"""Upload, sample library, live status and delete."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.adapters.db.models import (
    AuditLog,
    Bill,
    BillLine,
    CacheEntry,
    Check,
    Correction,
    Document,
    Extraction,
    Job,
    Page,
    PiiVault,
)
from backend.adapters.storage.local import FileStorage, file_key
from backend.config import Mode, Settings
from backend.core.pipeline.intake import EXTENSION, MIME, SNIFF_BYTES, sniff
from backend.worker.pipeline import FIRST_STEP, DocStatus, document_file_key
from backend.worker.runner import JobStatus

router = APIRouter(prefix="/api")

CHUNK = 1 << 20


class ReadSummary(BaseModel):
    pages_read: int
    text_source: str  # pdf_text | ocr | mixed
    ocr_confidence: float | None
    hard_scan: bool


class PageOut(BaseModel):
    page_no: int
    text_source: str
    engine: str
    ocr_confidence: float | None
    hard_scan: bool
    width: int
    height: int
    text: str
    masked_text: str | None
    lines: list[dict[str, Any]]
    prep: dict[str, Any]
    has_image: bool


class CheckOut(BaseModel):
    rule_id: str
    rule_version: int
    result: str
    message: str
    expected: str
    actual: str


class CheckSummary(BaseModel):
    failed: int
    warned: int
    passed: int


class DocumentOut(BaseModel):
    id: int
    filename: str
    status: str
    status_reason: str
    step: str | None
    mime: str
    size_bytes: int
    pages: int | None
    is_synthetic: bool
    source: str
    duplicate_of: int | None
    created_at: datetime
    read: ReadSummary | None = None
    doc_type: str | None = None
    checks: CheckSummary | None = None


class Rejected(BaseModel):
    filename: str
    reason: str


class UploadResult(BaseModel):
    accepted: list[DocumentOut]
    rejected: list[Rejected]


class SampleOut(BaseModel):
    id: str
    filename: str
    doc_type: str
    render: str


# ---------------------------------------------------------------- helpers


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.effective_settings()
    return settings


def _storage(request: Request) -> FileStorage:
    storage: FileStorage = request.app.state.storage
    return storage


def _summary(pages: list[Page]) -> ReadSummary | None:
    if not pages:
        return None
    sources = {p.text_source for p in pages}
    confs = [p.ocr_confidence for p in pages if p.ocr_confidence is not None]
    return ReadSummary(
        pages_read=len(pages),
        text_source=sources.pop() if len(sources) == 1 else "mixed",
        ocr_confidence=round(min(confs), 3) if confs else None,
        hard_scan=any(p.hard_scan for p in pages),
    )


def _out(
    doc: Document,
    job: Job | None,
    pages: list[Page] | None = None,
    checks: list[Check] | None = None,
) -> DocumentOut:
    return DocumentOut(
        id=doc.id,
        filename=doc.filename,
        status=doc.status,
        status_reason=doc.status_reason,
        step=job.step if job else None,
        mime=doc.mime,
        size_bytes=doc.size_bytes,
        pages=doc.pages,
        is_synthetic=doc.is_synthetic,
        source=doc.source,
        duplicate_of=doc.duplicate_of,
        created_at=doc.created_at,
        read=_summary(pages or []),
        doc_type=doc.doc_type,
        checks=CheckSummary(
            failed=sum(c.result == "fail" for c in checks),
            warned=sum(c.result == "warn" for c in checks),
            passed=sum(c.result == "pass" for c in checks),
        )
        if checks
        else None,
    )


def _checks_by_doc(s: Session, doc_ids: list[int]) -> dict[int, list[Check]]:
    out: dict[int, list[Check]] = {}
    if doc_ids:
        for c in s.scalars(select(Check).where(Check.document_id.in_(doc_ids))):
            out.setdefault(c.document_id, []).append(c)
    return out


def _pages_by_doc(s: Session, doc_ids: list[int]) -> dict[int, list[Page]]:
    out: dict[int, list[Page]] = {}
    if doc_ids:
        for p in s.scalars(select(Page).where(Page.document_id.in_(doc_ids))):
            out.setdefault(p.document_id, []).append(p)
    return out


def _audit(s: Session, action: str, target: str, details: dict[str, Any]) -> None:
    s.add(AuditLog(action=action, target=target, details=json.dumps(details)))


def _ensure_disk(settings: Settings) -> None:
    free_mb = shutil.disk_usage(settings.findoc_data_dir).free // 1_048_576
    if free_mb < settings.min_free_disk_mb:
        raise HTTPException(
            507, f"Uploads are paused: only {free_mb} MB of disk space left (needs 1 GB)."
        )


def _create(
    s: Session, *, sha: str, filename: str, mime: str, size: int, synthetic: bool, source: str
) -> tuple[Document, Job]:
    doc = Document(
        sha256=sha,
        filename=filename[:255],
        mime=mime,
        size_bytes=size,
        is_synthetic=synthetic,
        status=DocStatus.QUEUED,
        status_reason="",
        source=source,
    )
    s.add(doc)
    s.flush()
    job = Job(document_id=doc.id, step=FIRST_STEP, status=JobStatus.QUEUED, attempts=0)
    s.add(job)
    _audit(s, "upload", f"document:{doc.id}", {"source": source, "synthetic": synthetic})
    return doc, job


def _notify(request: Request) -> None:
    worker = getattr(request.app.state, "worker", None)
    if worker is not None:
        worker.notify()


def _clean_name(name: str | None) -> str:
    base = Path(name or "upload").name.strip()
    return "".join(ch for ch in base if ch.isprintable()) or "upload"


# ---------------------------------------------------------------- routes


@router.get("/documents")
def list_documents(request: Request, limit: int = 200) -> list[DocumentOut]:
    limit = max(1, min(limit, 500))
    with request.app.state.sessions() as s:
        rows = s.execute(
            select(Document, Job)
            .outerjoin(Job, Job.document_id == Document.id)
            .order_by(Document.id.desc())
            .limit(limit)
        ).all()
        ids = [d.id for d, _ in rows]
        pages, checks = _pages_by_doc(s, ids), _checks_by_doc(s, ids)
        return [_out(d, j, pages.get(d.id), checks.get(d.id)) for d, j in rows]


@router.get("/documents/{doc_id}")
def get_document(request: Request, doc_id: int) -> DocumentOut:
    with request.app.state.sessions() as s:
        row = s.execute(
            select(Document, Job)
            .outerjoin(Job, Job.document_id == Document.id)
            .where(Document.id == doc_id)
        ).first()
        if row is None:
            raise HTTPException(404, "Bill not found.")
        doc, job = row
        return _out(
            doc,
            job,
            _pages_by_doc(s, [doc_id]).get(doc_id),
            _checks_by_doc(s, [doc_id]).get(doc_id),
        )


ORDER = {"fail": 0, "warn": 1, "pass": 2}


@router.get("/documents/{doc_id}/checks")
def get_checks(request: Request, doc_id: int) -> list[CheckOut]:
    """Rule results for one bill, problems first."""
    with request.app.state.sessions() as s:
        if s.get(Document, doc_id) is None:
            raise HTTPException(404, "Bill not found.")
        rows = s.scalars(select(Check).where(Check.document_id == doc_id))
        out = [
            CheckOut(
                rule_id=c.rule_id,
                rule_version=c.rule_version,
                result=c.result,
                message=c.message,
                expected=c.expected,
                actual=c.actual,
            )  # fmt: skip
            for c in rows
        ]
    return sorted(out, key=lambda c: (ORDER.get(c.result, 3), c.rule_id))


@router.get("/documents/{doc_id}/pages")
def get_pages(request: Request, doc_id: int) -> list[PageOut]:
    """Raw reading of each page (stays on this computer; used by the review screen)."""
    with request.app.state.sessions() as s:
        if s.get(Document, doc_id) is None:
            raise HTTPException(404, "Bill not found.")
        pages = s.scalars(select(Page).where(Page.document_id == doc_id).order_by(Page.page_no))
        return [
            PageOut(
                page_no=p.page_no,
                text_source=p.text_source,
                engine=p.engine,
                ocr_confidence=p.ocr_confidence,
                hard_scan=p.hard_scan,
                width=p.width,
                height=p.height,
                text=p.text,
                masked_text=p.masked_text,
                lines=json.loads(p.lines_json),
                prep=json.loads(p.prep_json),
                has_image=bool(p.image_key),
            )
            for p in pages
        ]


@router.get("/documents/{doc_id}/pages/{page_no}/image")
def get_page_image(request: Request, doc_id: int, page_no: int) -> Response:
    with request.app.state.sessions() as s:
        page = s.scalar(select(Page).where(Page.document_id == doc_id, Page.page_no == page_no))
        if page is None or not page.image_key:
            raise HTTPException(404, "Page image not found.")
        key = page.image_key
    storage = _storage(request)
    if not storage.exists(key):
        raise HTTPException(404, "Page image not found.")
    return Response(
        storage.get(key), media_type="image/jpeg", headers={"Cache-Control": "no-store"}
    )


@router.post("/documents")
async def upload(request: Request, files: list[UploadFile]) -> UploadResult:
    settings = _settings(request)
    if settings.findoc_mode is Mode.DEMO:
        raise HTTPException(
            403,
            "Uploads are off in Demo mode. Try the sample bills, or switch to a real-data mode.",
        )
    if len(files) > settings.max_batch_files:
        raise HTTPException(413, f"Upload up to {settings.max_batch_files} files at once.")
    _ensure_disk(settings)
    storage = _storage(request)
    max_bytes = settings.max_file_mb * 1_048_576

    accepted: list[DocumentOut] = []
    rejected: list[Rejected] = []
    with request.app.state.sessions() as s:
        for f in files:
            name = _clean_name(f.filename)
            data = bytearray()
            while chunk := await f.read(CHUNK):
                data += chunk
                if len(data) > max_bytes:
                    break
            if len(data) > max_bytes:
                rejected.append(
                    Rejected(filename=name, reason=f"Larger than {settings.max_file_mb} MB.")
                )
                continue
            if not data:
                rejected.append(Rejected(filename=name, reason="The file is empty."))
                continue
            kind = sniff(bytes(data[:SNIFF_BYTES]))
            if kind is None:
                rejected.append(
                    Rejected(filename=name, reason="Not a PDF, JPEG, PNG, WebP or HEIC file.")
                )
                continue
            sha = hashlib.sha256(data).hexdigest()
            storage.put(file_key(sha, EXTENSION[kind]), bytes(data))
            # Uploads are never synthetic; this flag can't be changed later.
            doc, job = _create(
                s, sha=sha, filename=name, mime=MIME[kind], size=len(data),
                synthetic=False, source="upload",
            )  # fmt: skip
            accepted.append(_out(doc, job))
        s.commit()
    _notify(request)
    return UploadResult(accepted=accepted, rejected=rejected)


def _sample_manifest(settings: Settings) -> list[dict[str, Any]]:
    path = settings.samples_dir / "manifest.json"
    if not path.is_file():
        return []
    bills: list[dict[str, Any]] = json.loads(path.read_text())["bills"]
    return bills


@router.get("/samples")
def list_samples(request: Request) -> list[SampleOut]:
    return [
        SampleOut(
            id=b["id"], filename=Path(b["file"]).name, doc_type=b["doc_type"], render=b["render"]
        )
        for b in _sample_manifest(_settings(request))
    ]


@router.post("/samples/{sample_id}/process")
def process_sample(request: Request, sample_id: str) -> DocumentOut:
    settings = _settings(request)
    entry = next((b for b in _sample_manifest(settings) if b["id"] == sample_id), None)
    if entry is None:
        raise HTTPException(404, "Sample not found.")
    _ensure_disk(settings)
    samples_root = settings.samples_dir.resolve()
    path = (samples_root / entry["file"]).resolve()
    if not path.is_relative_to(samples_root) or not path.is_file():
        raise HTTPException(404, "Sample file missing.")
    data = path.read_bytes()
    kind = sniff(data[:SNIFF_BYTES])
    if kind is None:
        raise HTTPException(500, "Sample file is not a supported type.")
    sha = hashlib.sha256(data).hexdigest()
    _storage(request).put(file_key(sha, EXTENSION[kind]), data)
    with request.app.state.sessions() as s:
        doc, job = _create(
            s, sha=sha, filename=path.name, mime=MIME[kind], size=len(data),
            synthetic=True, source="sample",
        )  # fmt: skip
        s.commit()
        out = _out(doc, job)
    _notify(request)
    return out


@router.delete("/documents/{doc_id}", status_code=204, response_class=Response)
def delete_document(request: Request, doc_id: int) -> Response:
    storage = _storage(request)
    with request.app.state.sessions() as s:
        doc = s.get(Document, doc_id)
        if doc is None:
            raise HTTPException(404, "Bill not found.")
        keys = [document_file_key(doc)]
        keys += [p.image_key for p in s.scalars(select(Page).where(Page.document_id == doc_id))
                 if p.image_key]  # fmt: skip
        sha = doc.sha256
        # Children first, explicitly (no ORM relationships to order them).
        s.execute(sa_delete(Page).where(Page.document_id == doc_id))
        s.execute(sa_delete(PiiVault).where(PiiVault.document_id == doc_id))
        s.execute(sa_delete(CacheEntry).where(CacheEntry.document_id == doc_id))
        s.execute(sa_delete(Extraction).where(Extraction.document_id == doc_id))
        s.execute(sa_delete(Check).where(Check.document_id == doc_id))
        s.execute(sa_delete(Correction).where(Correction.document_id == doc_id))
        bill_ids = select(Bill.id).where(Bill.document_id == doc_id).scalar_subquery()
        s.execute(sa_delete(BillLine).where(BillLine.bill_id.in_(bill_ids)))
        s.execute(sa_delete(Bill).where(Bill.document_id == doc_id))
        s.execute(sa_delete(Job).where(Job.document_id == doc_id))
        s.execute(sa_delete(Document).where(Document.id == doc_id))
        _audit(s, "delete", f"document:{doc_id}", {})
        s.flush()
        others = s.scalar(select(func.count()).select_from(Document).where(Document.sha256 == sha))
        s.commit()
    if not others:
        for key in keys:
            storage.delete(key)
    return Response(status_code=204)

"""The ordered pipeline steps. Later milestones append read, mask, classify, extract,
validate and route; each step is idempotent so re-running it is always safe."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.adapters.db.models import Document, Page
from backend.adapters.ocr.models import ensure_models
from backend.adapters.storage.local import FileStorage, file_key
from backend.config import Settings
from backend.core.pipeline.intake import (
    EXTENSION,
    MIME,
    FileKind,
    IntakeLimits,
    IntakeRejected,
    check_size,
    inspect,
)
from backend.worker.read_task import PageRead, ReadConfig, read_image, read_pdf_page
from backend.worker.sandbox import SandboxCrashed, SandboxTimeout, run_isolated

log = logging.getLogger("findoc.pipeline")

KIND_BY_MIME = {mime: kind for kind, mime in MIME.items()}


class DocStatus:
    QUEUED = "queued"
    CHECKING_FILE = "checking_file"
    READING = "reading"
    RECEIVED = "received"  # passed every step that exists so far (M2: intake only)
    REJECTED = "rejected"
    DUPLICATE_FILE = "duplicate_file"
    FAILED = "failed"

    TERMINAL = frozenset({RECEIVED, REJECTED, DUPLICATE_FILE, FAILED})


@dataclass(frozen=True)
class StepContext:
    settings: Settings
    storage: FileStorage


@dataclass(frozen=True)
class StepOutcome:
    """`stop_status` ends the pipeline early with that document status."""

    stop_status: str | None = None
    reason: str = ""


StepFn = Callable[[StepContext, Session, Document], StepOutcome]


def limits_for(settings: Settings) -> IntakeLimits:
    return IntakeLimits(
        max_bytes=settings.max_file_mb * 1_048_576,
        max_pages=settings.max_pages,
        max_pixels=settings.max_megapixels * 1_000_000,
    )


def document_file_key(doc: Document) -> str:
    return file_key(doc.sha256, EXTENSION[KIND_BY_MIME[doc.mime]])


def step_intake(ctx: StepContext, session: Session, doc: Document) -> StepOutcome:
    kind = KIND_BY_MIME[doc.mime]
    data = ctx.storage.get(document_file_key(doc))
    limits = limits_for(ctx.settings)
    try:
        check_size(len(data), limits)
        insp = run_isolated(inspect, data, kind, limits, timeout=ctx.settings.intake_timeout_s)
    except IntakeRejected as exc:
        return StepOutcome(DocStatus.REJECTED, str(exc))
    except SandboxTimeout:
        return StepOutcome(DocStatus.REJECTED, "The file took too long to open; it may be damaged.")
    except SandboxCrashed:
        return StepOutcome(DocStatus.REJECTED, "The file could not be opened safely.")
    doc.pages = insp.pages

    earlier = session.scalar(
        select(Document)
        .where(
            Document.sha256 == doc.sha256,
            Document.id < doc.id,
            Document.status.not_in(
                [DocStatus.REJECTED, DocStatus.FAILED, DocStatus.DUPLICATE_FILE]
            ),
        )
        .order_by(Document.id)
        .limit(1)
    )
    if earlier is not None:
        doc.duplicate_of = earlier.id
        return StepOutcome(
            DocStatus.DUPLICATE_FILE,
            f"Same file as bill #{earlier.id} ({earlier.filename}); "
            "its result is reused at no cost.",
        )
    return StepOutcome()


def page_image_key(doc: Document, page_no: int) -> str:
    return f"{doc.sha256}.p{page_no}.jpg"


def read_config(settings: Settings) -> ReadConfig:
    have_models = ensure_models(settings.ocr_models_dir, allow_download=settings.ocr_model_download)
    return ReadConfig(
        dpi=settings.render_dpi,
        models_dir=settings.ocr_models_dir if have_models else None,
        hard_scan_confidence=settings.ocr_hard_scan_confidence,
    )


def _unreadable_page(page_no: int, why: str) -> PageRead:
    return PageRead(
        page_no=page_no, text_source="ocr", text="", lines=[], ocr_confidence=None,
        hard_scan=True, width=0, height=0, engine=why, image_jpeg=b"",
    )  # fmt: skip


def step_read(ctx: StepContext, session: Session, doc: Document) -> StepOutcome:
    """Steps 3-4: prepare each page and read its text (PDF text layer, else OCR).

    A page that times out or crashes the reader is stored as an unreadable hard scan
    rather than failing the bill, so the user can still review it by hand.
    """
    kind = KIND_BY_MIME[doc.mime]
    data = ctx.storage.get(document_file_key(doc))
    cfg = read_config(ctx.settings)
    timeout = ctx.settings.ocr_timeout_s
    results: list[PageRead] = []
    page_count = doc.pages or 1
    for index in range(page_count):
        try:
            if kind is FileKind.PDF:
                results.append(run_isolated(read_pdf_page, data, index, cfg, timeout=timeout))
            else:
                results.append(run_isolated(read_image, data, kind, cfg, timeout=timeout))
        except SandboxTimeout:
            results.append(_unreadable_page(index + 1, "timeout"))
        except SandboxCrashed:
            results.append(_unreadable_page(index + 1, "crashed"))

    # Idempotent: replace any pages from an earlier, interrupted attempt.
    session.execute(delete(Page).where(Page.document_id == doc.id))
    for r in results:
        key = page_image_key(doc, r.page_no)
        if r.image_jpeg:
            ctx.storage.put(key, r.image_jpeg)
        session.add(
            Page(
                document_id=doc.id,
                page_no=r.page_no,
                text_source=r.text_source,
                engine=r.engine,
                text=r.text,
                lines_json=json.dumps(r.lines),
                ocr_confidence=r.ocr_confidence,
                hard_scan=r.hard_scan,
                width=r.width,
                height=r.height,
                prep_json=json.dumps(r.prep),
                image_key=key if r.image_jpeg else "",
            )
        )
    log.info("document %s: read %s page(s)", doc.id, len(results))
    return StepOutcome()


# (step name, function, document status while it runs)
STEPS: list[tuple[str, StepFn, str]] = [
    ("intake", step_intake, DocStatus.CHECKING_FILE),
    ("read", step_read, DocStatus.READING),
]
FIRST_STEP = STEPS[0][0]
FINAL_STATUS = DocStatus.RECEIVED
DONE = "done"


def next_step(name: str) -> str:
    names = [s[0] for s in STEPS]
    i = names.index(name)
    return names[i + 1] if i + 1 < len(names) else DONE


def get_step(name: str) -> tuple[StepFn, str]:
    for step_name, fn, status in STEPS:
        if step_name == name:
            return fn, status
    raise KeyError(name)


__all__ = [
    "DONE",
    "FINAL_STATUS",
    "FIRST_STEP",
    "STEPS",
    "DocStatus",
    "FileKind",
    "StepContext",
    "StepOutcome",
    "document_file_key",
    "get_step",
    "limits_for",
    "next_step",
    "page_image_key",
]

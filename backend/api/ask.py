"""Ask FinDoc: questions about confirmed bills answered with guarded, read-only SQL."""

from __future__ import annotations

import sqlite3
import time
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from backend.adapters.db.models import Bill, Document, Question
from backend.adapters.llm.prompts import load_prompt
from backend.adapters.llm.router import LlmRouter, LlmUnavailable
from backend.adapters.llm.router import Request as LlmRequest
from backend.config import Mode, Settings
from backend.core.ask.answer import write_answer
from backend.core.ask.dates import resolve
from backend.core.ask.route import help_answer, route
from backend.core.ask.sql_guard import MAX_ROWS, SqlRefused, check_sql

router = APIRouter(prefix="/api/ask")

QUERY_TIMEOUT_S = 5.0
COULD_NOT = "I couldn't answer that reliably. The Reports page has your totals, fees and GST by month and vendor."
OUT_OF_SCOPE = "I can only answer questions about your uploaded bills."


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)


class FeedbackIn(BaseModel):
    feedback: Literal["helpful", "wrong"]


class SqlOut(BaseModel):
    sql: str


def run_readonly(
    db_path: str, sql: str, timeout: float = QUERY_TIMEOUT_S
) -> tuple[list[str], list[tuple[Any, ...]], bool]:
    """Run a checked SELECT on a separate read-only connection with a time limit."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=timeout)
    try:
        conn.execute("PRAGMA query_only = ON")
        deadline = time.monotonic() + timeout
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
        cur = conn.execute(sql)
        rows = cur.fetchmany(MAX_ROWS + 1)
        columns = [d[0] for d in cur.description or []]
        return columns, rows[:MAX_ROWS], len(rows) > MAX_ROWS
    finally:
        conn.close()


def sql_is_usable(db_path: str, data: dict[str, Any]) -> bool:
    """Validator for the router: only SQL that passes the guard AND compiles against the
    views is ever cached (never a refused or broken query)."""
    try:
        checked = check_sql(str(data.get("sql", "")))
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=QUERY_TIMEOUT_S)
        try:
            conn.execute(f"EXPLAIN QUERY PLAN {checked.sql}")
        finally:
            conn.close()
    except (SqlRefused, sqlite3.Error):
        return False
    return True


def _settings(request: Request) -> Settings:
    s: Settings = request.app.state.effective_settings()
    return s


def _log(request: Request, **fields: Any) -> int:
    with request.app.state.sessions() as s:
        q = Question(**fields)
        s.add(q)
        s.commit()
        return int(q.id)


@router.post("")
def ask(request: Request, body: AskIn, today: str = "") -> dict[str, Any]:
    settings = _settings(request)
    question = " ".join(body.question.split())
    on = date.fromisoformat(today) if today else date.today()
    beta = settings.findoc_mode is Mode.PRIVATE_REAL
    kind = route(question)
    if kind != "data":
        answer = help_answer(question) if kind == "help" else OUT_OF_SCOPE
        qid = _log(
            request,
            question=question,
            resolved=question,
            route=kind,
            sql="",
            row_count=0,
            answer=answer,
            status=kind,
        )
        return {
            "id": qid,
            "route": kind,
            "status": kind,
            "headline": answer,
            "columns": [],
            "rows": [],
            "sql": "",
            "beta": beta,
        }

    resolved = resolve(question, on)
    with request.app.state.sessions() as s:
        confirmed = s.scalar(select(func.count()).select_from(Bill)) or 0
        real_bills = s.scalar(
            select(func.count()).select_from(Bill).join(Document, Document.id == Bill.document_id).where(Document.is_synthetic.is_(False))
        ) or 0  # fmt: skip
    if confirmed == 0:
        answer = "There are no confirmed bills yet. Confirm some bills first, then ask again."
        qid = _log(
            request,
            question=question,
            resolved=resolved,
            route="data",
            sql="",
            row_count=0,
            answer=answer,
            status="no_data",
        )
        return {
            "id": qid,
            "route": "data",
            "status": "no_data",
            "headline": answer,
            "columns": [],
            "rows": [],
            "sql": "",
            "beta": beta,
        }

    llm: LlmRouter = request.app.state.llm
    prompt = load_prompt("ask_sql", settings.prompts_dir)
    db_path = str(settings.db_path)
    feedback = ""
    for attempt in range(2):
        text = (
            resolved
            if not feedback
            else f"{resolved}\n\nYour previous query was rejected: {feedback}. Write a corrected query."
        )
        try:
            result = llm.complete(
                LlmRequest(
                    task="ask_sql",
                    prompt=prompt,
                    values={"document": text},
                    is_synthetic=real_bills == 0,
                    tier=2,
                    schema=SqlOut,
                    escalate=attempt == 1,
                    use_cache=attempt == 0,  # cache the SQL (never the answer); retries skip it
                    validator=None if attempt else (lambda d: sql_is_usable(db_path, d)),
                )  # fmt: skip
            )
        except LlmUnavailable as exc:
            if attempt == 0 and any("failed checks" in r for r in exc.reasons):
                feedback = "the query used tables, columns or statements that are not allowed"
                continue
            break
        sql = (result.data or {}).get("sql", "")
        if not sql:
            feedback = "no query was returned"
            continue
        try:
            checked = check_sql(sql)
            columns, rows, truncated = run_readonly(db_path, checked.sql)
        except SqlRefused as exc:
            feedback = str(exc)
            continue
        except sqlite3.Error as exc:
            feedback = f"the query failed to run ({str(exc)[:120]})"
            continue
        written = write_answer(columns, rows, truncated)
        qid = _log(request, question=question, resolved=resolved, route="data", sql=checked.sql,
                   row_count=len(rows), answer=written["headline"], status="answered")  # fmt: skip
        return {
            "id": qid, "route": "data", "status": "answered", **written, "sql": checked.sql,
            "resolved": resolved, "confirmed_bills": confirmed, "truncated": truncated, "beta": beta,
        }  # fmt: skip

    qid = _log(
        request,
        question=question,
        resolved=resolved,
        route="data",
        sql="",
        row_count=0,
        answer=COULD_NOT,
        status="failed",
    )
    return {
        "id": qid,
        "route": "data",
        "status": "failed",
        "headline": COULD_NOT,
        "columns": [],
        "rows": [],
        "sql": "",
        "beta": beta,
    }


@router.post("/{question_id}/feedback")
def feedback(request: Request, question_id: int, body: FeedbackIn) -> dict[str, str]:
    with request.app.state.sessions() as s:
        q = s.get(Question, question_id)
        if q is None:
            raise HTTPException(404, "Question not found.")
        q.feedback = body.feedback
        s.commit()
    return {"status": "saved"}


@router.get("/history")
def history(request: Request, limit: int = 20) -> list[dict[str, Any]]:
    with request.app.state.sessions() as s:
        rows = s.scalars(
            select(Question).order_by(Question.id.desc()).limit(max(1, min(limit, 100)))
        )
        return [
            {
                "id": q.id,
                "question": q.question,
                "answer": q.answer,
                "status": q.status,
                "feedback": q.feedback,
            }
            for q in rows
        ]

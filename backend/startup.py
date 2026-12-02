"""Checks run on every launch (spec section 7). Each returns pass/warn/fail with a reason."""

from __future__ import annotations

import logging
import shutil
import uuid
from dataclasses import asdict, dataclass
from typing import Literal

from sqlalchemy import Engine

from backend.adapters.db.engine import migrations_current
from backend.config import LOCALHOST, AuthMode, Settings

Result = Literal["pass", "warn", "fail"]
log = logging.getLogger("findoc.startup")


@dataclass(frozen=True)
class CheckResult:
    name: str
    result: Result
    message: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


class UnsafeBindError(RuntimeError):
    pass


def ensure_data_dirs(settings: Settings) -> None:
    settings.findoc_data_dir.mkdir(parents=True, exist_ok=True)
    for sub in settings.data_subdirs():
        sub.mkdir(parents=True, exist_ok=True)


def check_bind(settings: Settings) -> CheckResult:
    if settings.findoc_bind == LOCALHOST:
        return CheckResult("bind", "pass", f"Listening on {LOCALHOST} only.")
    if settings.findoc_auth != AuthMode.ON:
        raise UnsafeBindError(
            f"FINDOC_BIND={settings.findoc_bind} exposes FinDoc to your network. "
            "Set FINDOC_AUTH=on first, or keep FINDOC_BIND=127.0.0.1."
        )
    return CheckResult("bind", "warn", f"LAN access on ({settings.findoc_bind}); login required.")


def check_data_dir_writable(settings: Settings) -> CheckResult:
    probe = settings.findoc_data_dir / f".write-test-{uuid.uuid4().hex}"
    try:
        probe.write_text("ok")
        probe.unlink()
    except OSError as exc:
        return CheckResult("data_dir", "fail", f"Data folder is not writable: {exc.strerror}")
    return CheckResult("data_dir", "pass", "Data folder is writable.")


def check_disk_space(settings: Settings) -> CheckResult:
    free_mb = shutil.disk_usage(settings.findoc_data_dir).free // (1024 * 1024)
    if free_mb < settings.min_free_disk_mb:
        return CheckResult(
            "disk", "warn", f"Only {free_mb} MB free. Uploads pause below 1 GB; free some space."
        )
    return CheckResult("disk", "pass", f"{free_mb} MB free.")


def check_migrations(engine: Engine, settings: Settings) -> CheckResult:
    if migrations_current(engine, settings.db_url):
        return CheckResult("migrations", "pass", "Database is up to date.")
    return CheckResult("migrations", "fail", "Database migrations are not up to date.")


def check_ai(settings: Settings) -> CheckResult:
    """Configured AI: key present for hosted models, Ollama reachable for local ones.
    Only Ollama (on this computer) is contacted; hosted providers are not called here."""
    from backend.adapters.llm.providers import LOCAL_PREFIXES, tiers
    from backend.adapters.llm.router import ollama_models

    problems = []
    for p in tiers(settings).values():
        if p.prefix in LOCAL_PREFIXES:
            if p.tier != 2:
                continue
            pulled = ollama_models(settings.ollama_url)
            name = p.model.split("/", 1)[1]
            if pulled is None:
                problems.append(f"Ollama isn't running at {settings.ollama_url}. Start Ollama.")
            elif name not in pulled:
                problems.append(f"Model {name} isn't downloaded. Run: ollama pull {name}")
        elif not p.api_key:
            problems.append(f"No API key for {p.model}. Add it to .env.")
    if problems:
        return CheckResult("ai", "warn", " ".join(dict.fromkeys(problems)))
    return CheckResult("ai", "pass", "AI provider configured.")


def check_rules(settings: Settings) -> CheckResult:
    from backend.adapters.rules_files import load_all

    try:
        rulesets = load_all(settings.rules_dir)
    except Exception as exc:
        return CheckResult("rules", "fail", f"Rules files are invalid: {exc}")
    versions = ", ".join(f"{k} {v.file_version}" for k, v in rulesets.items())
    log.info("rules loaded: %s", versions)
    return CheckResult("rules", "pass", f"Rules loaded ({versions}).")


MASKING_MODEL = "en_core_web_sm"


def check_masking_model() -> CheckResult:
    """The spaCy model that finds names for masking. Without it no bill can be masked,
    so say so at startup instead of failing at the masking step."""
    import importlib.util

    if importlib.util.find_spec(MASKING_MODEL) is None:
        return CheckResult(
            "masking",
            "fail",
            "The English name-detection model is missing, so bills can't be masked. "
            "Run `uv sync` again (it downloads from GitHub); see docs/troubleshooting.md.",
        )
    return CheckResult("masking", "pass", "Masking model installed.")


def run_startup_checks(engine: Engine, settings: Settings) -> list[CheckResult]:
    return [
        check_bind(settings),
        check_data_dir_writable(settings),
        check_disk_space(settings),
        check_migrations(engine, settings),
        check_ai(settings),
        check_rules(settings),
        check_masking_model(),
    ]

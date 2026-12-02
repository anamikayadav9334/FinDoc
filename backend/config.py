"""Application settings.

Priority (highest first): the `settings` table (Settings screen), then `.env` /
environment variables, then the defaults below. Code never hard-codes a model
name, key or limit; read them from here.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Mode(StrEnum):
    DEMO = "demo"
    PRIVATE_REAL = "private_real"
    REAL_PAID = "real_paid"


class AuthMode(StrEnum):
    OFF = "off"
    ON = "on"


LOCALHOST = "127.0.0.1"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    findoc_mode: Mode = Mode.DEMO
    findoc_auth: AuthMode = AuthMode.OFF
    findoc_bind: str = LOCALHOST
    findoc_port: int = 8000
    # Set by the Docker image. Inside a container the server must listen on 0.0.0.0;
    # FINDOC_BIND then controls the host-side publish address in docker-compose.yml.
    findoc_in_container: bool = False
    findoc_data_dir: Path = Path("./findoc-data")

    llm_tier1_model: str = "ollama/qwen2.5:7b"
    llm_main_model: str = ""  # empty: chosen by mode (see adapters/llm/providers.py)
    # Private mode's main model (local only). Empty: the default local vision model.
    # Small machines can use a smaller model, e.g. ollama/phi3 on 8 GB RAM.
    llm_private_model: str = ""
    # Context window asked of local models; Ollama's small default would cut long bills.
    llm_local_context: int = Field(default=8192, ge=2048, le=131072)
    llm_strong_model: str = ""  # tier 3, used only when tier 2 output fails; empty: none
    # Data policy per provider prefix: local | paid | free_hosted. Hosted providers are
    # free_hosted unless listed as paid here AND the paid-key confirmation is recorded.
    llm_provider_policy: str = "ollama=local"
    ollama_url: str = "http://localhost:11434"
    llm_timeout_local_s: float = Field(default=60, gt=0)
    llm_timeout_hosted_s: float = Field(default=30, gt=0)
    llm_retries: int = Field(default=2, ge=0, le=5)
    usd_inr: float = Field(default=85.0, gt=0)  # for cost estimates in paise
    # Set (as a timestamp) when the user ticks "This API key belongs to a paid account".
    paid_api_confirmed_at: str = ""
    llm_cache_days: int = Field(default=90, ge=0)

    gemini_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None

    monthly_spend_cap_inr: int = Field(default=200, ge=0)
    retention_days: int = Field(default=90, ge=0)
    max_file_mb: int = Field(default=20, gt=0)
    max_pages: int = Field(default=10, gt=0)
    review_confidence: float = Field(default=0.85, ge=0, le=1)
    rules_dir: Path = Path("./rules")
    prompts_dir: Path = Path("./prompts")
    idle_lock_minutes: float = Field(default=15, gt=0)  # PIN auto-lock
    home_state: str = "29"  # GST state code of your business; used when a buyer GSTIN is missing
    update_check: bool = False

    max_megapixels: int = Field(default=40, gt=0)
    max_batch_files: int = Field(default=50, gt=0)
    min_free_disk_mb: int = 1024

    samples_dir: Path = Path("./samples")
    worker_autostart: bool = True
    worker_threads: int = Field(default=1, ge=1, le=16)
    job_max_attempts: int = Field(default=3, ge=1)
    # When the AI service is down or busy (429/5xx/timeouts), wait and try again after
    # these many seconds; after the last one, fall back to manual entry with pre-fill.
    ai_retry_delays_s: list[int] = [60, 300, 900, 1800, 3600]
    intake_timeout_s: float = Field(default=30, gt=0)

    ocr_timeout_s: float = Field(default=60, gt=0)  # per page
    ocr_hard_scan_confidence: float = Field(default=0.80, ge=0, le=1)
    render_dpi: int = Field(default=200, ge=72, le=400)
    ocr_models_dir: Path = Path("./models")
    ocr_model_download: bool = True

    @property
    def listen_host(self) -> str:
        return "0.0.0.0" if self.findoc_in_container else self.findoc_bind

    @property
    def db_path(self) -> Path:
        return self.findoc_data_dir / "findoc.db"

    @property
    def db_url(self) -> str:
        return f"sqlite:///{self.db_path}"

    @property
    def key_file(self) -> Path:
        return self.findoc_data_dir / "vault.key"

    @property
    def files_dir(self) -> Path:
        return self.findoc_data_dir / "files"

    def data_subdirs(self) -> list[Path]:
        return [self.findoc_data_dir / n for n in ("files", "cache", "logs", "exports")]


# Keys the Settings screen may override (stored in the `settings` table).
# API keys are deliberately absent: they live only in .env or the key file.
DB_OVERRIDABLE: frozenset[str] = frozenset(
    {
        "findoc_mode",
        "llm_tier1_model",
        "llm_main_model",
        "llm_private_model",
        "llm_strong_model",
        "llm_provider_policy",
        "paid_api_confirmed_at",
        "home_state",
        "monthly_spend_cap_inr",
        "retention_days",
        "review_confidence",
        "update_check",
    }
)


@lru_cache
def get_settings() -> Settings:
    return Settings()


def apply_overrides(base: Settings, overrides: dict[str, str]) -> Settings:
    """Return a copy of `base` with allowed DB overrides applied and re-validated."""
    allowed = {k: v for k, v in overrides.items() if k in DB_OVERRIDABLE}
    if not allowed:
        return base
    merged = base.model_dump()
    merged.update(allowed)
    # Rebuild from the values already loaded only: never re-read .env here.
    return Settings(_env_file=None, **merged)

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
    llm_main_model: str = ""
    llm_provider_policy: str = ""
    ollama_url: str = "http://localhost:11434"

    gemini_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None

    monthly_spend_cap_inr: int = Field(default=200, ge=0)
    retention_days: int = Field(default=90, ge=0)
    max_file_mb: int = Field(default=20, gt=0)
    max_pages: int = Field(default=10, gt=0)
    review_confidence: float = Field(default=0.85, ge=0, le=1)
    rules_dir: Path = Path("./rules")
    update_check: bool = False

    max_megapixels: int = Field(default=40, gt=0)
    max_batch_files: int = Field(default=50, gt=0)
    min_free_disk_mb: int = 1024

    samples_dir: Path = Path("./samples")
    worker_autostart: bool = True
    worker_threads: int = Field(default=1, ge=1, le=16)
    job_max_attempts: int = Field(default=3, ge=1)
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
    return Settings.model_validate(merged)

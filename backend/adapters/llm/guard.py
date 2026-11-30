"""Data-policy guard: checked on every call, BEFORE anything is sent."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from backend.adapters.llm.providers import Policy, Provider
from backend.config import Mode, Settings
from backend.core.pipeline.mask import find_leaks


class PolicyRefused(Exception):
    """The call would break a data-safety rule. Nothing was sent."""


@dataclass(frozen=True)
class Payload:
    text: str  # the full outgoing prompt
    is_synthetic: bool
    known_pii: Sequence[str] = field(default_factory=tuple)  # this bill's vault values
    image: bytes | None = None
    image_redacted: bool = False


def check(provider: Provider, payload: Payload, settings: Settings) -> None:
    mode = settings.findoc_mode
    if mode is Mode.PRIVATE_REAL and not provider.is_local:
        raise PolicyRefused("Private mode uses local models only; nothing leaves this computer.")
    if payload.is_synthetic:
        return
    if mode is Mode.DEMO:
        raise PolicyRefused("Demo mode processes the fake sample bills only.")
    if provider.policy is Policy.FREE_HOSTED:
        raise PolicyRefused("Real bills are never sent to a free AI service.")
    if not provider.is_local:
        if find_leaks(payload.text, payload.known_pii):
            raise PolicyRefused("Personal details are still in the text; not sending it.")
        if payload.image is not None and not payload.image_redacted:
            raise PolicyRefused(
                "Images of real bills are sent only with personal details blacked out."
            )

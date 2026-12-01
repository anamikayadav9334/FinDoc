"""PIN lock for shared computers (and required for LAN access).

With a PIN set, the API answers only with a valid session cookie. Sessions end after
IDLE minutes without use; when none is left the data key is wiped from memory, so the
worker pauses and nothing encrypted can be read until the PIN is entered again.
Wrong PINs are slowed down: after 5 tries, waits of 1, 2, 4 ... minutes (max 15).
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.adapters import crypto
from backend.adapters.db.models import AuditLog
from backend.adapters.keystore import KeyStore, PinRules, WrongPin
from backend.config import AuthMode, Settings

COOKIE = "findoc_session"
FREE_TRIES = 5
MAX_WAIT_S = 15 * 60
# Reachable without a session: health/status for the shell and lock screen, unlocking.
OPEN_PATHS = {"/api/health", "/api/status", "/api/auth/unlock"}
# Reachable before a PIN exists when one is required (FINDOC_AUTH=on).
SETUP_PATHS = {"/api/setup/check", "/api/setup/complete", "/api/auth/pin"}


class LockState:
    def __init__(
        self, keystore: KeyStore, idle_minutes: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.keystore = keystore
        self.idle_s = idle_minutes * 60
        self.clock = clock
        self.sessions: dict[str, float] = {}
        self.failures = 0
        self.blocked_until = 0.0
        self._lock = threading.Lock()

    @property
    def pin_set(self) -> bool:
        return self.keystore.has_pin()

    def expire_idle(self) -> None:
        now = self.clock()
        with self._lock:
            for token, seen in list(self.sessions.items()):
                if now - seen > self.idle_s:
                    del self.sessions[token]
            if self.pin_set and not self.sessions and crypto.ready():
                crypto.clear()  # auto-lock: forget the key

    def valid(self, token: str | None) -> bool:
        self.expire_idle()
        with self._lock:
            if token and token in self.sessions:
                self.sessions[token] = self.clock()
                return True
            return False

    def check_pin(self, pin: str) -> bytes:
        """Verify a PIN (rate-limited). Returns the data key."""
        now = self.clock()
        if now < self.blocked_until:
            raise HTTPException(
                429,
                f"Too many wrong PINs. Try again in {int(self.blocked_until - now) + 1} seconds.",
            )
        try:
            key = self.keystore.unlock(pin)
        except WrongPin as exc:
            self.failures += 1
            if self.failures >= FREE_TRIES:
                self.blocked_until = now + min(60 * 2 ** (self.failures - FREE_TRIES), MAX_WAIT_S)
            raise HTTPException(401, "Wrong PIN.") from exc
        self.failures = 0
        return key

    def open_session(self, key: bytes) -> str:
        crypto.configure(key)
        token = secrets.token_urlsafe(32)
        with self._lock:
            self.sessions[token] = self.clock()
        return token

    def lock(self) -> None:
        with self._lock:
            self.sessions.clear()
        if self.pin_set:
            crypto.clear()


def _settings(request: Request) -> Settings:
    s: Settings = request.app.state.effective_settings()
    return s


def install_lock_middleware(app: FastAPI) -> None:
    @app.middleware("http")
    async def require_unlock(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        path = request.url.path
        if not path.startswith("/api/") or path in OPEN_PATHS:
            return await call_next(request)
        lock: LockState = request.app.state.lock
        base: Settings = request.app.state.base_settings
        if base.findoc_auth is AuthMode.ON and not lock.pin_set and path not in SETUP_PATHS:
            return JSONResponse({"detail": "pin_required"}, status_code=403)
        if lock.pin_set and not lock.valid(request.cookies.get(COOKIE)):
            return JSONResponse({"detail": "locked"}, status_code=401)
        return await call_next(request)


router = APIRouter(prefix="/api/auth")


class PinIn(BaseModel):
    pin: str = Field(min_length=1, max_length=64)


class PinChange(BaseModel):
    current: str | None = None
    new: str = Field(min_length=1, max_length=64)


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", path="/")


def _audit(request: Request, action: str) -> None:
    with request.app.state.sessions() as s:
        s.add(AuditLog(action=action, target="app", details=""))
        s.commit()


@router.post("/unlock")
def unlock(request: Request, body: PinIn, response: Response) -> dict[str, str]:
    lock: LockState = request.app.state.lock
    if not lock.pin_set:
        return {"status": "no_pin"}
    key = lock.check_pin(body.pin)
    _set_cookie(response, lock.open_session(key))
    request.app.state.worker.notify()
    return {"status": "unlocked"}


@router.post("/lock")
def lock_now(request: Request, response: Response) -> dict[str, str]:
    request.app.state.lock.lock()
    response.delete_cookie(COOKIE, path="/")
    return {"status": "locked"}


@router.post("/pin")
def set_or_change_pin(request: Request, body: PinChange, response: Response) -> dict[str, str]:
    lock: LockState = request.app.state.lock
    store: KeyStore = lock.keystore
    if lock.pin_set:
        if not body.current:
            raise HTTPException(422, "Enter your current PIN to change it.")
        key = lock.check_pin(body.current)
    else:
        key = store.load_plain()
    try:
        store.set_pin(body.new, key)
    except PinRules as exc:
        raise HTTPException(422, str(exc)) from exc
    _set_cookie(response, lock.open_session(key))  # stay unlocked after setting it
    _audit(request, "pin_changed" if body.current else "pin_set")
    return {"status": "pin_set"}


@router.delete("/pin")
def remove_pin(request: Request, body: PinIn) -> dict[str, str]:
    lock: LockState = request.app.state.lock
    if request.app.state.base_settings.findoc_auth is AuthMode.ON:
        raise HTTPException(409, "A PIN is required while LAN access (FINDOC_AUTH=on) is enabled.")
    if not lock.pin_set:
        return {"status": "no_pin"}
    key = lock.check_pin(body.pin)
    lock.keystore.remove_pin(key)
    crypto.configure(key)
    _audit(request, "pin_removed")
    return {"status": "pin_removed"}

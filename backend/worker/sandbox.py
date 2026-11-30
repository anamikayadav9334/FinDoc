"""Run untrusted-file parsing in a separate process with a time limit.

A malicious or pathological file can only hang or crash the child, never the app.
The child is long-lived (starting one costs ~0.2 s), killed and replaced on any
timeout or crash, and recycled every `RECYCLE_AFTER` tasks.
"""

from __future__ import annotations

import multiprocessing as mp
import sys
import threading
from collections.abc import Callable
from multiprocessing.connection import Connection
from typing import Any

_CTX: Any = mp.get_context("spawn" if sys.platform == "win32" else "forkserver")
if sys.platform != "win32":
    _CTX.set_forkserver_preload(
        [
            "pypdfium2",
            "PIL.Image",
            "cv2",
            "backend.core.pipeline.intake",
            "backend.worker.read_task",
        ]
    )

MEMORY_LIMIT_BYTES = 3 << 30  # 3 GB address space per child (OCR models), where supported
RECYCLE_AFTER = 50
START_TIMEOUT_S = 60.0


class SandboxTimeout(Exception):
    pass


class SandboxCrashed(Exception):
    pass


def _child_main(conn: Connection) -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))
    except (ImportError, ValueError, OSError):
        pass  # not supported on this OS (e.g. macOS, Windows)
    conn.send(("ready", None))
    while True:
        try:
            fn, args = conn.recv()
        except EOFError:
            return
        try:
            conn.send(("ok", fn(*args)))
        except BaseException as exc:  # re-raised in the parent
            conn.send(("err", exc))


class IsolatedRunner:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Any = None
        self._conn: Connection | None = None
        self._tasks = 0

    def _start(self) -> None:
        parent, child = _CTX.Pipe()
        proc = _CTX.Process(target=_child_main, args=(child,), daemon=True)
        proc.start()
        child.close()
        if not parent.poll(START_TIMEOUT_S):
            proc.kill()
            raise SandboxCrashed("parser process did not start")
        parent.recv()
        self._proc, self._conn, self._tasks = proc, parent, 0

    def _kill(self) -> None:
        if self._proc is not None:
            if self._proc.is_alive():
                self._proc.kill()
            self._proc.join(5)
        if self._conn is not None:
            self._conn.close()
        self._proc = self._conn = None

    def run(self, fn: Callable[..., Any], args: tuple[Any, ...], timeout: float) -> Any:
        with self._lock:
            if self._conn is None or self._tasks >= RECYCLE_AFTER or not self._proc.is_alive():
                self._kill()
                self._start()
            conn = self._conn
            assert conn is not None
            self._tasks += 1
            try:
                conn.send((fn, args))
                if not conn.poll(timeout):
                    self._kill()
                    raise SandboxTimeout(f"took longer than {timeout:.0f} s")
                status, value = conn.recv()
            except (EOFError, OSError, BrokenPipeError) as exc:
                code = self._proc.exitcode if self._proc is not None else None
                self._kill()
                raise SandboxCrashed(f"parser exited with code {code}") from exc
        if status == "err":
            raise value
        return value

    def close(self) -> None:
        with self._lock:
            self._kill()


_RUNNER = IsolatedRunner()


def run_isolated(fn: Callable[..., Any], *args: Any, timeout: float) -> Any:
    """Call `fn(*args)` in the sandbox process. `fn` and its result must be picklable."""
    return _RUNNER.run(fn, args, timeout)


def shutdown() -> None:
    _RUNNER.close()

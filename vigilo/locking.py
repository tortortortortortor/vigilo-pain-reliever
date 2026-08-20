"""Single-run lock.

A scheduled run and a hand-typed one can easily overlap. They would fight over
token.json and cookies.json, and a half-written cookie jar costs a BankID
ceremony to recover. The loser exits quietly with status 0 -- the winner is
already doing the work, so this is not a failure.
"""

from __future__ import annotations

import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager

from .errors import AlreadyRunning
from .storage import LOCK_PATH, ensure_state_dir


@contextmanager
def exclusive_run_lock() -> Iterator[None]:
    ensure_state_dir()
    fh = open(LOCK_PATH, "a+")
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyRunning("another vigilo run is in progress") from None
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        yield
    finally:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()

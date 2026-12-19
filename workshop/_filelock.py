"""Short, local transactions for workspace state files replaced atomically."""

import os
import threading
from contextlib import contextmanager
from pathlib import Path

from .review.records import regular

_WRITER = threading.Lock()


@contextmanager
def state_lock(target: Path):
    """Serialize read-modify-replace across threads and processes.

    The data file is replaced on each write. Lock a stable sibling instead.
    Closing its descriptor releases the lock, including on process exit.
    """
    with _WRITER:
        regular(target.parent, directory=True)
        lock = target.with_name(target.name + ".lock")
        try:
            if lock.exists() or lock.is_symlink() or lock.is_junction():
                regular(lock)
            fd = os.open(lock, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except OSError:
            raise ValueError("Cannot open the workspace state lock.") from None
        try:
            regular(lock)
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX)
            except OSError:
                raise ValueError("Workspace state is busy. Retry the operation.") from None
            yield
        finally:
            os.close(fd)

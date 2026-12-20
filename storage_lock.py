"""One process owns the JSON workspace, including offline maintenance commands."""
from contextlib import contextmanager
import fcntl
import os
from import_catalog import DATA


@contextmanager
def workspace_lock(directory=None):
    directory = DATA if directory is None else directory
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(directory / '.workspace.lock', os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Workspace is in use. Stop the service before maintenance.') from None
        yield
    finally:
        os.close(fd)

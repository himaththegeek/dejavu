import fcntl
import os


def get_lock(path):
    # open (or create) the lock file without following symlinks, with private perms
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    f = os.fdopen(fd, "r+")
    try:
        # ask the OS for an exclusive lock, and don't wait if it's taken
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except BlockingIOError:
        # someone else already has the lock
        f.close()
        return None

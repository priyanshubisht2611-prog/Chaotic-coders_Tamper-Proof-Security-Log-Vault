"""
Safe reading and writing of the JSON / text state files.

Writes are atomic (write to a temp file, then os.replace), and every
read-modify-write goes through a cross-process lock, so concurrent API
requests and background scripts can no longer corrupt a state file or let a
reader see a half-written one.

    with locked(path):
        data = read_json(path, default=[])
        data.append(item)
        write_json(path, data)
"""
import json
import os
import tempfile
import time
from contextlib import contextmanager

if os.name == "nt":
    import msvcrt
else:
    import fcntl


@contextmanager
def locked(path, timeout=10.0):
    """Exclusive inter-process lock tied to `path` (uses a sibling .lock file)."""
    lock_path = path + ".lock"
    os.makedirs(os.path.dirname(os.path.abspath(lock_path)), exist_ok=True)
    fh = open(lock_path, "a+")
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                if os.name == "nt":
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"Could not lock {path} within {timeout}s")
                time.sleep(0.02)
        yield
    finally:
        try:
            if os.name == "nt":
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        fh.close()


def read_json(path, default=None):
    """Return the parsed JSON in `path`, or `default` if it does not exist.
    Raises ValueError (with the path) if the file exists but is not valid JSON,
    instead of silently pretending it was empty."""
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    if not text.strip():
        return default
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Corrupt state file {path}: {e}") from e


def write_json(path, data, indent=2):
    """Atomically replace `path` with `data` serialised as JSON."""
    write_text(path, json.dumps(data, indent=indent, ensure_ascii=False) + "\n")


def write_text(path, text):
    """Atomically replace `path` with `text` (UTF-8)."""
    write_bytes(path, text.encode("utf-8"))


def write_bytes(path, data):
    """Atomically replace `path` with the raw bytes `data`.
    Used for logs.txt, whose bytes are evidence and must be kept exactly."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(50):           # Windows: a reader may briefly hold the file open
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                time.sleep(0.02)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def append_line(path, line):
    """Append one complete line (newline added) under the file's lock."""
    if not line.endswith("\n"):
        line += "\n"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with locked(path):
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())

"""
The one and only definition of how a log window is hashed.

Every component that seals or verifies a window (hash_windows.py, live_demo.py,
verification_core.py, verify.py, blockchain/*.py) must call window_hash() here,
so the sealer and the verifiers can never disagree again.

Version 2 (current)
    sha256( canonical JSON of {"v": 2, "prev": <previous hash hex>, "lines": [<line>, ...]} )
    - each line is the raw log line with only its line ending removed: exactly
      one "\\n" and at most one "\\r" before it (so CRLF and LF files hash the
      same, but any other whitespace, including extra "\\r", is evidence),
    - JSON encoding makes the line boundaries unambiguous, so moving text
      between two lines changes the hash (v1 did not: "ab"+"c" == "a"+"bc"),
    - the payload is hashed as the ORIGINAL bytes of each line: logs.txt is
      decoded with "surrogateescape", which keeps an invalid UTF-8 byte as a
      placeholder that turns back into the same byte when the payload is
      encoded. A lossy decode (errors="replace") would hash a broken byte and a
      real U+FFFD character the same, so swapping one for the other went unseen.

Version 1 (legacy, verification only)
    sha256( prev + "".join(line.strip() for line in lines) )
    Chain entries written before v2 have no "hash_version" field; verify them
    with window_hash(..., version=1).
"""
import hashlib
import json

HASH_VERSION = 2
GENESIS_HASH = "0" * 64


# Codec error handler that round-trips every byte of logs.txt (see above).
BYTE_SAFE = "surrogateescape"


def canonical_line(line):
    """A log line as it is hashed: its line ending removed, everything else kept.

    Only ONE "\\n" and at most ONE "\\r" before it are removed. rstrip("\\r\\n")
    removed any number of them, so appending "\\r\\r\\r" to a sealed line went
    unnoticed."""
    if line.endswith("\n"):
        line = line[:-1]
    if line.endswith("\r"):
        line = line[:-1]
    return line


def decode_log_bytes(data):
    """logs.txt bytes -> str without losing any byte (invalid UTF-8 bytes become
    placeholder characters that encode_log_text() turns back into the same bytes)."""
    return data.decode("utf-8", errors=BYTE_SAFE)


def encode_log_text(text):
    """Inverse of decode_log_bytes(): the exact original bytes."""
    return text.encode("utf-8", errors=BYTE_SAFE)


def display_line(line):
    """A line made safe for JSON files and screens: an invalid byte shows as U+FFFD.
    For display only, never for hashing."""
    return encode_log_text(line).decode("utf-8", errors="replace")


def split_log_lines(data):
    """Split raw logs.txt bytes into lines, keeping each trailing "\n".

    Only "\n" ends a line. (str.splitlines() would also split on characters
    such as U+2028 inside a line, so the sealer and the verifier could count
    lines differently.) A last piece without "\n" is returned as-is: it is a
    line still being written."""
    text = decode_log_bytes(bytes(data)) if isinstance(data, (bytes, bytearray)) else data
    lines = text.split("\n")
    result = [l + "\n" for l in lines[:-1]]
    if lines[-1]:
        result.append(lines[-1])
    return result


def window_hash(previous_hash, lines, version=HASH_VERSION):
    """Hex SHA-256 of one window.

    previous_hash: hex string of the previous window's hash (GENESIS_HASH for the first)
    lines:         the window's log lines, with or without trailing newlines
    version:       2 for new windows; 1 only to verify legacy chain entries
    """
    prev = previous_hash or ""
    if version == 1:
        combined = prev + "".join(l.strip() for l in lines)
        return hashlib.sha256(encode_log_text(combined)).hexdigest()
    if version != 2:
        raise ValueError(f"Unknown window hash version: {version}")
    payload = json.dumps(
        {"v": 2, "prev": prev, "lines": [canonical_line(l) for l in lines]},
        ensure_ascii=False, separators=(",", ":"), sort_keys=True,
    )
    return hashlib.sha256(encode_log_text(payload)).hexdigest()


def entry_version(entry):
    """Hash version used by a hash_chain.json entry (legacy entries have none)."""
    return int(entry.get("hash_version", 1))


def matches_seal(entry, lines):
    """True if `lines` reproduce the sealed window_hash of the hash_chain.json
    record `entry` (False for a malformed record)."""
    try:
        return window_hash(entry.get("previous_hash"), lines, version=entry_version(entry)) == entry.get("window_hash")
    except (AttributeError, TypeError, ValueError):
        return False


def to_bytes32(hex_hash):
    """'abc…' or '0xabc…' (64 hex chars) -> 32 raw bytes, for contract calls."""
    h = hex_hash[2:] if hex_hash.startswith(("0x", "0X")) else hex_hash
    b = bytes.fromhex(h)
    if len(b) != 32:
        raise ValueError(f"Expected a 32-byte hash, got {len(b)} bytes")
    return b


def from_bytes32(value):
    """bytes / HexBytes / hex string from web3 -> lowercase 64-char hex with no 0x.
    Normalises the web3 v6 vs v7 difference in HexBytes.hex()."""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    s = str(value)
    return (s[2:] if s.startswith(("0x", "0X")) else s).lower()

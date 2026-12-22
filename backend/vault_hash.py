"""
The one and only definition of how a log window is hashed.

Every component that seals or verifies a window (hash_windows.py, live_demo.py,
verification_core.py, verify.py, blockchain/*.py) must call window_hash() here,
so the sealer and the verifiers can never disagree again.

Version 2 (current)
    sha256( canonical JSON of {"v": 2, "prev": <previous hash hex>, "lines": [<line>, ...]} )
    - each line is the raw log line with only its trailing "\\r\\n" removed
      (inner and leading whitespace is evidence and is kept),
    - JSON encoding makes the line boundaries unambiguous, so moving text
      between two lines changes the hash (v1 did not: "ab"+"c" == "a"+"bc").

Version 1 (legacy, verification only)
    sha256( prev + "".join(line.strip() for line in lines) )
    Chain entries written before v2 have no "hash_version" field; verify them
    with window_hash(..., version=1).
"""
import hashlib
import json

HASH_VERSION = 2
GENESIS_HASH = "0" * 64


def canonical_line(line):
    """A log line as it is hashed: trailing CR/LF removed, everything else kept."""
    return line.rstrip("\r\n")


def split_log_lines(data):
    """Split raw logs.txt bytes into lines, keeping each trailing "\n".

    Only "\n" ends a line. (str.splitlines() would also split on characters
    such as U+2028 inside a line, so the sealer and the verifier could count
    lines differently.) A last piece without "\n" is returned as-is: it is a
    line still being written."""
    text = data.decode("utf-8", errors="replace") if isinstance(data, (bytes, bytearray)) else data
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
        return hashlib.sha256(combined.encode("utf-8")).hexdigest()
    if version != 2:
        raise ValueError(f"Unknown window hash version: {version}")
    payload = json.dumps(
        {"v": 2, "prev": prev, "lines": [canonical_line(l) for l in lines]},
        ensure_ascii=False, separators=(",", ":"), sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def entry_version(entry):
    """Hash version used by a hash_chain.json entry (legacy entries have none)."""
    return int(entry.get("hash_version", 1))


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

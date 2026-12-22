"""
Reading the local evidence (hash_chain.json + logs.txt) for the blockchain
scripts. Paths always come from backend/config.py, so the scripts work from
any working directory, and hashing always goes through backend/vault_hash.py,
so the scripts can never disagree with the sealer.

The scripts put backend/ on sys.path before importing this module.
"""
import config
import state_io
import vault_hash


def load_entries():
    """The window entries of hash_chain.json, sorted by window_id ([] if none)."""
    entries = state_io.read_json(config.CHAIN_FILE, default=[])
    if not isinstance(entries, list):
        raise ValueError(f"{config.CHAIN_FILE} should contain a JSON list of windows")
    return sorted(entries, key=lambda e: int(e["window_id"]))


def read_log_lines():
    """All lines of logs.txt ([] if the file does not exist)."""
    try:
        with open(config.LOG_FILE, "r", encoding="utf-8") as f:
            return f.readlines()
    except FileNotFoundError:
        return []


def sealed_hashes(entries):
    """{window_id: window hash as sealed in hash_chain.json}."""
    return {int(e["window_id"]): vault_hash.from_bytes32(e["window_hash"]) for e in entries}


def recompute_hashes(entries, log_lines):
    """{window_id: hash recomputed from the log lines, or None if lines are missing}.

    Windows are consecutive slices of logs.txt: each entry's `num_lines` lines
    follow the previous entry's. Each window is hashed with the hash version
    and previous_hash recorded in its own entry (vault_hash.window_hash).

    If a record was deleted from hash_chain.json (a gap in the window ids), we
    no longer know how many lines the missing window had. Instead of blaming
    every later window, we look for the line offset where the next window's
    lines reproduce its seal and continue from there. If no offset matches,
    the window keeps its expected position and is reported as changed."""
    result = {}
    position = 0
    expected_id = 0
    for entry in entries:
        window_id = int(entry["window_id"])
        count = int(entry["num_lines"])
        if window_id != expected_id:
            position = _find_offset(entry, log_lines, position)
        expected_id = window_id + 1
        lines = log_lines[position:position + count]
        position += count
        if len(lines) < count:
            result[window_id] = None
            continue
        result[window_id] = _hash_entry(entry, lines)
    return result


def _hash_entry(entry, lines):
    return vault_hash.window_hash(entry["previous_hash"], lines, version=vault_hash.entry_version(entry))


def _find_offset(entry, log_lines, start):
    """First offset >= start where `entry`'s lines hash to its sealed hash (else start)."""
    count = int(entry["num_lines"])
    sealed = vault_hash.from_bytes32(entry["window_hash"])
    for offset in range(start, len(log_lines) - count + 1):
        if _hash_entry(entry, log_lines[offset:offset + count]) == sealed:
            return offset
    return start

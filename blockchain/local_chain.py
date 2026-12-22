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


def read_log_lines(path=None):
    """All lines of logs.txt, or of the log file at `path` (e.g. in an archive
    folder); [] if the file does not exist."""
    try:
        with open(path or config.LOG_FILE, "r", encoding="utf-8") as f:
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

    Re-synchronisation: the expected position of a window is only a guess
    once something before it went wrong (a line was inserted or deleted, or a
    whole record was removed from hash_chain.json). So whenever the lines at
    the expected position do not reproduce a window's seal, we search for the
    offset where they do, starting right after the last window that DID
    match (lines before that are accounted for). Only the window that was
    really touched is then reported; later intact windows match again.
    If no offset reproduces the seal, the window keeps its expected position
    and is reported as changed (or None if the logs end too early).

    Cost: one extra scan of the remaining log per changed window, which is
    fine for the log sizes this project handles."""
    result = {}
    position = 0          # where the next window is expected to start
    verified_end = 0      # end of the last window whose lines matched its seal
    for entry in entries:
        window_id = int(entry["window_id"])
        count = int(entry["num_lines"])
        sealed = _sealed_or_none(entry)
        lines = log_lines[position:position + count]
        recomputed = _hash_entry(entry, lines) if len(lines) == count else None

        if recomputed != sealed and sealed is not None:
            offset = _find_offset(entry, log_lines, verified_end)
            if offset is not None:
                position, recomputed = offset, sealed

        if recomputed is not None and recomputed == sealed:
            verified_end = position + count
        result[window_id] = recomputed
        position += count
    return result


def _hash_entry(entry, lines):
    return vault_hash.window_hash(entry["previous_hash"], lines, version=vault_hash.entry_version(entry))


def _sealed_or_none(entry):
    """The entry's sealed hash as lowercase hex, or None if it is not a string
    (a corrupted record; there is then nothing to re-synchronise on)."""
    value = entry.get("window_hash")
    return vault_hash.from_bytes32(value) if isinstance(value, str) and value else None


def _find_offset(entry, log_lines, start):
    """First offset >= start where `entry`'s lines hash to its sealed hash, else None."""
    count = int(entry["num_lines"])
    sealed = _sealed_or_none(entry)
    for offset in range(start, len(log_lines) - count + 1):
        if _hash_entry(entry, log_lines[offset:offset + count]) == sealed:
            return offset
    return None

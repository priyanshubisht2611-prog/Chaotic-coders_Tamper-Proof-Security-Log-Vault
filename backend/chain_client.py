"""
Interface between Sentinel Vault and the LogVault smart contract.

This file is the contract between workstreams: verification_core.py and the
API call ONLY the functions below. The blockchain workstream implements them
(Merkle batch anchoring, access control, chain-id checks); everyone else may
rely on the names, arguments and return shapes documented here.

Window states returned by check_windows():
    "MATCH"            the window is anchored and the given hash matches the anchor
    "MISMATCH"         the window is anchored but the given hash differs from it
    "NOT_ON_CHAIN"     the window is not anchored (yet)
    "MISSING_LOCALLY"  the window is anchored but was not in the hashes given
                       (its local record was deleted)
"""

MATCH = "MATCH"
MISMATCH = "MISMATCH"
NOT_ON_CHAIN = "NOT_ON_CHAIN"
MISSING_LOCALLY = "MISSING_LOCALLY"


class ChainError(Exception):
    """The chain or contract is unreachable or misconfigured."""


class ChainClient:
    """A connected LogVault contract. Obtain one with get_client()."""

    chain_id = None       # int
    address = None        # checksum address string

    def anchored_batches(self):
        """All anchored batches, oldest first:
        [{"batch_id": int, "first_window_id": int, "last_window_id": int,
          "merkle_root": hex, "anchored_at": int (unix), "anchored_by": address}]"""
        raise NotImplementedError

    def check_windows(self, window_hashes):
        """window_hashes: {window_id: current hex hash recomputed from the logs}.
        Returns {window_id: {"state": MATCH|MISMATCH|NOT_ON_CHAIN|MISSING_LOCALLY,
                             "batch_id": int | None,
                             "anchored_hash": hex | None}}
        covering every id in window_hashes AND every anchored window id."""
        raise NotImplementedError

    def anchor_pending(self, chain_entries):
        """Anchor every entry of hash_chain.json that is not anchored yet, as one
        Merkle batch per call. chain_entries: the list from hash_chain.json.
        Returns {"anchored": [window_id, ...], "batch_id": int | None, "tx_hash": hex | None}."""
        raise NotImplementedError


def get_client():
    """Return (ChainClient, None) when the chain and a deployed contract are
    reachable, else (None, "human-readable reason"). Never raises."""
    return None, "Blockchain client not implemented yet"

// SPDX-License-Identifier: MIT
pragma solidity 0.8.34;

import {Ownable, Ownable2Step} from "@openzeppelin/contracts/access/Ownable2Step.sol";
import {MerkleProof} from "@openzeppelin/contracts/utils/cryptography/MerkleProof.sol";

/**
 * @title LogVault (v2): tamper-evident anchoring of Sentinel Vault log windows
 *
 * @notice The backend seals the security log into numbered windows (0, 1, 2, ...).
 * Each window has a 32-byte SHA-256 "window hash" that already chains to the
 * previous window (see backend/vault_hash.py). Instead of one transaction per
 * window, an allow-listed anchorer commits a contiguous RANGE of windows at once
 * as a single Merkle root (a "batch"). Batches form an append-only sequence:
 * the next batch must start exactly at `nextWindowId`, so there can be no gaps,
 * overlaps or rewrites.
 *
 * Merkle construction (identical to OpenZeppelin's StandardMerkleTree with
 * leaf types ["uint256", "bytes32"] and `sortLeaves: false`):
 *
 *   leaf(windowId, windowHash) =
 *       keccak256(bytes.concat(keccak256(abi.encode(uint256(windowId), windowHash))))
 *
 *   The leaves of a batch are taken in window order (firstWindowId first) and
 *   stored in a heap-shaped array `tree` of length 2n-1:
 *       tree[2n-2-i] = leaf_i                      for i = 0..n-1
 *       tree[k]      = hashPair(tree[2k+1], tree[2k+2])  for k = n-2 down to 0
 *       root         = tree[0]
 *   where hashPair(a, b) = keccak256(a < b ? a ++ b : b ++ a) (sorted pair,
 *   the convention OpenZeppelin's MerkleProof expects).
 *
 * Why the double hash: a 64-byte leaf preimage could otherwise be confused with
 * an internal node (two 32-byte children); hashing twice rules this out.
 * Why windowId is in the leaf: a proof for window 3 can never be replayed as
 * a proof for window 7, even if both had the same window hash.
 *
 * The contract recomputes the root from the window hashes passed in, and the
 * transaction reverts with RootMismatch if it differs from `merkleRoot`. That
 * catches any disagreement between the off-chain (Python) tree builder and this
 * contract at anchoring time instead of at verification time.
 */
contract LogVault is Ownable2Step {
    /// One anchored, contiguous range of windows. Packed into 4 storage slots.
    struct Batch {
        bytes32 merkleRoot; //      slot 0
        bytes32 lastWindowHash; //  slot 1 (hash of lastWindowId; the next batch chains to it)
        uint64 firstWindowId; //    slot 2
        uint64 lastWindowId; //     slot 2
        uint64 anchoredAt; //       slot 2 (block timestamp)
        address anchoredBy; //      slot 3
    }

    /// Batches in anchoring order; batchId is the index.
    Batch[] private _batches;

    /// The first window id that the next batch must start with.
    uint64 public nextWindowId;

    /// Accounts allowed to anchor batches (managed by the owner).
    mapping(address => bool) public isAnchorer;

    // ---- events ------------------------------------------------------------

    /// Emitted once per batch. `windowHashes` lets anyone rebuild the tree and
    /// pinpoint exactly which window changed if a local copy no longer matches.
    event BatchAnchored(
        uint256 indexed batchId,
        uint64 indexed firstWindowId,
        uint64 lastWindowId,
        bytes32 merkleRoot,
        bytes32 lastWindowHash,
        bytes32[] windowHashes,
        address indexed anchoredBy,
        uint64 anchoredAt
    );
    event AnchorerAdded(address indexed account);
    event AnchorerRemoved(address indexed account);

    // ---- errors (cheaper than revert strings, and easy to assert in tests) --

    error NotAnchorer(address account);
    error ZeroAddress();
    error EmptyBatch();
    error InvalidRange(uint64 firstWindowId, uint64 lastWindowId);
    error NotContiguous(uint64 expectedFirstWindowId, uint64 firstWindowId);
    error LengthMismatch(uint256 expected, uint256 actual);
    error LastHashMismatch();
    error RootMismatch(bytes32 expected, bytes32 computed);
    error BatchNotFound(uint256 batchId);
    error WindowNotAnchored(uint256 windowId);

    modifier onlyAnchorer() {
        if (!isAnchorer[msg.sender]) revert NotAnchorer(msg.sender);
        _;
    }

    /// The deployer becomes the owner and the first anchorer, so a fresh local
    /// deployment can anchor immediately.
    constructor() Ownable(msg.sender) {
        isAnchorer[msg.sender] = true;
        emit AnchorerAdded(msg.sender);
    }

    // ---- access control ----------------------------------------------------

    /// Allow `account` to anchor batches (e.g. a dedicated hot key on the server).
    function addAnchorer(address account) external onlyOwner {
        if (account == address(0)) revert ZeroAddress();
        if (!isAnchorer[account]) {
            isAnchorer[account] = true;
            emit AnchorerAdded(account);
        }
    }

    /// Revoke an anchorer, e.g. when its key is rotated or leaked.
    function removeAnchorer(address account) external onlyOwner {
        if (isAnchorer[account]) {
            isAnchorer[account] = false;
            emit AnchorerRemoved(account);
        }
    }

    // ---- anchoring ---------------------------------------------------------

    /**
     * @notice Anchor windows firstWindowId..lastWindowId (inclusive) as one batch.
     * @param firstWindowId  must equal nextWindowId (append-only, no gaps/overlaps)
     * @param lastWindowId   last window of the range (>= firstWindowId)
     * @param merkleRoot     root of the leaves described in the contract NatSpec
     * @param lastWindowHash window hash of lastWindowId (must equal windowHashes[last])
     * @param windowHashes   window hashes of the whole range, in window order;
     *                       only emitted in the event, never stored (cheap calldata)
     * @return batchId       index of the new batch
     */
    function anchorBatch(
        uint64 firstWindowId,
        uint64 lastWindowId,
        bytes32 merkleRoot,
        bytes32 lastWindowHash,
        bytes32[] calldata windowHashes
    ) external onlyAnchorer returns (uint256 batchId) {
        if (windowHashes.length == 0) revert EmptyBatch();
        if (lastWindowId < firstWindowId) revert InvalidRange(firstWindowId, lastWindowId);
        if (firstWindowId != nextWindowId) revert NotContiguous(nextWindowId, firstWindowId);
        uint256 expectedLength = uint256(lastWindowId) - firstWindowId + 1;
        if (windowHashes.length != expectedLength) revert LengthMismatch(expectedLength, windowHashes.length);
        if (windowHashes[windowHashes.length - 1] != lastWindowHash) revert LastHashMismatch();

        bytes32 computed = computeRoot(firstWindowId, windowHashes);
        if (computed != merkleRoot) revert RootMismatch(merkleRoot, computed);

        batchId = _batches.length;
        uint64 nowTs = uint64(block.timestamp);
        _batches.push(
            Batch({
                merkleRoot: merkleRoot,
                lastWindowHash: lastWindowHash,
                firstWindowId: firstWindowId,
                lastWindowId: lastWindowId,
                anchoredAt: nowTs,
                anchoredBy: msg.sender
            })
        );
        nextWindowId = lastWindowId + 1;

        emit BatchAnchored(
            batchId, firstWindowId, lastWindowId, merkleRoot, lastWindowHash, windowHashes, msg.sender, nowTs
        );
    }

    // ---- views -------------------------------------------------------------

    function batchCount() external view returns (uint256) {
        return _batches.length;
    }

    function getBatch(uint256 batchId) external view returns (Batch memory) {
        if (batchId >= _batches.length) revert BatchNotFound(batchId);
        return _batches[batchId];
    }

    /// Id of the batch that contains `windowId`. Binary search over the batch
    /// ranges: O(log batches), no extra storage per window.
    function batchOfWindow(uint256 windowId) public view returns (uint256) {
        if (windowId >= nextWindowId) revert WindowNotAnchored(windowId);
        uint256 low = 0;
        uint256 high = _batches.length - 1;
        while (low < high) {
            uint256 mid = (low + high) / 2;
            if (_batches[mid].lastWindowId < windowId) {
                low = mid + 1;
            } else {
                high = mid;
            }
        }
        return low;
    }

    /// True if `windowHash` is the anchored hash of `windowId`, proven by a
    /// Merkle `proof` against the root of the batch containing it. The leaf is
    /// derived here (not passed in) so a proof can only vouch for its own window.
    function verifyWindow(uint256 windowId, bytes32 windowHash, bytes32[] calldata proof)
        external
        view
        returns (bool)
    {
        if (windowId >= nextWindowId) return false;
        bytes32 root = _batches[batchOfWindow(windowId)].merkleRoot;
        return MerkleProof.verifyCalldata(proof, root, leafHash(windowId, windowHash));
    }

    // ---- Merkle helpers (pure; also handy for off-chain cross-checks) ------

    function leafHash(uint256 windowId, bytes32 windowHash) public pure returns (bytes32) {
        return keccak256(bytes.concat(keccak256(abi.encode(windowId, windowHash))));
    }

    /// Root of the batch tree described in the contract NatSpec.
    function computeRoot(uint256 firstWindowId, bytes32[] calldata windowHashes) public pure returns (bytes32) {
        uint256 n = windowHashes.length;
        if (n == 0) revert EmptyBatch();
        bytes32[] memory tree = new bytes32[](2 * n - 1);
        for (uint256 i = 0; i < n; i++) {
            tree[tree.length - 1 - i] = leafHash(firstWindowId + i, windowHashes[i]);
        }
        // Internal nodes, from the last one up to the root at index 0.
        for (uint256 k = n - 1; k > 0; k--) {
            tree[k - 1] = _hashPair(tree[2 * k - 1], tree[2 * k]);
        }
        return tree[0];
    }

    function _hashPair(bytes32 a, bytes32 b) private pure returns (bytes32) {
        return a < b ? keccak256(abi.encode(a, b)) : keccak256(abi.encode(b, a));
    }
}

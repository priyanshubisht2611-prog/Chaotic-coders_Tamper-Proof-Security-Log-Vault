/**
 * Known-answer Merkle vectors shared by the Hardhat tests and the Python tests
 * (backend/tests/test_chain_merkle.py). Both sides must reproduce the roots and
 * proofs that OpenZeppelin's StandardMerkleTree computes here, which is how we
 * know the Python tree, the JS library and the contract all agree.
 *
 *   node scripts/merkle-vectors.ts          # rewrite test/merkle_vectors.json
 */
import { createHash } from "node:crypto";
import { writeFileSync } from "node:fs";
import { fileURLToPath, pathToFileURL } from "node:url";
import { StandardMerkleTree } from "@openzeppelin/merkle-tree";

export const LEAF_TYPES = ["uint256", "bytes32"];

export interface MerkleVector {
  first_window_id: number;
  window_hashes: string[]; // 64 hex chars, no 0x (same format as hash_chain.json)
  root: string; // 0x-prefixed
  proofs: string[][]; // proofs[i] proves window first_window_id + i
}

/** Deterministic fake window hash: sha256("window-<id>"). */
export function fakeWindowHash(windowId: number): string {
  return createHash("sha256").update(`window-${windowId}`).digest("hex");
}

/** The batch tree exactly as LogVault.sol and backend/chain_client.py build it. */
export function batchTree(firstWindowId: number, windowHashes: string[]) {
  const values = windowHashes.map((h, i) => [BigInt(firstWindowId + i), `0x${h}`]);
  return StandardMerkleTree.of(values, LEAF_TYPES, { sortLeaves: false });
}

export function buildVectors(): MerkleVector[] {
  const cases: Array<[number, number]> = [
    [0, 1],
    [0, 2],
    [0, 3],
    [3, 5],
    [8, 8],
    [100, 7],
  ];
  return cases.map(([first, n]) => {
    const hashes = Array.from({ length: n }, (_, i) => fakeWindowHash(first + i));
    const tree = batchTree(first, hashes);
    return {
      first_window_id: first,
      window_hashes: hashes,
      root: tree.root,
      proofs: hashes.map((_, i) => tree.getProof(i)),
    };
  });
}

// Only write the file when run directly (the tests import this module).
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const out = fileURLToPath(new URL("../test/merkle_vectors.json", import.meta.url));
  writeFileSync(out, JSON.stringify(buildVectors(), null, 2) + "\n");
  console.log(`Wrote ${out}`);
}

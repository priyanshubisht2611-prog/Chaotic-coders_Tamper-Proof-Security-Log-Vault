/**
 * Tests for LogVault v2 (run with `npm test` or `npx hardhat test`).
 *
 * Covers: access control, owner transfer, batch contiguity (no gaps/overlaps),
 * input validation, events, batch lookups, Merkle proofs, and agreement between
 * the contract, OpenZeppelin's StandardMerkleTree and the shared vectors file
 * that the Python tests also check.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import { network } from "hardhat";
import { getAddress, type Hex } from "viem";
import { batchTree, buildVectors, fakeWindowHash, type MerkleVector } from "../scripts/merkle-vectors.ts";

const { viem } = await network.create();
const [owner, anchorer, stranger, newOwner] = await viem.getWalletClients();
const publicClient = await viem.getPublicClient();

const hex = (h: string): Hex => `0x${h}`;

async function deploy() {
  return viem.deployContract("LogVault");
}

/** Arguments for anchorBatch() covering windows first..first+n-1. */
function batchArgs(first: number, n: number) {
  const hashes = Array.from({ length: n }, (_, i) => fakeWindowHash(first + i));
  const tree = batchTree(first, hashes);
  return {
    hashes,
    tree,
    args: [BigInt(first), BigInt(first + n - 1), tree.root as Hex, hex(hashes[n - 1]), hashes.map(hex)] as const,
  };
}

describe("LogVault access control", () => {
  it("makes the deployer the owner and first anchorer", async () => {
    const vault = await deploy();
    assert.equal(await vault.read.owner(), getAddress(owner.account.address));
    assert.equal(await vault.read.isAnchorer([owner.account.address]), true);
    assert.equal(await vault.read.isAnchorer([stranger.account.address]), false);
  });

  it("rejects anchoring from an account that is not an anchorer", async () => {
    const vault = await deploy();
    const { args } = batchArgs(0, 2);
    await viem.assertions.revertWithCustomErrorWithArgs(
      vault.write.anchorBatch(args, { account: stranger.account }),
      vault,
      "NotAnchorer",
      [getAddress(stranger.account.address)],
    );
  });

  it("lets the owner add and remove anchorers, with events", async () => {
    const vault = await deploy();
    await viem.assertions.emitWithArgs(
      vault.write.addAnchorer([anchorer.account.address]),
      vault,
      "AnchorerAdded",
      [getAddress(anchorer.account.address)],
    );
    await vault.write.anchorBatch(batchArgs(0, 1).args, { account: anchorer.account });
    assert.equal(await vault.read.nextWindowId(), 1n);

    await viem.assertions.emitWithArgs(
      vault.write.removeAnchorer([anchorer.account.address]),
      vault,
      "AnchorerRemoved",
      [getAddress(anchorer.account.address)],
    );
    await viem.assertions.revertWithCustomError(
      vault.write.anchorBatch(batchArgs(1, 1).args, { account: anchorer.account }),
      vault,
      "NotAnchorer",
    );
  });

  it("only the owner can manage anchorers", async () => {
    const vault = await deploy();
    await viem.assertions.revertWithCustomErrorWithArgs(
      vault.write.addAnchorer([stranger.account.address], { account: stranger.account }),
      vault,
      "OwnableUnauthorizedAccount",
      [getAddress(stranger.account.address)],
    );
    await viem.assertions.revertWithCustomError(
      vault.write.removeAnchorer([owner.account.address], { account: stranger.account }),
      vault,
      "OwnableUnauthorizedAccount",
    );
    await viem.assertions.revertWithCustomError(
      vault.write.addAnchorer(["0x0000000000000000000000000000000000000000"]),
      vault,
      "ZeroAddress",
    );
  });

  it("transfers ownership in two steps", async () => {
    const vault = await deploy();
    await vault.write.transferOwnership([newOwner.account.address]);
    // Not effective until the new owner accepts (protects against typos).
    assert.equal(await vault.read.owner(), getAddress(owner.account.address));
    await viem.assertions.revertWithCustomError(
      vault.write.acceptOwnership({ account: stranger.account }),
      vault,
      "OwnableUnauthorizedAccount",
    );
    await viem.assertions.emitWithArgs(
      vault.write.acceptOwnership({ account: newOwner.account }),
      vault,
      "OwnershipTransferred",
      [getAddress(owner.account.address), getAddress(newOwner.account.address)],
    );
    assert.equal(await vault.read.owner(), getAddress(newOwner.account.address));
    // The old owner lost its admin rights; the new owner has them.
    await viem.assertions.revertWithCustomError(
      vault.write.addAnchorer([stranger.account.address]),
      vault,
      "OwnableUnauthorizedAccount",
    );
    await vault.write.addAnchorer([stranger.account.address], { account: newOwner.account });
    assert.equal(await vault.read.isAnchorer([stranger.account.address]), true);
  });
});

describe("LogVault batch anchoring", () => {
  it("stores the batch and emits BatchAnchored with every field", async () => {
    const vault = await deploy();
    const { args, hashes, tree } = batchArgs(0, 3);
    const txHash = await vault.write.anchorBatch(args);
    const receipt = await publicClient.waitForTransactionReceipt({ hash: txHash });
    const block = await publicClient.getBlock({ blockNumber: receipt.blockNumber });

    await viem.assertions.emitWithArgs(txHash, vault, "BatchAnchored", [
      0n,
      0n,
      2n,
      tree.root as Hex,
      hex(hashes[2]),
      hashes.map(hex),
      getAddress(owner.account.address),
      block.timestamp,
    ]);

    const batch = await vault.read.getBatch([0n]);
    assert.equal(batch.merkleRoot, tree.root);
    assert.equal(batch.lastWindowHash, hex(hashes[2]));
    assert.equal(batch.firstWindowId, 0n);
    assert.equal(batch.lastWindowId, 2n);
    assert.equal(batch.anchoredAt, block.timestamp);
    assert.equal(batch.anchoredBy, getAddress(owner.account.address));
    assert.equal(await vault.read.batchCount(), 1n);
    assert.equal(await vault.read.nextWindowId(), 3n);
  });

  it("requires batches to be contiguous: no gaps, overlaps or duplicates", async () => {
    const vault = await deploy();
    // The first batch must start at window 0.
    await viem.assertions.revertWithCustomErrorWithArgs(
      vault.write.anchorBatch(batchArgs(1, 2).args),
      vault,
      "NotContiguous",
      [0n, 1n],
    );
    await vault.write.anchorBatch(batchArgs(0, 3).args); // windows 0..2

    // Exact duplicate of the batch that was just anchored.
    await viem.assertions.revertWithCustomErrorWithArgs(
      vault.write.anchorBatch(batchArgs(0, 3).args),
      vault,
      "NotContiguous",
      [3n, 0n],
    );
    // Overlap: 2..4 re-anchors window 2.
    await viem.assertions.revertWithCustomErrorWithArgs(
      vault.write.anchorBatch(batchArgs(2, 3).args),
      vault,
      "NotContiguous",
      [3n, 2n],
    );
    // Gap: 4..5 skips window 3.
    await viem.assertions.revertWithCustomErrorWithArgs(
      vault.write.anchorBatch(batchArgs(4, 2).args),
      vault,
      "NotContiguous",
      [3n, 4n],
    );
    await vault.write.anchorBatch(batchArgs(3, 2).args); // windows 3..4
    assert.equal(await vault.read.nextWindowId(), 5n);
    assert.equal(await vault.read.batchCount(), 2n);
  });

  it("validates the range, the hash list, the last hash and the root", async () => {
    const vault = await deploy();
    const { args } = batchArgs(0, 3);
    const [first, last, root, lastHash, hashes] = args;

    await viem.assertions.revertWithCustomError(
      vault.write.anchorBatch([first, last, root, lastHash, []]),
      vault,
      "EmptyBatch",
    );
    await viem.assertions.revertWithCustomErrorWithArgs(
      vault.write.anchorBatch([2n, 1n, root, lastHash, hashes]),
      vault,
      "InvalidRange",
      [2n, 1n],
    );
    await viem.assertions.revertWithCustomErrorWithArgs(
      vault.write.anchorBatch([first, 3n, root, lastHash, hashes]),
      vault,
      "LengthMismatch",
      [4n, 3n],
    );
    await viem.assertions.revertWithCustomError(
      vault.write.anchorBatch([first, last, root, hashes[0], hashes]),
      vault,
      "LastHashMismatch",
    );
    const wrongRoot = hex("11".repeat(32));
    await viem.assertions.revertWithCustomErrorWithArgs(
      vault.write.anchorBatch([first, last, wrongRoot, lastHash, hashes]),
      vault,
      "RootMismatch",
      [wrongRoot, root],
    );
    assert.equal(await vault.read.batchCount(), 0n);
  });

  it("finds the batch of any anchored window", async () => {
    const vault = await deploy();
    // Batches of sizes 1, 4, 2, 3: windows 0 | 1..4 | 5..6 | 7..9
    let next = 0;
    for (const size of [1, 4, 2, 3]) {
      await vault.write.anchorBatch(batchArgs(next, size).args);
      next += size;
    }
    const expected = [0, 1, 1, 1, 1, 2, 2, 3, 3, 3];
    for (let w = 0; w < expected.length; w++) {
      assert.equal(await vault.read.batchOfWindow([BigInt(w)]), BigInt(expected[w]), `window ${w}`);
    }
    await viem.assertions.revertWithCustomErrorWithArgs(
      vault.read.batchOfWindow([10n]),
      vault,
      "WindowNotAnchored",
      [10n],
    );
    await viem.assertions.revertWithCustomErrorWithArgs(
      vault.read.getBatch([4n]),
      vault,
      "BatchNotFound",
      [4n],
    );
  });

  it("keeps gas per window low as the batch grows", async () => {
    const gasPerWindow: number[] = [];
    for (const size of [1, 8, 32]) {
      const vault = await deploy();
      const hash = await vault.write.anchorBatch(batchArgs(0, size).args);
      const receipt = await publicClient.waitForTransactionReceipt({ hash });
      gasPerWindow.push(Number(receipt.gasUsed) / size);
    }
    // One tx per window used to cost ~140k gas. A batch amortises the fixed cost.
    assert.ok(gasPerWindow[1] < 30_000, `8-window batch: ${gasPerWindow[1]} gas/window`);
    assert.ok(gasPerWindow[2] < 15_000, `32-window batch: ${gasPerWindow[2]} gas/window`);
  });
});

describe("LogVault Merkle proofs", () => {
  it("accepts valid proofs and rejects wrong hashes, wrong windows and wrong proofs", async () => {
    const vault = await deploy();
    await vault.write.anchorBatch(batchArgs(0, 2).args); // batch 0: windows 0..1
    const { hashes, tree } = batchArgs(2, 5); // batch 1: windows 2..6
    await vault.write.anchorBatch(batchArgs(2, 5).args);

    for (let i = 0; i < hashes.length; i++) {
      const proof = tree.getProof(i) as Hex[];
      assert.equal(await vault.read.verifyWindow([BigInt(2 + i), hex(hashes[i]), proof]), true);
    }
    const proof3 = tree.getProof(1) as Hex[]; // proves window 3
    // A changed window hash is rejected.
    assert.equal(await vault.read.verifyWindow([3n, hex("ab".repeat(32)), proof3]), false);
    // The same (hash, proof) cannot be claimed for another window id.
    assert.equal(await vault.read.verifyWindow([4n, hex(hashes[1]), proof3]), false);
    // A corrupted proof is rejected.
    const badProof = [...proof3];
    badProof[0] = hex("00".repeat(32));
    assert.equal(await vault.read.verifyWindow([3n, hex(hashes[1]), badProof]), false);
    // Windows that are not anchored yet are never "verified".
    assert.equal(await vault.read.verifyWindow([7n, hex(fakeWindowHash(7)), []]), false);
  });
});

describe("Merkle vectors shared with the Python tests", () => {
  const vectors: MerkleVector[] = JSON.parse(
    readFileSync(new URL("./merkle_vectors.json", import.meta.url), "utf-8"),
  );

  it("test/merkle_vectors.json is up to date with @openzeppelin/merkle-tree", () => {
    // If this fails, regenerate with `node scripts/merkle-vectors.ts`.
    assert.deepEqual(vectors, buildVectors());
  });

  it("the contract computes the same roots and leaves as the library", async () => {
    const vault = await deploy();
    for (const v of vectors) {
      const root = await vault.read.computeRoot([BigInt(v.first_window_id), v.window_hashes.map(hex)]);
      assert.equal(root, v.root, `root for ${v.window_hashes.length} leaves from ${v.first_window_id}`);
    }
    const tree = batchTree(5, [fakeWindowHash(5)]);
    assert.equal(await vault.read.leafHash([5n, hex(fakeWindowHash(5))]), tree.leafHash([5n, hex(fakeWindowHash(5))]));
  });

  it("the library's proofs verify on-chain for every vector", async () => {
    for (const v of vectors) {
      const vault = await deploy();
      // Fill windows before the vector's range so its batch can start at first_window_id.
      if (v.first_window_id > 0) {
        await vault.write.anchorBatch(batchArgs(0, v.first_window_id).args);
      }
      const n = v.window_hashes.length;
      await vault.write.anchorBatch([
        BigInt(v.first_window_id),
        BigInt(v.first_window_id + n - 1),
        v.root as Hex,
        hex(v.window_hashes[n - 1]),
        v.window_hashes.map(hex),
      ]);
      for (let i = 0; i < n; i++) {
        const ok = await vault.read.verifyWindow([
          BigInt(v.first_window_id + i),
          hex(v.window_hashes[i]),
          v.proofs[i] as Hex[],
        ]);
        assert.equal(ok, true, `vector from ${v.first_window_id}, leaf ${i}`);
      }
    }
  });
});

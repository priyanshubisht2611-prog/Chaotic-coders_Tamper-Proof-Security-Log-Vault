import { defineConfig } from "hardhat/config";
import hardhatViem from "@nomicfoundation/hardhat-viem";
import hardhatViemAssertions from "@nomicfoundation/hardhat-viem-assertions";
import hardhatNodeTestRunner from "@nomicfoundation/hardhat-node-test-runner";

export default defineConfig({
  plugins: [hardhatViem, hardhatViemAssertions, hardhatNodeTestRunner],
  solidity: {
    // Keep in sync with the exact `pragma solidity` in contracts/LogVault.sol.
    version: "0.8.34",
    settings: {
      optimizer: { enabled: true, runs: 200 },
      // "cancun" is supported by Hardhat's node and by current public testnets;
      // the compiler default ("osaka") is not available everywhere yet.
      evmVersion: "cancun",
    },
  },
});

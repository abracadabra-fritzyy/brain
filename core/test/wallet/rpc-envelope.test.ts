import { describe, expect, it } from "vitest";
import { jsonRpc } from "../../src/wallet/rpc.js";
import type { Deps } from "../../src/wallet/endpoints.js";

const deps = (body: string): Deps =>
  ({ fetch: async () => new Response(body, { status: 200 }) }) as unknown as Deps;

describe("jsonRpc answer envelope", () => {
  it("reads a JSON null answer as no result, not as a crash", async () => {
    await expect(jsonRpc(deps("null"), "https://node.example", "getBalance", [])).rejects.toThrow(
      "rpc getBalance: the node sent no result",
    );
  });

  it("does not read an answer naming a different request as ours", async () => {
    const body = JSON.stringify({ jsonrpc: "2.0", id: 2, result: { value: 7 } });
    await expect(jsonRpc(deps(body), "https://node.example", "getBalance", [])).rejects.toThrow(
      "rpc getBalance: the node answered a different request",
    );
  });

  it("still reads our own answer, with or without an id", async () => {
    for (const body of [
      JSON.stringify({ jsonrpc: "2.0", id: 1, result: { value: 7 } }),
      JSON.stringify({ result: { value: 7 } }),
      JSON.stringify({ jsonrpc: "2.0", id: 1, result: null }),
    ]) {
      await jsonRpc(deps(body), "https://node.example", "getBalance", []);
    }
    await expect(
      jsonRpc(deps(JSON.stringify({ jsonrpc: "2.0", id: 1, result: { value: 7 } })), "https://node.example", "getBalance", []),
    ).resolves.toEqual({ value: 7 });
    await expect(
      jsonRpc(deps(JSON.stringify({ jsonrpc: "2.0", id: 1, result: null })), "https://node.example", "eth_getTransactionReceipt", []),
    ).resolves.toBeNull();
  });
});

import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { Sealer } from "../../src/config/secrets.js";
import { DEFAULT_AGENT_TIMEOUT_SECS, SettingsStore } from "../../src/config/store.js";

const storeWith = (settings: unknown): SettingsStore => {
  const dir = mkdtempSync(join(tmpdir(), "settings-shape-"));
  writeFileSync(join(dir, "core-settings.json"), JSON.stringify(settings));
  return new SettingsStore(dir, new Sealer("test master key"));
};

describe("core settings file shapes", () => {
  it("a field in the wrong shape reads as its default instead of crashing its readers", () => {
    const store = storeWith({
      agentTimeoutSecs: "soon",
      localAi: { runtimeEnabled: "yes", apiKeySealed: 42 },
      models: null,
      modelRegistry: "nope",
      credentials: null,
    });
    expect(store.agentTimeoutSecs).toBe(DEFAULT_AGENT_TIMEOUT_SECS);
    expect(store.snapshot.localAi).toEqual({
      runtimeEnabled: false,
      optInConfirmed: false,
      nativeToolCalling: true,
    });
    expect(store.snapshot.models.default_model).toBeUndefined();
    expect(store.snapshot.modelRegistry.filter(() => true)).toEqual([]);
    store.storeCredential("provider", "token", true);
    expect(store.credential("provider")).toBe("token");
  });

  it("one bad field does not discard the valid settings beside it", () => {
    const store = storeWith({
      agentTimeoutSecs: 300,
      models: { default_model: "some-model", broken: 7 },
      modelRegistry: [
        { id: "m1", provider: "local-openai", context_window: 8192 },
        { id: "m2", provider: "local-openai", context_window: "wide" },
        { id: "m3", provider: "local-openai" },
        { provider: "local-openai", context_window: 4096 },
      ],
      credentials: {
        kept: { tokenSealed: "sealed-value", active: true },
        dropped: { tokenSealed: 9, active: true },
      },
    });
    expect(store.agentTimeoutSecs).toBe(300);
    expect(store.snapshot.models).toEqual({ default_model: "some-model" });
    // m2/m3 keep their registration, windowless (the Gateway default
    // budget applies); only the id-less entry is dropped. Dropping m2/m3
    // here would let the next unrelated save() durably delete them.
    expect(store.snapshot.modelRegistry.map((m) => m.id)).toEqual(["m1", "m2", "m3"]);
    expect(store.snapshot.modelRegistry[0]?.context_window).toBe(8192);
    expect(store.snapshot.modelRegistry[1]?.context_window).toBeUndefined();
    expect(store.snapshot.modelRegistry[2]?.context_window).toBeUndefined();
    expect(Object.keys(store.snapshot.credentials)).toEqual(["kept"]);
  });
});

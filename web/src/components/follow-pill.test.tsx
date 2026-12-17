import { describe, expect, it, vi } from "vitest"

// Capture the effect and the state setter instead of mounting in a DOM
// (the web tests run in node): what matters is which window events the
// pill re-checks its scroll threshold on.
const captured: { effect?: () => void | (() => void); setShown: ReturnType<typeof vi.fn> } = {
  setShown: vi.fn(),
}
vi.mock("react", () => ({
  useState: () => [false, captured.setShown],
  useEffect: (effect: () => void | (() => void)) => {
    captured.effect = effect
  },
}))

import { FollowPill } from "@/components/follow-pill"

describe("the follow pill", () => {
  it("re-checks its threshold on resize, not only on scroll", () => {
    const listeners = new Map<string, () => void>()
    const fakeWindow = {
      scrollY: 700,
      innerHeight: 1000,
      addEventListener: (name: string, fn: () => void) => listeners.set(name, fn),
      removeEventListener: (name: string) => listeners.delete(name),
    }
    vi.stubGlobal("window", fakeWindow)
    try {
      FollowPill()
      const cleanup = captured.effect?.()
      // 700 > 0.6 * 1000: shown after the hero.
      expect(captured.setShown).toHaveBeenLastCalledWith(true)
      // A taller viewport puts the same scroll position back inside the
      // hero; without a resize listener the pill stayed shown.
      fakeWindow.innerHeight = 2000
      expect(listeners.has("resize")).toBe(true)
      listeners.get("resize")?.()
      expect(captured.setShown).toHaveBeenLastCalledWith(false)
      if (typeof cleanup === "function") cleanup()
      expect(listeners.size).toBe(0)
    } finally {
      vi.unstubAllGlobals()
    }
  })
})

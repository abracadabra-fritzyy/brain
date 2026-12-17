import { describe, expect, it, vi } from "vitest"

// Capture the state initializer instead of mounting a canvas (the web tests
// run in node): what matters is the speed the scene starts at, before any
// effect has run.
const captured: { initial?: unknown } = {}
vi.mock("react", () => ({
  useState: (initial: unknown) => {
    captured.initial = typeof initial === "function" ? (initial as () => unknown)() : initial
    return [captured.initial, vi.fn()]
  },
  useEffect: () => {},
}))

import { useMotion } from "@/components/scene/motion"

describe("the scene motion speed", () => {
  it("starts still when the viewer asked for reduced motion", () => {
    vi.stubGlobal("window", {
      matchMedia: (query: string) => ({
        matches: query === "(prefers-reduced-motion: reduce)",
        addEventListener: () => {},
        removeEventListener: () => {},
      }),
    })
    try {
      expect(useMotion()).toBe(0)
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it("starts at full speed when they did not", () => {
    vi.stubGlobal("window", {
      matchMedia: () => ({
        matches: false,
        addEventListener: () => {},
        removeEventListener: () => {},
      }),
    })
    try {
      expect(useMotion()).toBe(1)
    } finally {
      vi.unstubAllGlobals()
    }
  })
})

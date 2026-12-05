---
name: verify-ui
description: Use after implementing or modifying frontend UI, React/Next.js pages, forms, layouts, or styling to verify real rendered behavior in a browser. Do NOT use for pure backend or CLI-only changes.
---

# Verify UI in Real Browser

Syntax checks and unit tests do not catch hydration mismatches, broken layouts, missing network calls, or runtime console errors. Always inspect rendered UI changes live before declaring done.

## Workflow

1. **Ensure Local Server Is Running**:
   - Start or confirm the local dev server is reachable without blocking the terminal (background daemon if starting it yourself).
2. **Open Affected Routes**:
   - Open the modified route(s) via the built-in browser subagent, Chrome DevTools MCP, or run existing E2E specs (`npx playwright test` in non-interactive mode).
3. **Check Console, Network & Hydration**:
   - Confirm zero runtime console errors, uncaught exceptions, React/Next.js hydration mismatches, and unexpected 4xx/5xx network responses.
4. **Exercise the Primary User Flow**:
   - Test inputs, button clicks, validation/error states, loading indicators, and persistence across page reload when applicable.
5. **Check Desktop & Mobile Viewports**:
   - Inspect both desktop (~1280px) and mobile (~375px) layouts for horizontal overflow, clipped text, overlapping elements, or broken contrast.
6. **Report Concrete Evidence**:
   - State exact routes visited, console/network status, user flows exercised, and any visual/functional issues fixed.

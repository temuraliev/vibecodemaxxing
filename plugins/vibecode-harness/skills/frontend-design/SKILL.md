---
name: frontend-design
description: Use when creating, redesigning, or polishing web UI, landing pages, dashboards, design systems, or DESIGN.md files to achieve intentional craft and avoid generic AI slop. Do NOT use for backend logic or pure automated browser testing.
---

# Frontend Design & UX Craft

Avoid generic "AI slop" (predictable purple-blue gradients, default Inter/Space Grotesk, cookie-cutter 3-column icon cards, random shadows). Pair strong aesthetic direction with strict token discipline and real browser verification.

## 1. Establish `DESIGN.md` First (When Missing)
Before building multi-page or greenfield UI, create or check `DESIGN.md` at the repo root (keep it concise, ~40–80 lines):
- **Aesthetic Direction:** Pick ONE clear visual identity tailored to the domain (e.g., editorial minimal, Swiss technical grid, refined studio, warm utilitarian — never generic SaaS).
- **Color Tokens (CSS Variables):** Neutral background/surface base + at most **one** intentional primary accent color. Zero hardcoded arbitrary hex values inside components.
- **Typography:** Intentional font pairing (distinct display + readable body), clear type scale, and readable line lengths (`60–75ch`).
- **Spacing & Radius Rhythm:** Stick strictly to the scale (`4px / 8px / 16px / 24px / 32px+`, consistent border radii). Never invent arbitrary pixel magic numbers (`h-[37px]`).
- **Component Registry:** Reuse project primitives (`src/components/ui/`, `shadcn/ui`, Radix UI) for dialogs, dropdowns, tabs, and forms rather than hand-rolling accessible widgets.

## 2. Hard Anti-Slop Bans
- NO cliché purple/violet-to-blue gradients on heroes or cards — and NO second-order "indie AI" cliché (warm oatmeal `#FBF9F5` + Playfair/Fraunces serif + JetBrains Mono + terracotta/sage) unless it genuinely fits the domain.
- NO floating glassmorphism cards (`backdrop-blur`) with heavy drop shadows, colored top-border "fingernail" strips on cards, or card-inside-card nesting.
- NO symmetrical 3-column feature grids filled with generic icon boxes and fake metrics.
- NO monospace uppercase eyebrows (`01 // OVERVIEW — ACTIVE`) above section headers.
- NO fake telemetry (pulsing status dots, static `LIVE` / `ACTIVE` / `VERIFIED` pills) or decorative badge clutter; badges mark real, non-default state changes only.
- NO context leakage in UI copy (never expose dev stack, prompt instructions, or internal state like "Processed locally in browser") and NO performative startup fluff ("Unleash", "Supercharge", "Elevate", decorative `✨`/`🚀` in headers/buttons, or "Lorem Ipsum").

## 3. UX & Usability Audit (Web Interface Guidelines)
Before finalizing any UI change, verify:
- **Interactive States:** Explicit `default`, `hover`, `focus-visible`, `disabled`, `loading` (skeleton/spinner), `empty`, and `error` states.
- **Accessibility:** Full keyboard navigation, semantic landmarks/headings, WCAG AA contrast, and `>=44px` tap targets on mobile.
- **Responsive Fit:** Intentional layout across desktop (~1280px) and mobile (~375px) with zero horizontal overflow.

## 4. Close the Visual Loop
Never declare UI work finished from code alone. Run the `verify-ui` skill (live browser / Chrome DevTools) to inspect rendered desktop and mobile views, console errors, and visual hierarchy, then polish before handoff.

For the full 6-step UI/UX creation workflow (references, DESIGN.md, component foundation, vertical slices, and visual polish), read [references/ui-workflow.md](./references/ui-workflow.md).
For animation physics, micro-interactions, UI stress-testing (overflow/CLS/long copy), and polish passes, read [references/craft-motion-stress.md](./references/craft-motion-stress.md).



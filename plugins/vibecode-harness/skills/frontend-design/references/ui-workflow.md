# 6-Step UI/UX Workflow (`Next.js + Tailwind + shadcn/ui`)

## Step 1: Copy & Structure Before Visuals (Wireframe Contract)
- Define inside `SPEC.md` before touching UI code:
  1. Target buyer / role on the screen.
  2. One primary Call-to-Action (CTA).
  3. Quantified proof (real numbers, product preview, or case studies).
- Draft real section order, 5-second hero headline, and copy (no Lorem Ipsum).
- **Gate #1:** Confirm structure and copy with the user before styling.

## Step 2: Visual References & Rapid Prototyping (`Google Stitch`)
- Collect **2–3 screenshots** from **Mobbin** (proven UX flows) and strong domain references, noting in 1 line what to borrow from each (spacing/air, typography, pricing layout, hero framing).
- **Google Stitch (`stitch.withgoogle.com`) decision rule:**
  - **Use Stitch before coding** for new client landing pages, marketing sites, or greenfield MVPs where visual direction isn't locked: generate **2–3 layout concepts** in minutes and get visual sign-off before touching React/Next.js.
  - **Skip Stitch** for internal tools, dashboards, features inside an existing app, or when a clear style reference / `VoltAgent/awesome-design-md` template is already chosen.
  - **Handoff rule:** Never dump raw Stitch HTML/DOM blindly into production — pass the approved screenshot (or pull Design DNA via Stitch MCP if connected) into Step 3 (`DESIGN.md`) and rebuild cleanly with `shadcn/ui` and real interactive states.

## Step 3: `DESIGN.md` Contract (Once per Project)
- **Fast bootstrap (`awesome-design-md`):** Optionally browse or fetch 1–2 matching brand design-system breakdowns from `VoltAgent/awesome-design-md` (134 real sites) via `gh api repos/VoltAgent/awesome-design-md/contents/design-md/<brand>/DESIGN.md -H "Accept: application/vnd.github.raw"` instead of drafting tokens from a blank page.
- Attach the reference screenshots / fetched breakdown and distill a concise project `DESIGN.md` (~40–70 lines) tailored to the brand:
  - One aesthetic direction (e.g., editorial minimal, Swiss technical, clean studio).
  - Semantic CSS variable tokens (neutral base + at most **1** primary accent color).
  - Font pairing + type scale + spacing/radius scale (`4/8/16/24/32px`).
  - Explicit anti-slop bans.
- **Gate #2:** Confirm `DESIGN.md`, then start a fresh session for implementation.

## Step 4: Component Foundation (Once per Project)
- Set up CSS variables from `DESIGN.md`, fonts via `next/font`, and accessible `shadcn/ui` (Radix) primitives in `src/components/ui/`.
- For standout hero/bento/pricing blocks, adapt polished components (e.g., from `21st.dev`) strictly onto `DESIGN.md` tokens.

## Step 5: Vertical Slices (1–2 Sections per Turn)
- Build incrementally (e.g., Header + Hero → Services + Proof → Pricing + Lead Form → Subpages) to stay out of the context "dumb zone".
- Apply `react-nextjs-best-practices` (Server Components, `next/image`, LCP) and keep all interactive states (`hover`, `focus-visible`, `loading`, `empty`, `error`) complete.

## Step 6: Live Browser Loop & Final 10% Polish
- Run `verify-ui` at desktop (`~1280px`) and mobile (`~375px`): check console, hydration, network, keyboard focus, and tap targets (`>=44px`).
- Iterate with precise critique passes (Impeccable vocabulary):
  - **Distill:** Remove extra borders, shadows, and badge clutter; increase breathing room.
  - **Hierarchy:** Strengthen primary headline & single CTA contrast; quiet secondary text.
  - **Normalize:** Snap all spacing, radii, and font sizes strictly to `DESIGN.md`.
- Before merge/release: run Chrome DevTools (`debug-optimize-lcp`, `a11y-debugging`) and `diff-review`.

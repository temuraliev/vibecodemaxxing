# Motion, Micro-Interactions, Stress-Testing & Polish Craft

## 1. Motion & Micro-Interaction Craft
- **Compositor-Only Properties:** Animate only `transform`, `opacity`, and `clip-path`. Never animate layout-triggering properties (`width`, `height`, `top`, `left`, `margin`, `padding`).
- **Timing & Physics:** Keep interactive UI transitions crisp (`150–250ms` ease-out for hovers/toggles/menus); use spring physics for drawers, modals, and gesture-driven surfaces; always respect `prefers-reduced-motion`.
- **Transform Origin:** Set explicit `transform-origin` on popovers, dropdowns, and tooltips (e.g., Radix/Base UI origin CSS vars) so menus scale smoothly from their trigger instead of floating out of nowhere.

## 2. UI Stress-Testing (`break-ui` & `fix-layout-shift`)
Before declaring a component done, test it against hostile inputs:
- **2x Long Copy:** Test headings, buttons, and table cells with 2x longer localized text (Russian copy is often 20–30% longer than English) — ensure clean wrapping/truncation without overflowing containers.
- **Boundary Counts & Async Failure:** Verify 0 items (intentional empty state), 100+ items (scroll/pagination), slow loading (skeleton matching final height), failed fetches (actionable retry), and rapid double-clicks (disable/idempotent submit).
- **Zero Layout Shift (CLS):** Reserve explicit dimensions for images, skeletons, badges, and async banners. Never shift layout on hover (avoid changing font-weight or border width on hover without reserving space).

## 3. Structured Polish Vocabulary
Run targeted refinement passes rather than vague "make it prettier" prompts:
- **Distill:** Strip redundant borders, heavy shadows, and decorative badges; increase breathing room.
- **Hierarchy:** Sharpen primary headline and single CTA contrast; mute secondary metadata.
- **Normalize:** Snap all spacing, border radii, and font sizes strictly to `DESIGN.md` tokens.
- **Learn-Taste:** Whenever the user manually adjusts a visual detail or preference, record the distilled token or rule in `DESIGN.md` so future screens match immediately.

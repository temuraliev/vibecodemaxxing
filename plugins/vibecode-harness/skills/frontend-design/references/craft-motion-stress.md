# Motion, Micro-Interactions, Stress-Testing & Polish Craft

## 1. Motion & Micro-Interaction Craft
- Match the purpose and rhythm of the approved interaction. Prefer `transform` and `opacity` where they fit. Check for dropped frames and unintended layout changes when animating.
- If an overlay grows from its trigger, align the transform origin to the trigger. Keep the final state and feedback clear with `prefers-reduced-motion` enabled.

## 2. UI Stress-Testing (`break-ui` & `fix-layout-shift`)
Before declaring a component done, test it against hostile inputs:
- **2x Long Copy:** Test headings, buttons, and table cells with 2x longer localized text (Russian copy is often 20–30% longer than English) — ensure clean wrapping/truncation without overflowing containers.
- **Boundary Counts & Async Failure:** Verify 0 items (intentional empty state), 100+ items (scroll/pagination), slow loading (skeleton matching final height), failed fetches (actionable retry), and rapid double-clicks (disable/idempotent submit).
- **Zero Layout Shift (CLS):** Reserve explicit dimensions for images, skeletons, badges, and async banners. Never shift layout on hover (avoid changing font-weight or border width on hover without reserving space).

## 3. Refine against the approved design
- Compare the screen with the chosen reference at matching sizes and content. Identify a specific usability problem or visible discrepancy before changing density, emphasis or decoration.
- Check whether people can find and distinguish the actions they need. Preserve deliberate choices such as a dense comparison table or several equally important actions.
- Reuse existing tokens where they express the approved design. Capture approved, reusable decisions in the project's design system. Keep screen-specific exceptions local.

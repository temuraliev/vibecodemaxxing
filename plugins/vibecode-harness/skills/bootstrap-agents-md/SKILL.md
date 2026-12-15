---
name: bootstrap-agents-md
description: Use when creating, auditing, or trimming a repository's AGENTS.md (or CLAUDE.md) for an existing or new codebase. Do NOT use for human-facing README documentation.
---

# Bootstrap Lean `AGENTS.md`

Create or trim a repository's `AGENTS.md` so it helps frontier models without context bloat. Research (ETH Zurich) shows bloated or generic context files lower task success rates and inflate token costs.

## Workflow

1. **Read-Only Repository Scan**:
   - Inspect applicable instructions, branch policy, language manifests, lockfiles, test/lint configs, CI, startup steps and project-native playbooks. Preserve project exceptions to the shared defaults, including working directly on a specified branch.
   - Do NOT dump folder trees or restate facts already obvious from `package.json`.

2. **Extract Exact Non-Interactive Commands**:
   - Capture real local commands for fast checks, focused tests and full acceptance. Distinguish deployment and checks requiring external systems. Compare against `python3 <harness>/hooks/verification.py --plan --cwd <project>`. Use the project's own instructions for extra or different checks.
   - Ensure test commands are non-interactive (`--run` or `CI=true`) so agents never hang in watch mode.
   - If bootstrapping a **new** TypeScript/Next.js project (or missing a fast `verify` script), read [references/ts-nextjs-tooling.md](./references/ts-nextjs-tooling.md) and offer the user a quick opt-in checklist of recommended `devDependencies` (Biome, Knip, `verify` script, React Grab/Agentation) before finalizing `AGENTS.md`.

3. **Ask 2–3 Questions About Uninferable Knowledge**:
   - Ask only what cannot be derived by reading the repo:
     - Architectural boundaries & forbidden imports (e.g., routes must go through `services/`).
     - Legacy "minefield" directories or generated files not to edit directly.
     - Strict library choices or bans (e.g., use `date-fns`, no new dependencies without confirmation).
     - High-risk domains requiring confirmation (migrations, auth, payments).

4. **Draft or Trim to 30–60 Lines Max**:
   - Apply the **Deletion Filter** to every line: *"If I remove this, would a frontier model actually make a mistake?"* If not, delete it.
   - **Exclude**: generic advice ("write clean code"), rules already enforced by TypeScript/ESLint/Prettier, and product marketing descriptions from `README.md`.
   - End the file with an empty `## # LESSONS` (or `# LESSONS`) section for future one-line rules when the agent makes a project-specific mistake.

5. **Confirm with User**:
   - Show the concise draft (or diff if trimming an existing file) and verify every command listed actually exists before writing.

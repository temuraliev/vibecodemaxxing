---
name: skill-creator
description: Use when creating, refactoring, or auditing a SKILL.md (project-specific domain skill or global skill) so it triggers reliably without bloating context. Do NOT use for AGENTS.md rules.
---

# Skill Creator

Build modular, high-precision `SKILL.md` skills that trigger accurately and stay lean. Too many overlapping skills cause skill shadowing and drop routing accuracy.

## 1. Pick the Right Scope
- **Project / Domain Skills** (e.g., SEO/GEO/AEO playbooks, proprietary APIs, internal deploys): place in `<repo>/.agents/skills/<skill-name>/SKILL.md` so they do not pollute other projects.
- **Global Workflow Skills** (universal across repos): place in the global plugin `skills/` directory.
- Keep active skills lean (~10–15 curated, non-overlapping skills max).

## 2. Author Precision YAML Frontmatter (Context Pointer Discipline)
- `name`: lowercase kebab-case matching the directory name.
- `description`: written in third person, concise and unambiguous (every word costs context load on every turn):
  - **Front-load** the leading trigger verb/keyword and use **one trigger per genuinely distinct branch** (collapse synonyms that rename the same case).
  - **Positive & Negative bounds:** state concrete triggers (`Use when...`) and explicit exclusions (`Do NOT use for...`), cutting any prose or identity the body already carries.

## 3. Apply Progressive Disclosure (3-Tier Hierarchy)
- **Tier 1 (Ordered steps):** keep `SKILL.md` lean (**under 120–250 lines**) as an actionable execution runbook.
- **Tier 2 (In-file reference):** put core rubrics/rules consulted on every run directly inside `SKILL.md`.
- **Tier 3 (Disclosed `references/` & `scripts/`):** push bulky templates, manuals, or deterministic scripts into sibling files behind sharp context pointers (`When X happens, read references/Y.md`) so they spend zero context until triggered.

## 4. Collision & Trigger Audit
- Compare the new `description` against all currently active skills to eliminate overlap.
- Verify with 2–3 sample user prompts that MUST trigger this skill and 2–3 adjacent prompts that MUST NOT.

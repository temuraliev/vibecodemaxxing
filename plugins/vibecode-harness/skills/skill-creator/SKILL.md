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

## 2. Author Precision YAML Frontmatter
- `name`: lowercase kebab-case matching the directory name.
- `description`: written in third person, concise and unambiguous. Must include:
  - **Positive triggers**: concrete scenarios and keywords (`Use when...`).
  - **Negative exclusions**: explicit boundaries (`Do NOT use for...`) so it never collides with adjacent skills.

## 3. Apply Progressive Disclosure
- Keep `SKILL.md` concise (target **under 120–250 lines**) — treat it as an actionable runbook, not a textbook.
- Put bulky templates, checklists, or domain manuals in `references/` and link to them with relative paths so they load only when needed.
- Offload deterministic validation, parsing, or formatting into executable `scripts/` rather than having the LLM re-invent commands each turn.

## 4. Collision & Trigger Audit
- Compare the new `description` against all currently active skills to eliminate overlap.
- Verify with 2–3 sample user prompts that MUST trigger this skill and 2–3 adjacent prompts that MUST NOT.

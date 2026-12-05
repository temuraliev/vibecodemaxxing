---
name: session-handoff
description: Use when a coding session grows long, context starts degrading, or work must pause and resume cleanly in a fresh conversation. Writes a compact HANDOFF.md.
---

# Session Handoff

Long sessions accumulate stale file reads and failed attempts that degrade model reasoning. Serialize ground-truth state to `HANDOFF.md` so a fresh session can resume immediately without re-exploring.

## Workflow

1. **Anchor on Real Repo State**:
   - Run `git status`, `git diff --stat`, and `git log -n 3 --oneline` so every claim comes from current disk state rather than chat memory.
2. **Write `HANDOFF.md` at Repo Root (40–80 Lines Max)**:
   - Overwrite any stale `HANDOFF.md` with:
     - **Goal & Branch**: 1–2 sentences + current branch + latest commit hash.
     - **Completed**: Verified edits and checks that actually passed.
     - **Key Decisions & Constraints**: Choices already settled that the next session must not re-litigate.
     - **Open Blockers / Failing Checks**: Exact failing command or unresolved user decision.
     - **Exact Next Step**: Single concrete first action for the fresh session with exact file paths.
3. **Hand Back Cleanly**:
   - Tell the user `HANDOFF.md` is ready and give a 1-line prompt they can paste into a new chat: `Read HANDOFF.md and continue from Exact Next Step.`

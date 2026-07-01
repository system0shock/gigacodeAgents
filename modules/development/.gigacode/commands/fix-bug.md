---
description: Investigate, plan, or implement a bug fix through the enterprise developer workflow.
---

Use the `development-flow` skill.

Run the bug workflow for these user arguments:

{{args}}

Follow this sequence:

1. Identify mode: `plan-only` unless implement mode is explicit.
2. Communicate with the user in Russian and write Markdown workflow artifacts in Russian unless the user asks otherwise.
3. Settle intake in the main session: task slug, symptom, expected vs actual behavior, reproduction evidence, affected environment, severity, workarounds; write `docs/development/<slug>/intake.json` (missing required fields are your questions to the user).
4. STOP and yield the turn: wait for the human to run `python .gigacode/hooks/confirm.py intake <slug>`. Meanwhile inspect analytics and Graphify when available (documented fallbacks otherwise) and map impacted code and likely failing paths.
5. Freeze scope in `docs/development/<slug>/contract.json` (`scope_globs`, `modules`).
6. STOP and yield the turn: wait for `python .gigacode/hooks/confirm.py contract <slug>`.
7. Create or continue an OpenSpec change whose id equals the task slug (`/opsx:propose`); keep the authoritative spec under `openspec/changes/<slug>/` and validate it with `openspec validate <slug> --strict`.
8. In implement mode, run git safety checks before editing source files; prefer regression evidence (a failing test) before making the fix; keep edits inside `scope_globs`.
9. Produce human run notes under `docs/development/<slug>/` that link to the OpenSpec change.
10. Record verification evidence in `verification.md` (regression test first), then end the turn: the machine writes `verdict.json` on Stop. Write `pr-summary.md` on the next turn, only when `verdict.json` is `pass`.
11. Do not auto-commit or auto-push.

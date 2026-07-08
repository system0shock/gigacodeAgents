---
description: Plan or implement a feature through the enterprise developer workflow.
---

Use the `development-flow` skill.

Run the feature workflow for these user arguments:

{{args}}

Follow this sequence:

1. Identify mode: `plan-only` unless implement mode is explicit.
2. Communicate with the user in Russian and write Markdown workflow artifacts in Russian unless the user asks otherwise.
3. Settle intake in the main session: task slug, feature goal, acceptance criteria, included/excluded scope, constraints; write `docs/development/<slug>/intake.json`, then create or continue the OpenSpec change whose id equals the task slug and write `proposal.md` + spec deltas (`/opsx:propose`, intake phase) under `openspec/changes/<slug>/` — missing required intake fields are your questions to the user.
4. STOP and yield the turn: wait for the human to run `python .gigacode/hooks/confirm.py intake <slug>`. Meanwhile inspect analytics and Graphify when available (documented fallbacks otherwise) and map impacted code.
5. Freeze scope in `docs/development/<slug>/contract.json` (`scope_globs`, `modules`), then write `tasks.md` (always), plus `design.md` only when the change carries a real decision, trade-off, or risk — skip it for a purely mechanical change with no alternatives to weigh (OpenSpec doesn't require it for apply, `applyRequires: ["tasks"]`); never write an empty/template-only `design.md` just to have the file exist (`/opsx:propose`, contract phase), and validate the change with `openspec validate <slug> --strict`.
6. STOP and yield the turn: wait for `python .gigacode/hooks/confirm.py contract <slug>`.
7. In implement mode, run git safety checks before editing source files; keep edits inside `scope_globs`.
8. Produce human run notes under `docs/development/<slug>/` that link to the OpenSpec change.
9. Record verification evidence in `verification.md`, then end the turn: the machine writes `verdict.json` on Stop. Write `pr-summary.md` on the next turn, only when `verdict.json` is `pass`.
10. Do not auto-commit or auto-push.

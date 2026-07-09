---
description: Investigate, plan, or implement a bug fix through the tiered bug workflow.
---

Use the `development-flow` skill.

Run the bug workflow for these user arguments:

{{args}}

Follow this sequence:

1. Identify mode: `plan-only` unless implement mode is explicit.
2. Communicate with the user in Russian and write Markdown workflow artifacts in Russian unless the user asks otherwise.
3. Triage in the main session — fill `docs/development/<slug>/intake.json`: symptom fields (`repro`, `expected`, `actual`, `severity`, `understanding`) and triage fields: `expected_basis` + `expected_ref` (where "correct" comes from: `test` | `docs` | `obvious-defect` | `de-facto`), `behavior_change`, `root_cause` + `root_cause_status` (`identified` | `hypothesis`), `repro_status` (`reproduced` | `needs-info` | `not-reproducible`), `scope_globs`, `modules`. Missing required fields are your questions to the user.
4. The tier is computed from those fields, not chosen: `behavior_change` or empty `expected_basis`/`expected_ref` → Tier 2; `root_cause_status: hypothesis` → Tier 1; else Tier 0.
5. STOP and yield the turn: wait for the human to run `python .gigacode/hooks/confirm.py intake <slug>` — the one stop confirms tier + understanding + scope. For Tier 0/1 it also freezes the scope (`contract.json` is generated from the intake `scope_globs` UNION the configured `test_globs` from `.gigacode/quality-gates.json`, so the repro-stage test write is always in-scope; there is no separate contract stop).
6. Tier 2 only: continue like `/develop-feature` from the contract stage — freeze scope in `contract.json`, then author the whole OpenSpec change on this same stop (`proposal.md` + `tasks.md`, always; plus `design.md` only when the change carries a real decision, trade-off, or risk — skip it for a purely mechanical fix, OpenSpec doesn't require it for apply; `/opsx:propose` contract phase; a bug intake carries only triage, no proposal.md) and validate with `openspec validate <slug> --strict` → STOP for `confirm.py contract` → implement → delivery.
7. Tier 0/1 — repro stage: write the failing regression test (test files only; production code is still locked) and declare it in `docs/development/<slug>/repro-request.json` (`test_id`, `test_files`). Tier 1 also writes `diagnosis.md` (root cause: causality, why the code is wrong, what must be preserved). End the turn: the machine runs the declared test and records the red-fact in `repro.json` (machine-owned). If it reports `not-red`, the test does not encode the bug — write a better test.

   Перед завершением хода проверь запуск репро-теста, не полагаясь на red-факт
   вслепую: `python .gigacode/hooks/gates/test_preflight.py --repro <slug> --dry-run`
   (покажет модуль/cwd/имена env-ключей/команду), затем без `--dry-run`. Итог
   `would-be-red` = тест падает как надо. Модуль берётся из `intake.modules`
   (если их несколько — укажи `module` в `repro-request.json`). Имя `test_id` —
   в формате фреймворка (Maven: `-Dtest=Класс#метод`).
8. Non-reproducible bug: set `repro_status` and agree an `exception` code with the human at the intake stop (`no-runtime-surface` | `untestable-surface` | `observability-first`) — it replaces the red-fact.
9. In implement mode: run git safety checks before editing source files; keep edits inside `scope_globs`; do not edit the declared test files after the red-fact (that invalidates it).
10. Record verification evidence in `verification.md`, then end the turn: the machine writes `verdict.json` on Stop (for bugs: full suite green AND the red-fact intact). Write `pr-summary.md` on the next turn, only when `verdict.json` is `pass`.
11. Do not auto-commit or auto-push.

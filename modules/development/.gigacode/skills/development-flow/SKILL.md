---
name: development-flow
description: MUST BE USED for GigaCode developer workflows that plan or implement features and bug fixes with enterprise git safety, project context, verification, and PR-ready Markdown artifacts.
---

# Development Flow

Use this skill when the developer asks to plan, implement, fix, debug, or prepare a code change.

## Language

Языковая политика — `rules/language-policy.md` (инжектится на старте): проза и
run-notes по-русски, технические идентификаторы ASCII/English, артефакты
OpenSpec-change — по-английски.

## Modes

- `plan-only`: analyze, map impact, and write Markdown artifacts without editing source code.
- `implement`: run the full plan-only flow, pass git safety checks, make scoped edits, verify behavior, and prepare PR-ready notes.

Default to `plan-only` when the requested mode is unclear, high-risk, or missing acceptance criteria.

## Request Types

- Feature work starts from a desired capability, behavior, or technical improvement.
- Bug work starts from an observed failure, regression, incident, error, failing test, or mismatch between expected and actual behavior.
- If the request type is unclear, ask before planning implementation.

Intake is done by the main session, not a subagent — only the main session can
ask the user questions. Before dispatching any agent, settle: task type
(`feature`/`bug`), mode, task slug (lowercase ASCII, digits, hyphens), included
and excluded scope, missing inputs, and safety blockers.

### Объявленный intake (`intake.json`)

Запиши намерение в `docs/development/<slug>/intake.json` — это первый артефакт
стадии. Не «спрашивай, если что-то неясно» — **заполни поля; чего не хватает,
назовёт гейт**. `gate_stage_order` не даст перейти к contract, пока пусты
required-поля (`intake_complete`); в блок-сообщении перечислены ровно недостающие
поля — это и есть вопросы к пользователю. Набор required зависит от `task_type`
(см. `.gigacode/stages.json` → `intake_required`):

- **feature:** `scope_intent`, `acceptance` (≥1), `understanding`.
- **bug:** см. Bug Flow — симптомные + триаж-поля (набор в stages.json → intake_required.bug).

Поле `understanding` — твой **рестейт задачи своими словами** (in/out scope,
открытые вопросы): на нём стоит understanding-checkpoint. Человек читает
`understanding` и подтверждает понимание командой
`python .gigacode/hooks/confirm.py intake <slug>` (вне сессии агента) — только
после этого contract разблокируется. Шаблон: `docs/templates/intake.json`.

Slug — единый идентификатор задачи насквозь: `docs/development/<slug>/` **и**
OpenSpec change (`openspec/changes/<slug>/`). Создавай change строго с этим id
(`openspec new change "<slug>"` / `/opsx:propose <slug>`), а не именем,
выведенным из описания: гейты резолвят approvals и вердикт по slug из пути —
при расхождении соответствующая стадия (intake/contract) останется
заблокированной, а `verdict.json` не будет произведён.

## Required Context

Порядок сбора контекста и fallbacks — `rules/development-flow.md` (инжектится).
Пропущенный опциональный контекст фиксируй в
`docs/development/<task-slug>/journal.md`. Перед правкой подтверждай текущее
поведение по live-файлам.

## Search Before Create

Before proposing any new function, class, module, or file, search for an existing
implementation using Serena's `find_symbol` tool:

```
mcp__serena__find_symbol(name_or_pattern="<SymbolName>")
```

If Serena is unavailable, use `rg` to search by symbol name across the repository:

```bash
rg -n "def <name>|class <Name>|fun <name>|function <name>" --type-add 'code:*.{py,ts,js,go,java,kt,kts,rs,rb,cs}' -t code
```

If a matching symbol is found:
1. Record its location in `docs/development/<task-slug>/journal.md`.
2. Read the existing implementation before proposing changes.
3. Extend or adapt the existing code; do not write a duplicate.

If no match is found, record that in `journal.md` and proceed with new implementation.
This rule applies in both plan-only and implement modes.

Карта модулей: хук инжектит `.gigacode/context/module-map.md` на старте сессии
и при запуске субагента coder (если файл есть). После заметных изменений архитектуры перегенерируй её:
`python scripts/build_module_map.py` (требует готовый `graphify-out/graph.json`,
см. README «Карта модулей»).

## Git Safety

Before source edits in implement mode:

1. Run `git status --short`.
2. Run `git branch --show-current`.
3. Run `git rev-list --left-right --count HEAD...@{u}` when upstream exists.
4. Stop on protected branches.
5. Stop when unrelated user changes overlap with planned edits.
6. Do not commit or push by default.

Never run destructive git operations, force pushes, branch deletion, or remote URL changes unless the user gives explicit instruction outside the normal workflow.

## Feature Flow

1. Интейк в главной сессии: определи slug, заполни
   `docs/development/<slug>/intake.json` (`scope_intent`, `acceptance`,
   `understanding`; см. «Объявленный intake»); тем же ходом заведи OpenSpec
   change **с id, равным slug**, и напиши `proposal.md` + спек-дельты
   (`/opsx:propose <slug>`, фаза intake). Недостающие required-поля intake —
   это твои вопросы пользователю.
2. **СТОП (человек):** заверши ход и дождись
   `python .gigacode/hooks/confirm.py intake <slug>` — запись `contract.json`,
   `design.md` и `tasks.md` до этого заблокирована. Пока ждёшь, можно собирать
   контекст (`repo-context`) и строить impact map в `journal.md`.
3. Заморозь scope: `docs/development/<slug>/contract.json` (`scope_globs`,
   `modules`; шаблон `docs/templates/contract.json`); тем же ходом допиши
   `tasks.md` (всегда) и, если в изменении есть архитектурное
   решение/trade-off/риск, `design.md` (для чисто механической правки его
   можно опустить — openspec не требует его для apply; критерии — скилл
   `openspec-propose`) (`/opsx:propose <slug>`, фаза contract) и доведи
   change до `openspec validate <slug> --strict`.
4. **СТОП (человек):** дождись `confirm.py contract <slug>` — запись
   production-кода до этого заблокирована.
5. В `plan-only` — на этом остановись: артефакты плана готовы.
6. В `implement`: git safety → **оркестратор-цикл по tasks.md:**
   - Прочитай `openspec/changes/<slug>/tasks.md`, возьми первую **группу**
     (секция `## N.`) с незакрытыми `[ ]`.
   - Запусти **одного** субагента `coder` на всю группу (передай пункты
     группы + `scope_globs` из `contract.json`). Не дроби диспатч на
     отдельные чекбоксы — группа задумана как связный срез работы; только
     огромную группу (>5 пунктов по разным файлам) разбей по смыслу.
   - После coder: lightweight-проверка — `compile` (`mvnw compile -q` /
     `gradlew compileJava`) для структурных групп, или targeted test
     (`mvnw test -Dtest=<TestClass>`) для групп-тестов. **Финальный suite,
     выбранный dispatcher'ом, — только на Stop** (`gate_verdict`): reactor для
     затронутых модулей, безопасный полный fallback при неизвестном пути.
   - Отметь `[x]` выполненные пункты группы (checkbox-обновления разрешены —
     tasks.md не frozen).
   - Повторяй, пока все группы не закрыты.
   - После всех `[x]` → **ЗАВЕРШИ ХОД**: Stop запустит `gate_verdict`
     (reactor-выбор или полный `test.command` → `verdict.json`).
7. `verifier`: прогони подходящую команду из quality-gates и зафиксируй evidence
   в `verification.md`; resolver можно проверить через
   `test_preflight.py --suite --changed --dry-run`.
8. **СТОП (машина):** заверши ход — на Stop `gate_verdict` независимо выберет
   reactor-команду или полный fallback и запишет `verdict.json`.
   `pr-summary.md` пиши только
   следующим ходом и только при `result: "pass"`; при `fail` — чини причину
   из `findings` и снова завершай ход.

## Bug Flow (тиры)

1. Триаж в главной сессии: заполни `intake.json` — симптомные поля (`repro`,
   `expected`, `actual`, `severity`, `understanding`) и триаж-поля:
   `expected_basis` + `expected_ref` (`test`|`docs`|`obvious-defect`|`de-facto`),
   `behavior_change`, `root_cause` + `root_cause_status`
   (`identified`|`hypothesis`), `repro_status`
   (`reproduced`|`needs-info`|`not-reproducible`), `scope_globs`, `modules`.
2. Тир вычисляется правилом, а не выбирается: `behavior_change` или пустой
   `expected_basis`/`expected_ref` → **Tier 2**; `root_cause_status:
   hypothesis` → **Tier 1**; иначе **Tier 0**.
3. **СТОП (человек):** `confirm.py intake <slug>` — один стоп подтверждает
   тир + понимание + scope. Для Tier 0/1 scope замораживается сразу
   (`contract.json` генерируется из intake `scope_globs` + настроенных
   `test_globs` из `.gigacode/quality-gates.json` — запись репро-теста всегда
   попадает в scope; отдельного contract-стопа нет).
4. **Tier 2:** дальше как фичевый флоу от contract — заморозь scope в
   `contract.json` и тем же ходом заведи весь OpenSpec change целиком
   (`proposal.md` + `tasks.md` всегда, `design.md` — если есть
   решение/trade-off (критерии как в Feature Flow), `/opsx:propose <slug>`,
   фаза contract — багов-интейк несёт только триаж, без `proposal.md`),
   доведи до `openspec validate <slug> --strict` → `confirm.py contract` →
   implement → delivery.
5. **Tier 0/1, стадия repro:** напиши падающий регрессионный тест (только
   тест-файлы — прод-код ещё заблокирован) и задекларируй его в
   `repro-request.json` (`test_id`, `test_files`); Tier 1 — плюс
   `diagnosis.md` (RCA: причинность, почему код неверен, что не должно
   сломаться). Заверши ход — машина запустит тест и запишет red-факт в
   `repro.json` (machine-owned). `not-red` = тест не кодирует баг, нужен
   другой тест. Перед завершением хода можно свериться заранее:
   `test_preflight.py --repro <slug> --dry-run` покажет модуль/cwd/env/команду
   без записи red-факта; при нескольких `intake.modules` укажи нужный явно
   в поле `module` `repro-request.json`.
6. Невоспроизводимый баг: `repro_status` + exception-код, подтверждаемый
   человеком на intake-стопе (`no-runtime-surface`|`untestable-surface`|
   `observability-first`) — заменяет red-факт.
7. В `plan-only` — остановись после intake-стопа (Tier 0/1) или плана (Tier 2).
8. В `implement`: git safety → фикс в рамках scope; заявленные тест-файлы
   после red-факта не редактируй (red-факт станет невалиден).
9. **СТОП (машина):** заверши ход — `gate_verdict` запишет `verdict.json`
   (для бага: suite green И red-факт цел); `pr-summary.md` — следующим ходом
   при `pass`.

## Specs and Output Files

Authoritative specifications use OpenSpec under `openspec/` (see
`rules/openspec.md`). Drive specs through the change lifecycle:

1. Create or continue a change with `/opsx:propose "<slug>"` (or `openspec new
   change "<slug>"`) (id change = slug задачи). This produces
   `openspec/changes/<change-id>/` in two phases, one per dev-flow stop:
   `proposal.md` + delta specs at intake (before `confirm.py intake`), then at
   contract (before `confirm.py contract`) — `tasks.md` always, plus
   `design.md` only when the change carries a real decision/trade-off/risk
   (OpenSpec doesn't require it for apply: `applyRequires: ["tasks"]`) — see
   the `openspec-propose` skill for the exact criteria.
2. Keep the authoritative requirement/scenario detail in the change's spec
   delta, not in free-form notes.
3. A change is not ready for implementation until
   `openspec validate <change-id> --strict` passes.

Human-facing run notes remain Markdown under `docs/development/<task-slug>/`:

- `journal.md` — context, impact map, link to the OpenSpec change plan, and implementation notes
- `verification.md` — commands run, evidence, skipped checks
- `pr-summary.md` — reviewer-facing summary

Run notes summarize and link to the OpenSpec change; they do not replace it.
Plan-only artifacts must clearly state when implementation or verification was
not executed.

## Agents

Use these project agents when appropriate:

1. `repo-context` — project intelligence and impact map (including event flows).
2. `coder` — scoped edits in implement mode after git safety passes.
3. `verifier` — verification evidence and reviewer-facing PR notes.

Intake and implementation planning stay in the main session: intake needs user
dialogue, and the plan lives in the OpenSpec change (`proposal.md`, `design.md`,
`tasks.md`), not in a separate planning artifact.

## Quality Gates

Hook-гейты сопровождают весь цикл: контекст инъецируется на старте сессии и
сабагентов (`^coder$`); записи в `openspec/specs/` и
`openspec/changes/archive/` требуют подтверждения (ask) — легитимны в рамках
`/opsx:sync` / `/opsx:archive`, прямая правка всплывает человеку; после
каждой записи файла запускаются линтер и advisory-эвристики; на Stop в момент
готовности PR — strict-валидация changes и сборка. Команды настраиваются в
`.gigacode/quality-gates.json`; ненастроенный
lint/build = silent allow (без записи в журнал). Исключение — `test.command`:
без него `gate_verdict` пишет `verdict.json` с `result: "fail"`
(«test.command не настроен»), и delivery не открывается — попроси человека
настроить команду.

## Явные остановки (enforced)

Переходы между стадиями энфорсятся `gate_stage_order` (`PreToolUse`,
fail-closed). На точке валидации **ОСТАНОВИСЬ и уступи ход** — не продолжай в
том же ответе. Запрос валидации не блокируется; блокируется только *продолжение*:
запись артефакта следующей стадии отклоняется, пока не выполнено условие входа.
Поэтому «попросил проверить и побежал дальше» структурно невозможно.

### Checkpoint-дисциплина (критично для чистого прогона)

Каждый checkpoint — это **завершение хода**, а не пауза в генерации. Правила:

- **После `intake.json` + `proposal.md`/спек-дельт** → ЗАВЕРШИ ХОД: одно
  handoff-сообщение человеку («заполнил intake.json и proposal.md, жду
  `python .gigacode/hooks/confirm.py intake <slug>`») и **ноль tool-call
  после**. Не пиши `contract.json`, `design.md` или `tasks.md` в том же ответе.
- **После `contract.json` + `tasks.md` (+ `design.md`, если он нужен по
  критериям выше) (+ `openspec validate --strict`)** → ЗАВЕРШИ ХОД: handoff
  про `confirm.py contract <slug>`. Не пиши production-код в том же ответе.
- **После правок кода (coder)** → ЗАВЕРШИ ХОД: Stop запустит `gate_verdict`
  (reactor-выбор по изменённым модулям либо реальный полный `test.command`) и
  запишет `verdict.json`. Не пиши
  `pr-summary.md` до `result: "pass"`.
- **На PreToolUse-deny со словом «СТРУКТУРНАЯ ОСТАНОВКА»** → НЕМЕДЛЕННО ЗАВЕРШИ
  ход. Не ищи обход: другой путь, инструмент или shell. Выдай одну строку handoff
  человеку и заверши генерацию. Следующий ход продолжится после подтверждения.

«Заверши ход» = прекрати генерацию после текущего сообщения. Не «доделай позже в
этом же ответе», а именно уступи управление человеку. Хук `UserPromptSubmit`
инжектит СТЕЕР-подсказку с текущей стадией — следуй ей.

Активные остановки v1:

- **contract → нужен полный intake + подтверждение понимания (человек).** Запись
  `docs/development/<slug>/contract.json`, `tasks.md` и (когда пишется)
  `design.md` заблокирована, пока (1) в `intake.json` не заполнены все
  required-поля для `task_type` (`intake_complete` — гейт назовёт недостающие)
  И (2) человек **вне сессии агента** не выполнит
  `python .gigacode/hooks/confirm.py intake <slug>`, подтвердив рестейт
  `understanding`. Сам агент эту команду запустить не может — её режет
  `git_guard`. `openspec/changes/<slug>/proposal.md` (+ спек-дельты) свободен
  для записи сразу на стадии intake — отдельного стопа под него нет; он
  замораживается тем же подтверждением intake (`frozen_after`). Исключение —
  bug Tier 2: его intake несёт только триаж, и `proposal.md` там пишется
  вместе с `tasks.md` (и `design.md`, если нужен) на contract (см. Bug Flow).
- **implement → пиши код в рамках scope (overshoot = ask).** Пока контракт
  заморожен (approval:contract есть), запись code-файла **вне `scope_globs`**
  даёт `ask` (`gate_scope_guard` — overshoot): подтверди расширение явно. Внутри
  scope — без вопросов. Контракт после подтверждения **заморожен**: правка
  `contract.json` блокируется (amend = пере-подтверждение), поэтому scope нельзя
  тихо расширить. Overshoot'ы журналируются и попадают в `verdict.json`
  (`overshoot_asks`, `out_of_contract_files`).
- **delivery → нужен прошедший verdict (машина).** Запись
  `docs/development/<slug>/pr-summary.md` заблокирована, пока `verdict.json` не
  получит `result: "pass"`. Вердикт производит **`gate_verdict` на Stop** из
  реального exit-кода reactor-команды либо полного `test.command` — не агент:
  `verdict.json` machine-owned,
  попытка записать его файловым инструментом блокируется (нельзя проставить
  `pass` вручную). Чтобы пройти — добейся, чтобы тесты реально прошли.

Не пытайся обойти остановку (переименование пути, shell-запись, другой
инструмент) — дождись подтверждения или прохождения проверки. Карта стадий и
условий входа — `.gigacode/stages.json`. Остаток жизненного цикла контракта
(amend/restart status, журнал overshoots, HMAC-штамп) — следующая итерация поверх
`gate_scope_guard`.

## Экономия контекста

- После каждого подтверждённого чекпойнта зафиксируй краткий итог стадии в
  `docs/development/<slug>/journal.md` и дальше ссылайся на артефакт — не
  цитируй прошлый диалог.
- Главная сессия не пишет в src/ — любые правки продукта только через субагента
  `coder` (см. AGENTS.md, «Триггеры делегирования»).
- `journal.md` читай хвостом (последние ~50 строк файла), большие артефакты — по
  секциям, не целиком; поток решений гейтов — `python .gigacode/hooks/projection.py --tail 20`.

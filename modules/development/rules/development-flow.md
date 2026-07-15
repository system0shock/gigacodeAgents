# Development Flow Rules

Эти правила используются для разработки функций и исправления дефектов.

Пользовательские вопросы, блокеры, резюме и generated developer workflow artifacts по умолчанию пишутся на русском языке. Технические идентификаторы, такие как filenames, commands, branch names, hook names, code symbols, package names, config keys и raw command output, остаются ASCII/English, если проектная конвенция не требует иного.

Operating modes:

- `plan-only`: анализировать задачу и писать Markdown-артефакты разработки без изменения исходного кода.
- `implement`: анализировать задачу, проверять git safety, делать scoped edits, проверять поведение и готовить PR-ready notes.

Required context order:

1. Прочитать project analytics, если они есть.
2. Использовать `Graphify` output, если он есть.
3. Если optional tools недоступны, перейти к direct repository inspection и manual impact mapping.
4. Подтвердить текущее поведение по live code до редактирования файлов.

Fallbacks:

- Если analytics отсутствует, зафиксировать это в плане и не делать выводы о проекте без проверки кода.
- Если `Graphify` output отсутствует или не покрывает область задачи, вручную составить `Impact Map`.

Implementation invariants:

- Классифицировать запрос как feature, bug или unclear.
- Спрашивать уточнение, когда scope или safety неясны.
- Сначала картировать релевантный код, затем редактировать.
- Защищать существующие пользовательские изменения.
- Работать на safe task branch перед изменением source files.
- Держать изменения строго в рамках запроса.
- Добавлять или обновлять tests пропорционально риску.
- Фиксировать verification evidence до заявления о завершении.
- Не выполнять auto-commit или auto-push в v1.

## Стадии и остановки (enforced)

Флоу проходит фиксированные стадии; переходы контролирует `gate_stage_order`
(карта — `.gigacode/stages.json`), подтверждения даёт человек вне сессии агента:

1. `intake` — `docs/development/<slug>/intake.json` + OpenSpec `proposal.md`
   (+ спек-дельты, id change = slug задачи) → человек:
   `python .gigacode/hooks/confirm.py intake <slug>`.
2. `contract` — заморозка scope в `contract.json` + OpenSpec `tasks.md`
   (всегда) + `design.md` (только если есть реальное решение/trade-off/риск
   — иначе openspec его не требует для apply, не создавай пустой ради
   галочки) (доведи до `openspec validate <slug> --strict`) → человек:
   `confirm.py contract <slug>`.
3. `repro` (только bug, Tier 0/1) — падающий регрессионный тест →
   декларация в `repro-request.json`; машина пишет red-факт в `repro.json`.
4. implement + verify — код строго в рамках `scope_globs`; на Stop машина
   выбирает reactor-тесты по изменённым модулям либо полный `test.command` и
   пишет `verdict.json` из реального exit-кода.
5. `delivery` — `pr-summary.md` доступен только при `verdict: pass`.

На точке остановки — заверши ход и жди подтверждения; не обходи блок другим
инструментом или путём. Детали — скилл `development-flow`.

## Serena: Search Before Create

When Serena MCP is available (`mcp__serena__find_symbol` tool is present):

1. Before proposing a new function, class, or module, call `find_symbol` with
   the intended name.
2. If a match is found anywhere in the repository, read it and reuse or extend
   it; do not write a duplicate.
3. Record the search result (found / not found / Serena unavailable) in
   `docs/development/<task-slug>/journal.md`.

When Serena is unavailable — including when a `mcp__serena__*` call returns an
error or the tool is not registered:
- Treat Serena as absent: do **not** retry the failing call.
- Fall back to `rg` symbol search as documented in the `development-flow` skill.
- Record that Serena was unavailable in `journal.md`.

## Quality Gates

Гейты качества (`.gigacode/hooks/gates/`) работают автоматически через hook
router. Команды линтера/сборки/тестов настраиваются в
`.gigacode/quality-gates.json`. Если команда не настроена, проверка
пропускается без записи в журнал (silent allow) — зафиксируй такой
пропуск в `verification.md`. Advisory-предупреждения гейтов (existing_code,
clean_code) не блокируют, но требуют явной реакции: переиспользовать найденное
или обосновать в journal.md, почему создаётся новое.

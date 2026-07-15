# GigaCode — модуль development

Это шаблон **enforced-флоу разработки** для GigaCode/Qwen Code: hook-гейты ведут
задачу по фиксированным стадиям с человеческими чекпойнтами; агент не может
самоодобриться, обойти стоп или проставить вердикт. Этот файл — точка входа
агента: он самодостаточен (харнесы читают AGENTS.md сами) и дополнительно
инжектится первым на SessionStart (`gate_context_inject`). Если инъекции rules
нет (хуки не активны), перед работой прочитай `rules/development-flow.md` и
`rules/language-policy.md`.

## Как устроен модуль

- `.gigacode/hooks/` — router + гейты (enforcement; не редактируй без явной задачи).
- `rules/*.md` — короткие правила; при активных хуках инжектятся на старте сессии.
- `.gigacode/skills/` — процедуры: `development-flow` (главная) + vendored `openspec-*`.
- `.gigacode/agents/` — роли сабагентов: `coder`, `repo-context`, `verifier`.
- `.gigacode/commands/` — слэш-команды: `/develop-feature`, `/fix-bug`, `/opsx:*`.
- `docs/development/<slug>/` — артефакты задачи: `intake.json`, `contract.json`,
  `journal.md`, `verification.md`, `verdict.json` (машинный), `pr-summary.md`.
- `openspec/changes/<slug>/` — план (proposal/design/tasks); id change = slug задачи.
- `.gigacode/stages.json` — карта стадий и условий входа (источник истины для гейтов).

## Флоу в двух словах

1. **intake** — определи slug, заполни `docs/development/<slug>/intake.json`
   и заведи OpenSpec change с id = slug: `proposal.md` + спек-дельты
   (`/opsx:propose <slug>`, фаза intake; недостающие required-поля назовёт
   гейт — это твои вопросы пользователю). **СТОП:** человек подтверждает вне
   сессии: `python .gigacode/hooks/confirm.py intake <slug>`.
2. **contract** — заморозь scope в `contract.json` (`scope_globs`, `modules`)
   и допиши `tasks.md` (всегда) + `design.md` — только если есть реальное
   решение/trade-off/риск, иначе openspec его не требует для apply
   (`applyRequires: ["tasks"]`); не создавай пустой/шаблонный `design.md`
   ради галочки (`/opsx:propose <slug>`, фаза contract), доведи до
   `openspec validate <slug> --strict`. **СТОП:** `confirm.py contract
   <slug>`.
3. **repro** (только bug, Tier 0/1) — падающий регрессионный тест
   (тест-файлы, прод-код заблокирован), декларация в `repro-request.json`;
   машина запускает тест и пишет red-факт в `repro.json`.
4. **implement** — код строго внутри `scope_globs` (запись вне даст ask у
   человека — не планируй overshoot молча).
5. **verify → delivery** — заверши ход: на Stop машина выберет reactor-тесты
   по изменённым модулям либо безопасный полный `test.command` и запишет
   `verdict.json` из реального exit-кода; `pr-summary.md` пиши только при
   `result: "pass"`.

Для багов тир вычисляется из полей intake, а не выбирается: изменение
поведения или пустой `expected_basis`/`expected_ref` → **Tier 2** (полный
фичевый флоу от contract); `root_cause_status: hypothesis` → **Tier 1**
(repro + `diagnosis.md`); иначе **Tier 0** (repro без диагноза). Для Tier 0/1
один intake-стоп подтверждает и тир, и scope — `contract.json` генерируется
из intake, отдельного contract-стопа нет. Подробности — скилл
`development-flow`, «Bug Flow».

Переходы энфорсятся fail-closed (`gate_stage_order`) — на точке стопа заверши
ход и жди подтверждения; не обходи блок другим инструментом или путём.
**Checkpoint-дисциплина:** после каждого stage-артефакта (`intake.json`,
`contract.json`, openspec change, правки кода) — ЗАВЕРШИ ХОД одним handoff
сообщением, ноль tool-call после. На PreToolUse-deny со «СТРУКТУРНАЯ ОСТАНОВКА» —
немедленно завершай генерацию, не ищи обход. Хук `UserPromptSubmit` инжектит
СТЕЕР-подсказку с текущей стадией — следуй ей.
Детальная процедура — скилл `development-flow`.

## Сквозные инварианты

- Не коммитить, не пушить, не переписывать историю (git_guard энфорсит; не проси обход).
- Проза для пользователя и run-notes — русская; идентификаторы, команды, вывод —
  ASCII/English. Артефакты OpenSpec-change — по-английски (rules/language-policy.md).
- Search before create: `mcp__serena__find_symbol` → fallback `rg`; результат
  поиска фиксируй в `docs/development/<slug>/journal.md`.
- `docs/development/<slug>/journal.md` читай хвостом (последние ~50 строк файла),
  не целиком; большие артефакты — по секциям. Журнал решений гейтов смотри через
  `python .gigacode/hooks/projection.py --tail 20`.
- Observer/projection — read-only инструменты человека и главной сессии;
  из сабагентов их не запускать.

## Матрица опциональных инструментов

| Инструмент | Признак доступности | Fallback |
|---|---|---|
| Serena | `mcp__serena__find_symbol` отвечает | `rg` / `git grep`; упавший вызов не повторять |
| Graphify | `graphify-out/graph.json` существует | ручная impact map: entry points, imports, call sites, tests, config |
| OpenSpec CLI | `openspec validate` доступен | зафиксировать пропуск строгой валидации в `verification.md` |
| Module map | `.gigacode/context/module-map.md` существует | перегенерировать: `python scripts/build_module_map.py` |

## Модели по ролям

(Guidance для деплоя: тиры назначаются в frontmatter агентов / конфиге раннера —
в шаблоне все `model: inherit`.)

- Главная сессия — оркестратор: intake, contract, план, диспатч, delivery-handoff;
  контекст держит компактным, код сама не пишет.
- `coder`, `verifier` — сильный tier (генерация кода, суждение о готовности).
- `repo-context` — дешёвый tier (чтение и поиск).

## Триггеры делегирования

- Первая правка кода в implement → субагент `coder` (главная сессия не пишет в src/).
- Impact/scope-карта до плана → `repo-context`.
- Verification evidence и PR-готовность → `verifier`.

## Экономия контекста

- После каждого подтверждённого чекпойнта: краткий итог стадии в
  `docs/development/<slug>/journal.md`; дальше ссылайся на артефакт, а не цитируй
  прошлый диалог.
- На границе стадий пере-заземлись: текущее место в флоу покажет
  `python .gigacode/hooks/projection.py --slug <slug>`.
- Stop-блоки персистентны: бюджет не пересиживается — чини причину из reason
  или зови человека (observer `--confirm` / escape hatch).

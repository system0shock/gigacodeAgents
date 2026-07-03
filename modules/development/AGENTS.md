# GigaCode — контракт модуля development

Единая точка ориентации: cross-cutting контракт для главной сессии.
Инжектится на SessionStart (`gate_context_inject`). Правила стадий — `rules/*.md`
(тоже инжектятся), процедуры — скиллы (load-on-demand), роли сабагентов —
`.gigacode/agents/*.md`. Этот файл не повторяет их — только то, что сквозное.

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

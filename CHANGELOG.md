# Changelog

Хронология развития шаблонов GigaCode (модули `modules/development/` и
`modules/analytics/`). Формат свободный, новое сверху; даты — по merge в
интеграционную ветку. Ветка `unstable` — пре-релизная: изменения ниже до
пометки «stable» могут уточняться.

## 2026-08-06 — Lifecycle: install/update/doctor и команды /flow-v3-*

- **Инсталлятор с версионными манифестами.** `scripts/gigacode_install.py`
  (подкоманды `make-manifest | install | update | doctor`) заменяет ручное
  копирование модулей: разбирает файлы (machine/user/merge), пишет
  `.gigacode/manifest.json`, версии `modules/*/VERSION = 0.1.0`; щадит
  пользовательские файлы и объединяет `.gitignore` без дублей; в конце установки
  сам гоняет smoke-check.
- **Read-only доктор.** `scripts/gigacode_doctor.py` (per module) без записи
  проверяет установку и готовность и выводит два вердикта:
  `installation: HEALTHY|BROKEN` и `workflow: READY|NOT-READY`; есть `--json`
  и `--full`.
- **`apply_quality_gates.py`** — человек применяет черновик профиля
  `quality-gates.proposed.json`: требует явный `--confirm`, валидирует структуру,
  печатает diff, бэкапит в `.gigacode/tmp/quality-gates.backup.json`;
  development дополнительно прогоняет preflight dry-run с откатом при неудаче.
- **Команды `/flow-v3-*`** (per module): `/flow-v3-doctor`,
  `/flow-v3-setup-gates`, `/flow-v3-apply-gates`.
- **`git_guard` блокирует lifecycle-скрипты** для агента
  (`apply_quality_gates.py`, `gigacode_install.py`, в т.ч. `-m`/обёртки);
  принятые остаточные риски — новым MINOR-пунктом в
  `docs/enforcement-limitations.md`.

## 2026-07-09/15 — Module/env-aware тесты и пользовательский bootstrap

- `gate_verdict` выбирает тесты по затронутым reactor-модулям и сохраняет
  `test_selection`; неизвестные code-пути fail-safe откатываются на полный
  `test.command`. Плоская конфигурация осталась обратно совместимой.
- Общие и module-level env, безопасный module cwd, `{module}`/`{modules}` и
  ручной override `GIGACODE_TEST_MODULES`; targeted bug-repro валидирует модуль,
  test-файлы и различает `red` / `not-red` / инфраструктурный `error`.
- Read-only `test_preflight.py` проверяет suite/repro через тот же resolver без
  записи machine-owned артефактов.
- Пользовательские документы теперь честно называют поставляемый
  `quality-gates.json` демонстрационным Gradle-профилем, описывают flat/reactor
  настройку свежего проекта, preflight и порядок создания integrity baseline.

## 2026-07-03 — Скилл-слой: единый контракт и тонкие команды (P3)

- **`modules/development/AGENTS.md`** — cross-cutting контракт модуля
  (сквозные инварианты, матрица fallback'ов опциональных инструментов, модели
  по ролям, триггеры делегирования, экономия контекста). Инжектится первым на
  SessionStart; при отсутствии файла инъекция не ломается.
- **SKILL.md (development-flow)**: новая секция «Экономия контекста» (итог
  стадии в `journal.md` после каждого чекпойнта; главная сессия не пишет в
  src/ — только субагент `coder`; `journal.md` читается хвостом файла, поток
  решений гейтов — `projection.py --tail 20`); секции Language и Required
  Context стали указателями на всегда-инжектируемые rules; удалён
  необоснованный лимит «10 000 символов» на agent-файлы.
- **Команды `/opsx:*` похудели с 4.7–6.9k до 0.3–0.9k символов**: вместо
  копий vendored-скиллов — тонкие указатели «Use the `<skill>` skill» +
  repo-дельта (propose: имя change = slug активной задачи; apply: приоритет
  staged-флоу; archive/sync: ask на `openspec/specs/**` ожидаем). Дрейф при
  апгрейде openspec CLI больше не гарантирован.
- **Языковая политика**: артефакты OpenSpec-change — по-английски,
  run-notes (`journal.md`/`verification.md`/`pr-summary.md`) и диалог —
  по-русски; противоречие «Russian-first vs английские OpenSpec-скиллы» снято.
- Замки консистентности: 62 → 74 проверок (`test_prompt_consistency.py`).

## 2026-07-03 — Жизненный цикл артефактов и честная телеметрия (P2)

- **Маркеры подтверждений привязаны к содержимому (sha256).** `confirm.py`
  штампует хеш подтверждаемого артефакта; `_stage.marker_valid` — единственное
  определение «одобрено» для предикатов, `gate_stage_order`,
  `gate_scope_guard` и observer. Изменился `intake.json`/`contract.json` —
  подтверждение требуется заново: повторное использование slug закрыто.
  Старые маркеры (без sha256) невалидны — одноразовое переподтверждение после
  апгрейда.
- **Scope guard взводится только активными задачами** (общий хелпер
  `_stage.active_slugs`): завершённая (закоммиченная) фича больше не держит
  гард взведённым и не «отбеливает» scope новых задач.
- **Свежесть вердикта**: `verdict.json` несёт карту хешей изменённых
  код-файлов (`tree`); устаревший `pass` (код менялся после прогона) не
  открывает delivery. Вердикты без `tree` невалидны.
- **Телеметрия**: счётчик overshoot-ask'ов живёт в router-state (по сессии,
  сатурация 10) вместо бесконечного скана журнала; Stop-бюджет читается из
  `router.config.json`; при исчерпании бюджета в reason добавляется advisory
  (block остаётся).
- **Ротация журнала**: `decisions.jsonl` больше 5 MB (конфиг
  `journal_max_bytes`) переезжает в `decisions.1.jsonl` на старте сессии.
- Правило scope_globs в промпте `coder`; честный amend-путь в сообщении
  frozen_after; документированы residual'ы (свежесть verdict, поведение
  scope guard при недоступном git).

## 2026-07-02/03 — Подтверждение чекпойнтов в один клик (P1)

- **`observer.py --confirm`**: кнопка «Подтвердить <стадия>» в blocker-панели
  веб-обсервера — человек снимает стоп одним кликом; `POST /api/confirm`
  журналируется (approved/denied). Fallback «Скопировать команду» работает и
  без флага.
- **PIN — явный опт-ин `--pin`** (ревизия: изначально был включён по
  умолчанию): 6-значный секрет печатается только в терминал сервера, вводится
  в браузере; hmac-сравнение, lockout после 5 неверных попыток, Origin-check.
  Без PIN остаточный риск самоподтверждения агентом задокументирован в
  `enforcement-limitations.md`.
- `confirm.py` отрефакторен в единую точку записи `write_approval()` — её же
  использует observer.

## 2026-07-01/02 — Консистентность staged-флоу

- Staged-флоу синхронизирован во всех зеркалах (SKILL, rules, команды, доки);
  закрыт verdict-дедлок; Kotlin покрыт rg-fallback'ом поиска;
  Serena-фолбэк без повторных вызовов упавшего инструмента; появился
  сьют `test_prompt_consistency.py` (замки от дрейфа промптов/конфигов).

## 2026-06-26 — Hardening контрол-плейна

- **Stop-инвариант `gate_stage_order` стал канало-независимым**: запись мимо
  файловых инструментов (shell `echo > artifact`) больше не завершает флоу в
  обход стопов.
- **S1**: мутаторы Serena/MCP нормализуются в канонические write-инструменты —
  write-гейты срабатывают и на symbol-level правках.
- **S2**: `gate_integrity` — sha256-манифест `.gigacode/**` на Stop
  (out-of-band `integrity.py generate|verify`); защита от подмены
  enforcement-кода каналами без PreToolUse.
- Абсолютные пути инструментов приводятся к repo-relative (ложные срабатывания
  scope/glob-гейтов на Windows-раннерах закрыты); observer получил
  разворачиваемый граф флоу и маршрут `/doc`; ветка помечена как UNSTABLE.

## 2026-06-25 — Контрол-плейн: стадии, стопы, наблюдаемость (WI-волна)

- **Стадийная машина** (`stages.json` + `gate_stage_order`): intake →
  contract → plan → delivery с fail-closed переходами.
- **Три реальных стопа**: understanding-checkpoint (человек подтверждает
  intake через `confirm.py`), заморозка scope (contract), delivery только по
  машинному вердикту.
- **`gate_verdict`** — механический производитель `verdict.json` из реального
  exit-кода `test.command`; артефакт machine-owned, агент его записать не
  может.
- **`gate_scope_guard`** — код вне замороженного `scope_globs` контракта →
  ask у человека (overshoot журналируется и попадает в вердикт).
- **Наблюдаемость**: `projection.py` (read-only CLI снимок флоу) и
  `observer.py` + `observer.html` (локальный веб-дашборд на SSE,
  127.0.0.1-only, без внешних ассетов). WI-2: каждая запись журнала несёт
  session_id/feature/agent.
- Kotlin/Gradle-профиль quality-gates; фикс backslash-обхода в git_guard.

## 2026-06-18 — Реструктуризация в модули и портируемость

- Шаблоны разведены по модулям: `modules/development/` (dev-флоу) и
  `modules/analytics/` (reverse-analysis) (PR #5).
- Портируемость хуков на Qwen Code/GigaCode: Node-лаунчер, нормализация
  raw tool id, `hookSpecificOutput`-совместимость (PR #3). Root README и
  QUICK_START (PR #4).

## 2026-06-15 — Dev-flow enforcement (PR #1)

- Базовый контур: hook-router (единый диспетчер событий) + гейты, журнал
  решений `decisions.jsonl`, `git_guard` (7 раундов ревью: защита от
  деструктивных git-операций, самозащита `.gigacode/**`), персистентные
  Stop-блоки без авто-деградации, скилл development-flow + агенты
  coder/repo-context/verifier, интеграция OpenSpec.

## 2026-05-17 — Первые шаблоны

- Дизайны и планы GigaCode developer template и analyst template; базовая
  структура репозитория.

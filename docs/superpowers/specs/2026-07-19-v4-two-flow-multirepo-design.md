# V4: два флоу, два режима запуска, multi-repo control plane и сквозной lifecycle фичи

**Статус:** draft for team review
**Дата:** 2026-07-19
**Обновлено:** 2026-08-21 — режимы запуска `full`/`express` и переключение по
модели Comet (Native/Classic)
**Ветка проектирования:** `V4/design`
**Область:** целевая архитектура и декомпозиция программы V4; не implementation plan

## 1. Резюме решения

V4 разделяет жизненный цикл продуктового изменения на два пользовательских
флоу:

- **Analytics Flow** отвечает за смысл изменения: бизнес-контекст, требования,
  сценарии, опциональный reverse-analysis, первоначальный code mapping и
  актуализацию бизнес-документации после реализации.
- **Development Flow** отвечает за техническое решение и доказанную реализацию:
  design, tasks, scope, код, сборку, тесты, проверки архитектурных стандартов,
  PR и delivery evidence.

Флоу не создают две независимые спеки. Они последовательно владеют разными
частями **одного OpenSpec change**. `openspec/specs/` остаётся текущей истиной о
поведении продукта, а `openspec/changes/<change-id>/` — временной дельтой до
archive.

Продуктовые репозитории подключаются Git submodules в оркестрационный
superproject:

```text
master-repo/
├── .gigacode/                   # control plane V4
│   └── current-change.json      # текущий change и его режим для hook router
├── repositories.yaml            # реестр submodules и quality profiles
├── flow.yaml                    # режимы запуска и default entry
├── work/<change-id>/             # runtime-состояние сквозной фичи
├── frontend/                     # git submodule
├── backend/                      # git submodule
└── specs/                        # git submodule, OpenSpec authority
    └── openspec/
        ├── specs/
        └── changes/<change-id>/
```

Superproject не содержит продуктовый код. Он владеет orchestration,
наблюдаемостью, агрегированными гейтами и согласованным снимком gitlink SHA.

Запуск выполняется в одном из двух независимых режимов: `full` (полный
двухфлоу lifecycle) или `express` (ускоренный development-путь для малых
изменений). Переключение режимов — configuration-driven: единая точка входа
читает только `flow.yaml` и детерминированно форвардит в выбранный режим, не
угадывая по размеру задачи; модель заимствована у переключения Native/Classic
в Comet (§7).

Один OpenSpec change может затрагивать несколько репозиториев и выполняться в
нескольких сессиях несколькими разработчиками. Точный runtime-контракт
распределения work items оставлен открытым решением OQ-01 (§16).

## 2. Цели

V4 должен:

1. Развести роли аналитика и разработчика без дублирования требований.
2. Дать fail-closed стык между одобренной аналитикой и началом разработки.
3. Поддержать одну бизнес-фичу, затрагивающую несколько Git-репозиториев.
4. Восстанавливаться после закрытия любой сессии только по состоянию в Git и
   machine-owned артефактам, без обязательной истории чата.
5. Проверять исходную работоспособность проекта до начала содержательной работы.
6. Компилировать затронутые Maven-модули во время implementation и выполнять
   воспроизводимый clean/compile/test pipeline перед приёмкой.
7. Дать честный workaround при сломанной тестовой инфраструктуре: только через
   явное, ограниченное и аудируемое решение человека.
8. Добавить архитектурные стандарты и СПРУТ в acceptance policy.
9. Показать оба флоу и всю cross-repo фичу в едином dashboard.
10. Улучшить долговременный контекст, Serena/fallback и session handoff.
11. Поддержать локальные звуковые уведомления о значимых событиях.
12. Автоматизировать безопасные ветки, этапные коммиты и PR без auto-merge.
13. Актуализировать бизнес-документацию по фактической реализации до delivery.
14. Дать два независимых режима запуска (`full`/`express`) с детерминированным
    configuration-driven переключением, единой точкой входа и resume probe.

## 3. Не-цели V4 MVP

- Автоматический merge продуктовых PR.
- Принудительное использование beta `OpenSpec context-store` или workspace.
- Единственная непрерывная AI-сессия на всю фичу.
- Хранение истины о прогрессе только в chat history или памяти модели.
- Безусловный fail-closed enforcement эвристических архитектурных правил.
- Установка MCP-серверов, хранение токенов или секретов в шаблоне.
- Распределённая транзакция merge между Git-репозиториями. Согласованность
  достигается проверяемыми SHA, зависимостями PR и финальным gitlink snapshot.
- Автоматическое переключение или «апгрейд» режима по ходу change: режим
  выбирается при входе, `express` не превращается в `full` и наоборот.
- Эвристическое угадывание режима по размеру задачи, числу репозиториев или
  длине описания.

## 4. Принципы

### P1. Один источник требований

Для одной когерентной продуктовой дельты существует один OpenSpec change.
Analytics и Development дополняют его по стадиям, а не копируют содержание в
независимые документы.

### P2. Состояние вне сессии

Продолжение работы должно быть возможно по `change-id`, OpenSpec-артефактам,
`work/<change-id>/`, журналу событий, Git SHA и PR metadata.

### P3. Gate = policy + evidence + freshness

Успех проверки — не текстовый самоотчёт агента. Каждый значимый гейт хранит:

- входные commit/tree/config hashes;
- команду или правило;
- результат и findings;
- время;
- evidence;
- признак свежести;
- сведения об override, если он был.

### P4. Опциональный инструмент не означает тихий пропуск

Отсутствующий optional-инструмент даёт `skipped` с причиной. Если профиль
проекта пометил интеграцию `required`, недоступность инструмента блокирует
приёмку либо требует human override.

### P5. Наблюдаемость не управляет

Dashboard, CLI projection и звуковые уведомления читают event log и артефакты,
но не являются источниками разрешения delivery.

### P6. Код не опережает одобренный intent

Production-write разрешён только относительно валидной и одобренной версии
OpenSpec change. Правка одобренных требований инвалидирует approval и требует
повторного G0.

### P7. Документация следует факту до delivery

Бизнес-документация сверяется с фактическим code PR. Изменение code tree после
сверки делает documentation verdict устаревшим.

### P8. Режим запуска детерминирован

Режим (`full`/`express`) задаётся конфигурацией и явным выбором при входе, а не
выводится из эвристик. Единая точка входа форвардит детерминированно; смешение
состояний, артефактов и каталогов двух режимов запрещено.

## 5. Почему выбран один repo-local OpenSpec project

В V4 canonical OpenSpec project живёт в submodule `specs`:

```text
specs/openspec/specs/                 # current truth
specs/openspec/changes/<change-id>/   # proposed delta
```

Не создаются отдельные OpenSpec stores для Analytics и Development. Это
устраняет конкурирующие proposal/spec deltas и сохраняет семантику archive.

Beta `context-store` может быть добавлен позже как координационный слой для
инициатив, охватывающих несколько независимых продуктов. Он не заменяет
repo-owned change и не входит в критический путь MVP.

Одна cross-repo спека допустима, пока части образуют единое согласуемое и
поставляемое изменение поведения. Если части можно независимо согласовать,
реализовать, выпустить, откатить и архивировать, они должны стать отдельными
OpenSpec changes под общей инициативой.

## 6. Multi-repo control plane

### 6.1 Реестр репозиториев

`repositories.yaml` описывает подключённые submodules без персональных путей и
секретов. Минимальная модель:

```yaml
version: 1
repositories:
  specs:
    path: specs
    kind: specs
    required: true
  backend:
    path: backend
    kind: maven
    required: false
    build_profile: backend-default
  frontend:
    path: frontend
    kind: node
    required: false
    build_profile: frontend-default
```

Реестр является declarative input. Команды, окружение и политики качества
находятся в отдельных versioned profiles, чтобы один файл не превратился в
смесь topology, shell и секретов.

### 6.2 Feature manifest

`work/<change-id>/manifest.json` связывает:

- режим запуска (`full`/`express`);
- версию OpenSpec change;
- approval requirements;
- baseline и текущие SHA submodules;
- затронутые репозитории;
- ветки и PR;
- состояния гейтов;
- documentation reconciliation;
- aggregate verdict.

Manifest не дублирует текст требований. Он ссылается на requirement IDs и
content hashes.

### 6.3 Gitlink snapshot

Superproject commit фиксирует точные submodule commits. Любое изменение gitlink
без отражения в active change и manifest блокируется. Detached HEAD внутри
рабочего submodule допустим только для read-only preflight; production commit из
detached HEAD запрещён.

## 7. Режимы запуска и переключение

V4 предоставляет два независимых режима запуска. Режим определяет, какой
lifecycle применяется к change, и фиксируется при входе. Режимы — не «лёгкий»
и «тяжёлый» уровни одного процесса и не апгрейдятся друг в друга: это два
независимых маршрута с собственными входами, состоянием и артефактами при
общих config, status, gate contract (§15), dashboard (§11) и event log.

Механизм переключения моделирует фичу Comet Native/Classic: shared entry,
`default_workflow` в конфигурации проекта, permanent entries, resume-probe и
hook router, маршрутизирующий каждую запись в guard ровно одного workflow.

### 7.1 Два режима

**`full` — полный двухфлоу-режим.** Применяется lifecycle §8 целиком:
preflight → Analytics intake → G0 → Development → delivery → archive.
Обязателен для изменений ожидаемого поведения, новых capability и cross-repo
фич.

**`express` — ускоренный development-режим.** Development-only путь для малых,
понятных изменений, без Analytics-фаз и G0. Вход — через current spec без
OpenSpec delta либо через минимальный OpenSpec change. Критерии допуска
(fail-closed, все обязательны):

1. Изменение не меняет ожидаемое поведение: bugfix, восстанавливающий уже
   описанное в `openspec/specs/` поведение, либо ограниченный tweak.
2. Для bugfix доказан red-fact (воспроизводимый падающий тест).
3. Один owning repository; cross-repo переводит изменение в `full`.
4. Scope заморожен по path globs до первой production-записи.
5. Классификация подтверждена человеком при входе; агент не классифицирует
   сам себя.

Входной гейт express (аналог G0) проверяет: current spec покрывает поведение,
red-fact доказан, baseline свежий, классификация подтверждена человеком.
Пропущенные по режиму Analytics-фазы отображаются в manifest и dashboard как
`skipped` с причиной `mode=express`, а не исчезают тихо (P4).

Documentation reconciliation в `express` заменяется обязательной
machine-проверкой «ожидаемое поведение не изменено» и documentation verdict
`not_affected` с проверяемым обоснованием (red-fact + ссылки на current spec).
Отсутствие diff само по себе обоснованием не является. Провал проверки —
эскалация (§7.5). Точные границы режима — OQ-04.

### 7.2 Конфигурация и единая точка входа

Режимы описываются в `flow.yaml` в superproject:

```yaml
version: 1
modes: [full, express]
default_mode: full
resume_probe: true
express:
  max_repositories: 1
```

Единая точка входа (рабочее имя `/flow`) читает только `flow.yaml` и
детерминированно форвардит в постоянный вход режима. Она не угадывает режим по
размеру задачи и не смешивает изменения, состояние и каталоги режимов. Каждый
режим имеет постоянный вход; `/flow` — только router, и resume всегда идёт
через постоянный вход режима.

Инициализация control plane поддерживает `--mode full|express|both`; `both`
ставит два независимых входа, сохраняя `default_mode`. Новые проекты по
умолчанию получают `full`.

### 7.3 Независимость режимов и ownership routing

- Каждый режим имеет собственные state-схемы, артефакты и guards; `full` не
  требует артефактов `express` и наоборот.
- Hook router один. `.gigacode/current-change.json` фиксирует текущий change и
  его режим; каждая запись маршрутизируется ровно в один guard текущего
  режима.
- Отсутствующий, устаревший или неоднозначный выбор останавливает resume и
  запись до явного выбора вместо угадывания.
- `manifest.json` фиксирует `mode`; status и dashboard показывают configured
  default entry и раздельные секции `full`/`express`.

### 7.4 Resume probe

Resume probe — read-only: резолвит режим из `flow.yaml`, инспектирует только
его сторону и возвращает `auto_resume`, `ask_user`, `out_of_scope` или `none`,
маршрутизируя продолжение в постоянный вход режима. Сломанный `flow.yaml`
останавливает восстановление вместо fallback или сканирования другого режима.

### 7.5 Инварианты переключения

- Режим фиксируется при входе и неизменяем после первой production-записи.
- Ошибка выбора исправляется повторным входом через нужный режим, пока не
  созданы production-артефакты.
- Express не апгрейдится в full: при нарушении критериев §7.1 (изменение
  ожидаемого поведения, multi-repo, отсутствие red-fact) production-write
  блокируется; change закрывается со статусом `escalated`, а работа
  продолжается в новом full change со ссылкой на него. Состояние не мигрирует
  тихо.
- Full не даунгрейдится в express.

## 8. Целевой lifecycle

```text
0. Workspace preflight
        ↓
1. Analytics intake
        ↓
2. Explore / optional reverse / mapping hypothesis
        ↓
3. proposal + spec deltas → validate → analytics approval
        ↓
   G0: approved OpenSpec version + mapping consistency + fresh baseline
        ↓
4. Development design + tasks + scope → plan approval
        ↓
5. Branch orchestration + implementation loops
        ↓
6. Compile per changed module/task group
        ↓
7. Clean → compile → test-system smoke → tests → code verdict → code PR
        ↓
8. Analytics documentation reconciliation → docs PR/verdict
        ↓
9. Architecture + SPRUT + aggregate acceptance
        ↓
10. Child merges → OpenSpec archive → final superproject snapshot/PR
```

Диаграмма описывает режим `full`. Режим `express` (§7) использует сокращённый
путь: preflight → express intake → implementation loop → acceptance pipeline →
delivery/archive, без Analytics-фаз и G0.

### 8.1 Workspace preflight

До intake проверяются:

- submodules инициализированы и соответствуют ожидаемым gitlink SHA;
- рабочие деревья не содержат конфликтующих изменений;
- remotes доступны в пределах разрешённой политики;
- toolchains существуют;
- baseline каждого обязательного репозитория собирается;
- OpenSpec tree валиден;
- control-plane integrity корректна.

Baseline build кешируется по tuple:

```text
repository + commit/tree SHA + toolchain fingerprint + build profile hash
```

Кеш — оптимизация, а не самоутверждение: запись подписывается machine producer,
имеет TTL/policy и инвалидируется при изменении любого элемента tuple.

### 8.2 Analytics Flow: prepare

Analytics Flow имеет режим подготовки change:

1. Получить бизнес-запрос.
2. Сформировать intake и явно зафиксировать missing inputs.
3. Выбрать способ исследования:
   - forward analysis для новой capability;
   - reverse-analysis для существующего поведения;
   - комбинированный режим.
4. Сформировать `proposal.md` и spec deltas с Requirement/Scenario.
5. Создать `mapping.json` со статусом `hypothesis` и evidence-ссылками.
6. Выполнить deterministic validation.
7. Получить human approval, привязанный к content hashes и commit SHA specs
   submodule.

Reverse-analysis — опция внутри Analytics Flow, а не отдельный competing
lifecycle.

### 8.3 G0: вход в Development Flow

G0 fail-closed проверяет результат, а не наличие файлов:

- OpenSpec change валиден;
- approval относится к текущим hashes;
- `mapping.json` ссылается на ту же версию change;
- specs submodule стоит на ожидаемом commit;
- workspace baseline свежий;
- нет незаявленного gitlink drift.

Bugfix, восстанавливающий уже описанное поведение, может входить напрямую через
существующий current spec и доказанный red-fact — это вход в режиме `express`
(§7). Изменение ожидаемого поведения всегда требует OpenSpec change и режима
`full`.

### 8.4 Development contract

Development Flow:

- верифицирует или исправляет mapping hypothesis;
- пишет `design.md`, когда есть решение/trade-off/риск;
- пишет `tasks.md` со стабильными task IDs и repo ownership;
- замораживает scope по репозиториям, модулям и path globs;
- получает approval плана до production-code.

Один change не означает одну сессию или одного агента. Runtime-декомпозиция
задач определится после OQ-01. Независимо от решения, два исполнителя не могут
одновременно владеть записью одного enforcement-артефакта.

### 8.5 Implementation loop

Минимальная единица цикла — связная task group в одном owning repository:

```text
claim/assignment
→ scoped edits
→ module-aware compile или targeted test
→ evidence
→ regular commit
→ progress event
```

После правок Maven-модуля запускается compile затронутого модуля и необходимых
upstream dependencies. Не требуется `clean` после каждого write: это слишком
дорого и уничтожает пользу incremental build. `clean` обязателен в финальном
acceptance pipeline.

Регулярный commit создаётся после завершённой, проверяемой task group, а не
после каждого файлового изменения. Сообщение содержит `change-id` и task/work
item ID. Агент не делает force-push, auto-merge или переписывание опубликованной
истории.

### 8.6 Test and acceptance pipeline

Перед code PR готовностью выполняется фиксированный порядок:

```text
clean targets
→ compile
→ test-system smoke
→ selected/targeted tests
→ affected + dependent modules
→ code verdict
```

Test-system smoke доказывает, что runner действительно запускает тесты. Успех
с `0 tests`, отсутствующие reports или нераспознанный runner не считаются
доказательством.

TUI-команда настройки свежего проекта должна:

- обнаружить build systems и reactor modules;
- предложить команды и cwd;
- настроить безопасный env passthrough по именам;
- выполнить dry-run без раскрытия секретов;
- запустить известный тест;
- проверить test count/report;
- сохранить versioned quality profile;
- не писать `verdict.json` во время конфигурации.

### 8.7 Human test workaround

При сломанной тестовой инфраструктуре человек может установить ограниченные
flags. Результат называется `overridden`, а не `pass`.

Override содержит:

- change/repository/commit scope;
- конкретные пропущенные гейты;
- причину и evidence инфраструктурной ошибки;
- approver и защищённый approval channel;
- срок действия;
- compensating checks;
- обязательное отображение в dashboard и PR summary.

Агент не может создавать, продлевать или расширять override. Изменение code tree
инвалидирует override, если политика явно не разрешает более широкий scope.

### 8.8 Analytics Flow: documentation reconciliation

Analytics Flow имеет второй режим, запускаемый после открытия стабильного code
PR и до разрешения final delivery:

```text
/reconcile-documentation <change-id>
```

Он читает:

- одобренный OpenSpec change;
- verified mapping;
- code PR diffs и tree hashes;
- test/verdict evidence;
- существующую бизнес-документацию.

И выпускает `documentation-verdict.json` со статусом:

- `updated` — перечислены изменённые документы и requirement coverage;
- `not_affected` — перечислены рассмотренные документы и проверяемое
  обоснование отсутствия изменений;
- `failed` — документация неполна или противоречит реализации;
- `stale` — изменились OpenSpec либо implementation tree hashes.

Отсутствие diff само по себе не является `not_affected`.

Рекомендуемая ownership-граница:

- Analytics: бизнес-процессы, пользовательские сценарии, бизнес-правила,
  глоссарий, интеграционное поведение и requirement traceability.
- Development: module README, API/SDK reference, runbooks, deployment и
  migration instructions.

Физическое размещение всех классов бизнес-документации остаётся OQ-02.

### 8.9 Delivery and archive

Delivery открывается, когда:

- code verdict свежий и допустимый;
- documentation verdict свежий;
- обязательные architecture/SPRUT checks удовлетворены;
- PR heads соответствуют manifest;
- scope и gitlinks согласованы;
- approvals не устарели.

После merge child PR выполняется финальная проверка tree equivalence. Затем
OpenSpec change архивируется в specs repo, а superproject фиксирует финальные
gitlink SHA. Parent PR не заменяет code review child PR; он показывает и
гейтит согласованный cross-repo snapshot. Для `express` вместо documentation
reconciliation принимается machine-проверка «ожидаемое поведение не изменено»
(§7.1); archive фиксирует `mode` в manifest.

## 9. Архитектурные стандарты

Архитектурные стандарты представлены двумя слоями:

1. **Skill layer** помогает применить релевантные стандарты при design и code.
2. **Acceptance gate** проверяет структурированное evidence и результаты
   детерминированных правил.

Для MVP skill обязателен для архитектурно значимого change, а gate может иметь
policy `advisory` или `ask`. Fail-closed enforcement включается по мере появления
стабильных машиночитаемых правил; эвристическое мнение модели не становится
безусловным блокером.

Каждый finding должен ссылаться на стабильный standard/rule ID, affected path и
evidence. Human exception использует общий override contract.

## 10. СПРУТ MCP

СПРУТ подключается через adapter, чтобы lifecycle не зависел от конкретного MCP
tool name или payload:

```text
discover → invoke → normalize findings → persist evidence → policy decision
```

Политика:

- integration absent + `optional` → `skipped` с видимой причиной;
- integration configured + `required` → недоступность блокирует acceptance;
- blocking findings → `fail`;
- human exception → `overridden` по общему контракту.

Точный protocol, семантика проверок и identifiers СПРУТ остаются OQ-03. До его
закрытия нельзя обещать конкретный enforcement beyond adapter contract.

## 11. Dashboard и event model

V4 использует один dashboard engine с тремя проекциями:

- **Analytics:** intake, reverse, proposal, deltas, mapping, approval,
  documentation reconciliation.
- **Development:** repositories, tasks/work items, branches, commits, builds,
  tests, findings и child PR.
- **Feature:** сквозной cross-repo lifecycle, dependencies, aggregate verdict и
  parent PR.

Status и dashboard показывают configured default entry из `flow.yaml` и
раздельные секции по режимам `full`/`express`, не смешивая их (§7.3).

Источник — append-only event log плюс machine-owned snapshots. Минимальный event
envelope:

```json
{
  "schema_version": 1,
  "event_id": "...",
  "timestamp": "...",
  "change_id": "payment-retry",
  "mode": "full",
  "session_id": "...",
  "actor": "...",
  "repository": "backend",
  "stage": "implement",
  "type": "gate.finished",
  "payload": {}
}
```

Dashboard read-only, перестраиваем и fail-open относительно hooks. Он явно
показывает `pass`, `fail`, `skipped`, `overridden`, `stale` и `pending`, не
схлопывая их в зелёный/красный бинарный статус.

## 12. Память и session handoff

Память делится на уровни:

- **Project memory:** topology, module map, architectural rules, quality
  profiles.
- **Feature memory:** OpenSpec change, mapping, decisions, manifest.
- **Session handoff:** выполнено, следующие действия, блокеры, использованные
  SHA и evidence.
- **Semantic access:** Serena для symbol search и references.
- **Fallback:** `rg`, compact indexes и versioned module map.

Serena не является единственным каналом доступа к коду. Ошибка Serena один раз
переключает конкретную операцию на fallback и журналируется; агент не повторяет
бесконечные вызовы недоступного MCP.

Resume начинается с compact handoff и актуальных hashes, а не с полного чтения
журналов или chat history. Derived memory имеет source references и может быть
перестроена.

## 13. Звуковые уведомления

Sound notifier — локальный opt-in subscriber на события, а не часть gate path.
События MVP:

- требуется действие человека;
- blocking gate failed;
- долгий build/test завершён;
- PR готов к review;
- фича готова к delivery.

Обязательны cooldown, дедупликация, quiet hours и возможность отключения по
event type. Потеря звука не изменяет состояние флоу.

## 14. Git automation и ветвление

До следующей смены версии новые рабочие ветки используют prefix `V4/`.
Ветка с точным именем `V4` не создаётся, потому что Git ref `V4` конфликтует с
namespace `V4/*`.

Рекомендуемые имена:

```text
V4/design
V4/control-plane-foundation
V4/build-test-pipeline
V4/analytics-doc-reconciliation
V4/<change-id>-<work-item-id>
```

Automation должна:

- создавать ветку отдельно в каждом affected submodule;
- проверять protected branches, detached HEAD и upstream divergence;
- сохранять baseline SHA до записи;
- создавать regular commits на завершённых task groups;
- публиковать child PR по репозиториям;
- создавать parent PR для gitlink snapshot;
- связывать PR с change/task IDs;
- никогда не выполнять auto-merge или force-push в MVP.

Детальная гранулярность веток и commits зависит от OQ-01.

## 15. Gate result contract

Все новые гейты нормализуются к контракту:

```json
{
  "gate": "test-suite",
  "policy": "required",
  "status": "pass",
  "inputs": {
    "repository": "backend",
    "mode": "full",
    "tree": "...",
    "config": "..."
  },
  "findings": [],
  "evidence": [],
  "producer": "machine",
  "created_at": "...",
  "expires_at": null,
  "override": null
}
```

Допустимые статусы:

- `pass`;
- `fail`;
- `skipped`;
- `overridden`;
- `stale`;
- `pending`.

Policy:

- `required` — `pass` либо допустимый `overridden`;
- `conditional` — required при выполнении детерминированного condition;
- `advisory` — findings видимы, но не блокируют.

## 16. Decision register

### OQ-01. Multi-session execution одной спеки

**Статус:** open; требуется обсуждение команды.
**Вопрос:** как задачи одного cross-repo OpenSpec change назначаются разным
разработчикам и сессиям, включая параллельную работу, claim/lease, ownership и
runtime progress.

Рассматриваемые модели:

1. общий mutable `tasks.md` — простой, но конфликтный;
2. frozen task definitions + machine-readable work item records — текущая
   рекомендация;
3. parent initiative + per-repo child OpenSpec changes — сильная изоляция, но
   больше церемонии.

До решения разрешено проектировать общие task IDs и event schema, но нельзя
финализировать concurrent claim, granularity branches/commits и runtime
dashboard work-item state.

### OQ-02. Физическое размещение бизнес-документации

**Статус:** open; требуется inventory команды.
**Вопрос:** вся ли бизнес-документация живёт в specs submodule, часть — в code
repos, либо authoritative документы находятся во внешней системе.

До решения documentation reconciliation использует абстрактный document
registry. Gate freshness и `updated/not_affected` не зависят от конкретного
storage adapter.

### OQ-03. Контракт СПРУТ MCP

**Статус:** open; требуется техническое описание интеграции.
**Вопрос:** доступные tools, входы, output schema, стабильные rule IDs,
freshness и failure semantics.

До решения реализуем только общий external-gate adapter contract; СПРУТ нельзя
объявлять fail-closed production gate без проверяемого нормализатора.

### OQ-04. Границы express-режима

**Статус:** open; требуется обсуждение команды.
**Вопрос:** допустим ли `express` за пределами bugfix (tweak, config-only,
docs-only изменения), какова точная семантика статуса `escalated` и как
express-изменения участвуют в multi-session execution (связь с OQ-01).

До решения `express` разрешён только в пределах критериев §7.1; расширение
перечня требует отдельного design review.

## 17. Обработка ошибок и восстановление

- Сломанный или отсутствующий submodule → preflight fail с точной repair
  command; автоматическое изменение remote запрещено.
- Изменение specs после approval → approval stale, G0 закрыт.
- Изменение code PR после docs reconciliation → docs verdict stale.
- Неизвестный code path при module selection → безопасный full-build/test
  fallback либо explicit config error, но не тихий пропуск.
- Недоступный optional MCP → `skipped`; required MCP → `fail`/human override.
- Прерванная сессия → resume по manifest, events и Git; незавершённый claim
  обрабатывается согласно будущему OQ-01 contract.
- Частично созданные child PR не открывают parent delivery; manifest показывает
  partial state.
- Повреждённый machine-owned артефакт считается invalid, а не отсутствующим
  advisory.
- Сломанный `flow.yaml` → resume probe останавливает восстановление; fallback
  на другой режим или сканирование чужого состояния запрещены.
- Нарушение express-критериев после начала implementation → production-write
  блокируется, change закрывается `escalated`, работа продолжается в новом
  full change (§7.5).
- Запись без определённого change/mode ownership → блокируется до явного
  выбора, режим не угадывается.

## 18. Verification strategy для реализации V4

Каждый трек обязан иметь:

- unit tests чистых предикатов и schema validation;
- fixture-репозитории с несколькими submodules;
- Windows и Linux smoke;
- negative tests обходов file/shell/MCP channels;
- freshness tests на изменение specs/code/config hashes;
- crash/timeout tests внешних инструментов;
- read-only proof для dashboard/projection;
- интеграционный happy path одной cross-repo фичи;
- resume test между стадиями в новой сессии;
- audit test для human override;
- test-system smoke, различающий реальный прогон и `0 tests`.

Критические end-to-end сценарии:

1. Analytics создаёт и согласует change; G0 пропускает только точную версию.
2. Backend и frontend меняются независимо, superproject фиксирует оба SHA.
3. Maven compile падает после module task group и блокирует продолжение.
4. Финальный clean/compile/tests создаёт свежий verdict.
5. Code PR изменяется после docs reconciliation — docs gate становится stale.
6. Human test override виден в verdict, dashboard и PR и не превращается в
   `pass`.
7. Required СПРУТ недоступен — delivery закрыт; optional — видимый `skipped`.
8. Сессия завершается и новая сессия корректно восстанавливает состояние.
9. Express-изменение нарушает критерии после начала implementation —
   production-write блокируется, change закрывается `escalated`, новый full
   change стартует с чистой историей.
10. Resume probe маршрутизирует продолжение в корректный режим; сломанный
    `flow.yaml` останавливает восстановление без fallback.

## 19. Декомпозиция roadmap

V4 — программа из независимых, но упорядоченных design/implementation tracks.
Каждый track после одобрения этой umbrella spec получает отдельную spec и plan.

### Track A. Multi-repo foundation

- repository registry;
- submodule integrity/preflight;
- feature manifest;
- gate result contract;
- базовый event envelope;
- `flow.yaml` и current-change ownership pointer.

### Track B. Build/test reliability

- baseline smoke и cache fingerprint;
- module-aware compile loop;
- clean/compile/test pipeline;
- test-system smoke;
- TUI test configuration;
- audited human overrides.

### Track C. Analytics lifecycle V4

- forward/reverse modes;
- canonical OpenSpec handoff;
- G0;
- documentation reconciliation;
- documentation freshness verdict.

### Track D. Governance

- architecture standards skill;
- advisory/enforced gate policy;
- external MCP adapter;
- СПРУТ integration после OQ-03.

### Track E. Observability and memory

- unified dashboard projections;
- project/feature/session memory;
- Serena/fallback;
- sound notifier.

### Track F. Git lifecycle

- branch orchestration;
- regular task-group commits;
- child and parent PR automation;
- final gitlink snapshot;
- детализация после OQ-01.

### Track G. Режимы запуска

- schema и validation `flow.yaml`;
- единая точка входа и детерминированный routing;
- express intake, критерии, входной гейт и escalation;
- resume probe;
- раздельные status/dashboard секции режимов;
- границы после OQ-04.

## 20. Рекомендуемый MVP

MVP должен доказать надёжный вертикальный путь:

```text
multi-repo preflight
→ analytics proposal/spec approval
→ G0
→ one affected code repo
→ module compile
→ clean/test/verdict
→ code PR
→ documentation reconciliation
→ aggregate delivery gate
```

В MVP входят минимальный dashboard и resume/handoff, потому что без них нельзя
честно эксплуатировать длинный multi-session flow. Architecture enforcement
может быть advisory; СПРУТ подключается conditional; звуки и полная PR
оркестрация идут после доказанного вертикального пути.

Вертикальный путь MVP проходит в режиме `full` при `default_mode: full`;
`express` добавляется после доказанного пути, при этом `flow.yaml`, единая
точка входа и resume probe проектируются сразу на два режима, чтобы
переключение не стало retrofit.

## 21. Traceability исходных требований

| Исходное пожелание | Решение V4 | Раздел / track |
|---|---|---|
| Скиллы по архитектурным стандартам и acceptance gate | Skill layer + policy-driven gate; advisory/ask в MVP, постепенный fail-closed | §9, Track D |
| Smoke до intake | Multi-repo workspace preflight и baseline build cache по SHA/config/toolchain | §8.1, Tracks A–B |
| Компиляция каждого изменённого Maven-модуля | Module-aware compile после связной task group, с reactor dependencies | §8.5, Track B |
| Ручные test flags/workaround | Human-owned scoped override со статусом `overridden`, expiry и audit | §8.7, Track B |
| Smoke корректности test runner | Проверка реального test count/report; `0 tests` не является успехом | §8.6, Track B |
| TUI настройки тестов свежего проекта | Discovery, dry-run, known-test proof и versioned quality profile | §8.6, Track B |
| СПРУТ MCP и enforcement | External-gate adapter + conditional/required policy; protocol — OQ-03 | §10, Track D |
| Clean и compile targets до тестов | Фиксированный финальный `clean → compile → smoke → tests` | §8.6, Track B |
| Dashboard в аналитике и разработке | Один engine, Analytics/Development/Feature projections | §11, Track E |
| Доработка памяти и Serena | Project/Feature/Handoff memory, Serena с `rg` fallback | §12, Track E |
| Звуковые уведомления | Opt-in event subscriber с cooldown/dedup/quiet hours | §13, Track E |
| Регулярные commits по Tasks | Commit после проверяемой task group; точная multi-dev гранулярность — OQ-01 | §§8.5, 14, Track F |
| Автосоздание веток и PR | Child branches/PR + parent gitlink PR, без auto-merge | §14, Track F |
| Актуализация бизнес-документации | Analytics reconciliation после стабильного code PR, freshness gate до delivery | §8.8, Track C |
| Переключение режима запуска (референс: Comet Native/Classic) | Два независимых режима `full`/`express`, `flow.yaml`, единая точка входа, resume probe, escalation без auto-upgrade | §7, Track G |

## 22. Критерии одобрения design-spec

Design готов к декомпозиции на implementation plans, когда команда:

1. подтверждает two-flow ownership и canonical OpenSpec в specs submodule;
2. подтверждает superproject как control plane и gitlink snapshot;
3. принимает lifecycle с documentation reconciliation до delivery;
4. принимает gate statuses и human override semantics;
5. подтверждает два режима запуска, критерии `express` и semantics escalation
   без auto-upgrade; границы режима — OQ-04;
6. выбирает решение OQ-01 либо явно откладывает Git Track F;
7. проводит inventory для OQ-02;
8. предоставляет контракт СПРУТ для OQ-03 либо оставляет интеграцию conditional;
9. утверждает границы MVP и порядок tracks.

До этого документа не следует создавать единый монолитный implementation plan
на всю V4: каждый track должен пройти собственный design/plan/review цикл.

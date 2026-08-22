# V4 Track A: Multi-repo foundation — Implementation Plan

**Статус:** ready for implementation
**Дата:** 2026-08-22
**Реализует:** [`../specs/2026-07-19-v4-two-flow-multirepo-design.md`](../specs/2026-07-19-v4-two-flow-multirepo-design.md) §6, §15, §11 (envelope), §19 Track A
**Веха:** M1 (критический путь — все остальные треки зависят от этого)
**Ветка:** `V4/control-plane-foundation`
**Зависимости:** нет
**Блокирует:** B, C, D, E, F, G

> **For agentic workers:** реализуйте задача-за-задачей; шаги в checkbox-формате
> (`- [ ]`). Каждый шаг — атомарный коммит. Не редактируйте `.gigacode/**` в
> обход человека — конечный артефакт ставит человек.

**Goal:** суперпроект становится работающим control plane: реестр submodules,
preflight целостности рабочего пространства, feature manifest, единый
gate result contract, append-only event log, `flow.yaml` +
`current-change.json` как ownership-указатель для hook router.

**Tech Stack:** Python 3 (stdlib only), идиомы существующих гейтов
(`run(event)` + `_lib`, UTF-8 `main()`), JSON/YAML-конфиги (парсер YAML —
минимальный собственный подмножество-парсер либо декларативный JSON с
`.yaml`-обёрткой: внешние зависимости не добавляем), тесты в стиле
`scripts/test_*` (`GIGACODE_ROOT`-override), кросс-платформенный лаунчер
`run-hook.cjs`.

---

## Скоуп

1. Шаблон суперпроекта (новый модуль-шаблон рядом с `modules/development` и
   `modules/analytics`).
2. `repositories.yaml` — реестр репозиториев.
3. `work/<change-id>/manifest.json` — feature manifest.
4. Gate result contract — библиотека нормализации результатов гейтов (§15
   дизайна).
5. Event log — append-only журнал с envelope §11 дизайна.
6. `flow.yaml` + `.gigacode/current-change.json` + mode-aware маршрутизация
   в роутере.
7. Submodule preflight (gitlink SHA, dirty trees, detached HEAD, toolchains,
   OpenSpec tree, integrity контрол-плейна).

## Вне скоупа

- Исполнение сборок/тестов и кеш baseline-сборок как продукта (трек B; здесь —
  только контракт хранилища и fingerprint-примитивы).
- Семантика стадий Analytics/Development (трек C), стадии экспресс-режима
  (трек G): `stages.json` v4 заводится как структура, наполнение — в C/G.
- Dashboard/UI (трек E), ветки/коммиты/PR (трек F), стандарты/СПРУТ (трек D).
- Реальные продуктовые репозитории: всё проверяется на фикстурах.

## Reuse v3

| Компонент | Как используется |
|---|---|
| `router.py` + `router.config.json` | база для mode-aware роутера суперпроекта |
| `integrity.py` | перенос: sha256-манифест `.gigacode/**` |
| `git_guard.py` | перенос + расширение на submodule-операции (минимум для preflight; полное — трек F) |
| `decisions.jsonl` + ротация (`journal_max_bytes`) | прообраз event log; ротация переносится |
| `run-hook.cjs` | без изменений: кросс-платформенный вход хуков |
| `_lib.py`, `_stage.py` | идиомы чтения событий, путей, маркеров |
| `smoke-check.ps1/sh` | шаблон офлайн smoke для нового модуля |

---

## Ключевые решения

### R-A1. Размещение шаблона суперпроекта

Рабочее решение: новый модуль `modules/master/` — шаблон суперпроекта,
открывается как корень проекта для `gigacode` (аналогично остальным модулям).
`modules/development` и `modules/analytics` эволюционируют в репо-уровневые
компоненты (их гейты/скиллы подключаются внутри соответствующих submodules).

```text
modules/master/
├── .gigacode/
│   ├── hooks/ (router.py, run-hook.cjs, gates/, confirm.py, integrity.py)
│   ├── approvals/
│   ├── stages.json          # v4: стадии режимов (наполнение — треки C, G)
│   ├── flow-state/          # current-change.json (runtime, gitignored)
│   └── settings.json
├── repositories.yaml
├── flow.yaml
├── work/                    # work/<change-id>/ — runtime фичи (частично gitignored)
├── rules/
├── scripts/                 # тесты, smoke, фикстуры
├── docs/
└── AGENTS.md
```

Субмодули (`backend/`, `frontend/`, `specs/`) монтируются при развёртывании
шаблона в конкретный суперпроект; шаблон содержит точки монтирования и
`.gitkeep`.

### R-A2. Gate result contract

Единый модуль `gates/_contract.py`:

```python
GATE_STATUSES = ("pass", "fail", "skipped", "overridden", "stale", "pending")
GATE_POLICIES = ("required", "conditional", "advisory")

def gate_result(gate, policy, status, *, inputs, findings=(), evidence=(),
                producer="machine", expires_at=None, override=None) -> dict
```

- Все новые гейты возвращают только через него; схема проверяется
  `validate_gate_result()` (используется и в тестах, и в event log).
- Референсная миграция: `gate_integrity` и preflight переводятся на контракт
  в этом треке; остальные гейты мигрируют в своих треках.

### R-A3. Event log

- Файл: `work/<change-id>/events.jsonl` (смена без change — в
  `.gigacode/logs/events.jsonl` с `change_id: null`).
- Envelope (§11 дизайна): `schema_version, event_id, timestamp, change_id,
  mode, session_id, actor, repository, stage, type, payload`.
- Append-only; ротация по `journal_max_bytes` (перенос механизма
  `decisions.jsonl`); читатель — только через `_events.py` (хвост, фильтр по
  change/mode/stage) — им пользуются проекции трека E.
- Каждое решение гейта пишется событием `gate.finished` с полным
  gate result в payload.

### R-A4. Manifest

`work/<change-id>/manifest.json` — machine-owned (защита: паттерн в
`machine_owned` stage-машины + `git_guard` на `.gigacode/**`-подходы). Поля:

```json
{
  "schema_version": 1,
  "change_id": "payment-retry",
  "mode": "full",
  "openspec": {"version": "...", "content_hash": "sha256:..."},
  "approvals": [{"stage": "g0", "content_hash": "...", "specs_sha": "..."}],
  "repositories": {
    "backend": {"baseline_sha": "...", "head_sha": "...", "branch": null, "pr": null}
  },
  "gates": {"<gate-id>": {"...gate result..."}},
  "documentation_reconciliation": null,
  "aggregate_verdict": null,
  "updated_at": "..."
}
```

Manifest ссылается на requirement IDs и content hashes, не дублирует текст
требований (принцип дизайна).

### R-A5. Ownership routing

`.gigacode/flow-state/current-change.json`: `{"change_id": "...", "mode":
"full|express"}`. Роутер:

- читает указатель до диспатча;
- каждая запись маршрутизируется ровно в один набор guard'ов текущего режима;
- указатель отсутствует/устарел/неоднозначен → блок записи с требованием
  явного выбора (режим не угадывается);
- изменение указателя — только через команды входа (трек G); прямой записи
  агентами сопротивляется `git_guard` (self-protection `.gigacode/**`).

### R-A6. Baseline cache — контракт (исполнение в треке B)

Ключ кеша: `repository + commit/tree SHA + toolchain fingerprint + build
profile hash`. Хранилище: `work/.cache/baselines/<key>.json` с подписью
производителя, `created_at`, `ttl`, элементами tuple. Трек A определяет
формат записи и функции ключа; трек B — исполнитель сборки.

---

## Задачи

### T-A1. Каркас модуля `modules/master/`

- [ ] Создать структуру каталогов по R-A1; `.gitkeep` в точках монтирования.
- [ ] Перенести `run-hook.cjs`, `router.py`, `_lib.py` с адаптацией путей
      суперпроекта; `settings.json` с хуками на события из
      `router.config.json` v4 (см. T-A9).
- [ ] `AGENTS.md` модуля (точка входа агента), `rules/` — минимум
      `language-policy.md`, `git-safety.md` (адаптация под multi-repo).
- [ ] `scripts/smoke-check.ps1` и `smoke-check.sh` (офлайн, по образцу
      существующих).

### T-A2. `repositories.yaml`

- [ ] Схема v1: `version`, `repositories: {<id>: {path, kind, required,
      build_profile?}}`; `kind ∈ {specs, maven, node, generic}`.
- [ ] Валидатор `gates/_registry.py`: уникальность path, существование точек
      монтирования, допустимость ссылок `build_profile` (профили — отдельные
      versioned-файлы `.gigacode/profiles/<name>.json`).
- [ ] Негативные тесты: дубли, неизвестный kind, отсутствующий профиль.

### T-A3. `flow.yaml` + `current-change.json`

- [ ] Схема v1 (§7.2 дизайна): `version, modes: [full, express],
      default_mode, resume_probe, express: {max_repositories}`.
- [ ] Валидатор; сломанный `flow.yaml` → явная ошибка без fallback.
- [ ] Контракт `current-change.json` (R-A5) + чтение/запись только через
      `_flowstate.py`.

### T-A4. Manifest

- [ ] Схема + `_manifest.py` (read/update только через функции модуля;
      атомарная запись, валидация схемы).
- [ ] Машина записи: `machine_owned`-паттерн `work/*/manifest.json` в
      `stages.json` v4; попытка прямой записи агента → блок.
- [ ] Тесты схемы и атомарности.

### T-A5. Gate result contract

- [ ] `_contract.py` по R-A2; `validate_gate_result()`.
- [ ] Миграция `gate_integrity` (перенос из v3) на контракт.
- [ ] Тесты: все статусы/политики, невалидные комбинации отклоняются.

### T-A6. Event log

- [ ] `_events.py`: append, ротация, читатель хвоста/фильтров.
- [ ] Интеграция с роутером: каждое решение гейта → `gate.finished` с
      gate result; события стадий/подтверждений — заготовки типов
      (`stage.entered`, `approval.granted`), наполнение в C/G.
- [ ] Тесты: ротация, воспроизводимость чтения, не-интерферирующая запись.

### T-A7. Submodule preflight

- [ ] `gate_preflight.py` (UserPromptSubmit/SessionStart + явный вызов
      `preflight.py <change-id>`):
  - submodules инициализированы, gitlink SHA = ожидаемым (из манифеста/реестра);
  - рабочие деревья без конфликтующих изменений;
  - detached HEAD: допустим только для read-only preflight;
  - remotes доступны в пределах политики (`preflight.remote_policy` в
    `repositories.yaml`, default — офлайн-толерантный);
  - toolchains существуют (по `kind` репо);
  - OpenSpec tree валиден (`specs/openspec/` структура);
  - integrity контрол-плейна (перенос `integrity.py`).
- [ ] Каждая проверка — отдельный finding в gate result; точные repair
      команды в сообщении (без авто-изменения remote).
- [ ] Фикстура: генератор суперпроекта с 2–3 вложенными git-репо
      (`scripts/fixtures/make_superproject.py`).

### T-A8. Baseline cache — контракт

- [ ] `_baseline_cache.py`: ключ tuple, формат записи (подпись производителя,
      TTL), invalidate-on-element-change.
- [ ] Тесты ключа и инвалидации (без реальных сборок — трек B).

### T-A9. Mode-aware роутер

- [ ] `router.config.json` v4: маршруты с учётом режима; инвариант «одна
      запись → один набор guard'ов текущего режима».
- [ ] Блок записи при отсутствующем/неоднозначном `current-change`.
- [ ] Негативные тесты: запись без ownership, подмена указателя.

### T-A10. Тесты и smoke

- [ ] `scripts/test_registry.py`, `test_manifest.py`, `test_contract.py`,
      `test_events.py`, `test_preflight_v4.py`, `test_router_modes.py`.
- [ ] Прогон на Windows и Linux; `smoke-check` обоих ОС зелёный.
- [ ] Негативные сценарии: gitlink drift; подделка манифеста; сломанный
      `flow.yaml` → остановка без fallback.

### T-A11. Документация

- [ ] `modules/master/README.md`, `docs/flow-overview.md` (control plane,
      реестр, манифест, контракт гейтов).
- [ ] Запись в корневой `CHANGELOG.md`.

---

## OQ-ограничения

- **OQ-01:** в схеме манифеста и в событиях зарезервировать поле
  `work_item_id` (стабильные task IDs проектируются сейчас); семантику
  concurrent claim не реализовывать.
- **OQ-02/03/04:** трек не затрагивает.

## Приёмка трека

1. Фикстурный суперпроект поднимается скриптом; `smoke-check` зелёный на
   Windows и Linux.
2. Preflight ловит: неинициализированный submodule, gitlink drift, dirty
   tree, detached HEAD (для production-операций), отсутствующий toolchain,
   сломанный OpenSpec tree, подмену `.gigacode/**`.
3. Запись без определённого change/mode блокируется роутером.
4. Все новые гейты возвращают валидный gate result contract; события пишутся
   в event log и читаются проекцией.
5. Манифест — единственный владелец состояния фичи; прямая запись агента
   блокируется.
6. Сломанный `flow.yaml` даёт явную ошибку, не угадывание.

## Риски

| Риск | Митигация |
|---|---|
| Нет `git` в окружении тестов | фикстуры используют реальный `git` (обязательная зависимость продукта); при отсутствии — явный пропуск с пометкой, не тихий |
| Разрастание роутера при двух режимах | таблица маршрутов декларативна; инвариант «один режим на запись» проверяется тестом |
| Дублирование кода с модулями v3 | перенос с одновременной адаптацией, без копипаста гейтов, которые будут заменены в C/G |

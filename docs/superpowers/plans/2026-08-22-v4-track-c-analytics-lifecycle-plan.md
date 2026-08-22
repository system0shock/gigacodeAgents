# V4 Track C: Analytics lifecycle V4 — Implementation Plan

**Статус:** ready for design freeze
**Дата:** 2026-08-22
**Реализует:** [`../specs/2026-07-19-v4-two-flow-multirepo-design.md`](../specs/2026-07-19-v4-two-flow-multirepo-design.md) §5, §8.2, §8.3, §8.4, §8.8, §19 Track C
**Веха:** M2
**Ветка:** `V4/analytics-doc-reconciliation`
**Зависимости:** трек A (манифест, gate contract, event log, stages v4)
**Блокирует:** MVP-вертикаль (G0 и documentation reconciliation входят в §20
дизайна)

**Goal:** Analytics Flow последовательно владеет смысловой частью одного
OpenSpec change: подготовка (бизнес-требования, исследование, дельты,
маппинг-гипотеза), человеческое согласование, связка с Development, а после
реализации — сверка бизнес-документации с фактическим кодом и вердикт
документации до доставки.

**Tech Stack:** Python 3 (stdlib), скиллы/команды/агенты в формате модулей
v3, перенос `confirm.py` (sha256-привязка), фикстуры: суперпроект трека A +
мини-`specs`-репозиторий с `openspec/`.

---

## Скоуп

1. Стадийная карта режима `full` в `stages.json` v4 (аналитическая и
   стыковочная части; development-стадии дополняет трек-потребитель).
2. Скилл `analytics-flow` (режим prepare) + intake-артефакты.
3. `mapping.json` — маппинг требований на код со статусом `hypothesis`.
4. Approval-машина: контент-хеши + commit SHA `specs`-сабмодуля.
5. **G0** — fail-closed вход в Development.
6. Reverse-analysis как опция внутри Analytics Flow (перенос из
   `modules/analytics`).
7. `/reconcile-documentation` + `documentation-verdict.json` + freshness.
8. Абстрактный document registry (обход OQ-02).

## Вне скоупа

- Физическое размещение бизнес-документации (OQ-02 открыт — только
  абстракция реестра).
- Разработка: design/tasks/scope/implement принадлежат development-потоку
  (перенос/адаптация существующего dev-флоу — рамка трека, детали в его
  планах; здесь фиксируется только контракт стыка).
- Режим `express` (трек G): здесь лишь договор, что G0 для него не
  применяется.

## Reuse v3

| Компонент | Как используется |
|---|---|
| `modules/analytics` целиком (скилл `reverse-analysis`, гейты `gate_techdocs`, `gate_spec_bootstrap`, `gate_final_format`, `validate_run_output`, агенты `code-mapping`/`documentation`/`verifier`) | перенос как опционального исследовательского режима внутри Analytics Flow |
| `confirm.py` / `write_approval()` | approval с привязкой к содержимому |
| `gate_spec_structure.py` | структурные проверки OpenSpec-дельт |
| `stages.json` + `gate_stage_order` | механизм стадий и предикатов входа |
| `gate_scope_guard` (active_slugs, frozen_after) | переносится на change-уровень суперпроекта |

---

## Ключевые решения

### R-C1. Один OpenSpec — в `specs`-сабмодуле

Канонический OpenSpec project: `specs/openspec/specs/` (текущая истина) и
`specs/openspec/changes/<change-id>/` (дельта до архива). Отдельные сторы для
аналитики и разработки не создаются. Аналитика пишет `proposal.md` +
дельты; разработка продолжает тот же change (`design.md`, `tasks.md`).
Манифест трека A хранит `openspec.content_hash` и версию.

### R-C2. Стадии `full`-режима (стык)

```text
preflight → analytics_intake → analytics_research → analytics_approval
  → G0 → dev_design (plan approval) → implement → acceptance →
  docs_reconciliation → delivery → archive
```

Предикаты входа (в терминах `_stage`):

- `analytics_approval`: approval-маркер с хешами дельт;
- `G0`: результат гейта `gate_g0` = `pass` (см. R-C4);
- `dev_design`: G0 пройден;
- `docs_reconciliation`: code verdict свежий и допустимый + стабилен
  code PR head (см. R-C6).

### R-C3. Prepare-режим аналитики

Последовательность скилла `analytics-flow`:

1. бизнес-запрос → `work/<change-id>/intake-analytics.json` (включая явный
   список missing inputs — вопросы пользователю);
2. выбор исследования: `forward` (новая capability) / `reverse`
   (существующее поведение, перенос `reverse-analysis`) / `combined`;
3. `specs/openspec/changes/<change-id>/proposal.md` + spec deltas
   (Requirement/Scenario);
4. `work/<change-id>/mapping.json`: записи
   `{requirement_id, repository, paths[], symbols[], status: hypothesis,
   evidence[]}`; development позже переводит в `verified`/исправляет;
5. детерминированная валидация (`openspec validate --strict` при наличии
   CLI; структурный гейт — всегда);
6. человеческий approval (R-C5).

### R-C4. G0

`gate_g0.py` — fail-closed, проверяет результат, а не наличие файлов:

- OpenSpec change валиден (структурный гейт + `openspec validate`, если CLI
  доступен; отсутствие CLI — видимый `skipped`-finding, не тихий пропуск);
- approval относится к **текущим** контент-хешам дельт;
- `mapping.json` ссылается на ту же версию change (хеш совпадает);
- `specs`-сабмодуль стоит на ожидаемом commit SHA (из манифеста);
- workspace baseline свежий (запись кеша треков A/B валидна);
- нет незаявленного gitlink drift (preflight-проверка трека A).

Любой непройденный пункт → блок входа в `dev_design`; результат —
gate result в манифест + событие.

### R-C5. Approval-машина

- `confirm.py analytics <change-id>`: штампует
  `sha256(proposal + deltas)` + commit SHA `specs`-сабмодуля на момент
  подтверждения (перенос механики `write_approval`).
- Правка дельт после approval → маркер невалиден (хеш расходится),
  approval `stale`, G0 закрыт до повторного подтверждения (принцип P6
  дизайна).

### R-C6. Documentation reconciliation

Команда `/reconcile-documentation <change-id>` (после открытия стабильного
code PR, до финальной доставки). Входы:

- одобренный OpenSpec change (хеши);
- `mapping.json` со статусом `verified`;
- code PR diffs и tree hashes затронутых репо;
- вердикты/евиденции тестов;
- бизнес-документы через document registry (R-C7).

Выход — `work/<change-id>/documentation-verdict.json` (machine-owned):

```json
{
  "status": "updated|not_affected|failed|stale",
  "documents": [{"id": "...", "action": "changed|reviewed", "hash_before": "...", "hash_after": "..."}],
  "requirement_coverage": {"<req-id>": ["<doc-id>"]},
  "inputs": {"spec_hash": "...", "code_tree": {"<repo>": "..."}, "mapping_hash": "..."},
  "rationale": "..."
}
```

Статусы:

- `updated` — перечислены изменённые документы и покрытие требований;
- `not_affected` — перечислены рассмотренные документы + **проверяемое
  обоснование** (ссылки на current spec, mapping, red-fact при `express`);
  отсутствие diff само по себе обоснованием не является;
- `failed` — документация неполна/противоречит реализации;
- `stale` — изменились OpenSpec-хеши или implementation tree после сверки.

### R-C7. Document registry (OQ-02)

Интерфейс `list_documents(change_id) / read(doc_id) / hash(doc_id) /
write(doc_id, content)`; MVP-адаптер — файловые документы в `specs`
и/или репо из `repositories.yaml` (поле `docs_root`). Freshness-логика и
статусы от адаптера не зависят.

### R-C8. Ownership-граница документации

- Аналитика: бизнес-процессы, пользовательские сценарии, бизнес-правила,
  глоссарий, интеграционное поведение, requirement traceability.
- Разработка: module README, API/SDK reference, runbooks, deployment/
  migration instructions.
  Граница декларируется в скилле и проверяется по `docs_root`-реестру.

---

## Задачи

### T-C1. Стадийная карта `full`

- [ ] `stages.json` v4: стадии по R-C2, предикаты, `writes`-глобы,
      `machine_owned`-список (`manifest.json`, `documentation-verdict.json`,
      `verdict-*.json`).
- [ ] Перенос/адаптация `gate_stage_order` на суперпроект.
- [ ] Тесты переходов (по образцу `test_stage_order.py`).

### T-C2. Скилл `analytics-flow` + intake

- [ ] `.gigacode/skills/analytics-flow/SKILL.md` (prepare по R-C3, секция
      экономии контекста — по образцу dev-скилла).
- [ ] `work/<change-id>/intake-analytics.json`: схема, обязательные поля,
      явные missing inputs.
- [ ] Команда `/analyze-change` (тонкий указатель на скилл, по образцу
      `/opsx:*`).

### T-C3. `mapping.json`

- [ ] Схема и производитель (аналитика создаёт `hypothesis`, разработка
      верифицирует); связь с версией change через хеш.
- [ ] Тесты: несовпадение версии change → `stale`-finding в G0.

### T-C4. Approval-машина

- [ ] Перенос `confirm.py`/`write_approval` в суперпроект: контент-хеши
      дельт + `specs` SHA.
- [ ] Инвалидация при правке дельт; повторное подтверждение обязательно.
- [ ] Тесты (по образцу `test_gates.py` на маркеры).

### T-C5. G0

- [ ] `gate_g0.py` по R-C4; результат в манифест и лог.
- [ ] Негативы: правка спеки после approval; mapping чужой версии;
      `specs` сабмодуль не на ожидаемом SHA; gitlink drift; протухший
      baseline.

### T-C6. Reverse-analysis как опция

- [ ] Перенос скилла/агентов/гейтов `modules/analytics` в структуру
      суперпроекта; статусы его `manifest.json` отображаются в события
      трека A.
- [ ] Документация: «опция внутри Analytics Flow, не конкурирующий
      лайфсайкл».

### T-C7. Document registry

- [ ] `_docreg.py`: интерфейс + файловый адаптер; хеши документов.
- [ ] Тесты интерфейса на фикстуре.

### T-C8. `/reconcile-documentation`

- [ ] Команда + производитель `documentation-verdict.json` по R-C6.
- [ ] Freshness-гейт доставки: изменение кода после сверки → `stale`,
      доставка закрыта.
- [ ] Тесты: `updated`/`not_affected` (обоснование обязательно)/`failed`/
      `stale`; сценарий §18.5 дизайна.

### T-C9. Тесты и документация

- [ ] `scripts/test_g0.py`, `test_mapping.py`, `test_doc_verdict.py`,
      расширение `test_stage_order.py` под v4.
- [ ] E2E-фикстура: аналитика создаёт и согласует change; G0 пропускает
      только точную версию (сценарий §18.1 дизайна).
- [ ] `docs/flow-overview.md` v4 (аналитическая часть), `CHANGELOG.md`.

---

## OQ-ограничения

- **OQ-02:** только абстрактный реестр документов; физическое размещение не
  финализировать.
- **OQ-04:** `express`-вариант `not_affected`-обоснования проектируется
  здесь (машина проверки), включается треком G.

## Приёмка трека

1. Полный цикл подготовки: intake → исследование → дельты → маппинг →
   валидация → approval — все артефакты в `work/<change-id>/` и
   `specs/openspec/changes/<change-id>/`.
2. G0 пропускает только точную согласованную версию: правка дельт, маппинга
   или сдвиг `specs`-сабмодуля закрывают вход (сценарий §18.1 дизайна).
3. После изменения code PR документационный вердикт становится `stale`
   (сценарий §18.5 дизайна).
4. `not_affected` без проверяемого обоснования отклоняется.
5. Все результаты — валидные gate results; события читаются проекцией.

## Риски

| Риск | Митигация |
|---|---|
| Перенос большого модуля аналитики | перенос без переписывания, адаптация только точек интеграции (журнал, манифест) |
| Доступность `openspec` CLI | структурный гейт обязателен всегда; строгая валидация — опциональный шаг с видимым `skipped` |
| Двойное владение дельтами | запись дельт только в стадии `analytics_*`; development-стадии пишут только `design.md`/`tasks.md` |

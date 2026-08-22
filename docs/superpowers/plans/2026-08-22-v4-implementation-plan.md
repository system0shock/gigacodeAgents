# V4: план реализации программы (треки A–G)

**Статус:** approved for decomposition
**Дата:** 2026-08-22
**Дизайн-основа:** [`../specs/2026-07-19-v4-two-flow-multirepo-design.md`](../specs/2026-07-19-v4-two-flow-multirepo-design.md)
(umbrella spec, draft от 2026-07-19, обновлена 2026-08-21 — режимы
`full`/`express`)
**Область:** программа реализации всей V4; каждому треку соответствует
отдельный план `docs/superpowers/plans/2026-08-22-v4-track-<X>-…-plan.md`
(создаётся при входе трека в работу)

## 0. Исходное состояние и посылки

- Реализации V4 нет; существует только дизайн (umbrella spec) и v3-контрол-плейн.
- Переиспользуемый фундамент (v3, `modules/development/.gigacode/` и
  `modules/analytics/`): `router.py` + `router.config.json`, `stages.json` +
  `gate_stage_order`, `gate_verdict` (freshness по tree-хешам), `gate_repro`
  (red-fact), `gate_scope_guard`, `confirm.py` (sha256-привязка подтверждений),
  `projection.py`/`observer.py`, `integrity.py`, `git_guard`, quality-профили
  `quality-gates.json`, скилл reverse-analysis.
- OQ-01…OQ-04 открыты — планируем вокруг них (адаптеры/заглушки, без
  финализации зависимых мест).
- Ключевое структурное решение (зафиксировать в Track A до кода): V4 живёт как
  новый шаблон суперпроекта (например `modules/master/`) + эволюция
  `modules/development` и `modules/analytics` в репо-уровневые компоненты;
  продуктового кода в суперпроекте нет.

## 1. Порядок и зависимости

```text
M0  одобрение umbrella (§22 дизайна) + планы треков
M1  A — фундамент (все зависят: реестр, manifest, gate contract, event log,
        flow.yaml/current-change)
M2  B (ядро) ∥ C (G0 + handoff) ∥ E (каркас dashboard)
M3  MVP-интеграция: вертикальный путь §20 дизайна (A+B+C+минимальные E/F) —
    критерий выпуска
M4  G — express после доказанного вертикального пути (проектируется с M1 на
    два режима, не retrofit)
M5  D (enforcement по мере зрелости правил), полные E (звук, память) и F
    (parent PR, archive)
```

Ветвление по §14 дизайна:

| Трек | Ветка |
|---|---|
| A | `V4/control-plane-foundation` |
| B | `V4/build-test-pipeline` |
| C | `V4/analytics-doc-reconciliation` |
| D | `V4/governance` |
| E | `V4/observability` |
| F | `V4/git-lifecycle` |
| G | `V4/launch-mode` (уже существует) |

Форма планов треков: `docs/superpowers/plans/2026-08-22-v4-track-<X>-…-plan.md`
по единому шаблону: цель / скоуп / вне скоупа / reuse v3 / deliverables /
зависимости / OQ-ограничения / приёмка / тесты. Детальные планы всех треков
созданы — см. индекс: [`2026-08-22-v4-track-plans-index.md`](2026-08-22-v4-track-plans-index.md).

## 2. Трек A — Multi-repo foundation (M1, критический путь)

**Цель:** суперпроект как control plane; всё, что читают остальные треки.

Deliverables:

1. Шаблон суперпроекта: `.gigacode/`, `repositories.yaml`, `flow.yaml`,
   `work/<change-id>/`, точки монтирования submodules.
2. `repositories.yaml` v1: декларативный реестр (path/kind/required/
   build_profile), валидатор; команды/политики — в отдельных versioned
   profiles.
3. Submodule preflight: gitlink SHA vs ожидаемые, dirty-деревья, detached HEAD
   (read-only допустим), remotes, toolchains, валидность OpenSpec tree,
   integrity контрол-плейна (перенос `integrity.py`).
4. `work/<change-id>/manifest.json`: mode, версия OpenSpec change, approvals,
   baseline/текущие SHA, репо, ветки/PR, состояния гейтов, documentation
   reconciliation, aggregate verdict; machine-owned, ссылки на requirement IDs
   + content hashes.
5. **Gate result contract** — общая библиотека нормализации (§15 дизайна):
   статусы `pass|fail|skipped|overridden|stale|pending`, политики
   `required|conditional|advisory`, поля
   inputs/findings/evidence/producer/expires_at/override.
6. Event log: append-only журнал с envelope §11 дизайна (`change_id`, `mode`,
   `session_id`, `repository`, `stage`, `type`); развитие `decisions.jsonl`.
7. `flow.yaml` (схема §7.2 дизайна) + `.gigacode/current-change.json`
   (change + mode); mode-aware маршрутизация в `router.py`: каждая запись →
   ровно один guard режима; неоднозначность → блок до явного выбора.

Приёмка: fixture-суперпроект с 2+ submodules; unit-тесты схем; негативные
тесты gitlink drift и записи без change/mode ownership; Windows+Linux smoke.

## 3. Трек B — Build/test reliability (M2)

Deliverables:

1. Baseline smoke + кеш по tuple `repo+SHA+toolchain+profile hash`,
   machine-signed, TTL, инвалидация при изменении любого элемента.
2. Module-aware compile loop: после task group — compile затронутого
   Maven-модуля + upstream зависимостей; без `clean` на каждый write.
3. Финальный пайплайн фиксированного порядка:
   `clean → compile → test-system smoke → targeted tests →
   affected+dependent modules → code verdict` (расширение `gate_verdict`,
   machine-owned).
4. Test-system smoke: доказательство реального прогона (test count/reports);
   `0 tests` / нераспознанный runner ≠ успех.
5. TUI-конфигурация тестов свежего проекта: discovery build-систем/модулей,
   команды+cwd, env по именам, dry-run без секретов, known-test proof,
   versioned quality profile; не пишет `verdict.json`.
6. Human override contract: scope (change/repo/commit), конкретные гейты,
   причина+evidence, approver+канал, срок, компенсационные проверки, видимость
   в dashboard/PR; статус `overridden` ≠ `pass`; агент не создаёт/продлевает;
   изменение code tree инвалидирует.

Reuse: `quality-gates.json`, `gate_build`, `gate_verdict`, `test_preflight.py`,
module map для выбора тестов (уже модуле-ориентирован).

Приёмка: краш/таймаут внешних инструментов; негатив `0 tests`; audit-тест
override; сценарии §18.3–4, 6 дизайна.

## 4. Трек C — Analytics lifecycle V4 (M2)

Deliverables:

1. Analytics Flow (prepare): intake + missing inputs; выбор
   forward/reverse/combined; `proposal.md` + spec deltas; `mapping.json`
   (`hypothesis`, evidence); deterministic validation; human approval,
   привязанный к content hashes + commit SHA specs submodule. Reverse-analysis
   — опция (перенос скилла `modules/analytics`).
2. Канонический OpenSpec в submodule `specs/` (`specs/` — истина,
   `changes/<id>/` — дельта до archive); один change на когерентную дельту
   (принцип P1 дизайна).
3. **G0** (fail-closed, проверяет результат): валидность change; approval к
   текущим хешам; `mapping.json` к той же версии; specs submodule на ожидаемом
   commit; свежий baseline; нет незаявленного gitlink drift.
4. `/reconcile-documentation <change-id>` после стабильного code PR: читает
   change, mapping, PR diffs/tree hashes, evidence, бизнес-доки; выпускает
   `documentation-verdict.json` (`updated|not_affected|failed|stale`);
   изменение code tree после сверки → `stale`; отсутствие diff ≠
   `not_affected`.
5. Абстрактный document registry (обход OQ-02): freshness и статусы не зависят
   от storage adapter.

Приёмка: сценарии §18.1, 5 дизайна; freshness-тесты на изменение specs/code
хешей.

## 5. Трек D — Governance (M5, адаптер в MVP)

1. Скилл архитектурных стандартов (обязателен для архитектурно значимых
   change).
2. Acceptance gate: в MVP политика `advisory`/`ask`; fail-closed только для
   стабильных машиночитаемых правил; finding = standard/rule ID + affected
   path + evidence.
3. External MCP adapter: `discover → invoke → normalize findings → persist
   evidence → policy decision`; `optional` → видимый `skipped`, `required` →
   блок/override; human exception через общий контракт (трек B).
4. СПРУТ — только через адаптер и только после OQ-03; до этого — никаких
   обещаний enforcement.

Приёмка: сценарий §18.7 дизайна; эвристическое мнение модели не становится
безусловным блокером.

## 6. Трек E — Observability и память (каркас в M2, полное в M5)

1. Один dashboard engine, три проекции (Analytics / Development / Feature),
   read-only, перестраиваем, fail-open; статусы не схлопываются в бинарные.
   Развитие `observer.py`/`projection.py`.
2. Раздельные секции `full`/`express` + отображение `default_mode` (стык с
   треком G).
3. Память: project / feature / session handoff; resume с compact handoff +
   актуальных хешей, не с чтения журналов; Serena — не единственный канал:
   одна ошибка → разовый переход операции на `rg`/индексы, журналируется, без
   повторных вызовов.
4. Звуковой нотификатор: локальный opt-in подписчик (5 событий §13 дизайна),
   cooldown/dedup/quiet hours; вне gate path; потеря звука не меняет
   состояние.

Приёмка: read-only proof для всех проекций; сценарий §18.8 дизайна (resume
между стадиями).

## 7. Трек F — Git lifecycle (ядро в M3, полное в M5)

1. Ветки `V4/<change-id>-<work-item-id>` отдельно в каждом affected
   submodule; проверки protected branches / detached HEAD / upstream
   divergence; baseline SHA до записи.
2. Регулярные коммиты по завершённым проверяемым task groups (в сообщении
   `change-id` + task/work item ID); никакого force-push/auto-merge/
   переписывания опубликованной истории (расширение `git_guard` на
   submodule-операции).
3. Child PR по репозиториям + parent PR для gitlink snapshot; связь PR ↔
   change/task IDs; частично созданные child PR не открывают delivery.
4. Финал: после merge child PR — tree equivalence check; archive OpenSpec
   change в specs repo; финальный superproject snapshot.

OQ-ограничение: до решения OQ-01 не финализировать гранулярность
веток/коммитов и concurrent claim; стабильные task IDs и event schema
проектируются сейчас.

Приёмка: сценарий §18.2 дизайна.

## 8. Трек G — Режимы запуска (M4, проектирование с M1)

1. `flow.yaml`: схема/валидация (реализована в A, здесь — semantics и init
   `--mode full|express|both`).
2. `/flow` — единая точка входа: читает только `flow.yaml`, детерминированный
   форвард в постоянный вход режима; не угадывает по размеру задачи; не
   смешивает состояния/каталоги режимов.
3. `express`: входной гейт (аналог G0) — current spec покрывает поведение,
   **red-fact доказан** (переиспользование машины `gate_repro`), baseline
   свежий, классификация подтверждена человеком (агент себя не
   классифицирует); все 5 критериев §7.1 дизайна обязательны; пропущенные фазы
   — `skipped` с причиной `mode=express`, не тихо; вместо documentation
   reconciliation — machine-проверка «ожидаемое поведение не изменено» →
   `not_affected` с проверяемым обоснованием.
4. **Escalation**: нарушение критериев после начала implementation →
   production-write блок, change закрывается `escalated`, работа в новом full
   change со ссылкой; без миграции состояния и без auto-upgrade; full не
   даунгрейдится.
5. Resume probe: read-only; `auto_resume|ask_user|out_of_scope|none`;
   инспектирует только свою сторону; сломанный `flow.yaml` → остановка
   восстановления без fallback.
6. Ownership routing: `current-change.json` (из A) — одна запись в один guard;
   отсутствующий/неоднозначный выбор → стоп до явного выбора.

OQ-ограничение: границы `express` — только §7.1 дизайна до закрытия OQ-04.

Приёмка: сценарии §18.9–10 дизайна; режим фиксируется при входе и неизменяем
после первой production-записи.

## 9. Вертикальный путь MVP (критерий выпуска, §20 дизайна)

```text
multi-repo preflight → analytics proposal/spec approval → G0 → один code repo →
module compile → clean/test/verdict → code PR → documentation reconciliation →
aggregate delivery gate
```

Проходит в `full` при `default_mode: full`; минимальные dashboard и
resume/handoff входят в MVP. Architecture enforcement — advisory, СПРУТ —
conditional-адаптер, звуки и полная PR-оркестрация — после.

## 10. Сквозная верификация (§18 дизайна)

Для каждого трека:

- unit-тесты чистых предикатов и schema validation;
- fixture-репозитории с несколькими submodules;
- Windows и Linux smoke;
- negative-тесты обходов file/shell/MCP каналов;
- freshness-тесты на изменение specs/code/config хешей;
- краш/таймаут внешних инструментов;
- интеграционный happy-path одной cross-repo фичи;
- resume-тест между стадиями в новой сессии;
- audit-тест human override;
- различение реального прогона тестов и `0 tests`.

10 E2E-сценариев §18 дизайна — release-критерий MVP (развитие подхода
`modules/development/scripts/test_*.py` + `smoke-check.*`).

## 11. Риски

| Риск | Митигация |
|---|---|
| OQ-01 не решён | стабильные task IDs / event schema сейчас; claim/гранулярность не финализировать (треки F, G частично заморожены) |
| OQ-03 (СПРУТ) | только адаптер-контракт; ничего не объявлять fail-closed |
| Расползание скоупа | гейт выпуска = вертикальный путь §20 дизайна; треки вне пути — после |
| Кросс-платформенность | единый `run-hook.cjs`-лаунчер; обязательный Win+Linux smoke в каждом треке |
| Дрейф промптов/конфигов | перенос практики `test_prompt_consistency.py` на шаблоны V4 |

## 12. Следующие шаги

1. Зафиксировать структурное решение о размещении шаблона суперпроекта
   (`modules/master/` vs иной вариант) — блок трека A.
2. Старт трека A по детальному плану
   [`2026-08-22-v4-track-a-multi-repo-foundation-plan.md`](2026-08-22-v4-track-a-multi-repo-foundation-plan.md)
   (ветка `V4/control-plane-foundation`).
3. Design freeze планов B, C, E, G при входе в M2; планы ведутся как живые
   документы (чекбоксы, решения, изменения скоупа с датой).

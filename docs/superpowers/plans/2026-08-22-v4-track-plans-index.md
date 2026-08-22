# V4: индекс планов реализации

**Дата:** 2026-08-22
**Дизайн-основа:** [`../specs/2026-07-19-v4-two-flow-multirepo-design.md`](../specs/2026-07-19-v4-two-flow-multirepo-design.md)
**Программный план:** [`2026-08-22-v4-implementation-plan.md`](2026-08-22-v4-implementation-plan.md)

| Трек | План | Ветка | Веха | Зависит от | Статус |
|---|---|---|---|---|---|
| A. Multi-repo foundation | [`track-a-multi-repo-foundation`](2026-08-22-v4-track-a-multi-repo-foundation-plan.md) | `V4/control-plane-foundation` | M1 | — | ready for implementation |
| B. Build/test reliability | [`track-b-build-test-reliability`](2026-08-22-v4-track-b-build-test-reliability-plan.md) | `V4/build-test-pipeline` | M2 | A | ready for design freeze |
| C. Analytics lifecycle V4 | [`track-c-analytics-lifecycle`](2026-08-22-v4-track-c-analytics-lifecycle-plan.md) | `V4/analytics-doc-reconciliation` | M2 | A | ready for design freeze |
| D. Governance | [`track-d-governance`](2026-08-22-v4-track-d-governance-plan.md) | `V4/governance` | M5 (адаптер — возможен в MVP) | A, B | draft |
| E. Observability и память | [`track-e-observability-memory`](2026-08-22-v4-track-e-observability-memory-plan.md) | `V4/observability` | каркас M2, полное M5 | A (+G для секций режимов) | ready for design freeze |
| F. Git lifecycle | [`track-f-git-lifecycle`](2026-08-22-v4-track-f-git-lifecycle-plan.md) | `V4/git-lifecycle` | ядро M3, полное M5 | A, B | draft (гранулярность после OQ-01) |
| G. Режимы запуска | [`track-g-launch-modes`](2026-08-22-v4-track-g-launch-modes-plan.md) | `V4/launch-mode` | проектирование с M1, исполнение M4 | A, B, C | ready for design freeze |

## Порядок исполнения

```text
M1: A (фундамент — критический путь)
M2: B (ядро) ∥ C ∥ E (каркас)
M3: MVP-вертикаль §20 дизайна (A+B+C+минимальные E, F)
M4: G (express) — после доказанного вертикального пути
M5: D (enforcement по мере зрелости правил), полные E и F
```

## Открытые вопросы (планируем вокруг)

- **OQ-01** (multi-session): стабильные task IDs и поле `work_item_id` в
  манифесте/событиях проектируются в A; concurrent claim не финализируется
  (затрагивает F, G).
- **OQ-02** (размещение бизнес-документации): абстрактный document registry
  в C; физическое хранение не финализируется.
- **OQ-03** (СПРУТ): только адаптерный контракт в D; никакой реализации
  протокола.
- **OQ-04** (границы express): только критерии §7.1 дизайна в G; расширение
  перечня — отдельный design review.

## Правило ведения

Каждый трек после входа в работу ведёт свой план как живой документ:
чекбоксы задач отмечаются по факту, решения фиксируются в секции «Ключевые
решения», изменения скоупа — через отдельную запись с датой.

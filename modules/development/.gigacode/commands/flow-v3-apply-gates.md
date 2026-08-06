---
description: Apply the drafted quality-gates profile (human tool, requires --confirm).
---

Примени подготовленный профиль quality gates:

```bash
!{python scripts/apply_quality_gates.py --confirm}
```

Если хост заблокировал это выполнение — запусти команду
`python scripts/apply_quality_gates.py --confirm` во втором терминале (инструмент
человека). После применения сгенерируй baseline:
`python .gigacode/hooks/integrity.py generate`.

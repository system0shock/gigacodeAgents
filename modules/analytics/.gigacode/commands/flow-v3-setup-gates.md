---
description: Interview + draft the project's quality-gates profile for the human to apply.
---

Подготовь черновик профиля quality gates для этого репозитория и остановись
перед применением — применить его должен человек.

## 1. Изучи стек репозитория

Определи, что реально есть: `build.gradle` / `build.gradle.kts`, `pom.xml`,
`package.json`, `pyproject.toml`, `Makefile`, OpenAPI/AsyncAPI-контракты
(`*.yaml`/`*.yml`), PlantUML-диаграммы (`*.puml`) — всё, что найдёшь. Не
выдумывай стек, которого нет.

## 2. Уточни у пользователя то, что нельзя вывести

Спроси про то, чего не видно в файлах:

- команды валидации финальных артефактов (для `final_validators[]`: `name`,
  `command`, `applies_to`);
- команду строгой валидации OpenSpec (`openspec_validate.command`).

## 3. Запиши черновик в КОРЕНЬ проекта

Запиши результат в `quality-gates.proposed.json` в КОРНЕ проекта (не в
`.gigacode/` — этот путь для агента закрыт от записи). Формат — по форме
`.gigacode/quality-gates.json`: список `final_validators[]` (пустая команда
допустима для валидаторов, которые ещё не настроены) и секция
`openspec_validate` с непустой командой. Кратко поясни каждое поле в ответе
пользователю.

## 4. СТОП — применение за человеком

Ничего не применяй сам. Заверши ход и передай человеку точную команду:

```
python scripts/apply_quality_gates.py --confirm
```

Она применит черновик после подтверждения и покажет diff до перезаписи.

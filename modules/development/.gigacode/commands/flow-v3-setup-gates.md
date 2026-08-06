---
description: Interview + draft the project's quality-gates profile for the human to apply.
---

Подготовь черновик профиля quality gates для этого репозитория и остановись
перед применением — применить его должен человек.

## 1. Изучи стек репозитория

Определи, что реально есть в проекте: `build.gradle` / `build.gradle.kts`,
`settings.gradle` / `settings.gradle.kts`, `pom.xml`, `package.json`,
`pytest.ini`, `pyproject.toml`, `Makefile` — всё, что найдёшь. Не выдумывай
стек, которого нет.

## 2. Уточни у пользователя то, что нельзя вывести

Спроси про то, чего не видно в файлах:

- полная команда тестов (`test.command`);
- команда запуска одного теста с плейсхолдером `{test_id}` в синтаксисе
  фреймворка (`test.single_command`);
- маски тестовых файлов (`test_globs`);
- команды линта и сборки (`lint.command`, `build.command`);
- для монорепозитория — reactor-модули (`test.reactor`).

## 3. Запиши черновик в КОРЕНЬ проекта

Запиши результат в `quality-gates.proposed.json` в КОРНЕ проекта (не в
`.gigacode/` — этот путь для агента закрыт от записи). Формат — по схеме
`docs/quality-gates.md`: секции `lint`/`build`/`test` (с `command`,
`single_command`, `env`), `test_globs`, `clean_code`. Кратко поясни каждое
поле в ответе пользователю.

## 4. СТОП — применение за человеком

Ничего не применяй сам. Заверши ход и передай человеку точную команду:

```
python scripts/apply_quality_gates.py --confirm
```

Она применит черновик после подтверждения и покажет diff до перезаписи.

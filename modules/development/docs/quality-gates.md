# Настройка quality gates и тестов

`.gigacode/quality-gates.json` — проектный профиль команд линта, сборки и
тестов. Шаблон не определяет стек автоматически: файл, который поставляется в
`modules/development`, — демонстрационный Gradle-профиль. Перед первой задачей
его должен заменить или адаптировать человек под реальный репозиторий.

## Что обязательно настроить

- `test.command` — полный безопасный прогон. Он обязателен даже при наличии
  `reactor`: при неизвестном пути или неполной карте модулей dispatcher
  откатывается на полный прогон. Без команды `gate_verdict` пишет `fail`, и
  delivery не открывается.
- `test.single_command` — запуск одного теста с `{test_id}`. Нужен для
  машинного red-факта в Tier 0/1 bug-flow.
- `test_globs` — пути тестовых файлов. Для Tier 0/1 они автоматически
  добавляются к замороженному scope, чтобы repro-тест можно было создать до
  правки production-кода.
- `lint` и `build` — рекомендуемые, но могут быть пустыми: ненастроенная
  команда пропускается. Это правило не относится к `test.command`.

## Одномодульный проект

Для начала используйте плоский профиль. Например, Gradle на Linux/macOS:

```json
{
  "lint": {
    "command": "./gradlew detekt ktlintCheck",
    "applies_to": ["**/*.kt", "**/*.kts", "**/*.java"],
    "timeout_seconds": 180
  },
  "build": {
    "command": "./gradlew build -x test",
    "timeout_seconds": 600
  },
  "test": {
    "command": "./gradlew test",
    "single_command": "./gradlew test --tests {test_id}",
    "timeout_seconds": 600,
    "env": {
      "TZ": "UTC"
    },
    "env_passthrough": []
  },
  "test_globs": [
    "**/src/test/**",
    "**/src/androidTest/**",
    "**/*Test.kt",
    "**/*Test.java",
    "**/*Spec.kt",
    "**/test_*.py",
    "**/*_test.py",
    "**/tests/**"
  ],
  "clean_code": {
    "max_file_lines": 400,
    "max_function_lines": 60,
    "placeholder_markers": ["TODO", "FIXME", "XXX"]
  }
}
```

На Windows явно указывайте путь к wrapper через `cmd /c`, например
`"cmd /c .\\gradlew.bat test"`: `gradlew.bat` без `.` может не находиться при
включённом `NoDefaultCurrentDirectoryInExePath`.

## Многомодульный проект

Секция `test.reactor` включает выбор тестов по изменённым production-файлам.
Dispatcher сопоставляет путь с самым длинным `module.path`, подставляет
координаты в `{modules}` и записывает реальный выбор в
`verdict.json.test_selection`. Любой несопоставленный code-путь приводит к
полному `test.command`, а не к частичному зелёному вердикту.

Пример Maven reactor:

```json
{
  "test": {
    "command": "./mvnw -q test",
    "single_command": "mvn -q -Dtest={test_id} test",
    "timeout_seconds": 600,
    "env": {
      "TZ": "UTC"
    },
    "env_passthrough": ["TESTCONTAINERS_HOST_OVERRIDE"],
    "reactor": {
      "command": "./mvnw -q -pl {modules} -amd test",
      "modules": [
        {
          "name": "core",
          "coordinate": "core",
          "path": "core"
        },
        {
          "name": "web",
          "coordinate": "web",
          "path": "web",
          "depends_on": ["core"],
          "env": {
            "SELENIUM_HEADLESS": "1"
          }
        }
      ]
    }
  },
  "test_globs": ["**/src/test/**", "**/*Test.java"]
}
```

Поля модуля:

- `name` — стабильное имя из `intake.modules` и `repro-request.json.module`;
- `coordinate` — значение для `{modules}` / `{module}`;
- `path` — repo-relative каталог: по нему dispatcher находит модуль, а
  targeted repro запускается с этим `cwd`;
- `depends_on` — дополнительные модули, которые нужно включить вместе с
  выбранным, если build-tool сам не знает это ребро;
- `env` — добавка к общему `test.env` для targeted repro этого модуля.

`{modules}` заменяется координатами через запятую. Это непосредственно подходит
Maven `-pl`; для Gradle и других форматов используйте небольшой проектный
wrapper, который принимает comma-separated список, или оставьте плоский полный
прогон.

Полный suite выполняется из корня с общим `test.env`. Module-level `cwd` и
`env` применяются к `single_command` при repro одного теста. `env` хранит только
несекретные проектные значения. Тестовый процесс наследует окружение хоста;
`env_passthrough` документирует важные машинные ключи и показывает их имена в
preflight, но не является sandbox/allowlist. Значения preflight не печатает.

Для ручной диагностики выбор можно переопределить переменной окружения
`GIGACODE_TEST_MODULES=all` или списком имён через запятую. В штатном Stop
режиме выбор строится по изменённым code-путям.

## Проверка до первой задачи

Сначала убедитесь, что конфигурация разрешается в ожидаемую команду:

```bash
python .gigacode/hooks/gates/test_preflight.py --suite --all --dry-run
python .gigacode/hooks/gates/test_preflight.py --suite --all
```

Для reactor отдельно проверьте адресный выбор:

```bash
python .gigacode/hooks/gates/test_preflight.py --suite --modules core,web --dry-run
python .gigacode/hooks/gates/test_preflight.py --suite --modules core,web
```

`--dry-run` показывает mode, coordinates, cwd, имена env-ключей и итоговую
команду, но ничего не запускает. Preflight read-only: он не создаёт
`verdict.json` и `repro.json`.

После настройки выполните общий smoke:

```powershell
.\scripts\smoke-check.ps1
```

```bash
bash scripts/smoke-check.sh
```

И только после окончательной ручной правки `.gigacode/**` создайте baseline
целостности:

```bash
python .gigacode/hooks/integrity.py generate
```

## Targeted repro для бага

Tier 0/1 bug-flow использует `test.single_command`. Декларация задачи:

```json
{
  "test_id": "com.acme.WebTest#reproducesBug",
  "test_files": ["web/src/test/java/com/acme/WebTest.java"],
  "module": "web"
}
```

Поле `module` обязательно, когда `intake.modules` содержит несколько имён и
настроен reactor. При одном модуле оно выводится автоматически. `test_id`
задаётся в синтаксисе тестового фреймворка: например, Maven Surefire принимает
`Class#method`, а Gradle `--tests` — framework-specific pattern.

Перед Stop проверьте тот же путь без записи machine-owned red-факта:

```bash
python .gigacode/hooks/gates/test_preflight.py --repro <slug> --dry-run
python .gigacode/hooks/gates/test_preflight.py --repro <slug>
```

Для repro успешный диагностический результат — `would-be-red`: заявленный тест
падает до исправления. `not-red` означает, что тест не кодирует дефект;
`error` — что неверны команда, module/cwd/env или инфраструктура.

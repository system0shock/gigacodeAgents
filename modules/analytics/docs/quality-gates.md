# Схема quality gates (аналитика)

`.gigacode/quality-gates.json` в модуле аналитики описывает проверки качества
результата reverse-analysis. Схема аналитики отличается от development-модуля
(там — `lint`/`build`/`test`): здесь две секции — `final_validators` и
`openspec_validate`. Применяется человеком через `/flow-v3-setup-gates` →
`/flow-v3-apply-gates` (см. README).

## final_validators[]

Список валидаторов финального слоя (`analytics/` + `architecture/`). Каждая
запись — объект:

```json
{
  "name": "имя валидатора",
  "command": "./scripts/check-final.sh",
  "applies_to": ["analytics/**", "architecture/**"],
  "timeout": 60
}
```

- `name` — непустая строка, человекочитаемое имя.
- `command` — строка команды. **Пустая `command` = валидатор выключен** (проверка
  пропускается, не ошибка).
- `applies_to` — список glob-путей, к которым применяется валидатор.
- `timeout` — таймаут в секундах (опционально).

## openspec_validate

Объект — команда строгой валидации спеки:

```json
{
  "command": "openspec validate --specs --strict",
  "timeout": 60
}
```

- `command` — обязательная непустая строка.
- `timeout` — таймаут в секундах (опционально).

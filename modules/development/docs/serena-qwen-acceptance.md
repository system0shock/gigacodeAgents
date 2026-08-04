# Приёмка opt-in Serena в Qwen/GigaCode: development

Проводите runbook только на **одноразовой копии** `modules/development`.

1. Создайте disposable-копию и запустите Qwen с PATH без `serena` и `serena-hooks`. Зафиксируйте `template`, `Qwen version`, `OS`, `launch command`, `PATH sanitisation`.
2. Дождитесь свежей сессии и первого prompt. Зафиксируйте `start result`: до `enable` Serena MCP не стартует.
3. Запросите поиск символа или файла; сохраните `search request` и `observed search mechanism`: ожидается `rg` / `git grep`, не Serena.
4. Выполните `python scripts/configure_serena.py disable`, перезапустите Qwen/GigaCode, повторите prompt и зафиксируйте `recovery result`: первый prompt достигнут, Serena не запущена, поиск — `rg` / `git grep`.

Все поля содержат фактические наблюдения.

**Acceptance rule:** blocked or incomplete = not pass/release blocker.

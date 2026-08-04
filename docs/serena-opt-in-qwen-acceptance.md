# Qwen acceptance: Serena opt-in is safe when disabled

Date: 2026-08-04
Result: **pass** — both disposable-template live runs passed.

## Shared environment

- Qwen Code: `0.20.0`
- Provider: OpenRouter (OpenAI-compatible)
- Model: `deepseek/deepseek-v4-flash`
- Launch configuration: `OPENAI_BASE_URL=https://openrouter.ai/api/v1` and
  `QWEN_MODEL=deepseek/deepseek-v4-flash` were set for each Qwen process.
  No credential value is recorded here.
- Serena-free PATH: `C:\Users\Omega\.local\bin`, the directory containing
  `serena` and `serena-hooks`, was removed for each run.
- Qwen prompts were read-only and bounded to 12 tool calls and 120 seconds.

## Development

- Template: disposable copy of `modules/development` at
  `F:\tmp\serena-opt-in-qwen-development-openrouter-20260804`.
- Profile before Qwen start: `disabled`.
- Start result: pass. The fresh Qwen prompt exited 0; Qwen confirmed that the
  settings expose no Serena MCP server or hooks.
- Search request: locate Serena/configuration references without Serena.
- Observed search mechanism: Qwen explicitly used
  `rg -n --glob '*.{md,json,yml,yaml,py,sh,ps1,bat,js,ts}' -e 'serena'`.
- Search result: the textual fallback operated normally; no Serena tool was
  used.
- Disable command: `python scripts/configure_serena.py disable` returned
  `unchanged`.
- Recovery result: pass. A fresh Qwen recovery prompt returned
  `QWEN_RECOVERY_READY`; Serena remained unavailable and the text-search
  fallback remained usable.

## Analytics

- Template: disposable copy of `modules/analytics` at
  `F:\tmp\serena-opt-in-qwen-analytics-openrouter-20260804`.
- Profile before Qwen start: `disabled`.
- Start result: pass. The fresh Qwen search prompt exited 0 and confirmed
  `mcpServers {}` with zero Serena hooks.
- Search request: locate Serena/configuration references without Serena.
- Observed search mechanism: Qwen explicitly used
  `rg -i serena -- <disposable-template-path>`.
- Search result: the textual `rg` / `git grep` fallback operated normally; no
  Serena tool was used.
- Disable command: `python scripts/configure_serena.py disable` returned
  `unchanged`.
- Recovery result: pass. A fresh Qwen recovery prompt returned
  `QWEN_RECOVERY_READY`; Serena remained unavailable and the text-search
  fallback remained usable.

Both results meet the runbooks' requirement: Serena does not start while
disabled, text search works without it, and an explicit disable/restart remains
safe.

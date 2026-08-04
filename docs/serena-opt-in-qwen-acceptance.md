# Qwen acceptance: Serena opt-in is safe when disabled

Date: 2026-08-04
Result: **pass** — both disposable-template live runs passed.

## Shared environment

- OS: Windows (disposable copies live under `F:\tmp\…`).
- Qwen Code: `0.20.0`.
- Launch command: `qwen` (Qwen Code CLI) started from the disposable template
  directory with the environment below; no credential value is recorded.
- Provider: OpenRouter (OpenAI-compatible).
- Model: `deepseek/deepseek-v4-flash`.
- Launch configuration: `OPENAI_BASE_URL=https://openrouter.ai/api/v1` and
  `QWEN_MODEL=deepseek/deepseek-v4-flash` were set for each Qwen process.
- Serena-free PATH: `C:\Users\Omega\.local\bin`, the directory containing
  `serena` and `serena-hooks`, was removed for each run.
- Qwen prompts were read-only and bounded to 12 tool calls and 120 seconds.
- Raw observed output: verbatim tool invocations (`rg …`) and the
  `QWEN_RECOVERY_READY` marker are recorded inline in each section; prompts
  were bounded, so no full transcript is appended.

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

## Recovery coverage and known gaps

The design spec (`docs/superpowers/specs/2026-08-04-serena-opt-in-design.md`,
step 4) calls for enabling Serena in a fixture where both `serena` and
`serena-hooks` are available, then disabling it and repeating the no-Serena
startup check. The live runs above did **not** exercise that variant: the test
environment is Serena-free, so the recorded `disable` returned `unchanged`
(idempotent) and Serena was never live-enabled inside Qwen.

What was validated live matches the plan's Task 5 runbook (a disable/restart
recovery check): both templates started cleanly from a `disabled` baseline, the
text-search fallback worked, and a disable + restart returned
`QWEN_RECOVERY_READY`.

The enable→disable transition itself is covered deterministically by the
automated profile contract
(`test_enable_disable_are_idempotent_and_preserve_unrelated_configuration` in
each module's `scripts/test_serena_profile.py`), which drives `enable` with a
stubbed `which` and then `disable`, asserting byte-identical restoration. A
live enable→disable with real Serena binaries remains as a known gap; it is
accepted here because the host startup path that the release gate targets
(Serena-free first prompt) is fully covered without binaries.

## Automated enforcement

Because each module's smoke script runs `test_serena_profile.py` with
`--allow-enabled-profile` (a copied module may legitimately have Serena
enabled), nothing in the per-module smoke fails if a Serena-enabled
`settings.json` is committed by mistake. The root guard
`scripts/check_serena_baselines.py` closes that gap: it runs each module's
profile test **without** the flag, so `test_baseline_has_no_serena_bootstrap`
is enforced on the committed baselines. Run it from the repository root before
merge.

Both results meet the runbooks' requirement: Serena does not start while
disabled, text search works without it, and an explicit disable/restart remains
safe.

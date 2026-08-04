# Serena opt-in configuration design

## Goal

Make `modules/development` and `modules/analytics` start safely when Serena is
not installed. Serena must be an explicit, reversible local opt-in, while the
normal search discipline continues through `rg` or `git grep`.

## Problem

Both template `settings.json` files unconditionally declare `mcpServers.serena`
and invoke `serena-hooks` during the session lifecycle. The MCP host attempts
those commands before `gate_context_inject.py` can tell an agent to use the
existing textual-search fallback. When `serena` or `serena-hooks` is absent, the
host can remain in startup/retry handling instead of reaching the first prompt.

The current gate fallback is retained: when the Serena tool is unavailable, it
instructs the session and coder subagents to use `rg` / `git grep` and never
retry `mcp__serena__*`.

## Scope

In scope:

- both self-contained templates: `modules/development` and `modules/analytics`;
- safe baseline configuration, a local Serena profile manager, automated
  configuration tests, smoke checks, and user documentation;
- a live Qwen acceptance test without Serena.

Out of scope:

- installing or upgrading Serena, Qwen, Node, or Context7;
- changing flow-stage enforcement or the existing `rg` fallback;
- pushing, merging, or otherwise changing a remote before explicit acceptance.

## Architecture

### Baseline settings

Each template's `.gigacode/settings.json` is the only configuration loaded by a
new installation. It contains no `mcpServers.serena` entry and no command that
starts `serena-hooks`. Existing `node .gigacode/hooks/run-hook.cjs` commands,
the development Context7 server, and unrelated settings remain unchanged.

This is the decisive boundary: an optional capability is absent from host
bootstrap configuration until a user enables it. The host therefore has no
missing Serena process to launch or retry.

### Local profile manager

Each template ships a self-contained standard-library Python script:

- `modules/development/scripts/configure_serena.py`
- `modules/analytics/scripts/configure_serena.py`

The script accepts `status`, `enable`, and `disable`.

`enable` first resolves both `serena` and `serena-hooks` via `shutil.which`.
If either is absent, it prints a precise diagnostic, returns a non-zero exit
code, and leaves `settings.json` byte-for-byte untouched. If both are present,
it atomically writes the managed profile:

- the exact `mcpServers.serena` command and arguments currently used by the
  template;
- the lifecycle hooks `activate`, `remind`, `auto-approve`, and `cleanup`.

`disable` removes only those exact managed entries. If a user-defined
`mcpServers.serena` value or Serena hook differs from the managed profile, the
script reports `inconsistent` and refuses to overwrite or delete it. `status`
returns one of `disabled`, `enabled`, or `inconsistent`; it never changes the
file.

The script writes through a temporary file in the settings directory followed
by `os.replace`, so a crash cannot leave partial JSON. Repeated `enable` and
`disable` operations are idempotent. Any configuration transition requires a
full host-session restart; the script prints that requirement after a change.

The scripts are intentionally duplicated as small self-contained files. Each
module is copied independently into a consuming repository, so a root-level
shared runtime would break the installation contract.

### Search behavior

`gate_context_inject.py` continues to probe `serena` only to select guidance.
With the baseline profile it always emits the existing `rg` / `git grep`
fallback warning. With the opt-in profile and a registered server it preserves
the existing semantic-search guidance. The profile manager does not alter gate
or stage behavior.

## Error handling and recovery

- Missing executable at enable time: fail before mutation and show the missing
  command.
- Invalid `settings.json`: fail before mutation and identify the JSON error.
- Unexpected user-owned Serena configuration: report `inconsistent`, preserve
  it, and direct the user to manual resolution.
- Serena causes a later startup failure: close Qwen, run `disable` in a shell,
  restart Qwen; the baseline has no Serena bootstrap dependency.

## Validation

### Automated tests

Each module receives configuration-profile tests using a temporary settings
file. They prove:

1. The committed baseline contains no Serena server or Serena hooks.
2. Missing `serena` or `serena-hooks` prevents `enable` without modifying the
   file.
3. `enable` adds exactly one server and the four managed hooks.
4. Repeated `enable` creates no duplicate entries.
5. `disable` restores the Serena-free baseline while preserving `run-hook.cjs`,
   Context7, and unrelated user hooks.
6. A conflicting custom Serena entry is reported as `inconsistent` and remains
   unchanged.
7. Every successful transition yields parseable JSON.

Smoke scripts run the profile tests and report the current profile state rather
than claiming that a missing Serena MCP will start automatically.

### Live Qwen acceptance test (release blocker)

Run the test for both templates in a disposable copied project with `serena`
and `serena-hooks` absent from Qwen's effective `PATH`.

1. Record Qwen version, OS, launch command, PATH sanitisation method, and
   template under test in the module's verification evidence.
2. Start a fresh Qwen session and require it to reach the first prompt without
   MCP startup/retry messages or an indefinite wait.
3. Submit a small development/analytics flow request that requires code search.
   Verify that the injected context directs use of `rg` / `git grep`, not
   `mcp__serena__*`.
4. Enable Serena in a fixture where both commands are available, then disable
   it from a shell and repeat the no-Serena startup check. This confirms the
   recovery path.

The live test result is recorded as pass, fail, or blocked with raw observed
output. It is required for acceptance; automated success alone is insufficient.

## Delivery workflow

All implementation work occurs in the linked worktree on branch
`fix/serena-opt-in`. Local commits stay on that branch. After all automated and
live-Qwen checks pass, the user reviews the diff and evidence. Only after
explicit acceptance may the branch be pushed and merged according to the
repository's remote workflow.

# Serena Opt-in Configuration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Both distributed templates start with no Serena installation, and Serena is enabled only by an explicit, reversible local command.

**Architecture:** The committed `settings.json` files are Serena-free baselines. Each copyable module owns a standard-library Python manager that atomically adds or removes the exact Serena MCP server and lifecycle hooks. Unit and smoke tests protect the configuration contract; a live Qwen run without Serena is a release blocker.

**Tech Stack:** Python 3 standard library, JSON, PowerShell, POSIX shell, Qwen.

## Global Constraints

- Work exclusively in `F:\Coding\gigacode_agents\.worktrees\fix-serena-opt-in` on `fix/serena-opt-in`.
- Keep `modules/development` and `modules/analytics` self-contained after either directory is copied into a user repository.
- Do not install Serena, Qwen, or any dependency; do not change flow-stage gates or the existing `rg` fallback.
- Do not push or merge remote changes until the user accepts the completed diff and live-Qwen evidence.
- Both live no-Serena Qwen checks must pass; `blocked` is not a pass.

---

### Task 1: Define the development profile contract with failing tests

**Files:**
- Create: `modules/development/scripts/test_serena_profile.py`
- Read: `modules/development/.gigacode/settings.json`
- Test: `modules/development/scripts/test_serena_profile.py`

**Interfaces:**
- Consumes future `configure_serena.py` exports: `classify(settings)`, `enable(path, which)`, and `disable(path)`.
- Produces the executable contract for safe profile transitions.

- [ ] **Step 1: Create a temporary settings fixture**

```python
def fixture_settings():
    tmp = tempfile.TemporaryDirectory(prefix="dev-serena-profile-")
    path = Path(tmp.name) / "settings.json"
    shutil.copy(ROOT / ".gigacode" / "settings.json", path)
    return tmp, path
```

- [ ] **Step 2: Write baseline, missing-binary, and idempotency tests**

```python
def test_baseline_has_no_serena_bootstrap():
    settings = json.loads((ROOT / ".gigacode" / "settings.json").read_text("utf-8"))
    assert "serena" not in settings.get("mcpServers", {})
    assert "serena-hooks" not in json.dumps(settings["hooks"])

def test_enable_without_binaries_preserves_file():
    tmp, path = fixture_settings(); before = path.read_bytes()
    assert manager.enable(path, which=lambda name: None) == manager.MISSING_EXECUTABLE
    assert path.read_bytes() == before
    tmp.cleanup()

def test_enable_disable_are_idempotent():
    tmp, path = fixture_settings(); present = lambda name: "C:/tools/" + name
    assert manager.enable(path, which=present) == manager.CHANGED
    assert manager.enable(path, which=present) == manager.UNCHANGED
    assert manager.disable(path) == manager.CHANGED
    assert manager.disable(path) == manager.UNCHANGED
    tmp.cleanup()
```

- [ ] **Step 3: Add safety assertions**

Assert that enable creates exactly one server and four `serena-hooks` entries; disable preserves `run-hook.cjs` and `context7`; a custom `mcpServers.serena = {"command": "custom-serena"}` is `INCONSISTENT` and remains byte-for-byte unchanged.

- [ ] **Step 4: Run the red test**

Run: `python scripts/test_serena_profile.py`

Expected: FAIL because the current settings start Serena unconditionally.

- [ ] **Step 5: Commit the red contract**

```bash
git add modules/development/scripts/test_serena_profile.py
git commit -m "test(development): define Serena profile contract"
```

### Task 2: Implement the development Serena profile manager

**Files:**
- Create: `modules/development/scripts/configure_serena.py`
- Modify: `modules/development/.gigacode/settings.json`
- Modify: `modules/development/scripts/test_serena_profile.py`
- Test: `modules/development/scripts/test_serena_profile.py`

**Interfaces:**
- Consumes `.gigacode/settings.json`.
- Produces `status`, `enable`, and `disable` CLI operations and the Task 1 functions.

- [ ] **Step 1: Define the managed server and hooks exactly**

```python
MANAGED_SERVER = {"command": "serena", "args": ["start-mcp-server", "--context", "ide", "--project-from-cwd"]}
MANAGED_HOOKS = (
    ("SessionStart", "", "serena-hooks activate --client=claude-code", 10000),
    ("PreToolUse", "", "serena-hooks remind --client=claude-code", 5000),
    ("PreToolUse", "mcp__serena__*", "serena-hooks auto-approve --client=claude-code", 5000),
    ("SessionEnd", "", "serena-hooks cleanup --client=claude-code", 5000),
)
```

- [ ] **Step 2: Implement classification and conflict detection**

Return `disabled` only when no Serena entry exists, `enabled` only when the exact server and all four exact hook wrapper objects exist once, and `inconsistent` otherwise. Treat a non-matching server or a `serena-hooks ` command that is not a managed wrapper as a conflict.

- [ ] **Step 3: Implement atomic JSON mutation**

```python
with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as out:
    json.dump(settings, out, ensure_ascii=False, indent=2)
    out.write("\n")
    temporary = Path(out.name)
os.replace(temporary, path)
```

Delete an unfinished temporary file after any exception before `os.replace`.

- [ ] **Step 4: Implement state transitions and CLI behavior**

`enable` checks `which("serena")` and `which("serena-hooks")` before mutation. It changes `disabled`, leaves `enabled` unchanged, and refuses `inconsistent`; `disable` is symmetric. Add `argparse` actions `status`, `enable`, and `disable` plus a `--settings` override for tests. Exit `0` for normal/idempotent operations, `2` for missing commands or invalid JSON, and `3` for conflicts. A changed profile prints `Restart Qwen/GigaCode session to apply the configuration.`

- [ ] **Step 5: Make the development baseline safe**

Delete only `mcpServers.serena` and the four async wrappers whose commands start `serena-hooks `. Preserve `context7`, every `node .gigacode/hooks/run-hook.cjs` wrapper, permissions, and UI settings.

- [ ] **Step 6: Run tests and commit**

Run: `python scripts/test_serena_profile.py`

Expected: all profile checks pass.

```bash
git add modules/development/.gigacode/settings.json modules/development/scripts/configure_serena.py modules/development/scripts/test_serena_profile.py
git commit -m "fix(development): make Serena opt-in"
```

### Task 3: Apply the same self-contained contract to analytics

**Files:**
- Create: `modules/analytics/scripts/configure_serena.py`
- Create: `modules/analytics/scripts/test_serena_profile.py`
- Modify: `modules/analytics/.gigacode/settings.json`
- Test: `modules/analytics/scripts/test_serena_profile.py`

**Interfaces:**
- Consumes exactly the Task 2 CLI and state contract.
- Produces an analytics template that imports nothing from development or the repository root.

- [ ] **Step 1: Copy the contract tests and change only the module root**

Retain baseline, missing executable, idempotent enable/disable, JSON parsing, unrelated-hook preservation, and custom-conflict checks.

- [ ] **Step 2: Run the red analytics test**

Run: `python scripts/test_serena_profile.py`

Expected: FAIL because the manager is missing and settings still include Serena.

- [ ] **Step 3: Implement the analytics-local manager and safe baseline**

Copy the Task 2 manager with `DEFAULT_SETTINGS` derived from its own script path. Remove only the exact server and four managed hooks from analytics settings. Preserve analytics `run-hook.cjs` wrappers, including their `--event=` syntax, and every other setting.

- [ ] **Step 4: Run tests and commit**

```bash
python scripts/test_serena_profile.py
git add modules/analytics/.gigacode/settings.json modules/analytics/scripts/configure_serena.py modules/analytics/scripts/test_serena_profile.py
git commit -m "fix(analytics): make Serena opt-in"
```

Expected: all analytics profile tests pass.

### Task 4: Protect the contract in both smoke suites

**Files:**
- Modify: `modules/development/scripts/smoke-check.ps1`
- Modify: `modules/development/scripts/smoke-check.sh`
- Modify: `modules/analytics/scripts/smoke-check.ps1`
- Modify: `modules/analytics/scripts/smoke-check.sh`

**Interfaces:**
- Consumes each module's `test_serena_profile.py` and `configure_serena.py status`.
- Produces a smoke failure for unsafe baselines or inconsistent local settings.

- [ ] **Step 1: Invoke profile tests in every smoke script**

```powershell
python scripts/test_serena_profile.py
if ($LASTEXITCODE -ne 0) { throw "test_serena_profile.py failed" }
```

```bash
python scripts/test_serena_profile.py
```

- [ ] **Step 2: Replace stale startup messaging**

Replace the current implicit-start warning with `python scripts/configure_serena.py status`. `disabled` must say `rg / git grep` is active; `enabled` is valid; `inconsistent` must fail non-destructively.

- [ ] **Step 3: Run smoke variants**

```powershell
Push-Location modules/development; pwsh -File scripts/smoke-check.ps1; Pop-Location
Push-Location modules/analytics; pwsh -File scripts/smoke-check.ps1; Pop-Location
```

Run each `bash scripts/smoke-check.sh` when Bash is installed; record an unavailable shell as skipped.

- [ ] **Step 4: Commit smoke coverage**

```bash
git add modules/development/scripts/smoke-check.ps1 modules/development/scripts/smoke-check.sh modules/analytics/scripts/smoke-check.ps1 modules/analytics/scripts/smoke-check.sh
git commit -m "test: verify Serena profile safety in smoke checks"
```

### Task 5: Document operation and Qwen acceptance

**Files:**
- Modify: `modules/development/README.md`
- Modify: `modules/development/docs/USER-GUIDE.md`
- Modify: `modules/development/docs/flow-overview.md`
- Modify: `modules/analytics/README.md`
- Modify: `modules/analytics/docs/flow-overview.md`
- Create: `modules/development/docs/serena-qwen-acceptance.md`
- Create: `modules/analytics/docs/serena-qwen-acceptance.md`

**Interfaces:**
- Consumes the Task 2/3 commands.
- Produces guidance that never implies Serena auto-starts.

- [ ] **Step 1: Publish exact commands and recovery**

```powershell
python scripts/configure_serena.py status
python scripts/configure_serena.py enable
python scripts/configure_serena.py disable
```

State that baseline search is `rg / git grep`, profile changes require Qwen/GigaCode restart, and `inconsistent` preserves user-owned configuration.

- [ ] **Step 2: Add one live-Qwen runbook per template**

Each runbook requires a disposable module copy, Qwen PATH without `serena` and `serena-hooks`, a fresh session reaching first prompt, a flow prompt proving `rg / git grep` guidance, and a disable/restart recovery check. It records `template`, `Qwen version`, `OS`, `launch command`, `PATH sanitisation`, `start result`, `search request`, `observed search mechanism`, and `recovery result`.

- [ ] **Step 3: Validate docs and command help**

```powershell
rg -n 'Serena MCP will not start|serena-hooks activate' modules/development modules/analytics
python modules/development/scripts/configure_serena.py --help
python modules/analytics/scripts/configure_serena.py --help
```

Expected: no stale auto-start claim; both CLIs expose all three actions.

- [ ] **Step 4: Commit documentation**

```bash
git add modules/development/README.md modules/development/docs modules/analytics/README.md modules/analytics/docs
git commit -m "docs: explain opt-in Serena and Qwen recovery"
```

### Task 6: Regression, live acceptance, and user handoff

**Files:**
- Create: `docs/serena-opt-in-qwen-acceptance.md`
- Test: `modules/development/scripts/test_gates.py`
- Test: `modules/development/scripts/test_prompt_consistency.py`
- Test: `modules/development/scripts/test_serena_profile.py`
- Test: `modules/analytics/scripts/test_gates.py`
- Test: `modules/analytics/scripts/test_serena_profile.py`

**Interfaces:**
- Consumes completed template changes and both runbooks.
- Produces acceptance evidence before any remote operation.

- [ ] **Step 1: Run the complete automated suite**

```powershell
python modules/development/scripts/test_gates.py
python modules/development/scripts/test_prompt_consistency.py
python modules/development/scripts/test_serena_profile.py
python modules/analytics/scripts/test_gates.py
python modules/analytics/scripts/test_serena_profile.py
```

Expected: every command exits `0`.

- [ ] **Step 2: Run live Qwen for both templates**

Execute each Task 5 runbook against a real Qwen installation; record raw output and all runbook fields in `docs/serena-opt-in-qwen-acceptance.md`, one section per module. If Qwen access is unavailable, record `blocked` and stop before acceptance.

- [ ] **Step 3: Enforce the release gate**

Do not replace a failed or blocked live Qwen test with a mock, unit test, or smoke result. Do not request merge until both results are `pass`.

- [ ] **Step 4: Verify and commit evidence**

```bash
git diff --check unstable...HEAD
git status --short
git add docs/serena-opt-in-qwen-acceptance.md
git commit -m "test: record Qwen Serena-free acceptance"
```

Present the full diff, commit list, automated results, and live evidence for explicit acceptance. Only after that acceptance may the branch be pushed and merged.


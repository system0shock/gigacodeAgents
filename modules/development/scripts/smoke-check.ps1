$ErrorActionPreference = "Stop"

$required = @(
  ".gigacode/settings.json",
  ".gigacode/skills/development-flow/SKILL.md",
  ".gigacode/commands/develop-feature.md",
  ".gigacode/commands/fix-bug.md",
  ".gigacode/hooks/gates/git_guard.py",
  ".gigacode/hooks/gates/preflight_check.py",
  ".gigacode/hooks/gates/validate_development_output.py",
  ".gigacode/hooks/router.py",
  ".gigacode/hooks/router.config.json",
  ".gigacode/hooks/hook_probe.py",
  "docs/templates/development-journal.md",
  "docs/templates/intake.json",
  "docs/templates/contract.json",
  "rules/development-flow.md",
  "rules/language-policy.md",
  "rules/git-safety.md",
  "rules/branch-naming.md",
  "openspec/config.yaml",
  "rules/openspec.md",
  ".gigacode/skills/openspec-propose/SKILL.md",
  ".serena/project.yml",
  ".gigacode/hooks/gates/_lib.py",
  ".gigacode/hooks/gates/gate_context_inject.py",
  ".gigacode/hooks/gates/gate_spec_structure.py",
  ".gigacode/hooks/gates/gate_lint.py",
  ".gigacode/hooks/gates/gate_build.py",
  ".gigacode/hooks/gates/gate_clean_code.py",
  ".gigacode/hooks/gates/gate_existing_code.py",
  ".gigacode/hooks/gates/gate_stage_order.py",
  ".gigacode/hooks/gates/gate_verdict.py",
  ".gigacode/hooks/gates/gate_scope_guard.py",
  ".gigacode/hooks/confirm.py",
  ".gigacode/stages.json",
  ".gigacode/quality-gates.json",
  "scripts/build_module_map.py",
  "scripts/test_module_map.py",
  "scripts/test_stage_order.py",
  "scripts/test_tree_baseline.py",
  "scripts/test_quality_gates.py",
  "scripts/test_verdict.py",
  "scripts/test_scope_guard.py",
  "scripts/test_projection.py",
  ".gigacode/hooks/projection.py",
  "scripts/test_observer.py",
  ".gigacode/hooks/observer.py",
  ".gigacode/hooks/observer.html",
  "scripts/test_doctor.py",
  ".gigacode/commands/flow-v3-doctor.md",
  ".gigacode/commands/flow-v3-setup-gates.md",
  ".gigacode/commands/flow-v3-apply-gates.md",
  "scripts/apply_quality_gates.py",
  "scripts/test_apply_gates.py"
)

foreach ($path in $required) {
  if (-not (Test-Path $path)) {
    throw "Missing required file: $path"
  }
}

if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
  throw "Node.js is required (GigaCode runtime + hook launcher)"
}

python -m json.tool .gigacode/settings.json | Out-Null
if ($LASTEXITCODE -ne 0) {
  throw "invalid JSON: .gigacode/settings.json"
}

Get-ChildItem .gigacode/agents/*.md | ForEach-Object {
  $content = Get-Content $_ -Raw
  if ($content.Length -ge 10000) {
    throw "$($_.Name) exceeds 10000 characters"
  }
  $frontmatter = Select-String $_ -Pattern '^---$'
  if ($frontmatter.Count -lt 2) {
    throw "$($_.Name) missing frontmatter"
  }
}

$block = '{"command":"git reset --hard HEAD"}' | python .gigacode/hooks/gates/git_guard.py
if ($block -notmatch '"decision":\s*"block"') {
  throw "git_guard did not block reset --hard"
}

$clean = '{"command":"git clean -f -d"}' | python .gigacode/hooks/gates/git_guard.py
if ($clean -notmatch '"decision":\s*"block"') {
  throw "git_guard did not block destructive git clean"
}

$flagBypass = '{"command":"git -C . reset --hard HEAD"}' | python .gigacode/hooks/gates/git_guard.py
if ($flagBypass -notmatch '"decision":\s*"block"') {
  throw "git_guard did not block reset --hard behind global -C flag"
}

$configBypass = '{"command":"git -c core.pager=cat clean -f -d"}' | python .gigacode/hooks/gates/git_guard.py
if ($configBypass -notmatch '"decision":\s*"block"') {
  throw "git_guard did not block git clean behind global -c flag"
}

$wrapBypass = '{"tool_input":{"command":"cd . && git reset --hard HEAD~5"}}' | python .gigacode/hooks/gates/git_guard.py
if ($wrapBypass -notmatch '"decision":\s*"block"') {
  throw "git_guard did not block chained git reset --hard"
}
$selfEdit = '{"tool_name":"WriteFile","tool_input":{"file_path":".gigacode/hooks/gates/git_guard.py"}}' | python .gigacode/hooks/gates/git_guard.py
if ($selfEdit -notmatch '"decision":\s*"block"') {
  throw "git_guard did not block self-edit of enforcement file"
}

$ask = '{"path":".github/workflows/deploy.yml"}' | python .gigacode/hooks/gates/git_guard.py
if ($ask -notmatch '"decision":\s*"ask"') {
  throw "git_guard did not ask on protected path"
}

# Task 3: the human-only lifecycle tool is blocked for the agent; the read-only
# doctor stays agent-runnable (round-trip through the piped-JSON CLI).
$lifecycle = '{"tool_input":{"command":"python scripts/apply_quality_gates.py --confirm"}}' | python .gigacode/hooks/gates/git_guard.py
if ($lifecycle -notmatch '"decision":\s*"block"') {
  throw "git_guard did not block the human-only lifecycle tool"
}
$lifecycleMod = '{"tool_input":{"command":"python -m scripts.apply_quality_gates --confirm"}}' | python .gigacode/hooks/gates/git_guard.py
if ($lifecycleMod -notmatch '"decision":\s*"block"') {
  throw "git_guard did not block the human-only lifecycle tool via python -m"
}
$lifecycleFlagged = '{"tool_input":{"command":"python -B -m scripts.apply_quality_gates --confirm"}}' | python .gigacode/hooks/gates/git_guard.py
if ($lifecycleFlagged -notmatch '"decision":\s*"block"') {
  throw "git_guard did not block the human-only lifecycle tool via python -B -m"
}
$lifecycleGlued = '{"tool_input":{"command":"python -mscripts.apply_quality_gates --confirm"}}' | python .gigacode/hooks/gates/git_guard.py
if ($lifecycleGlued -notmatch '"decision":\s*"block"') {
  throw "git_guard did not block the human-only lifecycle tool via glued python -m"
}
$doctorAllow = '{"tool_input":{"command":"python scripts/gigacode_doctor.py"}}' | python .gigacode/hooks/gates/git_guard.py
if ($doctorAllow -notmatch '"decision":\s*"allow"') {
  throw "git_guard blocked the read-only doctor"
}

$feature = '{"prompt":"/develop-feature plan-only payment retry"}' | python .gigacode/hooks/gates/preflight_check.py
if ($feature -notmatch '"decision":\s*"allow"') {
  throw "preflight did not allow complete plan-only feature prompt"
}

# validate_development_output triggers from the working tree, not the message,
# and validates only dev dirs in the CURRENT change. Requirements are
# STAGE-PROGRESSIVE (cce6f89): a task dir owes only what its maturity implies.
# Two isolated GIGACODE_ROOT git fixtures pin both sides of that contract
# (mirrors smoke-check.sh's vdo_allow_root/vdo_block_root, realigned in
# 8ae54fe for sh only -- ps1 had drifted onto the stale pre-cce6f89
# single-fixture "always block" assertion until this pass caught it).
#
# (a) intake-only: a journal-only dir with NO production-code change owes
#     nothing yet -> allow. This is the deadlock regression cce6f89 closed;
#     the pre-revision gate wrongly demanded the full artifact set here.
$vdoAllowRoot = Join-Path $env:TEMP "gigacode-smoke-vdo-allow"
Remove-Item -Recurse -Force $vdoAllowRoot -ErrorAction SilentlyContinue
$vdoAllowDev = Join-Path $vdoAllowRoot "docs/development/sample"
New-Item -ItemType Directory -Force -Path $vdoAllowDev | Out-Null
Set-Content -Path (Join-Path $vdoAllowDev "journal.md") -Value "partial" -Encoding utf8
git -C $vdoAllowRoot init -q
git -C $vdoAllowRoot add -A
$env:GIGACODE_ROOT = $vdoAllowRoot
$intakeOnly = '{"hook_event_name":"Stop","last_assistant_message":"done"}' | python .gigacode/hooks/gates/validate_development_output.py
Remove-Item Env:\GIGACODE_ROOT
Remove-Item -Recurse -Force $vdoAllowRoot -ErrorAction SilentlyContinue
if ($intakeOnly -notmatch '"decision":\s*"allow"') {
  throw "validate_development_output did not allow an intake-only dir with no production-code change"
}

# (b) code changed but verification.md absent: implement-maturity now owes
#     journal.md + verification.md -> hard block (message is irrelevant).
$vdoBlockRoot = Join-Path $env:TEMP "gigacode-smoke-vdo-block"
Remove-Item -Recurse -Force $vdoBlockRoot -ErrorAction SilentlyContinue
$vdoBlockDev = Join-Path $vdoBlockRoot "docs/development/sample"
New-Item -ItemType Directory -Force -Path $vdoBlockDev | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $vdoBlockRoot "src/main/java") | Out-Null
Set-Content -Path (Join-Path $vdoBlockDev "journal.md") -Value "partial" -Encoding utf8
Set-Content -Path (Join-Path $vdoBlockRoot "src/main/java/App.java") -Value "class App {}" -Encoding utf8
git -C $vdoBlockRoot init -q
git -C $vdoBlockRoot add -A
$env:GIGACODE_ROOT = $vdoBlockRoot
$missing = '{"hook_event_name":"Stop","last_assistant_message":"done"}' | python .gigacode/hooks/gates/validate_development_output.py
Remove-Item Env:\GIGACODE_ROOT
Remove-Item -Recurse -Force $vdoBlockRoot -ErrorAction SilentlyContinue
if ($missing -notmatch '"decision":\s*"block"') {
  throw "validate_development_output did not block a changed dev dir with missing artifacts"
}

# gate_repro (bugfix-flow-tiers spec 3.3): Stop-time MECHANICAL producer of
# docs/development/<slug>/repro.json. A bug Tier 0 intake + a declared
# repro-request.json pointed at quality-gates test.single_command records the
# outcome: a failing declared test -> "red", a passing one -> "not-red".
# Same isolated GIGACODE_ROOT git fixture idiom as the vdo fixture above.
# JSON fixture files use -Encoding ascii (not utf8): Windows PowerShell 5.1's
# utf8 encoding writes a BOM, and the gates parse these files with strict
# Python encoding="utf-8" (no utf-8-sig tolerance) -- a BOM would break
# json.load. All fixture content here is pure ASCII, so ascii is safe and BOM-free.
$bugIntakeSmoke = '{"task_type":"bug","repro":"steps","expected":"e","actual":"a","severity":"high","understanding":"u","expected_basis":"obvious-defect","expected_ref":"NPE in CartService.total()","behavior_change":false,"root_cause":"null cart passed through","root_cause_status":"identified","repro_status":"reproduced","scope_globs":["src/main/java/cart/**"],"modules":["cart"]}'

# (a) red: declared test command exits non-zero -> repro.json result "red"
$reproRedRoot = Join-Path $env:TEMP "gigacode-smoke-repro-red"
Remove-Item -Recurse -Force $reproRedRoot -ErrorAction SilentlyContinue
$reproRedDev = Join-Path $reproRedRoot "docs/development/smoke-repro-red"
New-Item -ItemType Directory -Force -Path $reproRedDev | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $reproRedRoot ".gigacode") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $reproRedRoot "src/test") | Out-Null
Set-Content -Path (Join-Path $reproRedDev "intake.json") -Value $bugIntakeSmoke -Encoding ascii
Set-Content -Path (Join-Path $reproRedRoot "src/test/SmokeRegressionTest.txt") -Value "smoke regression test" -Encoding utf8
Set-Content -Path (Join-Path $reproRedDev "repro-request.json") -Value '{"test_id":"SmokeRegressionTest","test_files":["src/test/SmokeRegressionTest.txt"]}' -Encoding ascii
Set-Content -Path (Join-Path $reproRedRoot ".gigacode/quality-gates.json") -Value '{"test":{"single_command":"python -c \"raise SystemExit(1)\" {test_id}"}}' -Encoding ascii
git -C $reproRedRoot init -q
git -C $reproRedRoot add -A
$env:GIGACODE_ROOT = $reproRedRoot
$redOut = '{"hook_event_name":"Stop","session_id":"smoke"}' | python .gigacode/hooks/gates/gate_repro.py
$redFact = Get-Content (Join-Path $reproRedDev "repro.json") -Raw
Remove-Item Env:\GIGACODE_ROOT
Remove-Item -Recurse -Force $reproRedRoot -ErrorAction SilentlyContinue
if ($redOut -notmatch '"decision":\s*"allow"') {
  throw "gate_repro did not allow on Stop"
}
if ($redFact -notmatch '"result":\s*"red"') {
  throw "gate_repro did not record a red fact for a failing declared test"
}

# (b) not-red: declared test command exits 0 -> repro.json result "not-red"
$reproNotredRoot = Join-Path $env:TEMP "gigacode-smoke-repro-notred"
Remove-Item -Recurse -Force $reproNotredRoot -ErrorAction SilentlyContinue
$reproNotredDev = Join-Path $reproNotredRoot "docs/development/smoke-repro-notred"
New-Item -ItemType Directory -Force -Path $reproNotredDev | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $reproNotredRoot ".gigacode") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $reproNotredRoot "src/test") | Out-Null
Set-Content -Path (Join-Path $reproNotredDev "intake.json") -Value $bugIntakeSmoke -Encoding ascii
Set-Content -Path (Join-Path $reproNotredRoot "src/test/SmokeRegressionTest.txt") -Value "smoke regression test" -Encoding utf8
Set-Content -Path (Join-Path $reproNotredDev "repro-request.json") -Value '{"test_id":"SmokeRegressionTest","test_files":["src/test/SmokeRegressionTest.txt"]}' -Encoding ascii
Set-Content -Path (Join-Path $reproNotredRoot ".gigacode/quality-gates.json") -Value '{"test":{"single_command":"python -c \"raise SystemExit(0)\" {test_id}"}}' -Encoding ascii
git -C $reproNotredRoot init -q
git -C $reproNotredRoot add -A
$env:GIGACODE_ROOT = $reproNotredRoot
$notredOut = '{"hook_event_name":"Stop","session_id":"smoke"}' | python .gigacode/hooks/gates/gate_repro.py
$notredFact = Get-Content (Join-Path $reproNotredDev "repro.json") -Raw
Remove-Item Env:\GIGACODE_ROOT
Remove-Item -Recurse -Force $reproNotredRoot -ErrorAction SilentlyContinue
if ($notredOut -notmatch '"decision":\s*"allow"') {
  throw "gate_repro did not allow on Stop"
}
if ($notredFact -notmatch '"result":\s*"not-red"') {
  throw "gate_repro did not record a not-red fact for a passing declared test"
}
Write-Host "gate_repro round-trip: red + not-red OK"

python -m json.tool .gigacode/hooks/router.config.json | Out-Null
if ($LASTEXITCODE -ne 0) {
  throw "invalid JSON: .gigacode/hooks/router.config.json"
}

python -m json.tool .gigacode/stages.json | Out-Null
if ($LASTEXITCODE -ne 0) {
  throw "invalid JSON: .gigacode/stages.json"
}

python scripts/test_router.py
if ($LASTEXITCODE -ne 0) {
  throw "router tests failed"
}

python -m json.tool .gigacode/quality-gates.json | Out-Null
if ($LASTEXITCODE -ne 0) {
  throw "invalid JSON: .gigacode/quality-gates.json"
}

python scripts/test_gates.py
if ($LASTEXITCODE -ne 0) {
  throw "gate tests failed"
}

python scripts/test_prompt_consistency.py
if ($LASTEXITCODE -ne 0) {
  throw "prompt consistency failed"
}

python scripts/test_stage_order.py
if ($LASTEXITCODE -ne 0) {
  throw "stage-order tests failed"
}

python scripts/test_tree_baseline.py
if ($LASTEXITCODE -ne 0) {
  throw "tree-baseline tests failed"
}

python scripts/test_bug_flow.py
if ($LASTEXITCODE -ne 0) {
  throw "bug-flow tests failed"
}

python scripts/test_quality_gates.py
if ($LASTEXITCODE -ne 0) {
  throw "quality-gates profile tests failed"
}

python scripts/test_verdict.py
if ($LASTEXITCODE -ne 0) {
  throw "verdict producer tests failed"
}

python scripts/test_scope_guard.py
if ($LASTEXITCODE -ne 0) {
  throw "scope-guard tests failed"
}

python scripts/test_projection.py
if ($LASTEXITCODE -ne 0) {
  throw "projection tests failed"
}

python scripts/test_observer.py
if ($LASTEXITCODE -ne 0) {
  throw "observer tests failed"
}

python scripts/test_module_map.py
if ($LASTEXITCODE -ne 0) {
  throw "module-map tests failed"
}

python scripts/test_doctor.py
if ($LASTEXITCODE -ne 0) {
  throw "doctor tests failed"
}

python scripts/test_apply_gates.py
if ($LASTEXITCODE -ne 0) {
  throw "apply-gates tests failed"
}

# Final-fix regression gate: the live doctor against this module's own tree must
# pass (both verdict lines) — catches stale / checkout-dependent manifest hashes.
$liveDoctor = python scripts/gigacode_doctor.py
if ($LASTEXITCODE -ne 0) {
  throw "live doctor failed (exit $LASTEXITCODE)"
}
if (-not ($liveDoctor -match "installation: HEALTHY")) {
  throw "live doctor: installation verdict not HEALTHY"
}
if (-not ($liveDoctor -match "workflow: READY")) {
  throw "live doctor: workflow verdict not READY"
}

# gate_stage_order: a contract-stage write without the intake approval is a hard
# stop (direct gate call, mirrors the git_guard block cases above).
$stageBlock = '{"hook_event_name":"PreToolUse","tool_name":"Edit","tool_input":{"file_path":"docs/development/smoke-nope/contract.json"}}' | python .gigacode/hooks/gates/gate_stage_order.py
if ($stageBlock -notmatch '"decision":\s*"block"') {
  throw "gate_stage_order did not block a contract write without intake approval"
}

# and the same write denied through the live router route (proves it is wired).
$stageRoute = '{"tool_name":"Edit","tool_input":{"file_path":"docs/development/smoke-nope/contract.json"}}' | node .gigacode/hooks/run-hook.cjs --event PreToolUse
if ($stageRoute -notmatch '"permissionDecision":\s*"deny"') {
  throw "router did not deny a contract write without intake approval"
}

# 2-gate model (intake/contract, no plan stage): proposal.md is owned by intake
# (entry_requires: []) -> free write, no approval needed yet.
$proposalAllow = '{"hook_event_name":"PreToolUse","tool_name":"Edit","tool_input":{"file_path":"openspec/changes/smoke-nope/proposal.md"}}' | python .gigacode/hooks/gates/gate_stage_order.py
if ($proposalAllow -notmatch '"decision":\s*"allow"') {
  throw "gate_stage_order did not allow an intake-stage proposal.md write"
}

# design.md/tasks.md are owned by contract (entry_requires: intake_complete +
# approval:intake) -> blocked until intake is confirmed.
$designBlock = '{"hook_event_name":"PreToolUse","tool_name":"Edit","tool_input":{"file_path":"openspec/changes/smoke-nope/design.md"}}' | python .gigacode/hooks/gates/gate_stage_order.py
if ($designBlock -notmatch '"decision":\s*"block"') {
  throw "gate_stage_order did not block a design.md write without intake approval"
}
Write-Host "gate_stage_order round-trip: contract block + proposal@intake allow + route deny OK"

if (Get-Command openspec -ErrorAction SilentlyContinue) {
  # Use 'list --specs' not 'validate --strict': validate requires --type change
  # when the name is ambiguous, and strict validation needs populated specs.
  openspec list --specs | Out-Null
  Write-Host "openspec config valid"
} else {
  Write-Warning "SKIP: openspec CLI not installed; spec validation not run"
}

$serenaStatus = python scripts/configure_serena.py status
if ($LASTEXITCODE -ne 0) {
  throw "Serena profile check failed (exit $LASTEXITCODE); no settings were changed. Output: $serenaStatus"
}
switch ($serenaStatus) {
  "disabled" { Write-Host "Serena profile disabled; rg / git grep is active" }
  "enabled" { Write-Host "Serena profile enabled" }
  default { throw "Unexpected Serena profile status: $serenaStatus" }
}

python scripts/test_serena_profile.py --allow-enabled-profile
if ($LASTEXITCODE -ne 0) { throw "test_serena_profile.py failed" }

$launcher = '{"tool_name":"Bash","tool_input":{"command":"git reset --hard HEAD"}}' | node .gigacode/hooks/run-hook.cjs --event PreToolUse
if ($launcher -notmatch '"permissionDecision":\s*"deny"') {
  throw "launcher round-trip did not return permissionDecision: deny"
}
Write-Host "launcher round-trip: deny OK"

Write-Host "Smoke check passed"

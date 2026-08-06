$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$required = @(
  ".gigacode/settings.json",
  ".gigacode/quality-gates.json",
  ".gigacode/skills/reverse-analysis/SKILL.md",
  ".gigacode/commands/reverse-analysis.md",
  "rules/openspec.md",
  "openspec/config.yaml",
  "openspec/specs/.gitkeep",
  "docs/templates/manifest.json",
  "scripts/build_module_map.py",
  "scripts/test_module_map.py",
  ".serena/project.yml",
  ".gigacode/hooks/router.py",
  ".gigacode/hooks/router.config.json",
  ".gigacode/hooks/hook_probe.py",
  ".gigacode/hooks/gates/_lib.py",
  ".gigacode/hooks/gates/git_guard.py",
  ".gigacode/hooks/gates/gate_context_inject.py",
  ".gigacode/hooks/gates/preflight_check.py",
  ".gigacode/hooks/gates/gate_spec_bootstrap.py",
  ".gigacode/hooks/gates/gate_techdocs.py",
  ".gigacode/hooks/gates/gate_final_format.py",
  ".gigacode/hooks/gates/validate_run_output.py",
  "docs/templates/feature-analysis.adoc",
  "rules/reverse-analysis.md",
  "rules/branch-naming.md",
  "README.md",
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

foreach ($jsonFile in @(".gigacode/settings.json", ".gigacode/hooks/router.config.json", ".gigacode/quality-gates.json", "docs/templates/manifest.json")) {
  Get-Content $jsonFile -Raw | ConvertFrom-Json | Out-Null
}

$agents = Get-ChildItem ".gigacode/agents/*.md"
if ($agents.Count -ne 3) {
  throw "Expected 3 agent files, found $($agents.Count)"
}

foreach ($agent in $agents) {
  $text = Get-Content $agent.FullName -Raw
  if ($text.Length -ge 10000) {
    throw "Agent file exceeds 10,000 characters: $($agent.Name)"
  }
  if (([regex]::Matches($text, "(?m)^---\s*$")).Count -lt 2) {
    throw "Agent file missing YAML frontmatter boundaries: $($agent.Name)"
  }
}

$session = '{"hook_event_name":"SessionStart"}' | python .gigacode/hooks/router.py --event=SessionStart | ConvertFrom-Json
if ($session.decision -ne "allow") {
  throw "Expected SessionStart routing to allow, got $($session.decision)"
}

$incomplete = '{"hook_event_name":"UserPromptSubmit","prompt":"reverse-analysis missing info"}' | python .gigacode/hooks/router.py --event=UserPromptSubmit | ConvertFrom-Json
if ($incomplete.decision -ne "block") {
  throw "Expected incomplete reverse-analysis prompt to block, got $($incomplete.decision)"
}

$template = Get-Content "docs/templates/feature-analysis.adoc" -Raw
if (-not $template.TrimStart().StartsWith("=")) {
  throw "AsciiDoc template must start with a document title"
}

if (-not (Select-String -Path "openspec/config.yaml" -Pattern '^schema:' -Quiet)) {
  throw "openspec/config.yaml must declare a schema"
}

$repomix = Get-ChildItem -Recurse -File ".gigacode/agents", "rules" |
  Select-String -Pattern 'repomix' -SimpleMatch
if ($repomix) {
  throw "repomix must not appear in agents or rules"
}
if (Select-String -Path "README.md" -Pattern 'repomix' -SimpleMatch -Quiet) {
  throw "repomix must not appear in README"
}

foreach ($d in @("architecture", "analytics/use-case", "analytics/integration/nfr and contact", "analytics/db/data-model")) {
  if (-not (Test-Path (Join-Path $d ".gitkeep"))) {
    throw "Missing final-tree skeleton dir: $d"
  }
}

python scripts/test_router.py
if ($LASTEXITCODE -ne 0) { throw "test_router.py failed" }
python scripts/test_gates.py
if ($LASTEXITCODE -ne 0) { throw "test_gates.py failed" }
python scripts/test_module_map.py
if ($LASTEXITCODE -ne 0) { throw "test_module_map.py failed" }

python scripts/test_doctor.py
if ($LASTEXITCODE -ne 0) { throw "test_doctor.py failed" }

python scripts/test_apply_gates.py
if ($LASTEXITCODE -ne 0) { throw "test_apply_gates.py failed" }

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

$launcher = '{"tool_name":"Bash","tool_input":{"command":"git reset --hard HEAD"}}' | node .gigacode/hooks/run-hook.cjs --event PreToolUse
if ($launcher -notmatch '"permissionDecision":\s*"deny"') {
  throw "launcher round-trip did not return permissionDecision: deny"
}
Write-Host "launcher round-trip: deny OK"

Write-Host "Analytics module smoke check passed."

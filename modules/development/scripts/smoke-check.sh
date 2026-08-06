#!/usr/bin/env bash
set -euo pipefail

required=(
  ".gigacode/settings.json"
  ".gigacode/skills/development-flow/SKILL.md"
  ".gigacode/commands/develop-feature.md"
  ".gigacode/commands/fix-bug.md"
  ".gigacode/hooks/gates/git_guard.py"
  ".gigacode/hooks/gates/preflight_check.py"
  ".gigacode/hooks/gates/validate_development_output.py"
  ".gigacode/hooks/router.py"
  ".gigacode/hooks/router.config.json"
  ".gigacode/hooks/hook_probe.py"
  "docs/templates/development-journal.md"
  "docs/templates/intake.json"
  "docs/templates/contract.json"
  "rules/development-flow.md"
  "rules/language-policy.md"
  "rules/git-safety.md"
  "rules/branch-naming.md"
  "openspec/config.yaml"
  "rules/openspec.md"
  ".gigacode/skills/openspec-propose/SKILL.md"
  ".serena/project.yml"
  ".gigacode/hooks/gates/_lib.py"
  ".gigacode/hooks/gates/gate_context_inject.py"
  ".gigacode/hooks/gates/gate_spec_structure.py"
  ".gigacode/hooks/gates/gate_lint.py"
  ".gigacode/hooks/gates/gate_build.py"
  ".gigacode/hooks/gates/gate_clean_code.py"
  ".gigacode/hooks/gates/gate_existing_code.py"
  ".gigacode/hooks/gates/gate_stage_order.py"
  ".gigacode/hooks/gates/gate_verdict.py"
  ".gigacode/hooks/gates/gate_scope_guard.py"
  ".gigacode/hooks/confirm.py"
  ".gigacode/stages.json"
  ".gigacode/quality-gates.json"
  "scripts/build_module_map.py"
  "scripts/test_module_map.py"
  "scripts/test_stage_order.py"
  "scripts/test_tree_baseline.py"
  "scripts/test_quality_gates.py"
  "scripts/test_verdict.py"
  "scripts/test_scope_guard.py"
  "scripts/test_projection.py"
  ".gigacode/hooks/projection.py"
  "scripts/test_observer.py"
  ".gigacode/hooks/observer.py"
  ".gigacode/hooks/observer.html"
  "scripts/test_doctor.py"
  ".gigacode/commands/flow-v3-doctor.md"
  ".gigacode/commands/flow-v3-setup-gates.md"
  ".gigacode/commands/flow-v3-apply-gates.md"
  "scripts/apply_quality_gates.py"
  "scripts/test_apply_gates.py"
)

for path in "${required[@]}"; do
  test -f "$path" || { echo "Missing required file: $path" >&2; exit 1; }
done

python_cmd=""
if command -v python >/dev/null 2>&1; then
  python_cmd="python"
elif command -v python3 >/dev/null 2>&1; then
  python_cmd="python3"
else
  echo "Python 3 is required" >&2
  exit 1
fi

command -v node >/dev/null 2>&1 || { echo "Node.js is required (GigaCode runtime + hook launcher)" >&2; exit 1; }

"$python_cmd" -m json.tool .gigacode/settings.json >/dev/null

for path in .gigacode/agents/*.md; do
  chars="$(wc -m < "$path")"
  if [ "$chars" -ge 10000 ]; then
    echo "$path exceeds 10000 characters" >&2
    exit 1
  fi
  boundaries="$(grep -c '^---$' "$path")"
  if [ "$boundaries" -lt 2 ]; then
    echo "$path missing frontmatter" >&2
    exit 1
  fi
done

block="$(printf '%s' '{"command":"git reset --hard HEAD"}' | "$python_cmd" .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$block" | grep -q '"decision": "block"'

clean="$(printf '%s' '{"command":"git clean -f -d"}' | "$python_cmd" .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$clean" | grep -q '"decision": "block"'

flag_bypass="$(printf '%s' '{"command":"git -C . reset --hard HEAD"}' | "$python_cmd" .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$flag_bypass" | grep -q '"decision": "block"'

config_bypass="$(printf '%s' '{"command":"git -c core.pager=cat clean -f -d"}' | "$python_cmd" .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$config_bypass" | grep -q '"decision": "block"'

ask="$(printf '%s' '{"path":".github/workflows/deploy.yml"}' | "$python_cmd" .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$ask" | grep -q '"decision": "ask"'

# Task 3: the human-only lifecycle tool is blocked for the agent; the read-only
# doctor stays agent-runnable (round-trip through the piped-JSON CLI).
lifecycle="$(printf '%s' '{"tool_input":{"command":"python scripts/apply_quality_gates.py --confirm"}}' | "$python_cmd" .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$lifecycle" | grep -q '"decision": "block"'
lifecycle_mod="$(printf '%s' '{"tool_input":{"command":"python -m scripts.apply_quality_gates --confirm"}}' | "$python_cmd" .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$lifecycle_mod" | grep -q '"decision": "block"'
lifecycle_flagged="$(printf '%s' '{"tool_input":{"command":"python -B -m scripts.apply_quality_gates --confirm"}}' | "$python_cmd" .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$lifecycle_flagged" | grep -q '"decision": "block"'
lifecycle_glued="$(printf '%s' '{"tool_input":{"command":"python -mscripts.apply_quality_gates --confirm"}}' | "$python_cmd" .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$lifecycle_glued" | grep -q '"decision": "block"'
doctor_allow="$(printf '%s' '{"tool_input":{"command":"python scripts/gigacode_doctor.py"}}' | "$python_cmd" .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$doctor_allow" | grep -q '"decision": "allow"'

feature="$(printf '%s' '{"prompt":"/develop-feature plan-only payment retry"}' | "$python_cmd" .gigacode/hooks/gates/preflight_check.py)"
printf '%s' "$feature" | grep -q '"decision": "allow"'

# validate_development_output triggers from the working tree, not the message,
# and validates only dev dirs in the CURRENT change. Requirements are
# STAGE-PROGRESSIVE (cce6f89): a task dir owes only what its maturity implies.
# Two isolated GIGACODE_ROOT git fixtures pin both sides of that contract.
#
# (a) intake-only: a journal-only dir with NO production-code change owes
#     nothing yet -> allow. This is the deadlock regression cce6f89 closed;
#     the pre-revision gate wrongly demanded the full artifact set here.
vdo_allow_root="$(mktemp -d)"
mkdir -p "$vdo_allow_root/docs/development/sample"
printf 'partial\n' > "$vdo_allow_root/docs/development/sample/journal.md"
git -C "$vdo_allow_root" init -q
git -C "$vdo_allow_root" add -A
intake_only="$(printf '%s' '{"hook_event_name":"Stop","last_assistant_message":"done"}' | GIGACODE_ROOT="$vdo_allow_root" "$python_cmd" .gigacode/hooks/gates/validate_development_output.py)"
rm -rf "$vdo_allow_root"
printf '%s' "$intake_only" | grep -q '"decision": "allow"'
#
# (b) code changed but verification.md absent: implement-maturity now owes
#     journal.md + verification.md -> hard block (message is irrelevant).
vdo_block_root="$(mktemp -d)"
mkdir -p "$vdo_block_root/docs/development/sample" "$vdo_block_root/src/main/java"
printf 'partial\n' > "$vdo_block_root/docs/development/sample/journal.md"
printf 'class App {}\n' > "$vdo_block_root/src/main/java/App.java"
git -C "$vdo_block_root" init -q
git -C "$vdo_block_root" add -A
missing="$(printf '%s' '{"hook_event_name":"Stop","last_assistant_message":"done"}' | GIGACODE_ROOT="$vdo_block_root" "$python_cmd" .gigacode/hooks/gates/validate_development_output.py)"
rm -rf "$vdo_block_root"
printf '%s' "$missing" | grep -q '"decision": "block"'

# gate_repro (bugfix-flow-tiers spec 3.3): Stop-time MECHANICAL producer of
# docs/development/<slug>/repro.json. A bug Tier 0 intake + a declared
# repro-request.json pointed at quality-gates test.single_command records the
# outcome: a failing declared test -> "red", a passing one -> "not-red".
# _active_bug_slugs() needs git (active_slugs() shells out to `git status`),
# so both fixtures use the same real-git-repo construction as the vdo_*
# fixtures above rather than monkeypatching (no in-process seam over a CLI
# invocation) -- flow_profile() reads intake.json directly, no stages.json
# needed.
BUG_INTAKE_SMOKE='{"task_type":"bug","repro":"steps","expected":"e","actual":"a","severity":"high","understanding":"u","expected_basis":"obvious-defect","expected_ref":"NPE in CartService.total()","behavior_change":false,"root_cause":"null cart passed through","root_cause_status":"identified","repro_status":"reproduced","scope_globs":["src/main/java/cart/**"],"modules":["cart"]}'
#
# (a) red: declared test command exits non-zero -> repro.json result "red"
repro_red_root="$(mktemp -d)"
mkdir -p "$repro_red_root/docs/development/smoke-repro-red" "$repro_red_root/.gigacode" "$repro_red_root/src/test"
printf '%s' "$BUG_INTAKE_SMOKE" > "$repro_red_root/docs/development/smoke-repro-red/intake.json"
printf 'smoke regression test\n' > "$repro_red_root/src/test/SmokeRegressionTest.txt"
printf '%s' '{"test_id":"SmokeRegressionTest","test_files":["src/test/SmokeRegressionTest.txt"]}' > "$repro_red_root/docs/development/smoke-repro-red/repro-request.json"
printf '%s' '{"test":{"single_command":"python -c \"raise SystemExit(1)\" {test_id}"}}' > "$repro_red_root/.gigacode/quality-gates.json"
git -C "$repro_red_root" init -q
git -C "$repro_red_root" add -A
red_out="$(printf '%s' '{"hook_event_name":"Stop","session_id":"smoke"}' | GIGACODE_ROOT="$repro_red_root" "$python_cmd" .gigacode/hooks/gates/gate_repro.py)"
red_fact="$(cat "$repro_red_root/docs/development/smoke-repro-red/repro.json")"
rm -rf "$repro_red_root"
printf '%s' "$red_out" | grep -q '"decision": "allow"'
printf '%s' "$red_fact" | grep -q '"result": "red"'
#
# (b) not-red: declared test command exits 0 -> repro.json result "not-red"
repro_notred_root="$(mktemp -d)"
mkdir -p "$repro_notred_root/docs/development/smoke-repro-notred" "$repro_notred_root/.gigacode" "$repro_notred_root/src/test"
printf '%s' "$BUG_INTAKE_SMOKE" > "$repro_notred_root/docs/development/smoke-repro-notred/intake.json"
printf 'smoke regression test\n' > "$repro_notred_root/src/test/SmokeRegressionTest.txt"
printf '%s' '{"test_id":"SmokeRegressionTest","test_files":["src/test/SmokeRegressionTest.txt"]}' > "$repro_notred_root/docs/development/smoke-repro-notred/repro-request.json"
printf '%s' '{"test":{"single_command":"python -c \"raise SystemExit(0)\" {test_id}"}}' > "$repro_notred_root/.gigacode/quality-gates.json"
git -C "$repro_notred_root" init -q
git -C "$repro_notred_root" add -A
notred_out="$(printf '%s' '{"hook_event_name":"Stop","session_id":"smoke"}' | GIGACODE_ROOT="$repro_notred_root" "$python_cmd" .gigacode/hooks/gates/gate_repro.py)"
notred_fact="$(cat "$repro_notred_root/docs/development/smoke-repro-notred/repro.json")"
rm -rf "$repro_notred_root"
printf '%s' "$notred_out" | grep -q '"decision": "allow"'
printf '%s' "$notred_fact" | grep -q '"result": "not-red"'
echo "gate_repro round-trip: red + not-red OK"

"$python_cmd" -m json.tool .gigacode/hooks/router.config.json >/dev/null
"$python_cmd" -m json.tool .gigacode/stages.json >/dev/null
"$python_cmd" scripts/test_router.py
"$python_cmd" -m json.tool .gigacode/quality-gates.json >/dev/null
"$python_cmd" scripts/test_gates.py
"$python_cmd" scripts/test_prompt_consistency.py
"$python_cmd" scripts/test_stage_order.py
"$python_cmd" scripts/test_tree_baseline.py
"$python_cmd" scripts/test_bug_flow.py
"$python_cmd" scripts/test_quality_gates.py
"$python_cmd" scripts/test_verdict.py
"$python_cmd" scripts/test_scope_guard.py
"$python_cmd" scripts/test_projection.py
"$python_cmd" scripts/test_observer.py
"$python_cmd" scripts/test_module_map.py
"$python_cmd" scripts/test_doctor.py
"$python_cmd" scripts/test_apply_gates.py
"$python_cmd" scripts/test_test_dispatch.py
"$python_cmd" scripts/test_preflight.py

# Final-fix regression gate: the live doctor against this module's own tree must
# pass (both verdict lines) — catches stale / checkout-dependent manifest hashes.
live_doctor="$("$python_cmd" scripts/gigacode_doctor.py)"
printf '%s' "$live_doctor" | grep -q 'installation: HEALTHY'
printf '%s' "$live_doctor" | grep -q 'workflow: READY'

# gate_stage_order: a contract-stage write without the intake approval is a hard
# stop (direct gate call, mirrors the git_guard block cases above).
stage_block="$(printf '%s' '{"hook_event_name":"PreToolUse","tool_name":"Edit","tool_input":{"file_path":"docs/development/smoke-nope/contract.json"}}' | "$python_cmd" .gigacode/hooks/gates/gate_stage_order.py)"
printf '%s' "$stage_block" | grep -q '"decision": "block"'

# and the same write denied through the live router route (proves it is wired).
stage_route="$(printf '%s' '{"tool_name":"Edit","tool_input":{"file_path":"docs/development/smoke-nope/contract.json"}}' | node .gigacode/hooks/run-hook.cjs --event PreToolUse)"
printf '%s' "$stage_route" | grep -q '"permissionDecision": "deny"'

# 2-gate model (intake/contract, no plan stage): proposal.md is owned by intake
# (entry_requires: []) -> free write, no approval needed yet.
proposal_allow="$(printf '%s' '{"hook_event_name":"PreToolUse","tool_name":"Edit","tool_input":{"file_path":"openspec/changes/smoke-nope/proposal.md"}}' | "$python_cmd" .gigacode/hooks/gates/gate_stage_order.py)"
printf '%s' "$proposal_allow" | grep -q '"decision": "allow"'

# design.md/tasks.md are owned by contract (entry_requires: intake_complete +
# approval:intake) -> blocked until intake is confirmed.
design_block="$(printf '%s' '{"hook_event_name":"PreToolUse","tool_name":"Edit","tool_input":{"file_path":"openspec/changes/smoke-nope/design.md"}}' | "$python_cmd" .gigacode/hooks/gates/gate_stage_order.py)"
printf '%s' "$design_block" | grep -q '"decision": "block"'
echo "gate_stage_order round-trip: contract block + proposal@intake allow + route deny OK"

if command -v openspec >/dev/null 2>&1; then
  # Use 'list --specs' not 'validate --strict': validate requires --type change
  # when the name is ambiguous, and strict validation needs populated specs.
  openspec list --specs >/dev/null
  echo "openspec config valid"
else
  echo "SKIP: openspec CLI not installed; spec validation not run" >&2
fi

if ! serena_status="$("$python_cmd" scripts/configure_serena.py status)"; then
  echo "Serena profile check failed; no settings were changed:" >&2
  printf '%s\n' "$serena_status" >&2
  exit 1
fi
case "$serena_status" in
  disabled) echo "Serena profile disabled; rg / git grep is active" ;;
  enabled) echo "Serena profile enabled" ;;
  *) echo "Unexpected Serena profile status: $serena_status" >&2; exit 1 ;;
esac

"$python_cmd" scripts/test_serena_profile.py --allow-enabled-profile

launcher="$(printf '%s' '{"tool_name":"Bash","tool_input":{"command":"git reset --hard HEAD"}}' | node .gigacode/hooks/run-hook.cjs --event PreToolUse)"
printf '%s' "$launcher" | grep -q '"permissionDecision": "deny"'
echo "launcher round-trip: deny OK"

echo "Smoke check passed"

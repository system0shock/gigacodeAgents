#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

required=(
  ".gigacode/settings.json"
  ".gigacode/quality-gates.json"
  ".gigacode/skills/reverse-analysis/SKILL.md"
  ".gigacode/commands/reverse-analysis.md"
  "rules/openspec.md"
  "openspec/config.yaml"
  "openspec/specs/.gitkeep"
  "docs/templates/manifest.json"
  "scripts/build_module_map.py"
  "scripts/test_module_map.py"
  ".serena/project.yml"
  ".gigacode/hooks/router.py"
  ".gigacode/hooks/router.config.json"
  ".gigacode/hooks/hook_probe.py"
  ".gigacode/hooks/gates/_lib.py"
  ".gigacode/hooks/gates/git_guard.py"
  ".gigacode/hooks/gates/gate_context_inject.py"
  ".gigacode/hooks/gates/preflight_check.py"
  ".gigacode/hooks/gates/gate_spec_bootstrap.py"
  ".gigacode/hooks/gates/gate_techdocs.py"
  ".gigacode/hooks/gates/gate_final_format.py"
  ".gigacode/hooks/gates/validate_run_output.py"
  "docs/templates/feature-analysis.adoc"
  "rules/reverse-analysis.md"
  "rules/branch-naming.md"
  "README.md"
  "scripts/test_doctor.py"
  ".gigacode/commands/flow-v3-doctor.md"
  ".gigacode/commands/flow-v3-setup-gates.md"
  ".gigacode/commands/flow-v3-apply-gates.md"
  "scripts/apply_quality_gates.py"
  "scripts/test_apply_gates.py"
)

for path in "${required[@]}"; do
  if [[ ! -e "$path" ]]; then
    echo "Missing required file: $path" >&2
    exit 1
  fi
done

command -v node >/dev/null 2>&1 || { echo "Node.js is required (GigaCode runtime + hook launcher)" >&2; exit 1; }

python -m json.tool .gigacode/settings.json >/dev/null
python -m json.tool .gigacode/hooks/router.config.json >/dev/null
python -m json.tool .gigacode/quality-gates.json >/dev/null
python -m json.tool docs/templates/manifest.json >/dev/null

agent_count="$(find .gigacode/agents -maxdepth 1 -name '*.md' | wc -l | tr -d ' ')"
if [[ "$agent_count" != "3" ]]; then
  echo "Expected 3 agent files, found $agent_count" >&2
  exit 1
fi

for agent in .gigacode/agents/*.md; do
  chars="$(wc -m < "$agent" | tr -d ' ')"
  if [[ "$chars" -ge 10000 ]]; then
    echo "Agent file exceeds 10,000 characters: $agent" >&2
    exit 1
  fi
  boundaries="$(grep -c '^---$' "$agent")"
  if [[ "$boundaries" -lt 2 ]]; then
    echo "Agent file missing YAML frontmatter boundaries: $agent" >&2
    exit 1
  fi
done

decision="$(
  printf '%s' '{"hook_event_name":"SessionStart"}' |
    python .gigacode/hooks/router.py --event=SessionStart |
    python -c 'import json,sys; print(json.load(sys.stdin)["decision"])'
)"
if [[ "$decision" != "allow" ]]; then
  echo "Expected SessionStart routing to allow, got $decision" >&2
  exit 1
fi

decision="$(
  printf '%s' '{"hook_event_name":"UserPromptSubmit","prompt":"reverse-analysis missing info"}' |
    python .gigacode/hooks/router.py --event=UserPromptSubmit |
    python -c 'import json,sys; print(json.load(sys.stdin)["decision"])'
)"
if [[ "$decision" != "block" ]]; then
  echo "Expected incomplete reverse-analysis prompt to block, got $decision" >&2
  exit 1
fi

if ! grep -q '^=' docs/templates/feature-analysis.adoc; then
  echo "AsciiDoc template must contain a document title" >&2
  exit 1
fi

if ! grep -q '^schema:' openspec/config.yaml; then
  echo "openspec/config.yaml must declare a schema" >&2
  exit 1
fi

if grep -rIli 'repomix' .gigacode/agents rules >/dev/null 2>&1; then
  echo "repomix must not appear in agents or rules" >&2
  exit 1
fi
if grep -qi 'repomix' README.md; then
  echo "repomix must not appear in README" >&2
  exit 1
fi

for d in architecture analytics/use-case "analytics/integration/nfr and contact" analytics/db/data-model; do
  if [[ ! -f "$d/.gitkeep" ]]; then
    echo "Missing final-tree skeleton dir: $d" >&2
    exit 1
  fi
done

python scripts/test_router.py
python scripts/test_gates.py
python scripts/test_module_map.py
python scripts/test_doctor.py
python scripts/test_apply_gates.py

# Final-fix regression gate: the live doctor against this module's own tree must
# pass (both verdict lines) — catches stale / checkout-dependent manifest hashes.
live_doctor="$(python scripts/gigacode_doctor.py)"
printf '%s' "$live_doctor" | grep -q 'installation: HEALTHY'
printf '%s' "$live_doctor" | grep -q 'workflow: READY'

if ! serena_status="$(python scripts/configure_serena.py status)"; then
  echo "Serena profile check failed; no settings were changed:" >&2
  printf '%s\n' "$serena_status" >&2
  exit 1
fi
case "$serena_status" in
  disabled) echo "Serena profile disabled; rg / git grep is active" ;;
  enabled) echo "Serena profile enabled" ;;
  *) echo "Unexpected Serena profile status: $serena_status" >&2; exit 1 ;;
esac

python scripts/test_serena_profile.py --allow-enabled-profile

# Task 3: the human-only lifecycle tool is blocked for the agent; the read-only
# doctor stays agent-runnable (round-trip through the piped-JSON CLI).
lifecycle="$(printf '%s' '{"tool_input":{"command":"python scripts/apply_quality_gates.py --confirm"}}' | python .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$lifecycle" | grep -q '"decision": "block"'
lifecycle_mod="$(printf '%s' '{"tool_input":{"command":"python -m scripts.apply_quality_gates --confirm"}}' | python .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$lifecycle_mod" | grep -q '"decision": "block"'
lifecycle_flagged="$(printf '%s' '{"tool_input":{"command":"python -B -m scripts.apply_quality_gates --confirm"}}' | python .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$lifecycle_flagged" | grep -q '"decision": "block"'
lifecycle_glued="$(printf '%s' '{"tool_input":{"command":"python -mscripts.apply_quality_gates --confirm"}}' | python .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$lifecycle_glued" | grep -q '"decision": "block"'
doctor_allow="$(printf '%s' '{"tool_input":{"command":"python scripts/gigacode_doctor.py"}}' | python .gigacode/hooks/gates/git_guard.py)"
printf '%s' "$doctor_allow" | grep -q '"decision": "allow"'

launcher="$(printf '%s' '{"tool_name":"Bash","tool_input":{"command":"git reset --hard HEAD"}}' | node .gigacode/hooks/run-hook.cjs --event PreToolUse)"
printf '%s' "$launcher" | grep -q '"permissionDecision": "deny"'
echo "launcher round-trip: deny OK"

echo "Analytics module smoke check passed."

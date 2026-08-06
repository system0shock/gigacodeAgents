#!/usr/bin/env python3
"""Offline consistency checks: the flow's prompt/config mirrors must not drift.
Run from the module root: python scripts/test_prompt_consistency.py"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASSED = 0


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as handle:
        return handle.read()


def check(name, condition, detail=""):
    global PASSED
    if not condition:
        raise SystemExit("FAIL %s: %s" % (name, detail))
    PASSED += 1
    print("ok: %s" % name)


coder = read(os.path.join(".gigacode", "agents", "coder.md"))
skill = read(os.path.join(".gigacode", "skills", "development-flow", "SKILL.md"))
stages = json.loads(read(os.path.join(".gigacode", "stages.json")))
inject = read(os.path.join(".gigacode", "hooks", "gates", "gate_context_inject.py"))

# 1. Search-Before-Create fallback: identical rg line, Kotlin covered
rg_lines = set(line.strip() for text in (coder, skill)
               for line in text.splitlines() if line.strip().startswith("rg -n"))
check("rg_fallback_single_source", len(rg_lines) == 1, rg_lines)
rg = rg_lines.pop()
check("rg_fallback_kotlin_fun", "fun <name>" in rg, rg)
check("rg_fallback_kotlin_globs", "kt,kts" in rg, rg)

# 2. Every enforced stage is described in the skill
for stage in stages["stages"]:
    check("stage_in_skill:" + stage["id"], stage["id"] in skill, stage["id"])

# 3. Intake required fields are described in the skill
for task_type, fields in stages["intake_required"].items():
    for field in fields:
        check("intake_field_in_skill:%s.%s" % (task_type, field),
              field in skill, field)

# 4. Injected rule files actually exist
match = re.search(r"RULE_FILES\s*=\s*\[(.*?)\]", inject, re.S)
check("rule_files_parsed", match is not None)
for name in re.findall(r'"([^"]+)"', match.group(1)):
    check("rule_file_exists:" + name,
          os.path.isfile(os.path.join(ROOT, "rules", name)), name)

# 5. Vendored openspec skills stay subordinated to the staged flow
import glob as _glob
for rel in sorted(_glob.glob(os.path.join(ROOT, ".gigacode", "skills", "*", "SKILL.md"))
                  + _glob.glob(os.path.join(ROOT, ".gigacode", "commands", "*.toml"))):
    with open(rel, encoding="utf-8") as handle:
        body = handle.read()
    name = os.path.relpath(rel, ROOT).replace(os.sep, "/")
    check("no_phase_locked:" + name, "not phase-locked" not in body, name)

# 6. The empty-test.command finding wording is mirrored where agents read it
finding = "test.command is not configured"
gate_verdict = read(os.path.join(".gigacode", "hooks", "gates", "gate_verdict.py"))
verifier = read(os.path.join(".gigacode", "agents", "verifier.md"))
check("finding_in_gate_verdict", finding in gate_verdict)
check("finding_in_verifier", finding in verifier)

# 7. Injected rule list is mirrored in user docs (the drift Tasks 11/12 fixed)
user_guide = read(os.path.join("docs", "USER-GUIDE.md"))
flow_overview = read(os.path.join("docs", "flow-overview.md"))
for name in re.findall(r'"([^"]+)"', match.group(1)):
    stem = name[:-3] if name.endswith(".md") else name
    check("rule_in_user_guide:" + stem, stem in user_guide, stem)
    check("rule_in_flow_overview:" + stem, stem in flow_overview, stem)

# 8. Both slash-commands carry the human checkpoints
for cmd in ("develop-feature.md", "fix-bug.md"):
    body = read(os.path.join(".gigacode", "commands", cmd))
    check("confirm_intake_in:" + cmd, "confirm.py intake" in body, cmd)
    check("confirm_contract_in:" + cmd, "confirm.py contract" in body, cmd)

# 9. The always-injected rules mirror names every stage
rules_flow = read(os.path.join("rules", "development-flow.md"))
for stage in stages["stages"]:
    check("stage_in_rules:" + stage["id"], stage["id"] in rules_flow, stage["id"])

# 10. coder.md warns about the frozen contract scope (P2.6)
check("coder_scope_globs_rule", "scope_globs" in coder,
      "coder.md must warn about the frozen contract scope (P2.6)")

# 11. AGENTS.md: самодостаточная точка входа + cross-cutting контракт (P3.1,
# ревизия 2026-07-03: харнесы тянут файл сами, без инъекции rules — поэтому он
# обязан сам ориентировать: что за модуль, карта, флоу со стопами)
agents_md = read("AGENTS.md")
for section in ("Как устроен модуль", "Флоу в двух словах",
                "Сквозные инварианты", "Матрица опциональных инструментов",
                "Модели по ролям", "Триггеры делегирования", "Экономия контекста"):
    check("agents_md_section:" + section, section in agents_md, section)
# флоу-пересказ не должен дрейфовать от stages.json
for stage in stages["stages"]:
    check("stage_in_agents_md:" + stage["id"], stage["id"] in agents_md, stage["id"])
check("agents_md_confirm_cmd", "confirm.py intake" in agents_md and
      "confirm.py contract" in agents_md, "AGENTS.md must carry both human checkpoints")
# и инжектится гейтом
check("agents_md_injected", "AGENTS_FILE" in inject,
      "gate_context_inject must deliver AGENTS.md at SessionStart")

# 12. SKILL.md несёт context-economy правила (P3.2: S2/S5/S6)
check("skill_economy_journal_summary", "итог стадии в" in skill and "journal.md" in skill)
check("skill_economy_no_src_writes", "не пишет в src/" in skill)
check("skill_economy_tail", "--tail" in skill)
# 13. Произвольный 10k-лимит удалён (skills-review №10)
check("skill_no_10k_limit", "10,000 characters" not in skill)

# 14. opsx-команды — тонкие указатели на скилл, не копии (P3.3)
OPSX_SKILLS = {"opsx-propose": "openspec-propose", "opsx-apply": "openspec-apply-change",
               "opsx-archive": "openspec-archive-change", "opsx-explore": "openspec-explore",
               "opsx-sync": "openspec-sync-specs"}
for cmd, skill_name in OPSX_SKILLS.items():
    body = read(os.path.join(".gigacode", "commands", cmd + ".toml"))
    check("opsx_thin_size:" + cmd, len(body) < 1500, "%d chars" % len(body))
    check("opsx_uses_skill:" + cmd, "Use the `%s` skill" % skill_name in body, cmd)

# 15. Языковая политика явно фиксирует EN для OpenSpec-артефактов (P3.4)
lang = read(os.path.join("rules", "language-policy.md"))
check("language_openspec_en", "OpenSpec" in lang and "по-английски" in lang, "language-policy must settle EN for openspec artifacts")

# 16. Bug-tier flow: config <-> text sync (spec 2026-07-05)
stages_doc = json.loads(read(os.path.join(".gigacode", "stages.json")))
fix_bug = read(os.path.join(".gigacode", "commands", "fix-bug.md"))
skill = read(os.path.join(".gigacode", "skills", "development-flow", "SKILL.md"))
for field in stages_doc["intake_required"]["bug"]:
    check("bug_field_in_fixbug:" + field, field in fix_bug, field)
    check("bug_field_in_skill:" + field, field in skill, field)
for artifact in ("repro-request.json", "repro.json", "diagnosis.md"):
    check("bug_artifact_in_fixbug:" + artifact, artifact in fix_bug, artifact)
    check("bug_artifact_in_skill:" + artifact, artifact in skill, artifact)
for tier in ("Tier 0", "Tier 1", "Tier 2"):
    check("tier_in_fixbug:" + tier, tier in fix_bug, tier)
    check("tier_in_skill:" + tier, tier in skill, tier)
qg = json.loads(read(os.path.join(".gigacode", "quality-gates.json")))
check("qg_single_command", isinstance(qg.get("test", {}).get("single_command"), str)
      and "{test_id}" in qg["test"]["single_command"])
check("qg_test_globs", isinstance(qg.get("test_globs"), list) and qg["test_globs"])
check("machine_owned_repro",
      "docs/development/*/repro.json" in stages_doc.get("machine_owned", []))
check("repro_stage_declared",
      any(st.get("id") == "repro" for st in stages_doc["stages"]))

# 17. /flow-v3-* lifecycle commands (Task 3): the three command files exist and
# their bodies reference the exact machine entry points so the prompt and the
# shipped tool cannot drift.
FLOW_V3 = ("flow-v3-doctor.md", "flow-v3-setup-gates.md", "flow-v3-apply-gates.md")
for cmd in FLOW_V3:
    check("flow_v3_exists:" + cmd,
          os.path.isfile(os.path.join(ROOT, ".gigacode", "commands", cmd)), cmd)
doctor_cmd = read(os.path.join(".gigacode", "commands", "flow-v3-doctor.md"))
check("flow_v3_doctor_refs_doctor", "scripts/gigacode_doctor.py" in doctor_cmd)
apply_cmd = read(os.path.join(".gigacode", "commands", "flow-v3-apply-gates.md"))
check("flow_v3_apply_refs_apply", "apply_quality_gates.py --confirm" in apply_cmd)
setup_cmd = read(os.path.join(".gigacode", "commands", "flow-v3-setup-gates.md"))
check("flow_v3_setup_refs_proposed", "quality-gates.proposed.json" in setup_cmd)
check("flow_v3_setup_refs_schema", "docs/quality-gates.md" in setup_cmd)

print("PASSED %d consistency checks" % PASSED)

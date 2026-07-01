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

print("PASSED %d consistency checks" % PASSED)

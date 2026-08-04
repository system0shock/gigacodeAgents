#!/usr/bin/env python3
"""Focused approval-readiness and confirm-parity checks."""
import importlib.util
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS = os.path.join(ROOT, ".gigacode", "hooks")
GATES = os.path.join(HOOKS, "gates")
sys.path.insert(0, GATES)
import _stage

PASSED = 0


def check(name, condition, detail=""):
    global PASSED
    if not condition:
        raise SystemExit("FAIL %s: %s" % (name, detail))
    PASSED += 1
    print("ok: " + name)


def load_hook(name):
    path = os.path.join(HOOKS, name + ".py")
    spec = importlib.util.spec_from_file_location("checkpoint_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_gate(name):
    path = os.path.join(GATES, name + ".py")
    spec = importlib.util.spec_from_file_location("checkpoint_gate_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class root_at:
    def __init__(self, root):
        self.root = root

    def __enter__(self):
        self.old = os.environ.get("GIGACODE_ROOT")
        os.environ["GIGACODE_ROOT"] = self.root
        return self.root

    def __exit__(self, *_):
        if self.old is None:
            os.environ.pop("GIGACODE_ROOT", None)
        else:
            os.environ["GIGACODE_ROOT"] = self.old
        shutil.rmtree(self.root, ignore_errors=True)


def write(root, rel, value):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(value if isinstance(value, str) else json.dumps(value))


def fixture(files):
    root = tempfile.mkdtemp(prefix="checkpoint-yield-")
    os.makedirs(os.path.join(root, ".gigacode"), exist_ok=True)
    shutil.copyfile(os.path.join(ROOT, ".gigacode", "stages.json"),
                    os.path.join(root, ".gigacode", "stages.json"))
    for rel, value in files.items():
        write(root, rel, value)
    return root


PROPOSAL_OK = "# Proposal\n\n## Why\nThe card flow needs a guard.\n\n## What Changes\nAdd the guard.\n"
PROPOSAL_EMPTY = "# Proposal\n\n## Why\nThe card flow needs a guard.\n\n## What Changes\n"
FEATURE_INTAKE = {"task_type": "feature"}
BUG_INTAKE = {
    "task_type": "bug", "repro": "POST /card returns 500", "expected": "200",
    "actual": "500", "severity": "high", "understanding": "Fix the regression.",
    "expected_basis": "test", "expected_ref": "tests/card_test.py",
    "behavior_change": False, "root_cause": "Missing null guard",
    "root_cause_status": "identified", "repro_status": "reproduced",
    "scope_globs": ["src/card/**"], "modules": ["card"],
}
CONTRACT = {"scope_globs": ["src/card/**"], "modules": ["card"]}


def check_parity(name, stage, slug, doc, confirm):
    readiness = _stage.approval_readiness(stage, slug, doc)
    if readiness["ready"]:
        made = confirm.write_approval(stage, slug, via="test")
        check(name + "_confirm_accepts", bool(made), made)
    else:
        try:
            confirm.write_approval(stage, slug, via="test")
            check(name + "_confirm_rejects", False,
                  "confirmation unexpectedly succeeded")
        except ValueError:
            check(name + "_confirm_rejects", True)


def test_readiness_and_confirm_parity():
    confirm = load_hook("confirm")

    root = fixture({
        "docs/development/card/intake.json": FEATURE_INTAKE,
        "openspec/changes/card/proposal.md": PROPOSAL_OK,
    })
    with root_at(root):
        doc = _stage.load_doc()
        feature_ready = _stage.approval_readiness("intake", "card", doc)
        check("feature_intake_ready",
              feature_ready == {"ready": True, "unmet": []}, feature_ready)
        check_parity("feature_intake_ready", "intake", "card", doc, confirm)

    root = fixture({
        "docs/development/card/intake.json": FEATURE_INTAKE,
        "openspec/changes/card/proposal.md": PROPOSAL_EMPTY,
    })
    with root_at(root):
        doc = _stage.load_doc()
        feature_bad = _stage.approval_readiness("intake", "card", doc)
        check("feature_empty_proposal_not_ready",
              not feature_bad["ready"]
              and any("proposal.md" in x for x in feature_bad["unmet"]), feature_bad)
        check_parity("feature_empty_proposal_not_ready", "intake", "card", doc, confirm)

    root = fixture({
        "docs/development/card/intake.json": FEATURE_INTAKE,
        "openspec/changes/card/proposal.md": PROPOSAL_OK,
        "docs/development/card/contract.json": CONTRACT,
    })
    with root_at(root):
        doc = _stage.load_doc()
        contract_bad = _stage.approval_readiness("contract", "card", doc)
        check("feature_contract_requires_tasks",
              not contract_bad["ready"]
              and any("tasks.md" in x for x in contract_bad["unmet"]), contract_bad)
        check_parity("feature_contract_requires_tasks", "contract", "card", doc, confirm)

    root = fixture({
        "docs/development/card/intake.json": FEATURE_INTAKE,
        "openspec/changes/card/proposal.md": PROPOSAL_OK,
        "docs/development/card/contract.json": CONTRACT,
        "openspec/changes/card/tasks.md": "# Tasks\n",
    })
    with root_at(root):
        doc = _stage.load_doc()
        check_parity("feature_contract_ready", "contract", "card", doc, confirm)

    root = fixture({"docs/development/bug-1/intake.json": BUG_INTAKE})
    with root_at(root):
        doc = _stage.load_doc()
        bug_bad = _stage.approval_readiness("intake", "bug-1", doc)
        check("tier0_requires_test_globs_or_exception",
              not bug_bad["ready"]
              and any("test_globs" in x for x in bug_bad["unmet"]), bug_bad)
        check_parity("tier0_requires_test_globs_or_exception", "intake", "bug-1", doc,
                     confirm)

    root = fixture({
        "docs/development/bug-1/intake.json": BUG_INTAKE,
        ".gigacode/quality-gates.json": {"test_globs": ["**/test_*.py"]},
    })
    with root_at(root):
        doc = _stage.load_doc()
        check_parity("tier0_ready", "intake", "bug-1", doc, confirm)


if __name__ == "__main__":
    test_readiness_and_confirm_parity()
    print("PASS %d checks" % PASSED)

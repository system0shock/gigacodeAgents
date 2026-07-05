#!/usr/bin/env python3
"""Offline unit tests for bug flow tier rule, flow profile, and intake validation.
Run from modules/development/:
    python scripts/test_bug_flow.py

The gate is loaded in-process; each test builds a throwaway template root in a
temp dir and points _lib.root() at it via the GIGACODE_ROOT env override (same
pattern as test_stage_order.py). The gate reads root() at call time, so no reload is
needed between scenarios."""
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATES_DIR = os.path.join(ROOT, ".gigacode", "hooks", "gates")
HOOKS_DIR = os.path.join(ROOT, ".gigacode", "hooks")
PASSED = 0

# Add hooks directory to sys.path so _lib can be imported
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)


def load_gate(name):
    # Pre-load _lib module so imports work
    _lib_path = os.path.join(GATES_DIR, "_lib.py")
    _lib_spec = importlib.util.spec_from_file_location("_lib", _lib_path)
    _lib_module = importlib.util.module_from_spec(_lib_spec)
    sys.modules["_lib"] = _lib_module
    _lib_spec.loader.exec_module(_lib_module)

    path = os.path.join(GATES_DIR, name + ".py")
    spec = importlib.util.spec_from_file_location("test_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_hook(name):
    path = os.path.join(HOOKS_DIR, name + ".py")
    spec = importlib.util.spec_from_file_location("test_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(name, condition, detail=""):
    # explicit raise (not assert) so python -O cannot neuter the suite
    global PASSED
    if not condition:
        raise SystemExit(f"FAIL {name}: {detail}")
    PASSED += 1
    print(f"ok: {name}")


def make_root(stages_obj, files=None, approvals=None):
    """Temp template root with .gigacode/stages.json, optional artifact files
    (path -> content) and approval markers (list of (stage, slug))."""
    tmp = tempfile.mkdtemp(prefix="bugflow-test-")
    gig = os.path.join(tmp, ".gigacode")
    os.makedirs(gig)
    if stages_obj is not None:
        with open(os.path.join(gig, "stages.json"), "w", encoding="utf-8") as h:
            if isinstance(stages_obj, str):
                h.write(stages_obj)  # raw (for the broken-JSON case)
            else:
                json.dump(stages_obj, h)
    for rel, content in (files or {}).items():
        dest = os.path.join(tmp, *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        # newline="": write the given string's bytes literally. Plain text mode
        # translates \n -> os.linesep on write (CRLF on Windows), which would
        # silently desync a fixture's content from a hash computed over the
        # same string's utf-8 bytes (P2.3 freshness fixtures hash file content).
        with open(dest, "w", encoding="utf-8", newline="") as h:
            h.write(content)
    for stage, slug in (approvals or []):
        adir = os.path.join(gig, "approvals", slug)
        os.makedirs(adir, exist_ok=True)
        payload = {"stage": stage, "slug": slug, "ts": "2026-07-03T00:00:00+0000",
                   "by": "test", "via": "cli"}
        bound = {"intake": "docs/development/%s/intake.json" % slug,
                 "contract": "docs/development/%s/contract.json" % slug}.get(stage)
        if bound:
            src = os.path.join(tmp, *bound.split("/"))
            if os.path.isfile(src):
                with open(src, "rb") as h:
                    payload["sha256"] = hashlib.sha256(h.read()).hexdigest()
        with open(os.path.join(adir, stage + ".ok"), "w", encoding="utf-8") as h:
            json.dump(payload, h)
    return tmp


class root_at:
    """Context manager: point _lib.root() at a fixture tree, clean up after."""

    def __init__(self, tmp):
        self.tmp = tmp

    def __enter__(self):
        self._orig = os.environ.get("GIGACODE_ROOT")
        os.environ["GIGACODE_ROOT"] = self.tmp
        return self.tmp

    def __exit__(self, *exc):
        if self._orig is None:
            os.environ.pop("GIGACODE_ROOT", None)
        else:
            os.environ["GIGACODE_ROOT"] = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)
        return False


BUG_INTAKE_OK = {
    "task_type": "bug", "repro": "steps", "expected": "e", "actual": "a",
    "severity": "high", "understanding": "u",
    "expected_basis": "obvious-defect", "expected_ref": "NPE in CartService.total()",
    "behavior_change": False, "root_cause": "null cart passed through",
    "root_cause_status": "identified", "repro_status": "reproduced",
    "scope_globs": ["src/main/java/cart/**"], "modules": ["cart"],
}

STAGES_BUG = {  # minimal doc for cfg: required maps only
    "version": 1,
    "intake_required": {
        "feature": ["scope_intent", "acceptance", "understanding"],
        "bug": ["repro", "expected", "actual", "severity", "understanding",
                "expected_basis", "expected_ref", "behavior_change",
                "root_cause", "root_cause_status", "repro_status",
                "scope_globs", "modules"]},
    "contract_required": ["scope_globs", "modules"],
    "stages": [],
}


def main():
    # T1a tier rule (pure function)
    stage_mod = load_gate("_stage")
    check("tier0", stage_mod.bug_tier(BUG_INTAKE_OK) == 0)
    check("tier1_hypothesis",
          stage_mod.bug_tier(dict(BUG_INTAKE_OK, root_cause_status="hypothesis")) == 1)
    check("tier2_behavior",
          stage_mod.bug_tier(dict(BUG_INTAKE_OK, behavior_change=True)) == 2)
    check("tier2_no_basis",
          stage_mod.bug_tier(dict(BUG_INTAKE_OK, expected_basis="")) == 2)
    check("tier2_no_ref",
          stage_mod.bug_tier(dict(BUG_INTAKE_OK, expected_ref="")) == 2)

    # T1b flow_profile reads intake.json under a fixture root
    tmp = make_root(STAGES_BUG, files={
        "docs/development/npe-cart/intake.json": json.dumps(BUG_INTAKE_OK)})
    with root_at(tmp):
        check("profile_bug", stage_mod.flow_profile("npe-cart") == ("bug", 0))
        check("profile_missing", stage_mod.flow_profile("ghost") == ("", None))
    tmp = make_root(STAGES_BUG, files={
        "docs/development/feat-x/intake.json": json.dumps({"task_type": "feature"})})
    with root_at(tmp):
        check("profile_feature", stage_mod.flow_profile("feat-x") == ("feature", None))

    # T1c intake_complete: bad enum blocked, missing new field named
    cfg = {"intake_required": STAGES_BUG["intake_required"], "contract_required": []}
    tmp = make_root(STAGES_BUG, files={"docs/development/s1/intake.json":
        json.dumps(dict(BUG_INTAKE_OK, expected_basis="vibes"))})
    with root_at(tmp):
        ok, label = stage_mod.predicate_holds({"type": "intake_complete"}, "s1", cfg)
        check("enum_blocked", not ok and "expected_basis" in label, label)
    tmp = make_root(STAGES_BUG, files={"docs/development/s2/intake.json":
        json.dumps({k: v for k, v in BUG_INTAKE_OK.items() if k != "behavior_change"})})
    with root_at(tmp):
        ok, label = stage_mod.predicate_holds({"type": "intake_complete"}, "s2", cfg)
        check("missing_named", not ok and "behavior_change" in label, label)

    # T1d repro_status != reproduced without exception blocks Tier 0/1 intake
    tmp = make_root(STAGES_BUG, files={"docs/development/s3/intake.json":
        json.dumps(dict(BUG_INTAKE_OK, repro_status="not-reproducible"))})
    with root_at(tmp):
        ok, label = stage_mod.predicate_holds({"type": "intake_complete"}, "s3", cfg)
        check("norepro_blocked", not ok and "exception" in label, label)
    # ...but passes WITH an exception code, and for Tier 2 without one
    tmp = make_root(STAGES_BUG, files={"docs/development/s4/intake.json":
        json.dumps(dict(BUG_INTAKE_OK, repro_status="not-reproducible",
                        exception="observability-first"))})
    with root_at(tmp):
        ok, _ = stage_mod.predicate_holds({"type": "intake_complete"}, "s4", cfg)
        check("norepro_exception_ok", ok)
    tmp = make_root(STAGES_BUG, files={"docs/development/s5/intake.json":
        json.dumps(dict(BUG_INTAKE_OK, repro_status="not-reproducible",
                        behavior_change=True))})
    with root_at(tmp):
        ok, _ = stage_mod.predicate_holds({"type": "intake_complete"}, "s5", cfg)
        check("norepro_tier2_ok", ok)

    # T1e _bug_exception: only with a VALID (hash-bound) intake approval marker
    intake_with_exc = json.dumps(dict(BUG_INTAKE_OK, exception="no-runtime-surface"))
    tmp = make_root(STAGES_BUG,
                    files={"docs/development/s6/intake.json": intake_with_exc},
                    approvals=[("intake", "s6")])
    with root_at(tmp):
        check("exception_approved", stage_mod._bug_exception("s6") == "no-runtime-surface")
    tmp = make_root(STAGES_BUG, files={"docs/development/s7/intake.json": intake_with_exc})
    with root_at(tmp):
        check("exception_unapproved_void", stage_mod._bug_exception("s7") == "")

    print(f"\nAll {PASSED} bug flow checks passed")


if __name__ == "__main__":
    main()

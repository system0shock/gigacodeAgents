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


# Task 2: mirrors _stage.APPROVAL_ARTIFACTS -- candidate paths a stage's
# approval marker MAY bind to; a candidate is bound (hashed into sha256_map)
# iff it exists on disk at fixture-build time, matching write_approval.
_APPROVAL_CANDIDATES = {
    "intake": ["docs/development/%s/intake.json",
               "openspec/changes/%s/proposal.md"],
    # tasks.md is presence-only (unbound/unfrozen): not a hash-bound candidate.
    "contract": ["docs/development/%s/contract.json",
                 "openspec/changes/%s/design.md"],
}


def _sha256_map(tmp, stage, slug):
    out = {}
    for tmpl in _APPROVAL_CANDIDATES.get(stage, []):
        rel = tmpl % slug
        src = os.path.join(tmp, *rel.split("/"))
        if os.path.isfile(src):
            with open(src, "rb") as h:
                out[rel] = hashlib.sha256(h.read()).hexdigest()
    return out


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
        if stage in _APPROVAL_CANDIDATES:
            payload["sha256_map"] = _sha256_map(tmp, stage, slug)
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
    for slug, value in (("s2-string", "true"), ("s2-number", 1)):
        tmp = make_root(STAGES_BUG, files={"docs/development/%s/intake.json" % slug:
            json.dumps(dict(BUG_INTAKE_OK, behavior_change=value))})
        with root_at(tmp):
            ok, label = stage_mod.predicate_holds({"type": "intake_complete"}, slug, cfg)
            check("behavior_change_%s_blocked" % slug, not ok and "behavior_change" in label, label)
    for slug, value in (("s2-false", False), ("s2-true", True)):
        tmp = make_root(STAGES_BUG, files={"docs/development/%s/intake.json" % slug:
            json.dumps(dict(BUG_INTAKE_OK, behavior_change=value))})
        with root_at(tmp):
            ok, label = stage_mod.predicate_holds({"type": "intake_complete"}, slug, cfg)
            check("behavior_change_%s_accepted" % slug, ok, label)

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

    # T2 fixture: full bug flow with repro stage + implement overrides
    STAGES_FULL_BUG = dict(STAGES_BUG, **{
        "machine_owned": ["docs/development/*/verdict.json",
                          "docs/development/*/repro.json"],
        "bug_tier0_max_files": 5,
        "stages": [
            {"id": "intake", "order": 0,
             "writes": ["docs/development/*/intake.json"], "entry_requires": []},
            {"id": "contract", "order": 1,
             "writes": ["docs/development/*/contract.json"],
             "entry_requires": [{"type": "intake_complete"},
                                {"type": "approval", "stage": "intake"}]},
            {"id": "plan", "order": 2,
             "writes": ["openspec/changes/*/proposal.md",
                        "openspec/changes/*/design.md",
                        "openspec/changes/*/tasks.md"],
             "entry_requires": [{"type": "contract_complete"},
                                {"type": "approval", "stage": "contract"}]},
            {"id": "repro", "order": 3,
             "when": {"task_type": ["bug"], "tier_max": 1},
             "writes": ["docs/development/*/repro-request.json",
                        "docs/development/*/diagnosis.md"],
             "entry_requires": [{"type": "intake_complete"},
                                {"type": "approval", "stage": "intake"}]},
            {"id": "implement", "order": 4, "writes": [],
             "entry_requires": [{"type": "file_exists",
                                 "artifact": "openspec/changes/<slug>/tasks.md"}],
             "entry_requires_overrides": [
                {"when": {"task_type": ["bug"], "tier_max": 0},
                 "entry_requires": [{"type": "red_fact",
                                     "artifact": "docs/development/<slug>/repro.json"}]},
                {"when": {"task_type": ["bug"], "tier_max": 1},
                 "entry_requires": [{"type": "red_fact",
                                     "artifact": "docs/development/<slug>/repro.json"},
                                    {"type": "file_exists",
                                     "artifact": "docs/development/<slug>/diagnosis.md"}]}]},
            {"id": "delivery", "order": 5,
             "writes": ["docs/development/*/pr-summary.md"],
             "entry_requires": [{"type": "verdict_pass",
                                 "artifact": "docs/development/<slug>/verdict.json"}]},
        ],
    })

    # T2a when-clause: repro applies to bug tier 0/1, not to feature / tier 2
    repro_st = STAGES_FULL_BUG["stages"][3]
    tmp = make_root(STAGES_FULL_BUG, files={
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b2/intake.json": json.dumps(dict(BUG_INTAKE_OK, behavior_change=True)),
        "docs/development/f0/intake.json": json.dumps({"task_type": "feature"})})
    with root_at(tmp):
        check("when_bug0", stage_mod.stage_applies(repro_st, "b0"))
        check("when_bug2", not stage_mod.stage_applies(repro_st, "b2"))
        check("when_feature", not stage_mod.stage_applies(repro_st, "f0"))
        check("when_absent_clause", stage_mod.stage_applies(STAGES_FULL_BUG["stages"][0], "f0"))

    # T2b entry_requires overrides: tier0 -> red_fact only; tier1 -> +diagnosis; feature -> tasks.md
    impl_st = STAGES_FULL_BUG["stages"][4]
    tmp = make_root(STAGES_FULL_BUG, files={
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b1/intake.json": json.dumps(dict(BUG_INTAKE_OK, root_cause_status="hypothesis")),
        "docs/development/f0/intake.json": json.dumps({"task_type": "feature"})})
    with root_at(tmp):
        check("ov_tier0", [p["type"] for p in stage_mod.stage_entry_requires(impl_st, "b0")] == ["red_fact"])
        check("ov_tier1", [p["type"] for p in stage_mod.stage_entry_requires(impl_st, "b1")] == ["red_fact", "file_exists"])
        check("ov_feature", [p["type"] for p in stage_mod.stage_entry_requires(impl_st, "f0")] == ["file_exists"])

    # T2c red_fact predicate matrix
    import hashlib
    TEST_SRC = "class CartRegressionTest { }\n"
    sha = hashlib.sha256(TEST_SRC.encode()).hexdigest()
    RED = json.dumps({"result": "red", "test_id": "CartRegressionTest",
                      "exit_code": 1, "tree": {"src/test/java/CartRegressionTest.java": sha},
                      "note": "exit 1"})
    cfg2 = {"intake_required": STAGES_BUG["intake_required"], "contract_required": []}
    PRED = {"type": "red_fact", "artifact": "docs/development/<slug>/repro.json"}
    base_files = {"docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
                  "src/test/java/CartRegressionTest.java": TEST_SRC}
    tmp = make_root(STAGES_FULL_BUG, files=dict(base_files, **{
        "docs/development/b0/repro.json": RED}))
    with root_at(tmp):
        ok, label = stage_mod.predicate_holds(PRED, "b0", cfg2)
        check("red_ok", ok and label == "red_fact", label)
    tmp = make_root(STAGES_FULL_BUG, files=base_files)
    with root_at(tmp):
        ok, label = stage_mod.predicate_holds(PRED, "b0", cfg2)
        check("red_missing", not ok and label == "red_fact:missing", label)
    tmp = make_root(STAGES_FULL_BUG, files=dict(base_files, **{
        "docs/development/b0/repro.json": RED.replace('"red"', '"not-red"')}))
    with root_at(tmp):
        ok, label = stage_mod.predicate_holds(PRED, "b0", cfg2)
        check("red_notred", not ok and label == "red_fact:not-red", label)
    tmp = make_root(STAGES_FULL_BUG, files=dict(base_files, **{
        "docs/development/b0/repro.json": RED,
        "src/test/java/CartRegressionTest.java": TEST_SRC + "// edited\n"}))
    with root_at(tmp):
        ok, label = stage_mod.predicate_holds(PRED, "b0", cfg2)
        check("red_stale", not ok and label == "red_fact:stale", label)
    # I1: a recorded "absent" digest fails the predicate directly -- a
    # nonexistent declared test file must never mint a valid red-fact, even
    # though current-hash-or-"absent" == recorded-"absent" would otherwise
    # look like a (ghost) match.
    RED_ABSENT_DIGEST = json.dumps({
        "result": "red", "test_id": "GhostTest", "exit_code": 1,
        "tree": {"src/test/java/GhostTest.java": "absent"}, "note": "exit 1"})
    tmp = make_root(STAGES_FULL_BUG, files={
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b0/repro.json": RED_ABSENT_DIGEST})
    with root_at(tmp):
        ok, label = stage_mod.predicate_holds(PRED, "b0", cfg2)
        check("red_absent_file", not ok and label == "red_fact:absent-file", label)
    # exception substitutes for red (approved intake with exception code)
    tmp = make_root(STAGES_FULL_BUG, files={
        "docs/development/bx/intake.json": json.dumps(dict(
            BUG_INTAKE_OK, repro_status="not-reproducible", exception="observability-first"))},
        approvals=[("intake", "bx")])
    with root_at(tmp):
        ok, label = stage_mod.predicate_holds(PRED, "bx", cfg2)
        check("red_exception", ok and label == "exception:observability-first", label)

    # T2d PreToolUse: repro-request write blocked before approval:intake, allowed after
    gate = load_gate("gate_stage_order")
    def write_event(path):
        return {"hook_event_name": "PreToolUse", "tool_name": "Write",
                "tool_input": {"file_path": path}}
    tmp = make_root(STAGES_FULL_BUG, files={
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK)})
    with root_at(tmp):
        out = gate.run(write_event("docs/development/b0/repro-request.json"))
        check("repro_write_blocked", out["decision"] == "block", out.get("reason", ""))
    tmp = make_root(STAGES_FULL_BUG, files={
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK)},
        approvals=[("intake", "b0")])
    with root_at(tmp):
        out = gate.run(write_event("docs/development/b0/repro-request.json"))
        check("repro_write_allowed", out["decision"] == "allow", out.get("reason", ""))
        # machine-owned: agent write to repro.json always blocked
        out = gate.run(write_event("docs/development/b0/repro.json"))
        check("repro_json_machine_owned", out["decision"] == "block", out.get("reason", ""))

    # T3 gate_repro tests
    QG_RED = json.dumps({"test": {"command": "python -c \"raise SystemExit(1)\"",
                                  "single_command": "python -c \"raise SystemExit(1)\" {test_id}"},
                         "test_globs": ["**/src/test/**", "**/test_*.py"]})
    QG_GREEN = QG_RED.replace("SystemExit(1)", "SystemExit(0)")
    REQ = json.dumps({"test_id": "CartRegressionTest",
                      "test_files": ["src/test/java/CartRegressionTest.java"]})

    def stop_event():
        return {"hook_event_name": "Stop", "session_id": "t"}

    grepro = load_gate("gate_repro")

    # T3a red: declared test fails -> repro.json result red, sha bound
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_RED,
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b0/repro-request.json": REQ,
        "src/test/java/CartRegressionTest.java": TEST_SRC})
    with root_at(tmp):
        # active_slugs needs git; monkeypatch the module's _stage.active_slugs
        grepro._active_bug_slugs = lambda session_id="": ["b0"]  # see Step 3: seam for tests
        out = grepro.run(stop_event())
        check("grepro_allow", out["decision"] == "allow")
        fact = json.load(open(os.path.join(tmp, "docs", "development", "b0", "repro.json")))
        check("grepro_red", fact["result"] == "red", fact)
        check("grepro_sha", fact["tree"]["src/test/java/CartRegressionTest.java"] == sha)

    # T3b not-red: declared test passes -> result not-red (no red-fact)
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_GREEN,
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b0/repro-request.json": REQ,
        "src/test/java/CartRegressionTest.java": TEST_SRC})
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["b0"]
        grepro.run(stop_event())
        fact = json.load(open(os.path.join(tmp, "docs", "development", "b0", "repro.json")))
        check("grepro_notred", fact["result"] == "not-red", fact)

    # T3b2: a production file cannot be declared as a regression-test witness.
    # Without this validation, the intentionally failing command below would
    # mint a red fact even though no test file was named.
    PROD_REQ = json.dumps({"test_id": "CartRegressionTest",
                           "test_files": ["src/main/java/CartService.java"]})
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_RED,
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b0/repro-request.json": PROD_REQ,
        "src/main/java/CartService.java": "class CartService {}\n"})
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["b0"]
        grepro.run(stop_event())
        fact = json.load(open(os.path.join(tmp, "docs", "development", "b0", "repro.json")))
        check("grepro_prod_file_rejected", fact["result"] == "error", fact)
        check("grepro_prod_file_names_test_globs", "test_globs" in fact["note"], fact)

    # T3c no single_command configured -> explicit error fact naming the key
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": json.dumps({
            "test": {"command": "x"}, "test_globs": ["**/src/test/**"]}),
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b0/repro-request.json": REQ,
        "src/test/java/CartRegressionTest.java": TEST_SRC})
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["b0"]
        grepro.run(stop_event())
        fact = json.load(open(os.path.join(tmp, "docs", "development", "b0", "repro.json")))
        check("grepro_nocmd", fact["result"] == "error"
              and "single_command" in fact["note"], fact)

    # T3d idempotence: valid red-fact for the same declaration -> no re-run.
    #     Seed a red fact with exit_code 7; the configured command would exit 1,
    #     so an (incorrect) re-run would overwrite exit_code -> assert it stays 7.
    #     BUG_INTAKE_OK carries modules=["cart"] (single entry), so REQ (which
    #     has no explicit "module") resolves to "cart" (Task 6 _resolve_module)
    #     -- the seeded fact must record the SAME module or the new freshness
    #     check correctly treats it as a different declaration and re-produces.
    RED7 = json.loads(RED); RED7["exit_code"] = 7; RED7["module"] = "cart"
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_RED,
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b0/repro-request.json": REQ,
        "docs/development/b0/repro.json": json.dumps(RED7),
        "src/test/java/CartRegressionTest.java": TEST_SRC})
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["b0"]
        grepro.run(stop_event())
        fact = json.load(open(os.path.join(tmp, "docs", "development", "b0", "repro.json")))
        check("grepro_idempotent", fact["exit_code"] == 7, fact)

    # T3e feature slug / tier2 slug / no request -> no repro.json written
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_RED,
        "docs/development/f0/intake.json": json.dumps({"task_type": "feature"})})
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["f0"]
        grepro.run(stop_event())
        check("grepro_feature_noop",
              not os.path.exists(os.path.join(tmp, "docs", "development", "f0", "repro.json")))

    # T3f signal-killed process -> error, not false red
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_RED,
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b0/repro-request.json": REQ,
        "src/test/java/CartRegressionTest.java": TEST_SRC})
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["b0"]
        # monkeypatch run_command to simulate signal-kill (rc -9); accepts
        # **kw since Task 6's produce_for now always passes cwd=/env=
        orig_run_command = grepro._lib.run_command
        try:
            grepro._lib.run_command = lambda cmd, t, **kw: (-9, "killed")
            grepro.run(stop_event())
            fact = json.load(open(os.path.join(tmp, "docs", "development", "b0", "repro.json")))
            check("grepro_signal_error", fact["result"] == "error" and fact["exit_code"] == -9, fact)
        finally:
            grepro._lib.run_command = orig_run_command

    # T3g _active_bug_slugs filter: tiers 0/1 only, feature excluded
    tmp = make_root(STAGES_FULL_BUG, files={
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b2/intake.json": json.dumps(dict(BUG_INTAKE_OK, behavior_change=True)),
        "docs/development/f0/intake.json": json.dumps({"task_type": "feature"})})
    with root_at(tmp):
        # patch only the git seam: _stage.active_slugs
        stage_mod = grepro._stage
        orig_active_slugs = stage_mod.active_slugs
        try:
            stage_mod.active_slugs = lambda: {"b0", "b2", "f0"}
            result = grepro._active_bug_slugs()
            check("grepro_slug_filter", result == ["b0"], f"got {result}")
        finally:
            stage_mod.active_slugs = orig_active_slugs

    # T3h (I1) reviewer's Probe A: repro-request.json declares a nonexistent
    # test file -> produce_for does NOT run the (failing) single_command at
    # all, and writes an "error" fact (not "red") whose tree marks the file
    # "absent" for diagnosability.
    REQ_ABSENT = json.dumps({"test_id": "GhostTest",
                             "test_files": ["src/test/java/GhostTest.java"]})
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_RED,  # single_command exits 1
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b0/repro-request.json": REQ_ABSENT})
        # NOTE: src/test/java/GhostTest.java is deliberately NOT written --
        # the declared test file does not exist on disk.
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["b0"]
        calls = []
        orig_run_command = grepro._lib.run_command
        try:
            grepro._lib.run_command = lambda cmd, t: (calls.append(cmd), (1, "x"))[1]
            grepro.run(stop_event())
            check("grepro_absent_command_not_run", calls == [], calls)
        finally:
            grepro._lib.run_command = orig_run_command
        fact = json.load(open(os.path.join(tmp, "docs", "development", "b0", "repro.json")))
        check("grepro_absent_error_not_red", fact["result"] == "error", fact)
        check("grepro_absent_distinct_exit_code", fact["exit_code"] == -3, fact)
        check("grepro_absent_tree_marks_absent",
              fact["tree"].get("src/test/java/GhostTest.java") == "absent", fact)
        check("grepro_absent_note_names_file",
              "GhostTest.java" in fact["note"], fact)

    # T3i (I1) _fact_fresh: a PRE-EXISTING red fact whose tree carries an
    # "absent" digest (the declared file was deleted after a real red run, or
    # hand-planted) must never be treated as fresh -- it forces re-produce.
    # Since the file is genuinely absent, re-produce writes an "error" fact,
    # NOT an idempotent re-use of the stale "red" one (which would otherwise
    # mint a ghost red-fact forever).
    STALE_ABSENT_RED = json.dumps({"result": "red", "test_id": "GhostTest",
                                   "exit_code": 1,
                                   "tree": {"src/test/java/GhostTest.java": "absent"},
                                   "note": "exit 1"})
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_RED,
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b0/repro-request.json": REQ_ABSENT,
        "docs/development/b0/repro.json": STALE_ABSENT_RED})
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["b0"]
        req = grepro._declared("b0")
        check("fact_fresh_rejects_absent", grepro._fact_fresh("b0", req) is False)
        grepro.run(stop_event())
        fact = json.load(open(os.path.join(tmp, "docs", "development", "b0", "repro.json")))
        check("grepro_absent_reproduces_not_stale_red", fact["result"] == "error", fact)

    # T3j (Task 6) module/env-aware repro: quality-gates reactor declares
    # module "web" (coordinate ":web", path "web/", env GC_MOD=ok); intake
    # has exactly one module ("web") so repro-request can omit "module" and
    # still resolve it; single_command exits 0 ONLY when BOTH {module} ->
    # ":web" and the module's env are correctly applied (rc 3 otherwise) --
    # so a "not-red" result here is proof of substitution+env, not a fluke.
    QG_MODULE = json.dumps({"test": {
        "single_command": ("python -c \"import os,sys;"
                            "sys.exit(0 if os.environ.get('GC_MOD')=='ok' "
                            "and '{module}'==':web' else 3)\""),
        "reactor": {"command": "x", "modules": [
            {"name": "web", "coordinate": ":web", "path": "web/",
             "env": {"GC_MOD": "ok"}}]}}})
    REQ_NO_MODULE = json.dumps({"test_id": "WebTest#bug",
                                "test_files": ["web/src/test/WebTest.java"]})
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_MODULE,
        "docs/development/b0/intake.json": json.dumps(dict(BUG_INTAKE_OK, modules=["web"])),
        "docs/development/b0/repro-request.json": REQ_NO_MODULE,
        "web/src/test/WebTest.java": "class WebTest {}\n"})
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["b0"]
        grepro.run(stop_event())
        fact = json.load(open(os.path.join(tmp, "docs", "development", "b0", "repro.json")))
        check("repro_module_env_applied", fact["result"] == "not-red", fact)
        check("repro_records_module", fact.get("module") == "web", fact)

    # T3k (Task 6b) repro-request PRESENT but invalid (module ambiguity):
    # intake.modules has two entries and the request omits "module" -> the
    # gate must not silently no-op; it writes an "error" repro.json whose
    # note names the ambiguity.
    QG_TK = json.dumps({"test": {"single_command": "python -c \"exit(1)\"",
                                 "reactor": {"command": "x", "modules": [
                                     {"name": "web", "coordinate": ":web",
                                      "path": "web/"}]}}})
    REQ_AMBIGUOUS = json.dumps({"test_id": "T#x",
                                "test_files": ["web/src/test/T.java"]})
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_TK,
        "docs/development/b0/intake.json": json.dumps(
            dict(BUG_INTAKE_OK, modules=["web", "core"])),
        "docs/development/b0/repro-request.json": REQ_AMBIGUOUS})
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["b0"]
        grepro.run(stop_event())
        fact = json.load(open(os.path.join(tmp, "docs", "development", "b0", "repro.json")))
        check("invalid_repro_error", fact["result"] == "error", fact)
        check("invalid_repro_note_names_module",
              "module" in fact["note"].lower(), fact["note"])

    # T3l (Task 6b) repro-request ABSENT -> clean no-op, no repro.json at all
    # (a repro turn in progress must never be flagged).
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_RED,
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK)})
        # NOTE: docs/development/b0/repro-request.json deliberately not written
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["b0"]
        grepro.run(stop_event())
        check("absent_repro_noop",
              not os.path.exists(os.path.join(tmp, "docs", "development", "b0", "repro.json")))

    # T3m (Task 6b) not-red note is structured: names the wrong-behavior
    # next-step so the agent knows what to do instead of a terse one-liner.
    QG_GREEN_ONLY = json.dumps({"test": {
        "single_command": "python -c \"raise SystemExit(0)\""}})
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_GREEN_ONLY,
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b0/repro-request.json": REQ,
        "src/test/java/CartRegressionTest.java": TEST_SRC})
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["b0"]
        grepro.run(stop_event())
        fact = json.load(open(os.path.join(tmp, "docs", "development", "b0", "repro.json")))
        check("not_red_structured", fact["result"] == "not-red"
              and "wrong" in fact["note"].lower(), fact["note"])

    # T5a (Fix 2a) flat config (no reactor) + ambiguous intake.modules (2
    # entries) must NOT trigger the "declare which module" ambiguity error --
    # with no reactor there is nothing for "module" to disambiguate against,
    # so under flat config the check must be a no-op (spec ss4 backward-compat).
    QG_FLAT_RED = json.dumps({"test": {
        "single_command": "python -c \"raise SystemExit(1)\" {test_id}"}})
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_FLAT_RED,
        "docs/development/b0/intake.json": json.dumps(
            dict(BUG_INTAKE_OK, modules=["a", "b"])),
        "docs/development/b0/repro-request.json": REQ,
        "src/test/java/CartRegressionTest.java": TEST_SRC})
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["b0"]
        grepro.run(stop_event())
        fact = json.load(open(os.path.join(tmp, "docs", "development", "b0", "repro.json")))
        check("flat_no_reactor_no_ambiguity_error", fact["result"] != "error", fact)
        check("flat_no_reactor_red", fact["result"] == "red", fact)

    # T5b (Fix 2b) flat config (no reactor), single intake module (resolves
    # "cart"), PRE-SEEDED legacy red-fact (RED, no "module" key) for the same
    # test_id/tree must still be treated as fresh -- Stop must NOT re-produce
    # (which would run the now-passing green command and overwrite red with
    # not-red, permanently failing the verdict for an in-flight legacy fact).
    QG_FLAT_GREEN = json.dumps({"test": {
        "single_command": "python -c \"raise SystemExit(0)\" {test_id}"}})
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_FLAT_GREEN,
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),  # modules=["cart"]
        "docs/development/b0/repro-request.json": REQ,
        "docs/development/b0/repro.json": RED,  # legacy shape: no "module" key
        "src/test/java/CartRegressionTest.java": TEST_SRC})
    with root_at(tmp):
        grepro._active_bug_slugs = lambda session_id="": ["b0"]
        req = grepro._declared("b0")
        check("legacy_fact_fresh_direct", grepro._fact_fresh("b0", req) is True, req)
        grepro.run(stop_event())
        fact = json.load(open(os.path.join(tmp, "docs", "development", "b0", "repro.json")))
        check("legacy_fact_untouched_by_stop",
              fact["result"] == "red" and "module" not in fact, fact)

    # T4: red-evidence enforcement, tier0 diff cap, vdo repro-awareness
    def patch_git(gate, changed, slugs):
        gate._lib.changed_code_files = lambda paths=None: changed
        gate._stage.active_slugs = lambda: set(slugs)

    BUG_FILES_APPROVED = {
        ".gigacode/quality-gates.json": QG_RED,
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b0/contract.json": json.dumps(
            {"scope_globs": ["src/main/java/cart/**", "src/test/**"], "modules": ["cart"]}),
    }

    # T4a Stop: prod code changed, no red-fact -> block with RED-ЭВИДЕНС
    gate = load_gate("gate_stage_order")
    tmp = make_root(STAGES_FULL_BUG, files=BUG_FILES_APPROVED,
                    approvals=[("intake", "b0"), ("contract", "b0")])
    with root_at(tmp):
        patch_git(gate, ["src/main/java/cart/CartService.java"], ["b0"])
        out = gate.run({"hook_event_name": "Stop"})
        check("stop_no_red_block", out["decision"] == "block"
              and "RED-ЭВИДЕНС" in out["reason"], out.get("reason", ""))

    # T4b Stop: test-only change, no red-fact -> allow (repro work itself)
    with root_at(make_root(STAGES_FULL_BUG, files=BUG_FILES_APPROVED,
                           approvals=[("intake", "b0"), ("contract", "b0")])):
        patch_git(gate, ["src/test/java/CartRegressionTest.java"], ["b0"])
        out = gate.run({"hook_event_name": "Stop"})
        check("stop_test_only_allow", out["decision"] == "allow", out.get("reason", ""))

    # T4c Stop: prod code + valid red-fact -> allow
    files_red = dict(BUG_FILES_APPROVED, **{
        "docs/development/b0/repro.json": RED,
        "src/test/java/CartRegressionTest.java": TEST_SRC})
    with root_at(make_root(STAGES_FULL_BUG, files=files_red,
                           approvals=[("intake", "b0"), ("contract", "b0")])):
        patch_git(gate, ["src/main/java/cart/CartService.java"], ["b0"])
        out = gate.run({"hook_event_name": "Stop"})
        check("stop_red_allow", out["decision"] == "allow", out.get("reason", ""))

    # T4d Stop: Tier 0 diff cap exceeded -> block with ЛИМИТ TIER 0
    with root_at(make_root(STAGES_FULL_BUG, files=files_red,
                           approvals=[("intake", "b0"), ("contract", "b0")])):
        patch_git(gate, ["src/main/java/cart/F%d.java" % i for i in range(6)], ["b0"])
        out = gate.run({"hook_event_name": "Stop"})
        check("stop_cap_block", out["decision"] == "block"
              and "ЛИМИТ TIER 0" in out["reason"], out.get("reason", ""))

    # T4e Stop: same 6-file diff on Tier 1 (hypothesis) -> no cap block
    files_t1 = dict(files_red)
    files_t1["docs/development/b0/intake.json"] = json.dumps(
        dict(BUG_INTAKE_OK, root_cause_status="hypothesis"))
    files_t1["docs/development/b0/diagnosis.md"] = "# RCA\n"
    with root_at(make_root(STAGES_FULL_BUG, files=files_t1,
                           approvals=[("intake", "b0"), ("contract", "b0")])):
        patch_git(gate, ["src/main/java/cart/F%d.java" % i for i in range(6)], ["b0"])
        out = gate.run({"hook_event_name": "Stop"})
        check("stop_cap_tier1_ok", out["decision"] == "allow", out.get("reason", ""))

    # T4f PreToolUse: prod-code write w/o red-fact -> block; test write -> allow
    gate2 = load_gate("gate_stage_order")
    tmp = make_root(STAGES_FULL_BUG, files=BUG_FILES_APPROVED,
                    approvals=[("intake", "b0"), ("contract", "b0")])
    with root_at(tmp):
        gate2._stage.active_slugs = lambda: {"b0"}
        out = gate2.run(write_event("src/main/java/cart/CartService.java"))
        check("pre_prod_block", out["decision"] == "block", out.get("reason", ""))
        out = gate2.run(write_event("src/test/java/CartRegressionTest.java"))
        check("pre_test_allow", out["decision"] == "allow", out.get("reason", ""))

    # T4h (I3) reviewer's Probe D: tier1 slug (root_cause_status: hypothesis),
    # prod code changed, VALID red-fact, but NO diagnosis.md -> Stop blocks.
    # stages.json's implement entry_requires_overrides lists BOTH red_fact and
    # file_exists:diagnosis.md for tier1; the RED-ЭВИДЕНС block must evaluate
    # the full list (not just the hardcoded red_fact predicate) to catch this.
    files_t1_no_diag = dict(files_red)
    files_t1_no_diag["docs/development/b0/intake.json"] = json.dumps(
        dict(BUG_INTAKE_OK, root_cause_status="hypothesis"))
    with root_at(make_root(STAGES_FULL_BUG, files=files_t1_no_diag,
                           approvals=[("intake", "b0"), ("contract", "b0")])):
        patch_git(gate, ["src/main/java/cart/CartService.java"], ["b0"])
        out = gate.run({"hook_event_name": "Stop"})
        check("stop_tier1_no_diagnosis_block",
              out["decision"] == "block" and "diagnosis.md" in out["reason"],
              out.get("reason", ""))

    # T4i (I3) same tier1 slug WITH diagnosis.md -> Stop allows.
    files_t1_diag = dict(files_t1_no_diag)
    files_t1_diag["docs/development/b0/diagnosis.md"] = "# RCA\n"
    with root_at(make_root(STAGES_FULL_BUG, files=files_t1_diag,
                           approvals=[("intake", "b0"), ("contract", "b0")])):
        patch_git(gate, ["src/main/java/cart/CartService.java"], ["b0"])
        out = gate.run({"hook_event_name": "Stop"})
        check("stop_tier1_with_diagnosis_allow", out["decision"] == "allow",
              out.get("reason", ""))

    # T4j (I3) same pair through _red_guard (PreToolUse production write).
    gate3 = load_gate("gate_stage_order")
    tmp = make_root(STAGES_FULL_BUG, files=files_t1_no_diag,
                    approvals=[("intake", "b0"), ("contract", "b0")])
    with root_at(tmp):
        gate3._stage.active_slugs = lambda: {"b0"}
        out = gate3.run(write_event("src/main/java/cart/OtherFile.java"))
        check("red_guard_tier1_no_diagnosis_block",
              out["decision"] == "block" and "diagnosis.md" in out.get("reason", ""),
              out.get("reason", ""))
    tmp = make_root(STAGES_FULL_BUG, files=files_t1_diag,
                    approvals=[("intake", "b0"), ("contract", "b0")])
    with root_at(tmp):
        gate3._stage.active_slugs = lambda: {"b0"}
        out = gate3.run(write_event("src/main/java/cart/OtherFile.java"))
        check("red_guard_tier1_with_diagnosis_allow", out["decision"] == "allow",
              out.get("reason", ""))

    # T4g vdo: bug tier0, TEST-ONLY diff -> allow (repro-stage turn owes nothing)
    vdo = load_gate("validate_development_output")
    tmp = make_root(STAGES_FULL_BUG, files=dict(BUG_FILES_APPROVED, **{
        "src/test/java/CartRegressionTest.java": TEST_SRC}))
    with root_at(tmp):
        vdo._lib.changed_code_files = lambda paths=None: ["src/test/java/CartRegressionTest.java"]
        vdo._lib.git_changed_paths = lambda: [
            "docs/development/b0/repro-request.json",
            "src/test/java/CartRegressionTest.java"]
        out = vdo.run({"hook_event_name": "Stop"})
        check("vdo_test_only_allow", out["decision"] == "allow", out.get("reason", ""))

    # T4h vdo: bug tier0, PRODUCTION diff -> journal/verification demanded as before
    with root_at(make_root(STAGES_FULL_BUG, files=BUG_FILES_APPROVED)):
        vdo._lib.changed_code_files = lambda paths=None: ["src/main/java/cart/CartService.java"]
        vdo._lib.git_changed_paths = lambda: [
            "docs/development/b0/intake.json",
            "src/main/java/cart/CartService.java"]
        out = vdo.run({"hook_event_name": "Stop"})
        check("vdo_prod_still_blocks", out["decision"] == "block"
              and "journal.md" in out["reason"], out.get("reason", ""))

    # T5: confirm.py -- intake stop collapses the scope freeze (Tier 0/1).
    # NOTE: root_at() already sets/restores GIGACODE_ROOT (see its __enter__/
    # __exit__ above), and confirm._root() reads that env var -- so the extra
    # `os.environ["GIGACODE_ROOT"] = tmp` line from the brief sketch is
    # redundant here and is dropped (root_at is the single source of truth).
    confirm = load_hook("confirm")

    # T5a bug tier0 intake confirm -> contract.json generated + both markers,
    # both hash-bound. test_globs duplicates the intake's own glob so the
    # union is a no-op here (T5f below is the dedicated union test) --
    # quality-gates.json is present because C1 now requires test_globs (or a
    # declared exception) at collapse time, else it raises ValueError (T5h).
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": json.dumps(
            {"test_globs": ["src/main/java/cart/**"]}),
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK)})
    with root_at(tmp):
        made = confirm.write_approval("intake", "b0", via="test")
        check("collapse_two_markers", len(made) == 2, made)
        contract = json.load(open(os.path.join(tmp, "docs", "development", "b0", "contract.json")))
        check("collapse_contract", contract["scope_globs"] == BUG_INTAKE_OK["scope_globs"]
              and contract["generated_from"] == "intake" and contract["tier"] == 0, contract)
        check("collapse_intake_marker", stage_mod.marker_valid("b0", "intake"))
        check("collapse_contract_marker", stage_mod.marker_valid("b0", "contract"))
        # bug_tier01_collapse_no_tasks_needed: the collapse stamps a valid
        # contract approval WITHOUT any tasks.md (bug Tier 0/1 has no openspec
        # plan); the presence-only tasks.md check applies to feature/Tier2 only.
        check("bug_tier01_collapse_no_tasks_needed",
              not os.path.exists(os.path.join(tmp, "openspec", "changes", "b0", "tasks.md"))
              and stage_mod.marker_valid("b0", "contract"))

    # T5b (I2, INVERTED from the old "no overwrite" behavior): a contract.json
    # planted on disk BEFORE the intake collapse (e.g. via shell, invisible to
    # gate_stage_order's PreToolUse) with a wide scope_globs must NOT survive
    # the collapse and get rubber-stamped -- collapse ALWAYS regenerates
    # contract.json from the intake-derived scope (planted content gone), then
    # stamps the marker against the REGENERATED bytes (hash-bound and valid).
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": json.dumps({"test_globs": ["src/test/**"]}),
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK),
        "docs/development/b0/contract.json": json.dumps(
            {"scope_globs": ["**"], "modules": ["other"]})})
    with root_at(tmp):
        confirm.write_approval("intake", "b0", via="test")
        contract = json.load(open(os.path.join(tmp, "docs", "development", "b0", "contract.json")))
        expected_scope = BUG_INTAKE_OK["scope_globs"] + ["src/test/**"]
        check("collapse_regenerates_planted_contract",
              contract["scope_globs"] == expected_scope
              and contract["modules"] == BUG_INTAKE_OK["modules"]
              and "**" not in contract["scope_globs"], contract)
        check("collapse_regenerated_marker_valid", stage_mod.marker_valid("b0", "contract"))

    # T5f (C1) collapse with test_globs configured -> generated contract
    # scope_globs contains both the intake globs and the test globs (dedupe,
    # intake first).
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": json.dumps(
            {"test_globs": ["src/test/**", "src/main/java/cart/**"]}),  # 2nd dupes an intake glob
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK)})
    with root_at(tmp):
        confirm.write_approval("intake", "b0", via="test")
        contract = json.load(open(os.path.join(tmp, "docs", "development", "b0", "contract.json")))
        check("collapse_test_globs_union",
              contract["scope_globs"] == ["src/main/java/cart/**", "src/test/**"], contract)

    # T5g (C1) end-to-end shape of Probe B: bug tier 0 intake scope
    # ["src/main/java/cart/**"], quality-gates test_globs: ["src/test/**"],
    # collapse, then a changed test file in git -> gate_stage_order's Stop
    # invariant does NOT emit "код вне scope контракта" for it, and
    # gate_scope_guard.run on that write returns allow.
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": json.dumps({"test_globs": ["src/test/**"]}),
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK)})
    with root_at(tmp):
        confirm.write_approval("intake", "b0", via="test")
        gate = load_gate("gate_stage_order")
        gate._lib.changed_code_files = lambda paths=None: ["src/test/java/CartRegressionTest.java"]
        gate._stage.active_slugs = lambda: {"b0"}
        out = gate.run({"hook_event_name": "Stop"})
        check("probeB_stop_no_oos_block",
              out["decision"] == "allow"
              or "код вне scope контракта" not in out.get("reason", ""), out)
        sg_gate = load_gate("gate_scope_guard")
        sg_gate._stage.active_slugs = lambda: {"b0"}
        out2 = sg_gate.run({"hook_event_name": "PreToolUse", "tool_name": "Write",
                            "tool_input": {"file_path": "src/test/java/CartRegressionTest.java"}})
        check("probeB_scope_guard_allow", out2["decision"] == "allow", out2)

    # T5h (C1) empty test_globs and no exception -> ValueError, no marker, no
    # contract on disk.
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": json.dumps({}),  # no test_globs configured
        "docs/development/b0/intake.json": json.dumps(BUG_INTAKE_OK)})
    with root_at(tmp):
        try:
            confirm.write_approval("intake", "b0", via="test")
            check("no_test_globs_raises", False, "no ValueError")
        except ValueError:
            check("no_test_globs_raises", True)
        check("no_test_globs_no_marker", not stage_mod.marker_valid("b0", "intake"))
        check("no_test_globs_no_contract",
              not os.path.exists(os.path.join(tmp, "docs", "development", "b0", "contract.json")))

    # T5i (C1) empty test_globs but intake exception code declared -> succeeds,
    # contract scope == intake scope (no test globs to append, no error).
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": json.dumps({}),
        "docs/development/bx/intake.json": json.dumps(dict(
            BUG_INTAKE_OK, repro_status="not-reproducible",
            exception="observability-first"))})
    with root_at(tmp):
        confirm.write_approval("intake", "bx", via="test")
        contract = json.load(open(os.path.join(tmp, "docs", "development", "bx", "contract.json")))
        check("exception_no_test_globs_ok",
              contract["scope_globs"] == BUG_INTAKE_OK["scope_globs"], contract)

    # T5c feature intake confirm -> single marker, no contract generated.
    # Task 2: a feature intake REQUIRES proposal.md (intake now owns it,
    # Task 1 re-partition) -- fixture must provide it or write_approval raises.
    tmp = make_root(STAGES_FULL_BUG, files={
        "docs/development/f0/intake.json": json.dumps({
            "task_type": "feature", "scope_intent": "Guard card checkout",
            "acceptance": ["card is blocked"], "understanding": "Confirm scope"}),
        "openspec/changes/f0/proposal.md": (
            "# Proposal\n\n## Why\nGuard the checkout.\n\n"
            "## What Changes\nAdd the card guard.\n")})
    with root_at(tmp):
        made = confirm.write_approval("intake", "f0", via="test")
        check("feature_one_marker", len(made) == 1, made)
        check("feature_no_contract",
              not os.path.exists(os.path.join(tmp, "docs", "development", "f0", "contract.json")))

    # T5d tier2 bug intake confirm -> single marker (two stops preserved)
    tmp = make_root(STAGES_FULL_BUG, files={
        "docs/development/b2/intake.json": json.dumps(dict(BUG_INTAKE_OK, behavior_change=True))})
    with root_at(tmp):
        made = confirm.write_approval("intake", "b2", via="test")
        check("tier2_one_marker", len(made) == 1, made)

    # T5e empty scope in intake -> ValueError (no half-collapsed state)
    tmp = make_root(STAGES_FULL_BUG, files={
        "docs/development/b0/intake.json": json.dumps(dict(BUG_INTAKE_OK, scope_globs=[]))})
    with root_at(tmp):
        try:
            confirm.write_approval("intake", "b0", via="test")
            check("empty_scope_raises", False, "no ValueError")
        except ValueError:
            check("empty_scope_raises", True)
        check("empty_scope_no_marker", not stage_mod.marker_valid("b0", "intake"))

    # T5f bug_intake_binds_intake_only (Task 2): a bug intake's approval binds
    # ONLY intake.json (proposal.md is a soft member for bug, never required)
    # -- no proposal.md needed to confirm, and editing intake.json alone
    # invalidates the marker. quality-gates.json's test_globs must be present
    # (C1): the intake->contract collapse for this Tier 0 bug now requires it
    # (or a declared exception), else _bug_scope raises before any marker is
    # written -- see the no_test_globs_raises/exception_no_test_globs_ok cases
    # above, which exercise that ValueError path deliberately.
    tmp = make_root(STAGES_FULL_BUG, files={
        "docs/development/b9/intake.json": json.dumps(BUG_INTAKE_OK),
        ".gigacode/quality-gates.json": json.dumps({"test_globs": ["src/test/**"]})})
    with root_at(tmp):
        made = confirm.write_approval("intake", "b9", via="test")
        marker_path = os.path.join(tmp, made[0])
        with open(marker_path, encoding="utf-8") as h:
            marker_data = json.load(h)
        check("bug_intake_binds_intake_only_map",
              set(marker_data.get("sha256_map", {})) ==
              {"docs/development/b9/intake.json"}, marker_data)
        check("bug_intake_binds_intake_only_valid",
              stage_mod.marker_valid("b9", "intake") is True)
        with open(os.path.join(tmp, "docs", "development", "b9", "intake.json"),
                  "w", encoding="utf-8") as h:
            json.dump(dict(BUG_INTAKE_OK, severity="low"), h)
        check("bug_intake_binds_intake_only_edit_invalidates",
              stage_mod.marker_valid("b9", "intake") is False)

    # T5g bug_tier01_collapse_preserved (Task 2): the intake->contract
    # collapse for bug Tier 0/1 still stamps a valid contract approval bound
    # to contract.json ALONE (no tasks.md required for bug), and editing
    # contract.json (not intake.json) invalidates only the contract marker.
    # Same C1 test_globs requirement as T5f above.
    tmp = make_root(STAGES_FULL_BUG, files={
        "docs/development/b10/intake.json": json.dumps(BUG_INTAKE_OK),
        ".gigacode/quality-gates.json": json.dumps({"test_globs": ["src/test/**"]})})
    with root_at(tmp):
        confirm.write_approval("intake", "b10", via="test")
        contract_marker = os.path.join(
            tmp, ".gigacode", "approvals", "b10", "contract.ok")
        with open(contract_marker, encoding="utf-8") as h:
            cm_data = json.load(h)
        check("bug_tier01_collapse_contract_map",
              set(cm_data.get("sha256_map", {})) ==
              {"docs/development/b10/contract.json"}, cm_data)
        check("bug_tier01_collapse_contract_valid",
              stage_mod.marker_valid("b10", "contract") is True)
        # overwrite contract.json with a trivially-different but valid payload
        with open(os.path.join(tmp, "docs", "development", "b10", "contract.json"),
                  "w", encoding="utf-8") as h:
            json.dump({"scope_globs": BUG_INTAKE_OK["scope_globs"],
                       "modules": BUG_INTAKE_OK["modules"], "task_type": "bug",
                       "tier": 0, "generated_from": "intake", "note": "edited"}, h)
        check("bug_tier01_collapse_contract_edit_invalidates",
              stage_mod.marker_valid("b10", "contract") is False)
        check("bug_tier01_collapse_intake_still_valid",
              stage_mod.marker_valid("b10", "intake") is True)

    # T6: gate_verdict -- bug trigger without OpenSpec + red-fact requirement
    gverdict = load_gate("gate_verdict")

    def run_verdict(tmp, slugs, changed):
        gverdict._active_slugs = lambda session_id="": slugs
        gverdict._lib.changed_code_files = lambda paths=None: changed
        gverdict._lib.code_tree = lambda paths=None: {p: "x" for p in changed}
        return gverdict.run({"hook_event_name": "Stop", "session_id": "t"})

    # T6a bug tier0, suite green, red-fact valid -> verdict pass + flow block
    tmp = make_root(STAGES_FULL_BUG, files=dict(files_red, **{
        ".gigacode/quality-gates.json": QG_GREEN}))  # suite exit 0
    with root_at(tmp):
        run_verdict(tmp, ["b0"], ["src/main/java/cart/CartService.java"])
        v = json.load(open(os.path.join(tmp, "docs", "development", "b0", "verdict.json")))
        check("verdict_bug_pass", v["result"] == "pass", v)
        check("verdict_flow", v["flow"] == {"task_type": "bug", "tier": 0, "exception": None}, v)

    # T6b bug tier0, suite green, NO red-fact -> fail naming red-fact
    tmp = make_root(STAGES_FULL_BUG, files=dict(BUG_FILES_APPROVED, **{
        ".gigacode/quality-gates.json": QG_GREEN}))
    with root_at(tmp):
        run_verdict(tmp, ["b0"], ["src/main/java/cart/CartService.java"])
        v = json.load(open(os.path.join(tmp, "docs", "development", "b0", "verdict.json")))
        check("verdict_no_red_fail", v["result"] == "fail"
              and any("red-fact" in f for f in v["findings"]), v)

    # T6c approved exception -> pass without red-fact, exception echoed
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_GREEN,
        "docs/development/bx/intake.json": json.dumps(dict(
            BUG_INTAKE_OK, repro_status="not-reproducible", exception="observability-first"))},
        approvals=[("intake", "bx")])
    with root_at(tmp):
        run_verdict(tmp, ["bx"], ["src/main/java/cart/CartService.java"])
        v = json.load(open(os.path.join(tmp, "docs", "development", "bx", "verdict.json")))
        check("verdict_exception_pass", v["result"] == "pass"
              and v["flow"]["exception"] == "observability-first", v)

    # T6d feature slug WITHOUT openspec tasks.md -> still no verdict (unchanged)
    tmp = make_root(STAGES_FULL_BUG, files={
        ".gigacode/quality-gates.json": QG_GREEN,
        "docs/development/f0/intake.json": json.dumps({"task_type": "feature"})})
    with root_at(tmp):
        run_verdict(tmp, ["f0"], ["src/x.py"])
        check("verdict_feature_needs_openspec",
              not os.path.exists(os.path.join(tmp, "docs", "development", "f0", "verdict.json")))

    # T6e broken stages.json: bug tier0 suite green, but stages.json is garbage
    # -> verdict still written with fail result and config-error finding
    tmp = make_root(STAGES_FULL_BUG, files=dict(files_red, **{
        ".gigacode/quality-gates.json": QG_GREEN}))
    # Overwrite stages.json with broken JSON after make_root
    with open(os.path.join(tmp, ".gigacode", "stages.json"), "w", encoding="utf-8") as h:
        h.write("{broken")
    with root_at(tmp):
        # Save original load_doc so we can restore it
        orig_load_doc = gverdict._stage.load_doc
        try:
            # This should not raise; verdict.json should be written with fail result
            run_verdict(tmp, ["b0"], ["src/main/java/cart/CartService.java"])
            v_path = os.path.join(tmp, "docs", "development", "b0", "verdict.json")
            check("verdict_config_error_failclosed_written",
                  os.path.exists(v_path), "verdict.json not written")
            v = json.load(open(v_path))
            check("verdict_config_error_failclosed_fail",
                  v["result"] == "fail", v)
            check("verdict_config_error_failclosed_finding",
                  any("red_fact:config-error" in f for f in v["findings"]), v)
        finally:
            gverdict._stage.load_doc = orig_load_doc

    # T7 (Task 3): bug Tier 2 authors proposal.md at the CONTRACT stage
    # (flow-aware ownership). Three mechanisms must agree: routing
    # (target_stage), approval binding (approval_candidates/required), and
    # freeze (frozen_after by owner stage). Feature + bug Tier 0/1 unchanged.
    stage_mod = load_gate("_stage")
    confirm = load_hook("confirm")
    gate = load_gate("gate_stage_order")

    # Stages doc mirroring the real (Task 1) re-partition: intake owns
    # proposal.md + specs/**, contract owns design.md + tasks.md, plus the
    # frozen_after rules. The target_stage special-case resolves proposal.md
    # to its owner stage by id regardless of which stage's writes list it.
    STAGES_T3 = {
        "version": 1,
        "intake_required": STAGES_BUG["intake_required"],
        "contract_required": ["scope_globs", "modules"],
        "machine_owned": ["docs/development/*/verdict.json",
                          "docs/development/*/repro.json"],
        "bug_tier0_max_files": 5,
        # tasks.md intentionally absent from frozen_after (presence-only).
        "frozen_after": [
            {"glob": "docs/development/*/contract.json", "approval": "contract"},
            {"glob": "openspec/changes/*/proposal.md", "approval": "intake"},
            {"glob": "openspec/changes/*/design.md", "approval": "contract"},
        ],
        "stages": [
            {"id": "intake", "order": 0,
             "writes": ["docs/development/*/intake.json",
                        "openspec/changes/*/proposal.md",
                        "openspec/changes/*/specs/**"],
             "entry_requires": []},
            {"id": "contract", "order": 1,
             "writes": ["docs/development/*/contract.json",
                        "openspec/changes/*/design.md",
                        "openspec/changes/*/tasks.md"],
             "entry_requires": [{"type": "intake_complete"},
                                {"type": "approval", "stage": "intake"}]},
            {"id": "delivery", "order": 4,
             "writes": ["docs/development/*/pr-summary.md"],
             "entry_requires": [{"type": "verdict_pass",
                                 "artifact": "docs/development/<slug>/verdict.json"}]},
        ],
    }
    TIER2 = json.dumps(dict(BUG_INTAKE_OK, behavior_change=True))
    TIER0 = json.dumps(BUG_INTAKE_OK)
    FEATURE = json.dumps({"task_type": "feature"})
    CONTRACT_JSON = json.dumps({"scope_globs": ["src/main/java/cart/**"],
                               "modules": ["cart"], "task_type": "bug", "tier": 2})

    # T7a proposal_owner_stage: bug Tier 2 -> contract; feature / Tier 0/1 -> intake
    tmp = make_root(STAGES_T3, files={
        "docs/development/b2/intake.json": TIER2,
        "docs/development/b0/intake.json": TIER0,
        "docs/development/f0/intake.json": FEATURE})
    with root_at(tmp):
        check("owner_tier2_contract", stage_mod.proposal_owner_stage("b2") == "contract")
        check("owner_tier0_intake", stage_mod.proposal_owner_stage("b0") == "intake")
        check("owner_feature_intake", stage_mod.proposal_owner_stage("f0") == "intake")

    # T7b tier2_proposal_routes_to_contract: write proposal.md is gated by the
    # contract stage (needs approval:intake), NOT the entry-less intake stage.
    tmp = make_root(STAGES_T3, files={"docs/development/b2/intake.json": TIER2})
    with root_at(tmp):
        out = gate.run(write_event("openspec/changes/b2/proposal.md"))
        check("tier2_proposal_block_before_intake",
              out["decision"] == "block", out.get("reason", ""))
    tmp = make_root(STAGES_T3, files={"docs/development/b2/intake.json": TIER2},
                    approvals=[("intake", "b2")])
    with root_at(tmp):
        out = gate.run(write_event("openspec/changes/b2/proposal.md"))
        check("tier2_proposal_allow_after_intake",
              out["decision"] == "allow", out.get("reason", ""))

    # T7c tier2_contract_binds_proposal: confirming contract for a bug Tier 2
    # binds proposal.md into the marker (tasks.md is presence-only, unbound);
    # editing proposal.md invalidates it. proposal.md is REQUIRED (missing ->
    # confirm raises); tasks.md is required-present but never hash-bound.
    tmp = make_root(STAGES_T3, files={
        "docs/development/b2/intake.json": TIER2,
        "docs/development/b2/contract.json": CONTRACT_JSON,
        "openspec/changes/b2/proposal.md": "# Proposal\n",
        "openspec/changes/b2/tasks.md": "# Tasks\n"})
    with root_at(tmp):
        check("tier2_candidates_include_proposal",
              "openspec/changes/<slug>/proposal.md"
              in stage_mod.approval_candidates("contract", "b2"))
        check("tier2_required_proposal_not_tasks",
              stage_mod.approval_required("contract", "b2") ==
              ["docs/development/b2/contract.json",
               "openspec/changes/b2/proposal.md"])
        made = confirm.write_approval("contract", "b2", via="test")
        check("tier2_contract_confirm_ok", len(made) == 1, made)
        marker = json.load(open(os.path.join(
            tmp, ".gigacode", "approvals", "b2", "contract.ok")))
        check("tier2_proposal_in_map",
              "openspec/changes/b2/proposal.md" in marker.get("sha256_map", {}),
              marker)
        check("tier2_tasks_not_in_map",
              "openspec/changes/b2/tasks.md" not in marker.get("sha256_map", {}),
              marker)
        check("tier2_contract_marker_valid", stage_mod.marker_valid("b2", "contract"))
        with open(os.path.join(tmp, "openspec", "changes", "b2", "proposal.md"),
                  "w", encoding="utf-8", newline="") as h:
            h.write("# Proposal edited\n")
        check("tier2_proposal_edit_invalidates",
              stage_mod.marker_valid("b2", "contract") is False)
    # proposal.md REQUIRED: missing -> ValueError
    tmp = make_root(STAGES_T3, files={
        "docs/development/b2/intake.json": TIER2,
        "docs/development/b2/contract.json": CONTRACT_JSON,
        "openspec/changes/b2/tasks.md": "# Tasks\n"})
    with root_at(tmp):
        try:
            confirm.write_approval("contract", "b2", via="test")
            check("tier2_proposal_required", False, "no ValueError")
        except ValueError:
            check("tier2_proposal_required", True)

    # T7d tier2_proposal_frozen_after_contract_not_intake: approval:intake alone
    # does NOT freeze proposal.md (contrast feature); approval:contract does.
    tmp = make_root(STAGES_T3, files={"docs/development/b2/intake.json": TIER2},
                    approvals=[("intake", "b2")])
    with root_at(tmp):
        out = gate.run(write_event("openspec/changes/b2/proposal.md"))
        check("tier2_not_frozen_after_intake",
              out["decision"] == "allow", out.get("reason", ""))
    tmp = make_root(STAGES_T3, files={
        "docs/development/b2/intake.json": TIER2,
        "docs/development/b2/contract.json": CONTRACT_JSON},
        approvals=[("intake", "b2"), ("contract", "b2")])
    with root_at(tmp):
        out = gate.run(write_event("openspec/changes/b2/proposal.md"))
        check("tier2_frozen_after_contract",
              out["decision"] == "block"
              and "approval:contract" in out.get("reason", ""), out.get("reason", ""))

    # T7e feature_proposal_unchanged (regression lock): proposal on intake,
    # writable with no approval, frozen after approval:intake.
    tmp = make_root(STAGES_T3, files={"docs/development/f0/intake.json": FEATURE})
    with root_at(tmp):
        out = gate.run(write_event("openspec/changes/f0/proposal.md"))
        check("feature_proposal_allow_no_approval",
              out["decision"] == "allow", out.get("reason", ""))
    tmp = make_root(STAGES_T3, files={
        "docs/development/f0/intake.json": FEATURE,
        "openspec/changes/f0/proposal.md": "# P\n"},
        approvals=[("intake", "f0")])
    with root_at(tmp):
        out = gate.run(write_event("openspec/changes/f0/proposal.md"))
        check("feature_proposal_frozen_after_intake",
              out["decision"] == "block"
              and "approval:intake" in out.get("reason", ""), out.get("reason", ""))

    # T7f tier01_unchanged (regression lock): bug Tier 0/1 contract binds only
    # contract.json (proposal.md NOT a candidate, NOT required).
    tmp = make_root(STAGES_T3, files={"docs/development/b0/intake.json": TIER0})
    with root_at(tmp):
        check("tier0_candidates_no_proposal",
              "openspec/changes/<slug>/proposal.md"
              not in stage_mod.approval_candidates("contract", "b0"))
        check("tier0_required_contract_only",
              stage_mod.approval_required("contract", "b0") ==
              ["docs/development/b0/contract.json"])

    print(f"\nAll {PASSED} bug flow checks passed")


if __name__ == "__main__":
    main()

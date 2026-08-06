#!/usr/bin/env python3
"""Offline tests for gate_verdict (WI-11): the mechanical verdict.json producer.
Run from modules/development:  python scripts/test_verdict.py

Each test builds a throwaway git repo (so git_changed_paths sees the tree) with a
fake test command whose exit code is controllable, runs the Stop gate against it
via the GIGACODE_ROOT override, and inspects the produced verdict.json."""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATES_DIR = os.path.join(ROOT, ".gigacode", "hooks", "gates")
PASSED = 0


def load_gate(name):
    path = os.path.join(GATES_DIR, name + ".py")
    spec = importlib.util.spec_from_file_location("test_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(name, condition, detail=""):
    global PASSED
    if not condition:
        raise SystemExit(f"FAIL {name}: {detail}")
    PASSED += 1
    print(f"ok: {name}")


def make_repo(test_exit=0, with_tasks=True, with_code=True, test_command=None,
              slug="card", state=None, missing_inputs=None, contract=None,
              quality_gates=None, code_path=None):
    tmp = tempfile.mkdtemp(prefix="verdict-test-")
    os.makedirs(os.path.join(tmp, ".gigacode", "logs"))
    # the fake test script lives under .gigacode/ so it is NOT counted as changed
    # product code (changed_code_files excludes .gigacode/) — matching reality
    # where the test command (./gradlew test) is not product source.
    with open(os.path.join(tmp, ".gigacode", "fake_test.py"), "w", encoding="utf-8") as h:
        h.write("import sys\nsys.exit(%d)\n" % test_exit)
    if quality_gates is not None:
        # caller supplies the full quality-gates.json body (e.g. to add a
        # "reactor" block) instead of the default flat test.command shape.
        qg = quality_gates
    else:
        cmd = "python .gigacode/fake_test.py" if test_command is None else test_command
        qg = {"test": {"command": cmd, "timeout_seconds": 30}}
    with open(os.path.join(tmp, ".gigacode", "quality-gates.json"), "w", encoding="utf-8") as h:
        json.dump(qg, h)
    devdir = os.path.join(tmp, "docs", "development", slug)
    os.makedirs(devdir)
    with open(os.path.join(devdir, "journal.md"), "w", encoding="utf-8") as h:
        h.write("notes\n")
    with open(os.path.join(devdir, "intake.json"), "w", encoding="utf-8") as h:
        json.dump({"task_type": "feature", "missing_inputs": missing_inputs or []}, h)
    if contract is not None:
        with open(os.path.join(devdir, "contract.json"), "w", encoding="utf-8") as h:
            json.dump(contract, h)
    if with_tasks:
        td = os.path.join(tmp, "openspec", "changes", slug)
        os.makedirs(td)
        with open(os.path.join(td, "tasks.md"), "w", encoding="utf-8") as h:
            h.write("# tasks\n")
    if with_code:
        rel = code_path or "src/cards/CardService.kt"
        parts = rel.split("/")
        cd = os.path.join(tmp, *parts[:-1])
        os.makedirs(cd, exist_ok=True)
        # newline="": literal bytes, so the sha256 test_pass compares against
        # (over the same string's utf-8 bytes) matches what's on disk on
        # Windows too (plain text mode would translate \n -> \r\n on write).
        with open(os.path.join(cd, parts[-1]), "w", encoding="utf-8",
                  newline="") as h:
            h.write("class CardService\n")
    if state is not None:
        with open(os.path.join(tmp, ".gigacode", "logs", "router-state.json"),
                  "w", encoding="utf-8") as h:
            json.dump(state, h)
    subprocess.run(["git", "init", "-q"], cwd=tmp,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return tmp


class root_at:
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
        return False


def stop_event(**kw):
    e = {"hook_event_name": "Stop", "session_id": "s1"}
    e.update(kw)
    return e


def verdict_path(root, slug="card"):
    return os.path.join(root, "docs", "development", slug, "verdict.json")


def read_verdict(root, slug="card"):
    with open(verdict_path(root, slug), "r", encoding="utf-8") as h:
        return json.load(h)


def test_pass():
    g = load_gate("gate_verdict")
    root = make_repo(test_exit=0)
    try:
        with root_at(root):
            res = g.run(stop_event())
        check("verdict_decision_allow", res["decision"] == "allow", res)
        v = read_verdict(root)
        check("verdict_stage_verify", v["stage"] == "verify", v)
        check("verdict_result_pass", v["result"] == "pass", v)
        check("verdict_findings_empty_on_pass", v["findings"] == [], v)
        check("verdict_scope_diff_files", v["risk"]["scope_diff_files"] >= 1, v["risk"])
        check("verdict_modules_touched", v["risk"]["modules_touched"] >= 1, v["risk"])
        check("verdict_out_of_contract_null", v["risk"]["out_of_contract_files"] is None, v["risk"])
        check("verdict_overshoot_zero", v["risk"]["overshoot_asks"] == 0, v["risk"])
        # P2.3: pass verdict carries a tree of changed-code-file hashes
        expect_hash = hashlib.sha256(b"class CardService\n").hexdigest()
        check("verdict_tree_dict", isinstance(v.get("tree"), dict), v.get("tree"))
        check("verdict_tree_key", "src/cards/CardService.kt" in v["tree"], v["tree"])
        check("verdict_tree_hash",
              v["tree"]["src/cards/CardService.kt"] == expect_hash, v["tree"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_session_baseline_producer_integration():
    """Real gate_verdict.run integration: stale slug/code are baselined,
    current slug/code are session-owned, and a successful mechanical run
    writes exactly one session-scoped verdict and risk/tree payload."""
    gate = load_gate("gate_verdict")
    lib = load_gate("_lib")
    stage = load_gate("_stage")
    stale_code = "src/stale/StaleService.kt"
    current_code = "src/current/CurrentService.kt"
    root = make_repo(
        test_exit=0, slug="stale", code_path=stale_code,
        contract={"scope_globs": ["src/stale/**"], "modules": ["stale"]})
    try:
        with root_at(root):
            session_id = "sess-verdict-integration"
            lib.write_tree_baseline(session_id)

            current_dir = os.path.join(root, "docs", "development", "current")
            os.makedirs(current_dir)
            with open(os.path.join(current_dir, "journal.md"), "w",
                      encoding="utf-8", newline="") as handle:
                handle.write("current work\n")
            with open(os.path.join(current_dir, "intake.json"), "w",
                      encoding="utf-8") as handle:
                json.dump({"task_type": "feature", "missing_inputs": []}, handle)
            with open(os.path.join(current_dir, "contract.json"), "w",
                      encoding="utf-8") as handle:
                json.dump({"scope_globs": ["src/current/**"],
                           "modules": ["current"]}, handle)
            tasks_dir = os.path.join(root, "openspec", "changes", "current")
            os.makedirs(tasks_dir)
            with open(os.path.join(tasks_dir, "tasks.md"), "w",
                      encoding="utf-8", newline="") as handle:
                handle.write("# tasks\n")
            code_path = os.path.join(root, *current_code.split("/"))
            os.makedirs(os.path.dirname(code_path))
            with open(code_path, "w", encoding="utf-8", newline="") as handle:
                handle.write("class CurrentService\n")

            event = stop_event(session_id=session_id)
            decision = gate.run(event)
            stale_verdict = verdict_path(root, "stale")
            current_verdict = verdict_path(root, "current")
            check("baseline_verdict_producer_allows",
                  decision == {"decision": "allow"}, decision)
            check("baseline_verdict_skips_stale_slug",
                  not os.path.exists(stale_verdict), stale_verdict)
            check("baseline_verdict_writes_current_slug",
                  os.path.isfile(current_verdict), current_verdict)
            verdict = read_verdict(root, "current")
            expected_tree = {
                current_code: hashlib.sha256(
                    b"class CurrentService\n").hexdigest()}
            check("baseline_verdict_mechanical_pass",
                  verdict.get("result") == "pass", verdict)
            check("baseline_verdict_exact_session_tree",
                  verdict.get("tree") == expected_tree, verdict.get("tree"))
            risk = verdict.get("risk") or {}
            check("baseline_verdict_session_scope_count",
                  risk.get("scope_diff_files") == 1, risk)
            check("baseline_verdict_session_module_count",
                  risk.get("modules_touched") == 1, risk)
            check("baseline_verdict_session_oos_count",
                  risk.get("out_of_contract_files") == 0, risk)
            fresh, label = stage.predicate_holds(
                {"type": "verdict_pass",
                 "artifact": "docs/development/<slug>/verdict.json"},
                "current", {})
            check("baseline_verdict_foreign_dirt_not_stale", fresh, label)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_verdict_no_code_skips():
    """No changed code files -> gate skips production entirely (guard 9aacf8d):
    running tests against an unchanged tree and recording pass would self-grant
    delivery on a plan-only Stop via an empty-tree verdict. No verdict.json is
    written; any stale prior verdict is left in place for the empty-tree/stale
    predicate to invalidate."""
    g = load_gate("gate_verdict")
    root = make_repo(test_exit=0, with_code=False)
    try:
        with root_at(root):
            decision = g.run(stop_event())
        check("verdict_no_code_allow", decision.get("decision") == "allow", decision)
        check("verdict_no_code_not_written",
              not os.path.exists(verdict_path(root)), verdict_path(root))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_fail():
    g = load_gate("gate_verdict")
    root = make_repo(test_exit=1)
    try:
        with root_at(root):
            g.run(stop_event())
        v = read_verdict(root)
        check("verdict_result_fail", v["result"] == "fail", v)
        check("verdict_findings_on_fail", len(v["findings"]) >= 1, v)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_no_production():
    g = load_gate("gate_verdict")
    # no test command, but an active openspec change exists -> explicit fail
    # verdict naming the missing test.command (not silence: delivery must not
    # stay closed with no visible reason).
    root = make_repo(test_command="")
    try:
        with root_at(root):
            g.run(stop_event())
        v = read_verdict(root)
        check("no_test_cmd_fail_verdict", os.path.exists(verdict_path(root)))
        check("no_test_cmd_result_fail", v["result"] == "fail", v)
        check("no_test_cmd_findings_mention_test_command",
              "test.command" in " ".join(v["findings"]), v["findings"])
    finally:
        shutil.rmtree(root, ignore_errors=True)
    # before verify (no openspec tasks.md) -> no verdict
    root = make_repo(test_exit=0, with_tasks=False)
    try:
        with root_at(root):
            g.run(stop_event())
        check("no_tasks_no_verdict", not os.path.exists(verdict_path(root)))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    # non-Stop event -> no verdict
    root = make_repo(test_exit=0)
    try:
        with root_at(root):
            g.run({"hook_event_name": "PreToolUse"})
        check("non_stop_no_verdict", not os.path.exists(verdict_path(root)))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_verdict_records_selection():
    """WI: verdict.json records test_selection (mode/coordinates) and honors
    the reactor command/coordinates from resolve_test_selection, not just a
    flat test.command."""
    g = load_gate("gate_verdict")
    qg = {
        "test": {
            "command": "python -c \"exit(0)\"",
            "timeout_seconds": 30,
            "reactor": {
                "command": "python -c \"exit(0)\"",
                "modules": [
                    {"name": "web", "coordinate": ":web", "path": "web/"},
                ],
            },
        }
    }
    root = make_repo(test_exit=0, quality_gates=qg, code_path="web/src/App.java")
    try:
        with root_at(root):
            g.run(stop_event())
        v = read_verdict(root)
        check("selection_verdict_pass", v["result"] == "pass", v)
        check("selection_mode_reactor",
              v["test_selection"]["mode"] == "reactor", v)
        check("selection_coordinates",
              v["test_selection"]["coordinates"] == [":web"], v)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_verdict_flat_config_selection_full():
    """The pre-existing flat-config path (no reactor) still resolves to
    mode="full" in the recorded test_selection — behavior parity check."""
    g = load_gate("gate_verdict")
    root = make_repo(test_exit=0)
    try:
        with root_at(root):
            g.run(stop_event())
        v = read_verdict(root)
        check("flat_selection_mode_full",
              v["test_selection"]["mode"] == "full", v)
        check("flat_selection_coordinates_empty",
              v["test_selection"]["coordinates"] == [], v)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_mechanical_risk_fields():
    g = load_gate("gate_verdict")
    # iteration_budget_left = budget(2) - state count
    root = make_repo(test_exit=0, state={"stop:s1": 1})
    try:
        with root_at(root):
            g.run(stop_event(session_id="s1"))
        v = read_verdict(root)
        check("budget_left_from_state", v["risk"]["iteration_budget_left"] == 1, v["risk"])
    finally:
        shutil.rmtree(root, ignore_errors=True)
    # open_questions = len(intake.missing_inputs)
    root = make_repo(test_exit=0, missing_inputs=["env?", "creds?"])
    try:
        with root_at(root):
            g.run(stop_event())
        v = read_verdict(root)
        check("open_questions_from_missing_inputs", v["risk"]["open_questions"] == 2, v["risk"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_out_of_contract():
    # WI-8: out_of_contract_files is now computed from contract.scope_globs.
    g = load_gate("gate_verdict")
    # the changed file src/cards/CardService.kt is inside the contract scope -> 0
    root = make_repo(test_exit=0,
                     contract={"scope_globs": ["src/cards/**"], "modules": ["cards"]})
    try:
        with root_at(root):
            g.run(stop_event())
        v = read_verdict(root)
        check("out_of_contract_zero_in_scope", v["risk"]["out_of_contract_files"] == 0, v["risk"])
    finally:
        shutil.rmtree(root, ignore_errors=True)
    # the changed file is OUTSIDE the contract scope -> counted
    root = make_repo(test_exit=0,
                     contract={"scope_globs": ["src/other/**"], "modules": ["other"]})
    try:
        with root_at(root):
            g.run(stop_event())
        v = read_verdict(root)
        check("out_of_contract_counted", v["risk"]["out_of_contract_files"] >= 1, v["risk"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_overshoot_from_state_and_budget_from_config():
    # P2.4: _overshoot_asks reads the router-state counter directly, and
    # _budget_left's budget comes from router.config.json (not a hardcoded 2).
    g = load_gate("gate_verdict")
    tmp = tempfile.mkdtemp(prefix="verdict-p24-")   # functions only need root()
    logs = os.path.join(tmp, ".gigacode", "logs")
    os.makedirs(logs, exist_ok=True)
    with open(os.path.join(logs, "router-state.json"), "w", encoding="utf-8") as h:
        json.dump({"overshoot:s1": 3, "stop:s1": 1}, h)
    hooks = os.path.join(tmp, ".gigacode", "hooks")
    os.makedirs(hooks, exist_ok=True)
    with open(os.path.join(hooks, "router.config.json"), "w", encoding="utf-8") as h:
        json.dump({"stop_block_budget": 5}, h)
    try:
        with root_at(tmp):
            event = {"session_id": "s1"}
            check("overshoot_from_state", g._overshoot_asks(event) == 3, g._overshoot_asks(event))
            check("budget_from_config", g._budget_left(event) == 4, g._budget_left(event))  # 5 - 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_overshoot_fallback_journal_scan():
    # P2.4: with no overshoot:<session> key in state (one-time migration case),
    # _overshoot_asks falls back to a session-filtered journal scan.
    g = load_gate("gate_verdict")
    tmp = tempfile.mkdtemp(prefix="verdict-p24-fallback-")
    logs = os.path.join(tmp, ".gigacode", "logs")
    os.makedirs(logs, exist_ok=True)
    with open(os.path.join(logs, "router-state.json"), "w", encoding="utf-8") as h:
        json.dump({}, h)  # no overshoot key -> forces the fallback path
    journal_path = os.path.join(logs, "decisions.jsonl")
    with open(journal_path, "w", encoding="utf-8") as h:
        h.write(json.dumps({"kind": "gate", "gate": "gate_scope_guard",
                            "decision": "ask", "session_id": "s1"}) + "\n")
        h.write(json.dumps({"kind": "gate", "gate": "gate_scope_guard",
                            "decision": "ask", "session_id": "other"}) + "\n")
    try:
        with root_at(tmp):
            check("overshoot_fallback_session_filtered",
                  g._overshoot_asks({"session_id": "s1"}) == 1,
                  g._overshoot_asks({"session_id": "s1"}))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_overshoot_seeded_dropped():
    # Anti-seeding defense: hand-seeded out-of-window overshoot (e.g., 99) must be
    # dropped by _read_state's clamp, forcing fallback to journal scan (0 if no journal).
    g = load_gate("gate_verdict")
    tmp = tempfile.mkdtemp(prefix="verdict-seeded-overshoot-")
    logs = os.path.join(tmp, ".gigacode", "logs")
    os.makedirs(logs, exist_ok=True)
    # Seed an out-of-window value (99 > 10 limit)
    with open(os.path.join(logs, "router-state.json"), "w", encoding="utf-8") as h:
        json.dump({"overshoot:s1": 99}, h)
    # No journal -> fallback returns 0
    try:
        with root_at(tmp):
            check("overshoot_seeded_dropped",
                  g._overshoot_asks({"session_id": "s1"}) == 0,
                  g._overshoot_asks({"session_id": "s1"}))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_budget_seeded_dropped():
    # Anti-seeding defense: hand-seeded out-of-window stop count (e.g., -3) must be
    # dropped by _read_state's clamp, so full budget remains.
    g = load_gate("gate_verdict")
    tmp = tempfile.mkdtemp(prefix="verdict-seeded-budget-")
    logs = os.path.join(tmp, ".gigacode", "logs")
    os.makedirs(logs, exist_ok=True)
    hooks = os.path.join(tmp, ".gigacode", "hooks")
    os.makedirs(hooks, exist_ok=True)
    # Seed an out-of-window stop count (-3 < 0 limit)
    with open(os.path.join(logs, "router-state.json"), "w", encoding="utf-8") as h:
        json.dump({"stop:s1": -3}, h)
    with open(os.path.join(hooks, "router.config.json"), "w", encoding="utf-8") as h:
        json.dump({"stop_block_budget": 2}, h)
    try:
        with root_at(tmp):
            # Dropped stop:-3 -> count clamped to 0 -> budget_left = 2 - 0 = 2 (full)
            check("budget_seeded_dropped",
                  g._budget_left({"session_id": "s1"}) == 2,
                  g._budget_left({"session_id": "s1"}))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    test_pass()
    test_session_baseline_producer_integration()
    test_verdict_no_code_skips()
    test_fail()
    test_no_production()
    test_verdict_records_selection()
    test_verdict_flat_config_selection_full()
    test_mechanical_risk_fields()
    test_out_of_contract()
    test_overshoot_from_state_and_budget_from_config()
    test_overshoot_fallback_journal_scan()
    test_overshoot_seeded_dropped()
    test_budget_seeded_dropped()
    print(f"\nAll {PASSED} verdict checks passed")


if __name__ == "__main__":
    main()

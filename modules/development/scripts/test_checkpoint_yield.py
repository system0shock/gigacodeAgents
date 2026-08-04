#!/usr/bin/env python3
"""Focused approval-readiness and confirm-parity checks."""
import importlib.util
import json
import os
import shutil
import subprocess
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


def run_router(router, event_name, payload, fixture_root):
    env = dict(os.environ)
    env["GIGACODE_ROOT"] = fixture_root
    proc = subprocess.run(
        [sys.executable, router, "--event", event_name],
        input=json.dumps(payload).encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        timeout=30,
    )
    if proc.returncode != 0:
        raise SystemExit(proc.stderr.decode("utf-8", errors="replace"))
    return json.loads(proc.stdout.decode("utf-8"))


def make_hooks_copy():
    temp_root = tempfile.mkdtemp(prefix="checkpoint-production-hooks-")
    copied = os.path.join(temp_root, "hooks")
    shutil.copytree(HOOKS, copied)
    return temp_root, os.path.join(copied, "router.py")


def make_e2e_fixture():
    fixture_root = tempfile.mkdtemp(prefix="checkpoint-production-flow-")
    write(
        fixture_root,
        ".gigacode/stages.json",
        open(os.path.join(ROOT, ".gigacode", "stages.json"),
             encoding="utf-8").read(),
    )
    write(fixture_root, "docs/development/card/intake.json",
          {"task_type": "feature"})
    write(
        fixture_root,
        "openspec/changes/card/proposal.md",
        "# Proposal\n\n## Why\nNeed a checkpoint.\n\n"
        "## What Changes\nExercise terminal yield.\n",
    )
    write(fixture_root, "src/App.kt", "class App\n")
    subprocess.run(
        ["git", "init", "-q"],
        cwd=fixture_root,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return fixture_root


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
CHECKPOINT = {
    "slug": "card", "approval_stage": "intake", "next_stage": "contract",
    "unmet": ["approval:intake"],
    "command": "python .gigacode/hooks/confirm.py intake card",
}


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


def run_with_active_slugs(gate, slugs, event):
    old = _stage.active_slugs
    _stage.active_slugs = lambda: set(slugs)
    try:
        return gate.run(event)
    finally:
        _stage.active_slugs = old


def test_checkpoint_classifier():
    """Ready-but-unapproved frontiers yield only for a human approval."""
    gate = load_gate("gate_checkpoint_yield")
    confirm = load_hook("confirm")
    stop = {"hook_event_name": "Stop", "session_id": "s"}

    root = fixture({
        "docs/development/card/intake.json": FEATURE_INTAKE,
        "openspec/changes/card/proposal.md": PROPOSAL_OK,
    })
    with root_at(root):
        out = run_with_active_slugs(gate, {"card"}, stop)
        check("complete_intake_yields",
              out.get("terminal_yield") is True
              and out.get("flow_status") == "waiting_for_human"
              and out["checkpoints"][0]["unmet"] == ["approval:intake"], out)
        check("no_active_slug_no_yield", gate.run(stop) == {"decision": "allow"})
        check("non_stop_no_yield",
              gate.run({"hook_event_name": "PreToolUse"}) == {"decision": "allow"})

    root = fixture({"docs/development/card/intake.json": FEATURE_INTAKE})
    with root_at(root):
        check("incomplete_intake_no_yield",
              run_with_active_slugs(gate, {"card"}, stop).get("terminal_yield")
              is not True)

    root = fixture({
        "docs/development/card/intake.json": FEATURE_INTAKE,
        "openspec/changes/card/proposal.md": PROPOSAL_OK,
        "docs/development/card/contract.json": CONTRACT,
        "openspec/changes/card/tasks.md": "# Tasks\n",
    })
    with root_at(root):
        confirm.write_approval("intake", "card", via="test")
        out = run_with_active_slugs(gate, {"card"}, stop)
        check("complete_contract_yields",
              out.get("terminal_yield") is True
              and out["checkpoints"] == [{
                  "slug": "card", "approval_stage": "contract",
                  "next_stage": "implement", "unmet": ["approval:contract"],
                  "command": "python .gigacode/hooks/confirm.py contract card",
              }], out)

    root = fixture({
        "docs/development/card/intake.json": FEATURE_INTAKE,
        "openspec/changes/card/proposal.md": PROPOSAL_OK,
        "docs/development/card/contract.json": CONTRACT,
    })
    with root_at(root):
        confirm.write_approval("intake", "card", via="test")
        check("missing_tasks_no_contract_checkpoint",
              run_with_active_slugs(gate, {"card"}, stop).get("terminal_yield")
              is not True)

    root = fixture({"docs/development/bug-1/intake.json": BUG_INTAKE,
                    ".gigacode/quality-gates.json":
                    {"test_globs": ["**/test_*.py"]}})
    with root_at(root):
        confirm.write_approval("intake", "bug-1", via="test")
        check("missing_red_fact_no_human_checkpoint",
              run_with_active_slugs(gate, {"bug-1"}, stop).get("terminal_yield")
              is not True)

    root = fixture({
        "docs/development/card/intake.json": FEATURE_INTAKE,
        "openspec/changes/card/proposal.md": PROPOSAL_OK,
        "docs/development/card/contract.json": CONTRACT,
        "openspec/changes/card/tasks.md": "# Tasks\n",
    })
    with root_at(root):
        confirm.write_approval("intake", "card", via="test")
        confirm.write_approval("contract", "card", via="test")
        check("missing_verdict_no_human_checkpoint",
              run_with_active_slugs(gate, {"card"}, stop).get("terminal_yield")
              is not True)

    root = fixture({
        "docs/development/a/intake.json": FEATURE_INTAKE,
        "openspec/changes/a/proposal.md": PROPOSAL_OK,
        "docs/development/b/intake.json": FEATURE_INTAKE,
        "openspec/changes/b/proposal.md": PROPOSAL_OK,
    })
    with root_at(root):
        out = run_with_active_slugs(gate, {"b", "a"}, stop)
        check("multiple_checkpoints_sorted",
              [item["slug"] for item in out.get("checkpoints", [])] == ["a", "b"],
              out)

    root = fixture({
        ".gigacode/stages.json": {"stages": [{"id": "bad", "order": 0,
                                                   "entry_requires": [{"type": "unknown"}]}]},
    })
    with root_at(root):
        try:
            run_with_active_slugs(gate, {"card"}, stop)
            check("unknown_predicate_propagates", False, "ValueError was swallowed")
        except ValueError:
            check("unknown_predicate_propagates", True)


def test_router_terminal_precedence():
    """Fatal results outrank terminal yields, which outrank normal aggregates."""
    router = load_hook("router")
    temp = tempfile.mkdtemp(prefix="checkpoint-router-state-")
    old_logs, old_state, old_journal = (
        router.LOGS_DIR, router.STATE_PATH, router.JOURNAL_PATH)
    old_checkpoint_state = getattr(router, "CHECKPOINT_STATE_PATH", None)
    try:
        router.LOGS_DIR = temp
        router.STATE_PATH = os.path.join(temp, "router-state.json")
        router.JOURNAL_PATH = os.path.join(temp, "decisions.jsonl")
        router.CHECKPOINT_STATE_PATH = os.path.join(temp, "checkpoint-state.json")
        _check_router_terminal_precedence(router)
    finally:
        router.LOGS_DIR, router.STATE_PATH, router.JOURNAL_PATH = (
            old_logs, old_state, old_journal)
        if old_checkpoint_state is not None:
            router.CHECKPOINT_STATE_PATH = old_checkpoint_state
        shutil.rmtree(temp, ignore_errors=True)


def _check_router_terminal_precedence(router):
    checkpoint = CHECKPOINT
    enabled = {"checkpoint_yield": {"enabled": True}}
    event = {"session_id": "s"}
    terminal = {
        "gate": "gate_checkpoint_yield", "error": "", "safety_critical": True,
        "result": {
            "decision": "allow", "terminal_yield": True,
            "flow_status": "waiting_for_human", "checkpoints": [checkpoint],
        },
    }
    normal_block = {
        "gate": "gate_stage_order", "error": "", "safety_critical": False,
        "result": {"decision": "block", "reason": "dirty code"},
    }
    fatal_block = {
        "gate": "gate_integrity", "error": "tampered", "safety_critical": True,
        "result": {
            "decision": "block", "fatal": True,
            "reason": "integrity violation",
        },
    }

    safety_failure, _ = router.run_gate(
        "fixture_gate_that_does_not_exist", event, True)
    check("safety_gate_failure_is_fatal",
          safety_failure["decision"] == "block"
          and safety_failure.get("fatal") is True, safety_failure)

    final = router.resolve_terminal(
        "Stop", {"decision": "block", "reason": "dirty code"},
        [terminal, normal_block], enabled, event)
    check("terminal_overrides_normal_block",
          final["decision"] == "allow"
          and final["flow_status"] == "waiting_for_human"
          and final["diagnostics"] == [{
              "gate": "gate_stage_order", "decision": "block",
              "reason": "dirty code",
          }], final)

    final = router.resolve_terminal(
        "Stop", {"decision": "block"}, [terminal, fatal_block], enabled, event)
    check("fatal_overrides_terminal", final["decision"] == "block", final)

    ask = {
        "gate": "gate_scope_guard", "error": "", "safety_critical": False,
        "result": {"decision": "ask", "reason": "confirm scope"},
    }
    final = router.resolve_terminal(
        "Stop", {"decision": "ask"}, [terminal, ask], enabled, event)
    check("terminal_overrides_ask_with_diagnostic",
          final["decision"] == "allow"
          and final["diagnostics"] == [{
              "gate": "gate_scope_guard", "decision": "ask",
              "reason": "confirm scope",
          }], final)

    original = {"decision": "block", "reason": "original"}
    check("no_terminal_preserves_aggregate_object",
          router.resolve_terminal("Stop", original, [normal_block], enabled, event)
          is original)
    check("disabled_preserves_aggregate_object",
          router.resolve_terminal(
              "Stop", original, [terminal, normal_block],
              {"checkpoint_yield": {"enabled": False}}, event)
          is original)

    duplicate = {
        "gate": "gate_stage_order", "error": "repeat", "safety_critical": True,
        "result": {"decision": "block", "reason": "dirty code"},
    }
    final = router.resolve_terminal(
        "Stop", {"decision": "block"},
        [terminal, normal_block, duplicate], enabled, event)
    check("diagnostics_deduplicate_gate_decision_reason",
          final["diagnostics"] == [{
              "gate": "gate_stage_order", "decision": "block",
              "reason": "dirty code",
          }], final)

    final = router.resolve_terminal(
        "PreToolUse", {"decision": "allow"}, [terminal], enabled, event)
    check("terminal_non_stop_is_fatal",
          final["decision"] == "block" and final.get("fatal") is True, final)

    malformed = {
        **terminal,
        "result": {
            **terminal["result"],
            "checkpoints": [{"slug": "card"}],
        },
    }
    final = router.resolve_terminal(
        "Stop", {"decision": "allow"}, [malformed], enabled, event)
    check("malformed_checkpoint_is_fatal",
          final["decision"] == "block" and final.get("fatal") is True, final)

    router.save_state({"stop:s": 1})
    final = router.resolve_terminal(
        "Stop", {"decision": "block"}, [terminal, normal_block],
        enabled, event)
    router.apply_stop_budget("Stop", final, {"stop_block_budget": 2}, event)
    router.apply_stop_budget("Stop", final, {"stop_block_budget": 2}, event)
    check("terminal_clears_stop_budget",
          "stop:s" not in router.load_state(), router.load_state())

    check("severity_unchanged",
          router.SEVERITY == {"allow": 0, "ask": 1, "block": 2},
          router.SEVERITY)


def test_checkpoint_state_and_lifecycle():
    """Checkpoint latch state is bounded, tolerant, atomic, and session scoped."""
    router = load_hook("router")
    temp = tempfile.mkdtemp(prefix="checkpoint-latch-state-")
    old_logs, old_journal = router.LOGS_DIR, router.JOURNAL_PATH
    old_checkpoint_state = getattr(router, "CHECKPOINT_STATE_PATH", None)
    try:
        router.LOGS_DIR = temp
        router.JOURNAL_PATH = os.path.join(temp, "decisions.jsonl")
        router.CHECKPOINT_STATE_PATH = os.path.join(temp, "checkpoint-state.json")

        error = router.arm_checkpoint({"session_id": "one"}, [CHECKPOINT])
        check("arm_success", error == "" and router.has_checkpoint_latch(
              {"session_id": "one"}), error)
        check("other_session_unlatched", not router.has_checkpoint_latch(
              {"session_id": "two"}))
        check("second_session_arm_success", router.arm_checkpoint(
              {"session_id": "two"}, [CHECKPOINT]) == "")

        prior, error = router.release_checkpoint({"session_id": "one"})
        check("prompt_release", prior and error == ""
              and not router.has_checkpoint_latch({"session_id": "one"}),
              (prior, error))
        check("prompt_release_preserves_other_session",
              router.has_checkpoint_latch({"session_id": "two"}))

        write(temp, "checkpoint-state.json", "{malformed")
        check("malformed_state_is_empty", router.load_checkpoint_state() == {
            "version": 1, "sessions": {}}, router.load_checkpoint_state())

        sessions = {}
        for index in range(51):
            sessions["session-%02d" % index] = {
                "status": "yielded", "created_at": "now",
                "checkpoints": [CHECKPOINT],
            }
        state = router._sanitize_checkpoint_state({
            "version": 1, "sessions": sessions})
        check("checkpoint_sessions_bounded",
              len(state["sessions"]) == 50
              and "session-00" not in state["sessions"], state)

        overlong = {
            "slug": "s" * 600, "approval_stage": "a" * 600,
            "next_stage": "n" * 600, "unmet": ["u" * 600] * 12,
            "command": "c" * 600,
        }
        state = router._sanitize_checkpoint_state({
            "version": 1, "sessions": {
                "x" * 200: {"status": "yielded", "created_at": "t" * 600,
                            "checkpoints": [overlong] * 12},
            }})
        session_id, yielded = next(iter(state["sessions"].items()))
        item = yielded["checkpoints"][0]
        check("checkpoint_strings_truncated",
              len(session_id) == 150 and len(yielded["created_at"]) == 500
              and all(len(item[key]) == 500 for key in (
                  "slug", "approval_stage", "next_stage", "command")), state)
        check("checkpoint_arrays_truncated",
              len(yielded["checkpoints"]) == 8
              and len(item["unmet"]) == 8
              and all(len(value) == 500 for value in item["unmet"]), state)

        enabled = {"checkpoint_yield": {"enabled": True}}
        terminal = {
            "gate": "gate_checkpoint_yield", "error": "",
            "safety_critical": True,
            "result": {"decision": "allow", "terminal_yield": True,
                       "flow_status": "waiting_for_human",
                       "checkpoints": [CHECKPOINT]},
        }
        original_save = router.save_checkpoint_state
        router.save_checkpoint_state = lambda _state: "disk unavailable"
        try:
            final = router.resolve_terminal(
                "Stop", {"decision": "allow"}, [terminal], enabled,
                {"session_id": "write-failure"})
        finally:
            router.save_checkpoint_state = original_save
        check("latch_write_failure_allows_with_diagnostic",
              final["decision"] == "allow"
              and final["diagnostics"][-1] == {
                  "gate": "checkpoint_state", "decision": "allow",
                  "reason": "checkpoint latch persistence failed: disk unavailable",
              }, final)
    finally:
        router.LOGS_DIR, router.JOURNAL_PATH = old_logs, old_journal
        if old_checkpoint_state is not None:
            router.CHECKPOINT_STATE_PATH = old_checkpoint_state
        shutil.rmtree(temp, ignore_errors=True)


def test_checkpoint_effect_boundary():
    """A session latch blocks configured mutators until the next human prompt."""
    router = load_hook("router")
    temp = tempfile.mkdtemp(prefix="checkpoint-latch-effect-")
    old_logs, old_journal = router.LOGS_DIR, router.JOURNAL_PATH
    old_checkpoint_state = getattr(router, "CHECKPOINT_STATE_PATH", None)
    try:
        router.LOGS_DIR = temp
        router.JOURNAL_PATH = os.path.join(temp, "decisions.jsonl")
        router.CHECKPOINT_STATE_PATH = os.path.join(temp, "checkpoint-state.json")
        cfg = {"checkpoint_yield": {"enabled": True}, "routes": [
            {"event": "PreToolUse", "tool_pattern": "^(Bash|Shell)$",
             "effect": "mutating", "gates": []},
            {"event": "PreToolUse", "tool_pattern": "^WriteFile$",
             "effect": "mutating", "gates": []},
            {"event": "PreToolUse", "tool_pattern": "^future_patch_tool$",
             "effect": "mutating", "gates": []},
            {"event": "PreToolUse", "tool_pattern": "^ReadFile$", "gates": []},
            {"event": "PreToolUse", "tool_pattern": "^UnknownEffectTool$",
             "effect": "unknown", "gates": []},
        ]}
        check("bash_is_mutating", router.is_mutating_event(
              cfg, "PreToolUse", "Bash", {"tool_name": "Bash"}))
        check("read_is_not_mutating", not router.is_mutating_event(
              cfg, "PreToolUse", "ReadFile", {"tool_name": "ReadFile"}))
        check("unknown_effect_is_not_mutating", not router.is_mutating_event(
              cfg, "PreToolUse", "UnknownEffectTool",
              {"tool_name": "UnknownEffectTool"}))

        check("effect_arm_success", router.arm_checkpoint(
              {"session_id": "one"}, [CHECKPOINT]) == "")
        for name in ("Bash", "WriteFile", "future_patch_tool"):
            final = router.decide(
                {"session_id": "one", "tool_name": name},
                "PreToolUse", name, cfg)
            check("latched_mutator_blocks::" + name,
                  final["decision"] == "block"
                  and final.get("flow_status") == "waiting_for_human", final)

        final = router.decide(
            {"session_id": "one", "tool_name": "ReadFile"},
            "PreToolUse", "ReadFile", cfg)
        check("latched_read_allows", final["decision"] == "allow", final)
        final = router.decide(
            {"session_id": "one", "tool_name": "UnknownEffectTool"},
            "PreToolUse", "UnknownEffectTool", cfg)
        check("latched_unknown_effect_allows",
              final["decision"] == "allow", final)
        final = router.decide(
            {"session_id": "two", "tool_name": "WriteFile"},
            "PreToolUse", "WriteFile", cfg)
        check("other_session_mutator_routes_normally",
              final["decision"] == "allow", final)

        final = router.decide(
            {"session_id": "one"}, "UserPromptSubmit", "", cfg)
        context = final.get("additionalContext", "")
        check("prompt_releases_with_bounded_context",
              final["decision"] == "allow"
              and "Previous turn yielded" in context
              and CHECKPOINT["command"] in context
              and len(context) <= 900
              and not router.has_checkpoint_latch({"session_id": "one"}), final)
        check("prompt_release_creates_no_approval",
              not os.path.exists(os.path.join(temp, ".gigacode", "approvals")))
    finally:
        router.LOGS_DIR, router.JOURNAL_PATH = old_logs, old_journal
        if old_checkpoint_state is not None:
            router.CHECKPOINT_STATE_PATH = old_checkpoint_state
        shutil.rmtree(temp, ignore_errors=True)


def test_production_config():
    """Production config wires the terminal route and mutation boundary."""
    config_path = os.path.join(HOOKS, "router.config.json")
    with open(config_path, "r", encoding="utf-8") as handle:
        config = json.load(handle)

    check("config_checkpoint_enabled",
          config.get("checkpoint_yield") == {"enabled": True}, config)
    critical = [
        route for route in config["routes"]
        if route.get("event") == "Stop" and route.get("safety_critical")
    ]
    check(
        "config_terminal_critical_route",
        len(critical) == 1
        and critical[0]["gates"] == [
            "gate_integrity", "gate_checkpoint_yield"],
        critical,
    )
    check(
        "config_integrity_runs_once",
        sum(route.get("gates", []).count("gate_integrity")
            for route in config["routes"]) == 1,
        config,
    )

    ordinary = [
        route for route in config["routes"]
        if route.get("event") == "Stop" and not route.get("safety_critical")
    ]
    check(
        "config_ordinary_stop_order",
        len(ordinary) == 1
        and ordinary[0]["gates"] == [
            "validate_development_output", "gate_spec_structure",
            "gate_build", "gate_repro", "gate_verdict",
            "gate_stage_order",
        ],
        ordinary,
    )

    mutating_patterns = {
        "^(Bash|Shell)$",
        "^(Write|WriteFile|Edit|MultiEdit|NotebookEdit)$",
        ("(?i)(?:write|edit|insert|create|replace|delete|append|prepend|"
         "rename|truncate|patch|mkfile|new_file|put_file|move_file|save)"),
    }
    mutating_routes = [
        route for route in config["routes"]
        if route.get("event") == "PreToolUse"
        and route.get("tool_pattern") in mutating_patterns
    ]
    check(
        "config_mutating_routes_have_effect",
        len(mutating_routes) == 7
        and all(route.get("effect") == "mutating"
                for route in mutating_routes),
        mutating_routes,
    )
    prompt_routes = [
        route for route in config["routes"]
        if route.get("event") == "UserPromptSubmit"
    ]
    check(
        "config_prompt_route_is_not_mutating",
        len(prompt_routes) == 1 and "effect" not in prompt_routes[0],
        prompt_routes,
    )


def test_production_end_to_end():
    """Production routes yield, quiesce, release, and honor confirmation."""
    hooks_root, router = make_hooks_copy()
    fixture_root = make_e2e_fixture()
    try:
        stop_payload = {
            "session_id": "e2e",
            "last_assistant_message": "Waiting for intake approval.",
        }
        proposal_write = {
            "session_id": "e2e",
            "tool_name": "WriteFile",
            "tool_input": {
                "file_path": "openspec/changes/card/proposal.md",
            },
        }
        contract_write = {
            "session_id": "e2e",
            "tool_name": "WriteFile",
            "tool_input": {
                "file_path": "docs/development/card/contract.json",
            },
        }
        read_payload = {
            "session_id": "e2e",
            "tool_name": "ReadFile",
            "tool_input": {
                "file_path": "openspec/changes/card/proposal.md",
            },
        }
        correction_prompt = {
            "session_id": "e2e",
            "prompt": "Revise intake before approval.",
        }

        stop = run_router(router, "Stop", stop_payload, fixture_root)
        check(
            "e2e_stop_terminal_allow",
            stop["decision"] == "allow"
            and stop["flow_status"] == "waiting_for_human"
            and bool(stop.get("diagnostics")),
            stop,
        )
        journal_path = os.path.join(hooks_root, "logs", "decisions.jsonl")
        with open(journal_path, "r", encoding="utf-8") as handle:
            stop_gates = [
                record["gate"]
                for record in (json.loads(line) for line in handle)
                if record.get("kind") == "gate"
                and record.get("event") == "Stop"
            ]
        check(
            "e2e_all_stop_gates_run",
            stop_gates == [
                "gate_integrity", "gate_checkpoint_yield",
                "validate_development_output", "gate_spec_structure",
                "gate_build", "gate_repro", "gate_verdict",
                "gate_stage_order",
            ],
            stop_gates,
        )
        mutation = run_router(
            router, "PreToolUse", proposal_write, fixture_root)
        check("e2e_latched_mutation_denied",
              mutation["decision"] == "block", mutation)
        read = run_router(router, "PreToolUse", read_payload, fixture_root)
        check("e2e_latched_read_allowed", read["decision"] == "allow", read)

        run_router(router, "UserPromptSubmit", correction_prompt, fixture_root)
        check(
            "e2e_prompt_releases_intake_edit",
            run_router(router, "PreToolUse", proposal_write,
                       fixture_root)["decision"] == "allow",
        )
        check(
            "e2e_prompt_does_not_open_contract",
            run_router(router, "PreToolUse", contract_write,
                       fixture_root)["decision"] == "block",
        )

        env = dict(os.environ)
        env["GIGACODE_ROOT"] = fixture_root
        confirm = os.path.join(hooks_root, "hooks", "confirm.py")
        proc = subprocess.run(
            [sys.executable, confirm, "intake", "card"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            timeout=30,
        )
        check("e2e_confirm_succeeds", proc.returncode == 0,
              proc.stderr.decode("utf-8", errors="replace"))
        check(
            "e2e_contract_after_approval",
            run_router(router, "PreToolUse", contract_write,
                       fixture_root)["decision"] == "allow",
        )

        write(
            fixture_root,
            "openspec/changes/card/proposal.md",
            "# Proposal\n\n## Why\nNeed a checkpoint.\n\n"
            "## What Changes\n",
        )
        incomplete = run_router(router, "Stop", stop_payload, fixture_root)
        check("e2e_incomplete_stop_blocks",
              incomplete["decision"] == "block", incomplete)
        check("e2e_incomplete_stop_not_waiting",
              incomplete.get("flow_status") != "waiting_for_human", incomplete)
    finally:
        shutil.rmtree(fixture_root, ignore_errors=True)
        shutil.rmtree(hooks_root, ignore_errors=True)


def test_production_fatal_precedence_end_to_end():
    """A real integrity fatal outranks a real checkpoint candidate."""
    hooks_root, router = make_hooks_copy()
    fixture_root = make_e2e_fixture()
    try:
        env = dict(os.environ)
        env["GIGACODE_ROOT"] = fixture_root
        integrity = os.path.join(hooks_root, "hooks", "integrity.py")
        generated = subprocess.run(
            [sys.executable, integrity, "generate"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            timeout=30,
        )
        manifest_path = os.path.join(
            fixture_root, ".gigacode", "integrity.manifest")
        check(
            "e2e_fatal_fixture_manifest_generated",
            generated.returncode == 0 and os.path.exists(manifest_path),
            generated.stderr.decode("utf-8", errors="replace"),
        )

        candidate = run_router(
            router,
            "Stop",
            {
                "session_id": "fatal-candidate",
                "last_assistant_message": "Waiting for intake approval.",
            },
            fixture_root,
        )
        check(
            "e2e_fatal_fixture_has_checkpoint_candidate",
            candidate["decision"] == "allow"
            and candidate.get("terminal_yield") is True
            and candidate.get("flow_status") == "waiting_for_human",
            candidate,
        )

        checkpoint_state = os.path.join(
            hooks_root, "logs", "checkpoint-state.json")
        os.remove(checkpoint_state)
        stages_path = os.path.join(
            fixture_root, ".gigacode", "stages.json")
        with open(stages_path, "a", encoding="utf-8") as handle:
            handle.write("\n")

        fatal_session = "fatal-e2e"
        fatal = run_router(
            router,
            "Stop",
            {
                "session_id": fatal_session,
                "last_assistant_message": "Waiting for intake approval.",
            },
            fixture_root,
        )
        journal_path = os.path.join(hooks_root, "logs", "decisions.jsonl")
        with open(journal_path, "r", encoding="utf-8") as handle:
            fatal_stop_gates = [
                record["gate"]
                for record in (json.loads(line) for line in handle)
                if record.get("kind") == "gate"
                and record.get("event") == "Stop"
                and record.get("session_id") == fatal_session
            ]
        check(
            "e2e_fatal_all_stop_gates_run",
            fatal_stop_gates == [
                "gate_integrity", "gate_checkpoint_yield",
                "validate_development_output", "gate_spec_structure",
                "gate_build", "gate_repro", "gate_verdict",
                "gate_stage_order",
            ],
            fatal_stop_gates,
        )
        check(
            "e2e_integrity_fatal_overrides_checkpoint",
            fatal["decision"] == "block"
            and fatal.get("terminal_yield") is not True
            and fatal.get("flow_status") != "waiting_for_human",
            fatal,
        )
        check(
            "e2e_integrity_fatal_names_violation",
            "integrity violation" in fatal.get("reason", "").lower()
            and "modified: stages.json" in fatal.get("reason", ""),
            fatal,
        )
        check(
            "e2e_integrity_fatal_does_not_arm_checkpoint",
            not os.path.exists(checkpoint_state),
            checkpoint_state,
        )
    finally:
        shutil.rmtree(fixture_root, ignore_errors=True)
        shutil.rmtree(hooks_root, ignore_errors=True)


def test_disabled_feature_compatibility():
    """Disabling checkpoint yield preserves the legacy Stop aggregate."""
    hooks_root, router = make_hooks_copy()
    fixture_root = make_e2e_fixture()
    try:
        config_path = os.path.join(hooks_root, "hooks", "router.config.json")
        with open(config_path, "r", encoding="utf-8") as handle:
            config = json.load(handle)
        config["checkpoint_yield"]["enabled"] = False
        with open(config_path, "w", encoding="utf-8", newline="") as handle:
            json.dump(config, handle)

        stop = run_router(
            router,
            "Stop",
            {
                "session_id": "disabled-e2e",
                "last_assistant_message": "Waiting for intake approval.",
            },
            fixture_root,
        )
        check("disabled_e2e_keeps_legacy_block",
              stop["decision"] == "block", stop)
        state_path = os.path.join(
            hooks_root, "logs", "checkpoint-state.json")
        check("disabled_e2e_does_not_arm_latch",
              not os.path.exists(state_path), state_path)
    finally:
        shutil.rmtree(fixture_root, ignore_errors=True)
        shutil.rmtree(hooks_root, ignore_errors=True)


if __name__ == "__main__":
    test_readiness_and_confirm_parity()
    test_checkpoint_classifier()
    test_router_terminal_precedence()
    test_checkpoint_state_and_lifecycle()
    test_checkpoint_effect_boundary()
    test_production_config()
    test_production_end_to_end()
    test_production_fatal_precedence_end_to_end()
    test_disabled_feature_compatibility()
    print("PASS %d checks" % PASSED)

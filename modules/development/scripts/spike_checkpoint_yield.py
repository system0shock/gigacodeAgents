#!/usr/bin/env python3
"""Isolated experiment for yielding at a human-owned intake checkpoint.

The script copies the real development hooks into a temporary installation and
points them at a temporary Git repository. Production hooks and real flow
artifacts are never modified.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS_DIR = os.path.join(ROOT, ".gigacode", "hooks")
SLUG = "mock-checkpoint"

STAGES = {
    "version": 1,
    "intake_required": {"feature": []},
    "contract_required": ["scope_globs", "modules"],
    "stages": [
        {
            "id": "intake",
            "order": 0,
            "writes": [
                "docs/development/*/intake.json",
                "openspec/changes/*/proposal.md",
            ],
            "entry_requires": [],
        },
        {
            "id": "contract",
            "order": 1,
            "writes": ["docs/development/*/contract.json"],
            "entry_requires": [
                {"type": "intake_complete"},
                {"type": "approval", "stage": "intake"},
            ],
        },
    ],
}

ROUTES = [
    {
        "event": "PreToolUse",
        "tool_pattern": "^WriteFile$",
        "gates": ["gate_stage_order"],
        "safety_critical": True,
    },
    {"event": "Stop", "gates": ["gate_stage_order"]},
]

INTAKE = {"task_type": "feature"}
PROPOSAL = (
    "# Proposal\n\n"
    "## Why\nNeed a mock checkpoint.\n\n"
    "## What Changes\nTest terminal yielding.\n"
)

CHECKPOINT_GATE = r'''#!/usr/bin/env python3
"""Temporary spike-only classifier for a human-owned checkpoint."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _stage


def run(event):
    if event.get("hook_event_name") != "Stop":
        return {"decision": "allow"}
    try:
        doc = _stage.load_doc()
        cfg = _stage.cfg_from_doc(doc)
        contract = next(
            stage for stage in doc["stages"] if stage.get("id") == "contract"
        )
        for slug in sorted(_stage.active_slugs()):
            outcomes = [
                (pred, *_stage.predicate_holds(pred, slug, cfg))
                for pred in _stage.stage_entry_requires(contract, slug)
            ]
            agent_unmet = [
                label
                for pred, ok, label in outcomes
                if not ok and pred.get("type") != "approval"
            ]
            human_unmet = [
                label
                for pred, ok, label in outcomes
                if not ok and pred.get("type") == "approval"
            ]
            if not agent_unmet and human_unmet:
                return {
                    "decision": "allow",
                    "terminal_yield": True,
                    "flow_status": "waiting_for_human",
                    "slug": slug,
                    "checkpoint": human_unmet,
                }
    except (OSError, ValueError, StopIteration):
        pass
    return {"decision": "allow"}
'''

ROUTER_AGGREGATION_NEEDLE = '''    final = aggregate(results)
    final = apply_stop_budget(event_name, final, config, event)
'''

ROUTER_AGGREGATION_OVERLAY = '''    final = aggregate(results)
    if event_name == "Stop":
        terminal = next(
            (result for result in results if result.get("terminal_yield")), None
        )
        if terminal:
            final["diagnostics"] = [
                result["reason"]
                for result in results
                if result.get("decision") == "block" and result.get("reason")
            ]
            final["decision"] = "allow"
            for key in ("flow_status", "slug", "checkpoint"):
                final[key] = terminal[key]
    final = apply_stop_budget(event_name, final, config, event)
'''


def write_text(root, relative_path, content):
    target = os.path.join(root, *relative_path.split("/"))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="") as handle:
        handle.write(content)


def write_json(root, relative_path, content):
    write_text(root, relative_path, json.dumps(content, ensure_ascii=False))


def check(name, condition, detail=""):
    if not condition:
        raise SystemExit("FAIL %s: %s" % (name, detail))
    print("ok: " + name)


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
        raise SystemExit(
            "router exited %d: %s"
            % (proc.returncode, proc.stderr.decode("utf-8", errors="replace"))
        )
    return json.loads(proc.stdout.decode("utf-8"))


def make_fixture():
    fixture = tempfile.mkdtemp(prefix="checkpoint-yield-fixture-")
    write_json(fixture, ".gigacode/stages.json", STAGES)
    write_json(fixture, "docs/development/%s/intake.json" % SLUG, INTAKE)
    write_text(fixture, "openspec/changes/%s/proposal.md" % SLUG, PROPOSAL)
    write_text(fixture, "src/App.kt", "class App\n")
    subprocess.run(
        ["git", "init", "-q"],
        cwd=fixture,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return fixture


def make_hooks_copy():
    temp_root = tempfile.mkdtemp(prefix="checkpoint-yield-hooks-")
    copied = os.path.join(temp_root, "hooks")
    shutil.copytree(HOOKS_DIR, copied)
    with open(os.path.join(copied, "router.config.json"), "w", encoding="utf-8") as handle:
        json.dump(
            {"version": 1, "stop_block_budget": 2, "routes": ROUTES},
            handle,
        )
    return temp_root, os.path.join(copied, "router.py")


def install_experimental_overlay(hooks_root):
    copied = os.path.join(hooks_root, "hooks")
    gate_path = os.path.join(copied, "gates", "gate_checkpoint_yield.py")
    with open(gate_path, "w", encoding="utf-8", newline="") as handle:
        handle.write(CHECKPOINT_GATE)

    config_path = os.path.join(copied, "router.config.json")
    with open(config_path, "r", encoding="utf-8") as handle:
        config = json.load(handle)
    stop_route = next(route for route in config["routes"] if route["event"] == "Stop")
    stop_route["gates"].append("gate_checkpoint_yield")
    with open(config_path, "w", encoding="utf-8") as handle:
        json.dump(config, handle)

    router_path = os.path.join(copied, "router.py")
    with open(router_path, "r", encoding="utf-8") as handle:
        source = handle.read()
    if source.count(ROUTER_AGGREGATION_NEEDLE) != 1:
        raise SystemExit("FAIL overlay: router aggregation seam changed")
    source = source.replace(
        ROUTER_AGGREGATION_NEEDLE, ROUTER_AGGREGATION_OVERLAY, 1
    )
    with open(router_path, "w", encoding="utf-8", newline="") as handle:
        handle.write(source)


def confirm_intake(hooks_root, fixture_root):
    env = dict(os.environ)
    env["GIGACODE_ROOT"] = fixture_root
    confirm = os.path.join(hooks_root, "hooks", "confirm.py")
    proc = subprocess.run(
        [sys.executable, confirm, "intake", SLUG],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        timeout=30,
    )
    if proc.returncode != 0:
        raise SystemExit(
            "confirm exited %d: %s"
            % (proc.returncode, proc.stderr.decode("utf-8", errors="replace"))
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline-only", action="store_true")
    args = parser.parse_args()

    fixture = make_fixture()
    hooks_root, router = make_hooks_copy()
    try:
        stop_payload = {
            "session_id": "checkpoint-yield-spike",
            "last_assistant_message": "Intake is ready; waiting for human approval.",
        }
        contract_payload = {
            "session_id": "checkpoint-yield-spike",
            "tool_name": "WriteFile",
            "tool_input": {
                "file_path": "docs/development/%s/contract.json" % SLUG
            },
        }
        baseline_stop = run_router(router, "Stop", stop_payload, fixture)
        contract_before = run_router(
            router, "PreToolUse", contract_payload, fixture
        )

        check("baseline_stop=block", baseline_stop.get("decision") == "block", baseline_stop)
        check(
            "contract_before_approval=block",
            contract_before.get("decision") == "block",
            contract_before,
        )

        if args.baseline_only:
            print(
                json.dumps(
                    {
                        "baseline_stop": baseline_stop["decision"],
                        "contract_before_approval": contract_before["decision"],
                    },
                    sort_keys=True,
                )
            )
            return

        install_experimental_overlay(hooks_root)

        experimental_first = run_router(router, "Stop", stop_payload, fixture)
        experimental_second = run_router(router, "Stop", stop_payload, fixture)
        contract_still_blocked = run_router(
            router, "PreToolUse", contract_payload, fixture
        )

        for label, result in (
            ("experimental_first", experimental_first),
            ("experimental_second", experimental_second),
        ):
            check(label + "=allow", result.get("decision") == "allow", result)
            check(
                label + "=waiting_for_human",
                result.get("flow_status") == "waiting_for_human",
                result,
            )
            check(
                label + "=approval:intake",
                result.get("checkpoint") == ["approval:intake"],
                result,
            )
            check(label + "_keeps_diagnostics", bool(result.get("diagnostics")), result)
            check(label + "_never_asks", result.get("decision") != "ask", result)

        check(
            "contract_still_blocked_before_approval",
            contract_still_blocked.get("decision") == "block",
            contract_still_blocked,
        )

        confirm_intake(hooks_root, fixture)
        contract_after = run_router(router, "PreToolUse", contract_payload, fixture)
        check(
            "contract_after_approval=allow",
            contract_after.get("decision") == "allow",
            contract_after,
        )

        incomplete_fixture = make_fixture()
        try:
            write_text(
                incomplete_fixture,
                "openspec/changes/%s/proposal.md" % SLUG,
                "# Proposal\n\n## Why\nNeed a mock checkpoint.\n\n"
                "## What Changes\n",
            )
            incomplete_stop = run_router(
                router, "Stop", stop_payload, incomplete_fixture
            )
            check(
                "incomplete_intake_stop=block",
                incomplete_stop.get("decision") == "block",
                incomplete_stop,
            )
            check(
                "incomplete_intake_not_waiting",
                incomplete_stop.get("flow_status") != "waiting_for_human",
                incomplete_stop,
            )
        finally:
            shutil.rmtree(incomplete_fixture, ignore_errors=True)

        print(
            json.dumps(
                {
                    "baseline_stop": baseline_stop["decision"],
                    "experimental_stop": experimental_first["decision"],
                    "contract_before_approval": contract_still_blocked["decision"],
                    "contract_after_approval": contract_after["decision"],
                    "incomplete_intake_stop": incomplete_stop["decision"],
                },
                sort_keys=True,
            )
        )
    finally:
        shutil.rmtree(fixture, ignore_errors=True)
        shutil.rmtree(hooks_root, ignore_errors=True)


if __name__ == "__main__":
    main()

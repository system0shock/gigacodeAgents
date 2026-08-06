#!/usr/bin/env python3
"""Offline unit tests for gate_stage_order. Run from the repo root:
    python scripts/test_stage_order.py

The gate is loaded in-process; each test builds a throwaway template root in a
temp dir and points _lib.root() at it via the GIGACODE_ROOT env override (same
pattern as test_gates.py). The gate reads root() at call time, so no reload is
needed between scenarios."""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATES_DIR = os.path.join(ROOT, ".gigacode", "hooks", "gates")
HOOKS_DIR = os.path.join(ROOT, ".gigacode", "hooks")
PASSED = 0


def load_gate(name):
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


# Task 2: mirrors _stage.APPROVAL_ARTIFACTS -- the candidate paths a stage's
# approval marker MAY bind to. Fixture helpers hash whichever of these exist
# on disk at fixture-build time into a sha256_map, matching write_approval's
# real behavior (a candidate is bound iff present; not every candidate is
# required -- see _stage.approval_required for the flow-aware subset).
_APPROVAL_CANDIDATES = {
    "intake": ["docs/development/%s/intake.json",
               "openspec/changes/%s/proposal.md"],
    # tasks.md is presence-only (unbound/unfrozen): the implement loop must
    # edit its checkboxes, so it is NOT a hash-bound candidate. contract.json +
    # design.md stay bound.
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


# Full predicate matrix — exercises every entry_requires type. The LIVE
# stages.json defers plan->contract (WI-7); this fixture keeps it so the
# predicate engine is proven end-to-end regardless of the shipped config.
FULL_STAGES = {
    "version": 1,
    "stages": [
        {"id": "intake", "order": 0,
         "writes": ["docs/development/*/intake.json"], "entry_requires": []},
        {"id": "contract", "order": 1,
         "writes": ["docs/development/*/contract.json"],
         "entry_requires": [{"type": "approval", "stage": "intake"}]},
        {"id": "plan", "order": 2,
         "writes": ["openspec/changes/*/proposal.md",
                    "openspec/changes/*/design.md",
                    "openspec/changes/*/tasks.md"],
         "entry_requires": [{"type": "file_exists",
                             "artifact": "docs/development/<slug>/contract.json"}]},
        {"id": "verify", "order": 3,
         "writes": ["docs/development/*/verdict.json"],
         "entry_requires": [{"type": "file_exists",
                             "artifact": "openspec/changes/<slug>/tasks.md"}]},
        {"id": "delivery", "order": 4,
         "writes": ["docs/development/*/pr-summary.md"],
         "entry_requires": [{"type": "verdict_pass",
                             "artifact": "docs/development/<slug>/verdict.json"}]},
    ],
}


def make_root(stages_obj, files=None, approvals=None):
    """Temp template root with .gigacode/stages.json, optional artifact files
    (path -> content) and approval markers (list of (stage, slug))."""
    tmp = tempfile.mkdtemp(prefix="stageorder-test-")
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


def ev(path, tool="Edit"):
    return {"hook_event_name": "PreToolUse", "tool_name": tool,
            "tool_input": {"file_path": path}}


def decide(gate, path, **kw):
    with root_at(make_root(**kw)):
        return gate.run(ev(path))["decision"]


def decide_full(gate, path, **kw):
    with root_at(make_root(**kw)):
        return gate.run(ev(path))


# WI-20/ADR-7: intake_complete predicate — empty required fields derive the questions.
INTAKE_STAGES = {
    "version": 1,
    "intake_required": {
        "feature": ["scope_intent", "acceptance", "understanding"],
        "bug": ["repro", "expected", "actual", "severity", "understanding"],
    },
    "stages": [
        {"id": "intake", "order": 0,
         "writes": ["docs/development/*/intake.json"], "entry_requires": []},
        {"id": "contract", "order": 1,
         "writes": ["docs/development/*/contract.json"],
         "entry_requires": [{"type": "intake_complete"},
                            {"type": "approval", "stage": "intake"}]},
    ],
}
FULL_FEATURE = {"task_type": "feature", "scope_intent": "block card on fraud",
                "acceptance": ["status -> BLOCKED"], "understanding": "restate ..."}
FULL_BUG = {"task_type": "bug", "repro": "POST /x 500", "expected": "200",
            "actual": "500", "severity": "high", "understanding": "restate ...",
            "behavior_change": False}


def _intake_file(slug, obj):
    return {"docs/development/%s/intake.json" % slug: json.dumps(obj)}


# Med-3 regression fix: intake_required.feature = [] (Task 1) moved the
# understanding checkpoint's prose into proposal.md, but nothing validated
# that prose -- an empty proposal.md passed intake unchecked. proposal.md
# with substantive ## Why / ## What Changes sections, for fixtures that
# need intake_complete to hold for a feature slug.
PROPOSAL_OK = ("# Proposal\n\n## Why\nFraud slips through on checkout.\n\n"
               "## What Changes\nBlock the card before capture.\n")


def _proposal_file(slug, text):
    return {"openspec/changes/%s/proposal.md" % slug: text}


# WI-7/ADR-2: contract_complete predicate + plan<-contract re-enable.
CONTRACT_STAGES = {
    "version": 1,
    "contract_required": ["scope_globs", "modules"],
    "stages": [
        {"id": "contract", "order": 0,
         "writes": ["docs/development/*/contract.json"], "entry_requires": []},
        {"id": "plan", "order": 1,
         "writes": ["openspec/changes/*/proposal.md"],
         "entry_requires": [{"type": "contract_complete"},
                            {"type": "approval", "stage": "contract"}]},
    ],
}
FULL_CONTRACT = {"feature": "card", "status": "active",
                 "scope_globs": ["src/cards/**"], "modules": ["cards"],
                 "tests": [], "overshoots": []}


def _contract_file(slug, obj):
    return {"docs/development/%s/contract.json" % slug: json.dumps(obj)}


def test_contract_complete():
    g = load_gate("gate_stage_order")
    proposal = "openspec/changes/card/proposal.md"

    # complete contract + approval:contract -> plan allowed
    check("contract_complete_plan_allow",
          decide(g, proposal, stages_obj=CONTRACT_STAGES,
                 files=_contract_file("card", FULL_CONTRACT),
                 approvals=[("contract", "card")]) == "allow")

    # contract.json absent -> block
    check("contract_absent_plan_block",
          decide(g, proposal, stages_obj=CONTRACT_STAGES,
                 approvals=[("contract", "card")]) == "block")

    # missing a required contract field (scope_globs) -> block, named
    no_scope = {k: v for k, v in FULL_CONTRACT.items() if k != "scope_globs"}
    res = decide_full(g, proposal, stages_obj=CONTRACT_STAGES,
                      files=_contract_file("card", no_scope),
                      approvals=[("contract", "card")])
    check("contract_missing_scope_block", res["decision"] == "block", res)
    check("contract_missing_scope_named", "scope_globs" in res.get("reason", ""), res)

    # empty modules list counts as missing -> block
    empty_mods = dict(FULL_CONTRACT, modules=[])
    check("contract_empty_modules_block",
          decide(g, proposal, stages_obj=CONTRACT_STAGES,
                 files=_contract_file("card", empty_mods),
                 approvals=[("contract", "card")]) == "block")

    # complete contract but NO approval:contract -> block (the human scope-freeze)
    check("contract_complete_no_approval_block",
          decide(g, proposal, stages_obj=CONTRACT_STAGES,
                 files=_contract_file("card", FULL_CONTRACT)) == "block")

    # writing the contract artifact itself (contract stage) is unblocked
    check("contract_write_itself_allow",
          decide(g, "docs/development/card/contract.json",
                 stages_obj=CONTRACT_STAGES) == "allow")


def test_intake_complete():
    g = load_gate("gate_stage_order")
    contract = "docs/development/card/contract.json"

    # complete feature intake + approval -> allow (proposal.md substance
    # required alongside intake.json's required fields, see Med-3 checks below)
    check("intake_feature_complete_allow",
          decide(g, contract, stages_obj=INTAKE_STAGES,
                 files=dict(_intake_file("card", FULL_FEATURE),
                            **_proposal_file("card", PROPOSAL_OK)),
                 approvals=[("intake", "card")]) == "allow")

    # complete bug intake + approval -> allow
    check("intake_bug_complete_allow",
          decide(g, contract, stages_obj=INTAKE_STAGES,
                 files=_intake_file("card", FULL_BUG),
                 approvals=[("intake", "card")]) == "allow")

    # missing a required field -> block, and the missing field is NAMED (the question)
    no_acc = {k: v for k, v in FULL_FEATURE.items() if k != "acceptance"}
    res = decide_full(g, contract, stages_obj=INTAKE_STAGES,
                      files=_intake_file("card", no_acc), approvals=[("intake", "card")])
    check("intake_missing_field_block", res["decision"] == "block", res)
    check("intake_missing_field_named", "acceptance" in res.get("reason", ""), res)

    # empty list / whitespace-only count as MISSING
    empty_acc = dict(FULL_FEATURE, acceptance=[])
    check("intake_empty_list_block",
          decide(g, contract, stages_obj=INTAKE_STAGES,
                 files=_intake_file("card", empty_acc),
                 approvals=[("intake", "card")]) == "block")
    blank_under = dict(FULL_FEATURE, understanding="   ")
    check("intake_blank_string_block",
          decide(g, contract, stages_obj=INTAKE_STAGES,
                 files=_intake_file("card", blank_under),
                 approvals=[("intake", "card")]) == "block")

    # bug missing severity -> block (per-task_type required set)
    no_sev = {k: v for k, v in FULL_BUG.items() if k != "severity"}
    check("intake_bug_missing_severity_block",
          decide(g, contract, stages_obj=INTAKE_STAGES,
                 files=_intake_file("card", no_sev),
                 approvals=[("intake", "card")]) == "block")

    # intake.json absent entirely -> block
    check("intake_absent_block",
          decide(g, contract, stages_obj=INTAKE_STAGES,
                 approvals=[("intake", "card")]) == "block")

    # unknown / missing task_type -> block (fail-closed: cannot derive required set)
    check("intake_unknown_tasktype_block",
          decide(g, contract, stages_obj=INTAKE_STAGES,
                 files=_intake_file("card", {"task_type": "chore", "scope_intent": "x"}),
                 approvals=[("intake", "card")]) == "block")

    # complete intake but NO approval -> still block (the approval predicate);
    # a complete intake does not let the agent skip the human understanding ack
    check("intake_complete_no_approval_block",
          decide(g, contract, stages_obj=INTAKE_STAGES,
                 files=dict(_intake_file("card", FULL_FEATURE),
                            **_proposal_file("card", PROPOSAL_OK))) == "block")

    # Med-3: feature intake.json fields complete, but proposal.md exists with
    # only a heading -- empty Why/What Changes -> block, reason names both
    empty_proposal = "# Proposal\n\n## Why\n\n## What Changes\n"
    res = decide_full(g, contract, stages_obj=INTAKE_STAGES,
                      files=dict(_intake_file("card", FULL_FEATURE),
                                 **_proposal_file("card", empty_proposal)),
                      approvals=[("intake", "card")])
    check("intake_complete_feature_requires_proposal_substance",
          res["decision"] == "block", res)
    check("intake_complete_feature_requires_proposal_substance_named",
          "Why" in res.get("reason", "") and "What Changes" in res.get("reason", ""),
          res)

    # Med-3: proposal.md with real Why/What Changes content -> allow
    check("intake_complete_feature_ok_with_substance",
          decide(g, contract, stages_obj=INTAKE_STAGES,
                 files=dict(_intake_file("card", FULL_FEATURE),
                            **_proposal_file("card", PROPOSAL_OK)),
                 approvals=[("intake", "card")]) == "allow")

    # Med-3: proposal.md absent entirely for a feature slug -> block
    check("intake_complete_feature_no_proposal_fails",
          decide(g, contract, stages_obj=INTAKE_STAGES,
                 files=_intake_file("card", FULL_FEATURE),
                 approvals=[("intake", "card")]) == "block")

    # Med-3 regression lock: bug has no proposal.md at all -- intake_complete
    # must stay True for bug (its intake_required is triage fields, not prose;
    # the substance check is feature-only, this branch is NOT touched)
    check("intake_complete_bug_unchanged",
          decide(g, contract, stages_obj=INTAKE_STAGES,
                 files=_intake_file("card", FULL_BUG),
                 approvals=[("intake", "card")]) == "allow")


def test_frozen_after():
    """WI-8/P6: once a contract is approved its artifact is frozen — the agent
    cannot edit it (amend goes through a fresh re-approval), so it cannot widen
    scope past gate_scope_guard after the human froze it."""
    g = load_gate("gate_stage_order")
    frozen = {"version": 1,
              "frozen_after": [{"glob": "docs/development/*/contract.json",
                                "approval": "contract"}],
              "stages": [{"id": "contract", "order": 0,
                          "writes": ["docs/development/*/contract.json"],
                          "entry_requires": []}]}
    contract = "docs/development/card/contract.json"
    check("contract_writable_before_approval",
          decide(g, contract, stages_obj=frozen) == "allow")
    # P2.1: the approval marker binds to the artifact's sha256, so a REAL
    # contract.json must exist for the marker to be valid (unrealistic to
    # approve an artifact that was never written -> write_approval itself
    # would refuse it; the fixture must mirror that).
    check("contract_frozen_after_approval",
          decide(g, contract, stages_obj=frozen,
                 files={"docs/development/card/contract.json": "{}"},
                 approvals=[("contract", "card")]) == "block")
    # freeze is per-slug: another task's contract approval does not freeze this one
    check("contract_freeze_per_slug",
          decide(g, contract, stages_obj=frozen,
                 approvals=[("contract", "other")]) == "allow")


def test_machine_owned():
    """WI-11/P6: an agent file-tool write to a machine-owned artifact (verdict.json)
    is blocked — it is produced by gate_verdict in the router process, so the agent
    cannot self-grant result:pass."""
    g = load_gate("gate_stage_order")
    mo = {"version": 1,
          "machine_owned": ["docs/development/*/verdict.json"],
          "stages": [{"id": "delivery", "order": 0,
                      "writes": ["docs/development/*/pr-summary.md"],
                      "entry_requires": []}]}
    check("verdict_agent_write_block",
          decide(g, "docs/development/card/verdict.json", stages_obj=mo) == "block")
    # a non-machine-owned path under the same tree is unaffected
    check("journal_not_machine_owned",
          decide(g, "docs/development/card/journal.md", stages_obj=mo) == "allow")
    # machine_owned blocks via any write tool form
    with root_at(make_root(stages_obj=mo)):
        ev2 = {"hook_event_name": "PreToolUse", "tool_name": "Write",
               "tool_input": {"file_path": "docs/development/card/verdict.json"}}
        check("verdict_machine_owned_any_tool", g.run(ev2)["decision"] == "block")


def test_matrix():
    g = load_gate("gate_stage_order")

    # 1. intake write, no requires -> allow
    check("intake_no_requires_allow",
          decide(g, "docs/development/card/intake.json", stages_obj=FULL_STAGES)
          == "allow")

    # 2. contract without approval:intake -> block
    check("contract_no_approval_block",
          decide(g, "docs/development/card/contract.json", stages_obj=FULL_STAGES)
          == "block")

    # 3. contract with approvals/<slug>/intake.ok -> allow
    check("contract_with_approval_allow",
          decide(g, "docs/development/card/contract.json", stages_obj=FULL_STAGES,
                 files={"docs/development/card/intake.json": "{}"},
                 approvals=[("intake", "card")]) == "allow")

    # 4. plan without contract.json -> block (full-matrix fixture)
    check("plan_no_contract_block",
          decide(g, "openspec/changes/card/proposal.md", stages_obj=FULL_STAGES)
          == "block")

    # 5. plan with contract.json -> allow
    check("plan_with_contract_allow",
          decide(g, "openspec/changes/card/proposal.md", stages_obj=FULL_STAGES,
                 files={"docs/development/card/contract.json": "{}"}) == "allow")

    # 6. verify without openspec/changes/<slug>/tasks.md -> block
    check("verify_no_tasks_block",
          decide(g, "docs/development/card/verdict.json", stages_obj=FULL_STAGES)
          == "block")

    # 6b. verify with tasks.md -> allow
    check("verify_with_tasks_allow",
          decide(g, "docs/development/card/verdict.json", stages_obj=FULL_STAGES,
                 files={"openspec/changes/card/tasks.md": "# tasks"}) == "allow")

    # 7. delivery with verdict result=fail -> block
    check("delivery_verdict_fail_block",
          decide(g, "docs/development/card/pr-summary.md", stages_obj=FULL_STAGES,
                 files={"docs/development/card/verdict.json":
                        json.dumps({"result": "fail"})}) == "block")

    # 8. delivery with a VALID pass verdict -> allow. Valid = result:pass AND a
    #    fresh, non-empty tree whose stored hashes still match the code on disk
    #    (P2.3 freshness). An empty tree is NOT a valid pass since the empty-tree
    #    guard (9aacf8d) — see delivery_empty_tree_block below.
    _code = "class App {}\n"
    _digest = hashlib.sha256(_code.encode("utf-8")).hexdigest()
    check("delivery_verdict_pass_allow",
          decide(g, "docs/development/card/pr-summary.md", stages_obj=FULL_STAGES,
                 files={"src/main/java/App.java": _code,
                        "docs/development/card/verdict.json":
                        json.dumps({"result": "pass",
                                    "tree": {"src/main/java/App.java": _digest}})})
          == "allow")

    # 8a. delivery with an empty-tree pass verdict -> block (a verdict that binds
    #     no code cannot self-grant delivery; guard 9aacf8d / _stage empty-tree).
    check("delivery_empty_tree_block",
          decide(g, "docs/development/card/pr-summary.md", stages_obj=FULL_STAGES,
                 files={"docs/development/card/verdict.json":
                        json.dumps({"result": "pass", "tree": {}})}) == "block")

    # 8b. delivery with missing/corrupt verdict.json -> block (not crash)
    check("delivery_missing_verdict_block",
          decide(g, "docs/development/card/pr-summary.md", stages_obj=FULL_STAGES)
          == "block")

    # 9. write to an early stage after later stages exist -> allow (fix-up upward)
    check("early_stage_fixup_allow",
          decide(g, "docs/development/card/intake.json", stages_obj=FULL_STAGES,
                 files={"docs/development/card/pr-summary.md": "done"}) == "allow")

    # 10. ungoverned path (journal / notes / source) -> allow
    check("journal_path_allow",
          decide(g, "docs/development/card/journal.md", stages_obj=FULL_STAGES)
          == "allow")
    check("source_path_allow",
          decide(g, "src/cards/CardService.kt", stages_obj=FULL_STAGES) == "allow")

    # 11. broken stages.json, path inside flow tree -> block (fail-closed)
    check("broken_stages_in_tree_block",
          decide(g, "docs/development/card/contract.json", stages_obj="{ not json")
          == "block")

    # 12. broken stages.json, path outside flow tree -> allow (must not brick)
    check("broken_stages_out_of_tree_allow",
          decide(g, "src/cards/CardService.kt", stages_obj="{ not json") == "allow")

    # 13. governed path without a resolvable slug -> block
    weird = {"version": 1, "stages": [
        {"id": "weird", "order": 0, "writes": ["docs/special/*"],
         "entry_requires": []}]}
    check("governed_no_slug_block",
          decide(g, "docs/special/file.md", stages_obj=weird) == "block")

    # 14. unknown predicate type -> block (fail-closed)
    bad = {"version": 1, "stages": [
        {"id": "delivery", "order": 0, "writes": ["docs/development/*/pr-summary.md"],
         "entry_requires": [{"type": "nope"}]}]}
    check("unknown_predicate_block",
          decide(g, "docs/development/card/pr-summary.md", stages_obj=bad) == "block")

    # 15. no path in event -> allow (nothing to govern)
    with root_at(make_root(stages_obj=FULL_STAGES)):
        check("no_path_allow", g.run({"hook_event_name": "PreToolUse",
                                      "tool_name": "Edit", "tool_input": {}})
              ["decision"] == "allow")


def _load_live_stages():
    with open(os.path.join(ROOT, ".gigacode", "stages.json"), encoding="utf-8") as h:
        return json.load(h)


def test_openspec_repartition():
    """Task 1 (openspec phased checkpoints): proposal.md moves onto intake
    (entry_requires: [] — authoring the proposal needs no prior approval);
    design.md/tasks.md move onto contract, gated by the SAME approval:intake
    that already guards contract.json. Exercised against the LIVE stages.json
    so the actual shipped predicate wiring is proven, not just a synthetic
    fixture."""
    g = load_gate("gate_stage_order")
    live = _load_live_stages()
    design = "openspec/changes/card/design.md"
    proposal = "openspec/changes/card/proposal.md"

    # design.md (now owned by contract) without approval:intake -> block
    check("design_no_intake_approval_block",
          decide(g, design, stages_obj=live,
                 files=_intake_file("card", {"task_type": "feature"})) == "block")

    # design.md WITH approval:intake (intake.json filled + approved, proposal.md
    # with substance so intake_complete holds for a feature slug) -> allow
    check("design_with_intake_approval_allow",
          decide(g, design, stages_obj=live,
                 files=dict(_intake_file("card", {"task_type": "feature"}),
                            **_proposal_file("card", PROPOSAL_OK)),
                 approvals=[("intake", "card")]) == "allow")

    # proposal.md (now owned by intake, entry_requires: []) -> allow, no
    # approvals/artifacts needed at all (was gated behind approval:contract
    # on the now-removed plan stage).
    check("proposal_on_intake_allow",
          decide(g, proposal, stages_obj=live) == "allow")


def test_live_stages_repartition():
    """Lock the Task-1 decision: the SHIPPED stages.json drops the dedicated
    `plan` stage; its openspec globs are re-partitioned across intake
    (proposal.md) and contract (design.md/tasks.md), each gated by that
    stage's own entry_requires. Supersedes the old plan<-contract deferral
    lock (test_live_stages_deferral)."""
    data = _load_live_stages()
    by_id = {s["id"]: s for s in data["stages"]}
    check("live_plan_stage_dropped", "plan" not in by_id, sorted(by_id))

    intake_writes = by_id["intake"]["writes"]
    check("live_proposal_on_intake",
          "openspec/changes/*/proposal.md" in intake_writes, intake_writes)
    check("live_intake_entry_requires_empty",
          by_id["intake"]["entry_requires"] == [], by_id["intake"]["entry_requires"])

    contract_writes = by_id["contract"]["writes"]
    check("live_design_on_contract",
          "openspec/changes/*/design.md" in contract_writes, contract_writes)
    check("live_tasks_on_contract",
          "openspec/changes/*/tasks.md" in contract_writes, contract_writes)
    check("live_contract_requires_intake_approval",
          {"type": "approval", "stage": "intake"} in by_id["contract"]["entry_requires"])
    check("live_contract_requires_intake_complete",
          any(p.get("type") == "intake_complete"
              for p in by_id["contract"]["entry_requires"]))
    check("live_contract_required_fields",
          isinstance(data.get("contract_required"), list) and data["contract_required"],
          data.get("contract_required"))

    # WI-8: the contract artifact AND the openspec authoring artifacts it now
    # governs are all frozen after their owning approval.
    frozen = {(r.get("glob"), r.get("approval")) for r in data.get("frozen_after", [])}
    check("live_contract_frozen_after_approval",
          ("docs/development/*/contract.json", "contract") in frozen, frozen)
    check("live_proposal_frozen_after_intake",
          ("openspec/changes/*/proposal.md", "intake") in frozen, frozen)
    check("live_design_frozen_after_contract",
          ("openspec/changes/*/design.md", "contract") in frozen, frozen)
    # tasks.md is presence-only: NOT frozen (the implement loop edits its
    # checkboxes). Variant A of the whole-branch fix.
    check("live_tasks_not_frozen_after_contract",
          ("openspec/changes/*/tasks.md", "contract") not in frozen, frozen)

    check("live_delivery_requires_verdict_pass",
          any(p.get("type") == "verdict_pass"
              for p in by_id["delivery"]["entry_requires"]))
    # WI-11: verdict.json/repro.json stay machine-owned; apply-ready.json joins
    # them (materialization gate itself is a later task in this track).
    g = load_gate("gate_stage_order")
    check("live_verdict_machine_owned",
          any("verdict.json" in glob for glob in data.get("machine_owned", [])),
          data.get("machine_owned"))
    check("live_repro_machine_owned",
          any("repro.json" in glob for glob in data.get("machine_owned", [])),
          data.get("machine_owned"))
    check("live_apply_ready_machine_owned",
          any("apply-ready.json" in glob for glob in data.get("machine_owned", [])),
          data.get("machine_owned"))
    check("live_verdict_agent_write_blocked",
          g.run({"hook_event_name": "PreToolUse", "tool_name": "Edit",
                 "tool_input": {"file_path": "docs/development/x/verdict.json"}})["decision"]
          == "block")

    # WI-20/Task-1: feature's intake-required prose moved to proposal.md, so
    # intake_required.feature is now empty (task_type alone still resolves a
    # required set / fail-closed on unknown types); bug's triage fields stay.
    req = data.get("intake_required", {})
    check("live_intake_required_feature_empty",
          req.get("feature") == [], req)
    check("live_intake_required_bug",
          isinstance(req.get("bug"), list) and req["bug"], req)

    # implement now enters on approval:contract (tasks.md ownership moved off
    # the removed plan stage); the bug-tier red-fact overrides are untouched.
    check("live_implement_requires_contract_approval",
          {"type": "approval", "stage": "contract"} in by_id["implement"]["entry_requires"],
          by_id["implement"]["entry_requires"])
    check("live_implement_overrides_preserved",
          len(by_id["implement"].get("entry_requires_overrides", [])) == 2,
          by_id["implement"].get("entry_requires_overrides"))


def test_confirm_is_agent_blocked():
    """DoD: the agent cannot run confirm.py — git_guard blocks any command that
    names a .gigacode path (P6, self-approval impossible)."""
    # The documented invocation uses forward slashes (`python .gigacode/hooks/
    # confirm.py ...`); that is the form Bash emits and the form the agent is
    # told to avoid. RESIDUAL: git_guard's shell tokenizer treats `\` as an
    # escape, so a backslash path (`.gigacode\hooks\confirm.py`) collapses to
    # `.gigacodehooksconfirm.py` and slips the self-protect regex. That is a
    # pre-existing git_guard tokenizer gap (broader than confirm.py), tracked
    # for WI-3 git_guard hardening — not introduced or owned by WI-22.
    gg = load_gate("git_guard")
    for cmd in ("python .gigacode/hooks/confirm.py intake card",
                "python ./.gigacode/hooks/confirm.py intake card",
                "py -3 .gigacode/hooks/confirm.py intake card"):
        ev_cmd = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                  "tool_input": {"command": cmd}}
        check("git_guard_blocks_confirm::" + cmd,
              gg.run(ev_cmd)["decision"] == "block", cmd)


def test_confirm_records_marker():
    """confirm.py (run by a human, no hooks) writes the approval marker that
    gate_stage_order then reads to unblock the contract stage."""
    tmp = make_root(stages_obj=FULL_STAGES,
                    files={"docs/development/card/intake.json": "{}"})
    try:
        confirm = os.path.join(ROOT, ".gigacode", "hooks", "confirm.py")
        # confirm.py derives ROOT from its own location, so copy it (and its
        # sibling gates/ dir, now that it imports _lib/_stage from there — P2.1)
        # into the fixture tree to record the marker under the fixture's .gigacode.
        dest_hooks = os.path.join(tmp, ".gigacode", "hooks")
        os.makedirs(dest_hooks, exist_ok=True)
        shutil.copy(confirm, dest_hooks)
        shutil.copytree(os.path.join(ROOT, ".gigacode", "hooks", "gates"),
                        os.path.join(dest_hooks, "gates"))
        rc = subprocess.run(
            [sys.executable, os.path.join(dest_hooks, "confirm.py"), "intake", "card"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
        check("confirm_returns_zero", rc == 0, rc)
        marker = os.path.join(tmp, ".gigacode", "approvals", "card", "intake.ok")
        check("confirm_writes_marker", os.path.isfile(marker))
        # and the gate now allows the contract write
        g = load_gate("gate_stage_order")
        with root_at(tmp):
            check("contract_allowed_after_confirm",
                  g.run(ev("docs/development/card/contract.json"))["decision"]
                  == "allow")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_write_approval_api():
    """write_approval() is the single write point for approval markers.
    Tests the API directly (not the CLI subprocess)."""
    confirm = load_hook("confirm")
    tmp = make_root(stages_obj=FULL_STAGES,
                    files={"docs/development/demo/intake.json": "{}"})
    try:
        with root_at(tmp):
            # test: marker written with correct fields
            # write_approval() now returns a LIST of marker paths (bug Tier
            # 0/1 intake collapses the scope freeze -> 2 markers); a feature
            # slug always yields exactly one.
            made = confirm.write_approval("intake", "demo", via="observer")
            check("wa_single_marker", len(made) == 1, made)
            rel = made[0]
            marker = os.path.join(tmp, rel)
            check("wa_marker_written", os.path.isfile(marker), rel)
            with open(marker, encoding="utf-8") as h:
                data = json.load(h)
            check("wa_fields", data["stage"] == "intake" and data["slug"] == "demo", data)
            check("wa_via", data["via"] == "observer", data)

            # test: bad slug raises ValueError
            try:
                confirm.write_approval("intake", "../evil", via="cli")
                check("wa_bad_slug_raises", False, "expected ValueError")
            except ValueError:
                check("wa_bad_slug_raises", True)

            # test: bad stage raises ValueError
            try:
                confirm.write_approval("in take", "demo")
                check("wa_bad_stage_raises", False, "expected ValueError")
            except ValueError:
                check("wa_bad_stage_raises", True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# Stop-invariant: channel-independent enforcement from the working tree (closes
# the shell-channel bypass + source-ordering, found live on petclinic).
STOP_STAGES = {
    "version": 1,
    "intake_required": {"feature": ["scope_intent", "acceptance", "understanding"]},
    "contract_required": ["scope_globs", "modules"],
    "machine_owned": ["docs/development/*/verdict.json"],
    "stages": [
        {"id": "intake", "order": 0, "writes": ["docs/development/*/intake.json"],
         "entry_requires": []},
        {"id": "contract", "order": 1, "writes": ["docs/development/*/contract.json"],
         "entry_requires": [{"type": "intake_complete"},
                            {"type": "approval", "stage": "intake"}]},
        {"id": "delivery", "order": 4, "writes": ["docs/development/*/pr-summary.md"],
         "entry_requires": [{"type": "verdict_pass",
                             "artifact": "docs/development/<slug>/verdict.json"}]},
    ],
}
_STOP_FEAT = json.dumps({"task_type": "feature", "scope_intent": "x",
                         "acceptance": ["a"], "understanding": "u"})
_STOP_CONTRACT = json.dumps({"feature": "card", "status": "active",
                             "scope_globs": ["src/cards/**"], "modules": ["cards"]})


def _git_fixture(files=None, approvals=None):
    tmp = tempfile.mkdtemp(prefix="stopinv-")
    gig = os.path.join(tmp, ".gigacode")
    os.makedirs(gig)
    with open(os.path.join(gig, "stages.json"), "w", encoding="utf-8") as h:
        json.dump(STOP_STAGES, h)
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
        ad = os.path.join(gig, "approvals", slug)
        os.makedirs(ad, exist_ok=True)
        payload = {"stage": stage, "slug": slug, "ts": "2026-07-03T00:00:00+0000",
                   "by": "test", "via": "cli"}
        if stage in _APPROVAL_CANDIDATES:
            payload["sha256_map"] = _sha256_map(tmp, stage, slug)
        with open(os.path.join(ad, stage + ".ok"), "w", encoding="utf-8") as h:
            json.dump(payload, h)
    subprocess.run(["git", "init", "-q"], cwd=tmp,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return tmp


def _stop_and_read_ar(gate, slug, files=None, approvals=None, openspec_missing=True):
    """Run a Stop event over a _git_fixture tree and read back the
    materialized docs/development/<slug>/apply-ready.json (Task 5), if any.
    openspec_missing redirects OPENSPEC_BIN to a nonexistent binary so
    _apply_ready falls back to the deterministic plain tasks.md check (same
    trick as test_apply_ready) -- no dependency on a real openspec install."""
    tmp = _git_fixture(files=files, approvals=approvals)
    if openspec_missing:
        os.environ["OPENSPEC_BIN"] = os.path.join(tmp, "missing-openspec")
    try:
        with root_at(tmp):
            out = gate.run({"hook_event_name": "Stop"})
            ar_path = os.path.join(tmp, "docs", "development", slug, "apply-ready.json")
            data = None
            if os.path.isfile(ar_path):
                with open(ar_path, "r", encoding="utf-8") as h:
                    data = json.load(h)
            return out, data
    finally:
        if openspec_missing:
            os.environ.pop("OPENSPEC_BIN", None)


def test_stop_invariant():
    g = load_gate("gate_stage_order")

    def stop_decide(**kw):
        tmp = _git_fixture(**kw)
        try:
            with root_at(tmp):
                return g.run({"hook_event_name": "Stop"})["decision"]
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # THE bypass scenario: pr-summary present without a passing verdict -> block
    check("stop_premature_delivery_block",
          stop_decide(files={"docs/development/card/pr-summary.md": "done"}) == "block")
    # contract present without the intake approval -> block
    check("stop_contract_without_intake_block",
          stop_decide(files={"docs/development/card/contract.json": _STOP_CONTRACT}) == "block")
    # in order (intake filled + approved, nothing premature) -> allow
    check("stop_in_order_allow",
          stop_decide(files={"docs/development/card/intake.json": _STOP_FEAT},
                      approvals=[("intake", "card")]) == "allow")
    # delivery in order: a complete honest end-state — intake+contract approved,
    # in-scope code present, pr-summary, and a VALID pass verdict whose non-empty
    # tree hashes match that code on disk (empty-tree pass no longer opens
    # delivery since 9aacf8d) -> allow.
    _stop_code = "class X"
    _stop_tree = {"src/cards/X.kt":
                  hashlib.sha256(_stop_code.encode("utf-8")).hexdigest()}
    # Task 4: apply-ready now real -- a "complete honest end-state" for an
    # openspec-flow slug needs a tasks.md too (else Stop blocks on
    # apply-ready). Real checkbox items (not just a heading) so this stays
    # 'allow' both when the openspec CLI is installed (state:ready needs
    # actual pending tasks, confirmed against the live CLI) and when it is
    # not (fallback is a plain tasks.md file_exists check).
    _stop_tasks = "# Tasks\n\n- [ ] Implement\n- [ ] Test\n"
    check("stop_delivery_in_order_allow",
          stop_decide(files={"docs/development/card/intake.json": _STOP_FEAT,
                             "openspec/changes/card/proposal.md": PROPOSAL_OK,
                             "docs/development/card/contract.json": _STOP_CONTRACT,
                             "openspec/changes/card/tasks.md": _stop_tasks,
                             "src/cards/X.kt": _stop_code,
                             "docs/development/card/pr-summary.md": "done",
                             "docs/development/card/verdict.json":
                             json.dumps({"result": "pass", "tree": _stop_tree})},
                      approvals=[("intake", "card"), ("contract", "card")])
          == "allow")
    # source-ordering: changed code without an approved contract -> block
    check("stop_source_without_contract_block",
          stop_decide(files={"docs/development/card/intake.json": _STOP_FEAT,
                             "src/cards/X.kt": "class X"},
                      approvals=[("intake", "card")]) == "block")
    # source in an approved contract's scope -> allow. Task 4: needs a
    # ready tasks.md too now (apply-ready), isolated from the scope concern
    # this case is about.
    check("stop_source_in_scope_allow",
          stop_decide(files={"docs/development/card/intake.json": _STOP_FEAT,
                             "openspec/changes/card/proposal.md": PROPOSAL_OK,
                             "docs/development/card/contract.json": _STOP_CONTRACT,
                             "openspec/changes/card/tasks.md": _stop_tasks,
                             "src/cards/X.kt": "class X"},
                      approvals=[("intake", "card"), ("contract", "card")]) == "allow")
    # source OUTSIDE the contract scope -> block
    check("stop_source_out_of_scope_block",
          stop_decide(files={"docs/development/card/intake.json": _STOP_FEAT,
                             "docs/development/card/contract.json": _STOP_CONTRACT,
                             "src/other/Y.kt": "class Y"},
                      approvals=[("intake", "card"), ("contract", "card")]) == "block")
    # no active task -> allow (don't brick unrelated Stops)
    check("stop_no_task_allow", stop_decide() == "allow")


# Task 4: apply-ready -- "plan must exist before code" made real. An
# openspec-flow slug (feature, or bug Tier 2) with changed production code
# inside its APPROVED contract scope must have an apply-ready openspec change
# (a valid tasks.md); otherwise Stop blocks. Shells to the openspec CLI ONLY
# from _stop_invariant (never predicate_holds -- read-only contract B1); the
# CLI-unavailable path is exercised here (same OPENSPEC_BIN-to-a-missing-path
# trick as test_gates.py::test_spec_structure), which falls back to a plain
# tasks.md file_exists check.
_APPLY_READY_FEAT_FILES = {
    "docs/development/card/intake.json": _STOP_FEAT,
    "openspec/changes/card/proposal.md": PROPOSAL_OK,
    "docs/development/card/contract.json": _STOP_CONTRACT,
}
# Bug Tier 0/1 has no openspec change at all (it is gated by red-fact, see
# test_bug_flow.py) -- apply-ready must stay silent for it even with an
# approved contract and changed in-scope production code. An 'implement'
# stage (mirroring the live stages.json bug-flow shape) must be present too:
# the merged red-evidence Stop-invariant (_implement_stage) looks it up to
# gate Tier 0/1 prod writes on red_fact (+ diagnosis.md for Tier 1), and a
# missing stage now fails CLOSED ("'implement' стадия отсутствует") rather
# than silently no-op'ing -- so this fixture needs it to exercise the
# red-fact-not-apply-ready assertion below instead of tripping that
# structural guard.
_APPLY_READY_BUG_STAGES = dict(
    STOP_STAGES,
    intake_required=dict(STOP_STAGES["intake_required"], bug=[]),
    stages=STOP_STAGES["stages"] + [
        {
            "id": "implement",
            "order": 3,
            "writes": [],
            "entry_requires": [{"type": "approval", "stage": "contract"}],
            "entry_requires_overrides": [
                {"when": {"task_type": ["bug"], "tier_max": 0},
                 "entry_requires": [
                     {"type": "red_fact",
                      "artifact": "docs/development/<slug>/repro.json"}]},
                {"when": {"task_type": ["bug"], "tier_max": 1},
                 "entry_requires": [
                     {"type": "red_fact",
                      "artifact": "docs/development/<slug>/repro.json"},
                     {"type": "file_exists",
                      "artifact": "docs/development/<slug>/diagnosis.md"}]},
            ],
        },
    ],
)
_APPLY_READY_BUG_INTAKE = json.dumps({
    "task_type": "bug", "behavior_change": False,
    "expected_basis": "obvious-defect", "expected_ref": "ref",
    "root_cause_status": "identified", "repro_status": "reproduced"})
_APPLY_READY_BUG_CONTRACT = json.dumps({"scope_globs": ["src/bugs/**"], "modules": ["bugs"]})


def test_apply_ready():
    g = load_gate("gate_stage_order")
    orig_changed = g._lib.changed_code_files
    orig_active = g._stage.active_slugs

    def patch_git(changed, slugs):
        g._lib.changed_code_files = lambda paths=None: changed
        g._stage.active_slugs = lambda: set(slugs)

    try:
        # CLI unavailable (OPENSPEC_BIN -> nonexistent binary), tasks.md
        # absent -> fallback says 'blocked', Stop blocks naming apply-ready.
        tmp = make_root(stages_obj=STOP_STAGES, files=_APPLY_READY_FEAT_FILES,
                        approvals=[("intake", "card"), ("contract", "card")])
        os.environ["OPENSPEC_BIN"] = os.path.join(tmp, "missing-openspec")
        try:
            with root_at(tmp):
                patch_git(["src/cards/X.kt"], ["card"])
                out = g.run({"hook_event_name": "Stop"})
                check("apply_ready_fallback_blocks_without_tasks",
                      out["decision"] == "block"
                      and "apply-ready" in out.get("reason", ""), out)
        finally:
            os.environ.pop("OPENSPEC_BIN", None)

        # same, but tasks.md IS present -> fallback says 'ready', no
        # apply-ready block (other Stop checks are satisfied by this fixture,
        # same as stop_source_in_scope_allow above, so the whole Stop allows).
        files_with_tasks = dict(_APPLY_READY_FEAT_FILES, **{
            "openspec/changes/card/tasks.md": "# Tasks\n"})
        tmp = make_root(stages_obj=STOP_STAGES, files=files_with_tasks,
                        approvals=[("intake", "card"), ("contract", "card")])
        os.environ["OPENSPEC_BIN"] = os.path.join(tmp, "missing-openspec")
        try:
            with root_at(tmp):
                patch_git(["src/cards/X.kt"], ["card"])
                out = g.run({"hook_event_name": "Stop"})
                check("apply_ready_fallback_allows_with_tasks",
                      out["decision"] == "allow", out)
        finally:
            os.environ.pop("OPENSPEC_BIN", None)

        # bug Tier 0/1: approved contract + in-scope changed code + a valid
        # red-fact (the predicate that DOES gate this flow) -> allow, and
        # apply-ready never even mentioned (it does not apply to this flow).
        bug_code = "class Y"
        bug_digest = hashlib.sha256(bug_code.encode("utf-8")).hexdigest()
        bug_files = {
            "docs/development/bug1/intake.json": _APPLY_READY_BUG_INTAKE,
            "docs/development/bug1/contract.json": _APPLY_READY_BUG_CONTRACT,
            "src/bugs/Y.kt": bug_code,
            "docs/development/bug1/repro.json": json.dumps(
                {"result": "red", "tree": {"src/bugs/Y.kt": bug_digest}}),
        }
        tmp = make_root(stages_obj=_APPLY_READY_BUG_STAGES, files=bug_files,
                        approvals=[("intake", "bug1"), ("contract", "bug1")])
        with root_at(tmp):
            patch_git(["src/bugs/Y.kt"], ["bug1"])
            out = g.run({"hook_event_name": "Stop"})
            check("bug_tier01_not_apply_ready_gated",
                  out["decision"] == "allow"
                  and "apply-ready" not in out.get("reason", ""), out)
    finally:
        g._lib.changed_code_files = orig_changed
        g._stage.active_slugs = orig_active


def test_apply_ready_state_all_done_allow():
    """`openspec instructions apply --json` can report state "all_done" (all
    tasks [x], change ready to archive) -- that IS a valid plan, not an
    unstarted one, so it must be treated as apply-ready, not blocked. Stubs
    gate_spec_structure.openspec_instructions directly (module-attribute
    monkeypatch, same seam _apply_ready calls through) since exercising the
    real "ready"/"all_done" CLI states (vs. the CLI-unavailable fallback
    covered by test_apply_ready) needs no subprocess at all."""
    g = load_gate("gate_stage_order")
    orig_changed = g._lib.changed_code_files
    orig_active = g._stage.active_slugs
    orig_instructions = g.gate_spec_structure.openspec_instructions
    try:
        g._lib.changed_code_files = lambda: ["src/cards/X.kt"]
        g._stage.active_slugs = lambda: {"card"}
        g.gate_spec_structure.openspec_instructions = (
            lambda artifact, slug: {"state": "all_done"})
        tmp = make_root(stages_obj=STOP_STAGES, files=_APPLY_READY_FEAT_FILES,
                        approvals=[("intake", "card"), ("contract", "card")])
        with root_at(tmp):
            out = g.run({"hook_event_name": "Stop"})
            check("apply_ready_state_all_done_allow",
                  out["decision"] == "allow", out)
    finally:
        g._lib.changed_code_files = orig_changed
        g._stage.active_slugs = orig_active
        g.gate_spec_structure.openspec_instructions = orig_instructions


# Task 5: Stop materializes docs/development/<slug>/apply-ready.json (a
# machine-owned read-model artifact, same pattern as verdict.json) so the web
# observer/projection can show apply-ready status without a subprocess (B1).
# Production code need not have changed -- an openspec-flow slug with an
# approved contract is materialized as soon as that approval exists, so the
# observer can show "plan ready for implement" right after contract confirm.
_AR_FILES = {
    "docs/development/card/intake.json": _STOP_FEAT,
    "openspec/changes/card/proposal.md": PROPOSAL_OK,
    "docs/development/card/contract.json": _STOP_CONTRACT,
    "openspec/changes/card/tasks.md": "# Tasks\n\n- [ ] Implement\n",
}
_AR_APPROVALS = [("intake", "card"), ("contract", "card")]


def test_apply_ready_materialized_on_stop():
    g = load_gate("gate_stage_order")
    out, data = _stop_and_read_ar(g, "card", files=_AR_FILES, approvals=_AR_APPROVALS)
    check("apply_ready_materialize_allow", out["decision"] == "allow", out)
    check("apply_ready_materialize_present", data is not None, data)
    check("apply_ready_materialize_ready", data and data.get("state") == "ready", data)
    tasks_sha = hashlib.sha256(
        _AR_FILES["openspec/changes/card/tasks.md"].encode("utf-8")).hexdigest()
    check("apply_ready_materialize_tree",
          data and data.get("tree") == {"openspec/changes/card/tasks.md": tasks_sha},
          data)


def test_apply_ready_materialized_blocked():
    g = load_gate("gate_stage_order")
    files_no_tasks = {k: v for k, v in _AR_FILES.items()
                      if k != "openspec/changes/card/tasks.md"}
    out, data = _stop_and_read_ar(g, "card", files=files_no_tasks,
                                  approvals=_AR_APPROVALS)
    check("apply_ready_materialize_blocked_state",
          data and data.get("state") == "blocked", data)
    check("apply_ready_materialize_blocked_empty_tree",
          data and data.get("tree") == {}, data)


def test_apply_ready_agent_write_blocked():
    g = load_gate("gate_stage_order")
    mo = {"version": 1,
          "machine_owned": ["docs/development/*/apply-ready.json"],
          "stages": [{"id": "delivery", "order": 0,
                      "writes": ["docs/development/*/pr-summary.md"],
                      "entry_requires": []}]}
    check("apply_ready_agent_write_blocked",
          decide(g, "docs/development/card/apply-ready.json", stages_obj=mo) == "block")


def test_apply_ready_materialized_even_when_stop_blocks():
    g = load_gate("gate_stage_order")
    files_premature = dict(_AR_FILES,
                           **{"docs/development/card/pr-summary.md": "done"})
    out, data = _stop_and_read_ar(g, "card", files=files_premature,
                                  approvals=_AR_APPROVALS)
    check("apply_ready_materialize_stop_blocks", out["decision"] == "block", out)
    check("apply_ready_materialize_survives_block",
          data and data.get("state") == "ready", data)


def test_no_materialize_without_contract_approval():
    g = load_gate("gate_stage_order")
    out, data = _stop_and_read_ar(g, "card", files=_AR_FILES,
                                  approvals=[("intake", "card")])
    check("no_materialize_without_contract_approval", data is None, data)


def test_marker_hash_binding():
    """P2.1: маркер валиден только пока sha256 (теперь sha256_map, Task 2)
    совпадает с текущим артефактом. task_type НЕ 'feature', чтобы
    approval_required("intake", ...) не требовал proposal.md -- этот тест
    про базовый hash-binding одного bound-артефакта, не про flow-aware набор
    (см. test_marker_list_binding для списков)."""
    st = load_gate("_stage")
    confirm = load_hook("confirm")
    intake = '{"scope_intent": "x"}'
    tmp = make_root(stages_obj=FULL_STAGES,
                    files={"docs/development/card/intake.json": intake})
    try:
        with root_at(tmp):
            # write_approval добавляет sha256_map текущего файла
            rel = confirm.write_approval("intake", "card")[0]
            with open(os.path.join(tmp, rel), encoding="utf-8") as h:
                data = json.load(h)
            expect = hashlib.sha256(intake.encode("utf-8")).hexdigest()
            check("wa_sha256_written",
                  data.get("sha256_map") ==
                  {"docs/development/card/intake.json": expect}, data)
            check("mv_fresh_valid", st.marker_valid("card", "intake") is True)
            # файл изменился -> маркер невалиден (slug-reuse закрыт)
            p = os.path.join(tmp, "docs", "development", "card", "intake.json")
            with open(p, "w", encoding="utf-8") as h:
                h.write('{"task_type": "bug"}')
            check("mv_stale_invalid", st.marker_valid("card", "intake") is False)
            # предикат approval идёт через marker_valid
            cfg = {"intake_required": {}, "contract_required": []}
            ok, _ = st.predicate_holds({"type": "approval", "stage": "intake"}, "card", cfg)
            check("pred_approval_stale_false", ok is False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_verdict_freshness():
    """P2.3: pass-вердикт открывает delivery только пока код не изменился."""
    st = load_gate("_stage")
    code = "print('v1')\n"
    tree = {"src/app.py": hashlib.sha256(code.encode("utf-8")).hexdigest()}
    verdict = json.dumps({"result": "pass", "tree": tree})
    tmp = make_root(stages_obj=FULL_STAGES,
                    files={"docs/development/card/verdict.json": verdict,
                           "src/app.py": code})
    try:
        with root_at(tmp):
            cfg = {"intake_required": {}, "contract_required": []}
            pred = {"type": "verdict_pass",
                    "artifact": "docs/development/<slug>/verdict.json"}
            ok, _ = st.predicate_holds(pred, "card", cfg)
            check("verdict_fresh_pass", ok is True)
            # код изменился после вердикта -> stale, delivery закрыта
            with open(os.path.join(tmp, "src", "app.py"), "w", encoding="utf-8") as h:
                h.write("print('v2')\n")
            ok, label = st.predicate_holds(pred, "card", cfg)
            check("verdict_stale_false", ok is False, label)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_verdict_legacy_no_tree():
    st = load_gate("_stage")
    tmp = make_root(stages_obj=FULL_STAGES,
                    files={"docs/development/card/verdict.json":
                           '{"result": "pass"}'})
    try:
        with root_at(tmp):
            cfg = {"intake_required": {}, "contract_required": []}
            ok, _ = st.predicate_holds(
                {"type": "verdict_pass",
                 "artifact": "docs/development/<slug>/verdict.json"}, "card", cfg)
            check("verdict_no_tree_invalid", ok is False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_marker_legacy_and_missing_artifact():
    st = load_gate("_stage")
    confirm = load_hook("confirm")
    tmp = make_root(stages_obj=FULL_STAGES,
                    files={"docs/development/card/intake.json": "{}"})
    try:
        with root_at(tmp):
            # легаси-маркер без sha256 -> невалиден (форс-переподтверждение)
            adir = os.path.join(tmp, ".gigacode", "approvals", "card")
            os.makedirs(adir, exist_ok=True)
            with open(os.path.join(adir, "intake.ok"), "w", encoding="utf-8") as h:
                h.write('{"stage": "intake", "slug": "card"}')
            check("mv_legacy_invalid", st.marker_valid("card", "intake") is False)
            # подтверждать нечего: артефакта нет -> ValueError, маркер не создан
            try:
                confirm.write_approval("contract", "card")
                check("wa_missing_artifact_raises", False, "no ValueError")
            except ValueError:
                check("wa_missing_artifact_raises", True)
            check("wa_missing_artifact_no_marker",
                  not os.path.isfile(os.path.join(adir, "contract.ok")))
            # непривязанная стадия (нет в APPROVAL_ARTIFACTS): маркер без sha256 валиден
            rel = confirm.write_approval("plan", "card")[0]
            check("wa_unbound_ok", os.path.isfile(os.path.join(tmp, rel)))
            check("mv_unbound_valid", st.marker_valid("card", "plan") is True)
            # валидный JSON, но не объект -> невалиден (не AttributeError)
            for payload in ("null", "[]", '"x"'):
                with open(os.path.join(adir, "intake.ok"), "w", encoding="utf-8") as h:
                    h.write(payload)
                check("mv_nondict_invalid:" + payload,
                      st.marker_valid("card", "intake") is False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_marker_list_binding():
    """Task 2: approval markers bind to a LIST of candidate artifacts
    (_stage.APPROVAL_ARTIFACTS), not a single path. Editing ANY bound member
    re-arms the checkpoint; a present-but-not-required candidate (soft
    member, e.g. design.md on contract) does not need to exist to confirm,
    and appearing later does not retroactively bind it."""
    st = load_gate("_stage")
    confirm = load_hook("confirm")

    # marker_over_list: contract.json + design.md present (feature flow) ->
    # confirm binds both; editing either invalidates the marker. (tasks.md is
    # presence-only now -- unbound -- so design.md is the second bound member.)
    tmp = make_root(stages_obj=FULL_STAGES, files={
        "docs/development/card/intake.json": json.dumps({"task_type": "feature"}),
        "docs/development/card/contract.json": '{"scope_globs": ["src/**"], "modules": ["m"]}',
        "openspec/changes/card/design.md": "# Design\n",
        "openspec/changes/card/tasks.md": "# Tasks\n"})
    try:
        with root_at(tmp):
            rel = confirm.write_approval("contract", "card")[0]
            with open(os.path.join(tmp, rel), encoding="utf-8") as h:
                data = json.load(h)
            check("marker_over_list_two_entries",
                  set(data.get("sha256_map", {})) ==
                  {"docs/development/card/contract.json",
                   "openspec/changes/card/design.md"}, data)
            check("marker_over_list_tasks_not_bound",
                  "openspec/changes/card/tasks.md"
                  not in data.get("sha256_map", {}), data)
            check("marker_over_list_valid",
                  st.marker_valid("card", "contract") is True)
            with open(os.path.join(tmp, "openspec", "changes", "card", "design.md"),
                      "w", encoding="utf-8") as h:
                h.write("# Design\nedited\n")
            check("marker_over_list_edit_invalidates",
                  st.marker_valid("card", "contract") is False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # design_soft_member: contract.json present, design.md absent at confirm
    # time -> confirm does not raise, marker valid. Creating design.md
    # afterwards does NOT retroactively invalidate the marker (it was never
    # bound); editing contract.json (a bound member) does.
    tmp = make_root(stages_obj=FULL_STAGES, files={
        "docs/development/card/intake.json": json.dumps({"task_type": "feature"}),
        "docs/development/card/contract.json": '{"scope_globs": ["src/**"], "modules": ["m"]}',
        "openspec/changes/card/tasks.md": "# Tasks\n"})
    try:
        with root_at(tmp):
            confirm.write_approval("contract", "card")
            check("design_soft_member_confirm_ok",
                  st.marker_valid("card", "contract") is True)
            design_path = os.path.join(tmp, "openspec", "changes", "card", "design.md")
            with open(design_path, "w", encoding="utf-8") as h:
                h.write("# Design\n")
            check("design_soft_member_still_valid_after_create",
                  st.marker_valid("card", "contract") is True)
            contract_path = os.path.join(tmp, "docs", "development", "card", "contract.json")
            with open(contract_path, "w", encoding="utf-8") as h:
                h.write('{"scope_globs": ["src/**"], "modules": ["m"], "x": 1}')
            check("design_soft_member_bound_edit_invalidates",
                  st.marker_valid("card", "contract") is False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # old_single_sha_marker_invalid: a pre-list marker carrying a singular
    # `sha256` field (no sha256_map) is invalid -> one-time forced re-confirm.
    tmp = make_root(stages_obj=FULL_STAGES, files={
        "docs/development/card/intake.json": json.dumps({"task_type": "feature"}),
        "docs/development/card/contract.json": '{"scope_globs": ["src/**"], "modules": ["m"]}'})
    try:
        with root_at(tmp):
            cpath = os.path.join(tmp, "docs", "development", "card", "contract.json")
            with open(cpath, "rb") as h:
                digest = hashlib.sha256(h.read()).hexdigest()
            adir = os.path.join(tmp, ".gigacode", "approvals", "card")
            os.makedirs(adir, exist_ok=True)
            with open(os.path.join(adir, "contract.ok"), "w", encoding="utf-8") as h:
                json.dump({"stage": "contract", "slug": "card",
                           "via": "cli", "sha256": digest}, h)
            check("old_single_sha_marker_invalid",
                  st.marker_valid("card", "contract") is False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_tasks_presence_only():
    """Whole-branch fix (variant A): tasks.md is presence-only for an
    openspec-flow contract -- it must EXIST to confirm the contract (a plan
    with tasks was approved), but it is NOT hash-bound and NOT frozen, so the
    implement loop can tick its checkboxes without re-arming the checkpoint or
    invalidating approval:contract."""
    g = load_gate("gate_stage_order")
    confirm = load_hook("confirm")
    live = _load_live_stages()

    # tasks_edit_allowed_during_implement: a feature with intake+contract
    # approved. Editing tasks.md is a contract-stage write (its writes-glob
    # still owns tasks.md) gated only by approval:intake + intake_complete
    # (both hold), and tasks.md is no longer in frozen_after -> allow. And
    # actually editing it on disk leaves approval:contract valid (unbound).
    # proposal.md carries real Why/What Changes so intake_complete's Med-3
    # substance check holds too.
    tmp = make_root(stages_obj=live, files={
        "docs/development/card/intake.json": json.dumps({"task_type": "feature"}),
        "openspec/changes/card/proposal.md": PROPOSAL_OK,
        "docs/development/card/contract.json":
            '{"scope_globs": ["src/**"], "modules": ["m"]}',
        "openspec/changes/card/design.md": "# Design\n",
        "openspec/changes/card/tasks.md": "# Tasks\n- [ ] a\n"},
        approvals=[("intake", "card"), ("contract", "card")])
    try:
        with root_at(tmp):
            check("tasks_edit_allowed_during_implement",
                  g.run(ev("openspec/changes/card/tasks.md"))["decision"] == "allow",
                  g.run(ev("openspec/changes/card/tasks.md")).get("reason", ""))
            st = load_gate("_stage")
            check("tasks_presence_contract_marker_valid_before",
                  st.marker_valid("card", "contract") is True)
            # tick a checkbox on disk -> marker stays valid (tasks.md unbound)
            with open(os.path.join(tmp, "openspec", "changes", "card", "tasks.md"),
                      "w", encoding="utf-8") as h:
                h.write("# Tasks\n- [x] a\n")
            check("tasks_edit_keeps_contract_marker_valid",
                  st.marker_valid("card", "contract") is True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # confirm_contract_requires_tasks_present (feature): tasks.md must exist to
    # confirm contract (presence-only), but is never hash-bound.
    tmp = make_root(stages_obj=live, files={
        "docs/development/card/intake.json": json.dumps({"task_type": "feature"}),
        "docs/development/card/contract.json":
            '{"scope_globs": ["src/**"], "modules": ["m"]}'})
    try:
        with root_at(tmp):
            try:
                confirm.write_approval("contract", "card")
                check("confirm_contract_requires_tasks_present", False,
                      "expected ValueError (no tasks.md)")
            except ValueError:
                check("confirm_contract_requires_tasks_present", True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    tmp = make_root(stages_obj=live, files={
        "docs/development/card/intake.json": json.dumps({"task_type": "feature"}),
        "docs/development/card/contract.json":
            '{"scope_globs": ["src/**"], "modules": ["m"]}',
        "openspec/changes/card/tasks.md": "# Tasks\n"})
    try:
        with root_at(tmp):
            made = confirm.write_approval("contract", "card")
            check("confirm_contract_with_tasks_ok", len(made) == 1, made)
            marker = json.load(open(os.path.join(tmp, made[0]), encoding="utf-8"))
            check("confirm_contract_tasks_not_in_map",
                  "openspec/changes/card/tasks.md"
                  not in marker.get("sha256_map", {}), marker)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    test_matrix()
    test_intake_complete()
    test_contract_complete()
    test_frozen_after()
    test_machine_owned()
    test_stop_invariant()
    test_apply_ready()
    test_apply_ready_state_all_done_allow()
    test_apply_ready_materialized_on_stop()
    test_apply_ready_materialized_blocked()
    test_apply_ready_agent_write_blocked()
    test_apply_ready_materialized_even_when_stop_blocks()
    test_no_materialize_without_contract_approval()
    test_openspec_repartition()
    test_live_stages_repartition()
    test_confirm_is_agent_blocked()
    test_confirm_records_marker()
    test_write_approval_api()
    test_marker_hash_binding()
    test_marker_legacy_and_missing_artifact()
    test_marker_list_binding()
    test_tasks_presence_only()
    test_verdict_freshness()
    test_verdict_legacy_no_tree()
    print(f"\nAll {PASSED} stage_order checks passed")


if __name__ == "__main__":
    main()

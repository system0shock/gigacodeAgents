# Production Checkpoint Terminal Yield Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the development flow end a model turn at a mechanically verified human checkpoint without approving or advancing the flow, while preserving fatal control-plane failures as hard Stop blockers.

**Architecture:** Add a pure approval-readiness contract and a safety-critical checkpoint classifier, then teach the router to resolve Stop on two independent axes: normal permission severity and terminal yield. A bounded session latch blocks mutating tools after yield until the next `UserPromptSubmit`; durable approval markers remain the only stage-transition truth.

**Tech Stack:** Python 3 standard library, JSON hook configuration/state, existing plain-Python offline harnesses (`check(...)`, no pytest), Git fixtures, Qwen/GigaCode hook wire format.

## Global Constraints

- Work in an isolated worktree created with `superpowers:using-git-worktrees` at execution time; do not implement directly on `unstable`.
- Follow strict RED -> GREEN -> REFACTOR for every behavior change; record the expected failing assertion before production edits.
- Do not introduce a `human_wait` severity. Keep `SEVERITY == {"allow": 0, "ask": 1, "block": 2}`.
- Checkpoint precedence is exactly `fatal > terminal_yield > normal aggregate`.
- `Stop: allow` means only “end this turn”; it never creates approval, advances a stage, or marks delivery complete.
- Approval truth remains `.gigacode/approvals/<slug>/<stage>.ok`, written only by `confirm.py` or the existing observer confirmation endpoint.
- No checkpoint path returns or depends on `ask`.
- Keep all existing Stop gates running; no Stop-suite short-circuit optimization in this change.
- Use `.gigacode/logs/checkpoint-state.json` for checkpoint latches. Do not admit dict values into `router-state.json`.
- A latch write failure is diagnostic and must not turn terminal yield back into `block`.
- A new human prompt clears quiescence but never implies approval.
- Read-only tool calls remain allowed while latched; every matching route tagged `effect: mutating` is denied once per event before ordinary gates.
- Unknown predicates, invalid terminal payloads, safety-critical gate failures, router/config errors, and positive integrity violations fail closed.
- Use only Python standard-library dependencies.
- Spec: `docs/superpowers/specs/2026-08-05-production-checkpoint-terminal-yield-design.md`.

## File Responsibility Map

| File | Responsibility in this change |
|---|---|
| `modules/development/.gigacode/hooks/gates/_stage.py` | Pure approval readiness and shared bug-collapse validation |
| `modules/development/.gigacode/hooks/confirm.py` | Sole approval writer; consumes shared readiness |
| `modules/development/.gigacode/hooks/gates/gate_checkpoint_yield.py` | Stop-only repository-state classifier; emits terminal metadata |
| `modules/development/.gigacode/hooks/router.py` | Gate provenance, fatal/terminal precedence, latch persistence, effect enforcement, prompt release |
| `modules/development/.gigacode/hooks/gates/gate_integrity.py` | Marks positive control-plane integrity violations fatal |
| `modules/development/.gigacode/hooks/router.config.json` | Feature flag, safety-critical Stop route, `effect: mutating` route metadata |
| `modules/development/scripts/test_checkpoint_yield.py` | Focused readiness, classifier, router, latch, and end-to-end tests |
| `modules/development/scripts/test_integrity.py` | Integrity fatal-boundary regression |
| Existing router/stage/bug/observer suites | Compatibility coverage for changed shared contracts |

---

### Task 1: Shared Approval Readiness and Confirm Parity

**Files:**
- Create: `modules/development/scripts/test_checkpoint_yield.py`
- Modify: `modules/development/.gigacode/hooks/gates/_stage.py` (`approval_required`, predicate helpers, new readiness functions)
- Modify: `modules/development/.gigacode/hooks/confirm.py` (`_bug_scope`, `write_approval` validation entry)
- Test: `modules/development/scripts/test_stage_order.py`
- Test: `modules/development/scripts/test_bug_flow.py`

**Interfaces:**
- Produces: `_stage.bug_collapse_scope(slug: str) -> tuple[int, list[str], list[str]] | None`.
- Produces: `_stage.approval_readiness(stage: str, slug: str, doc: dict | None = None) -> dict` with exact shape `{"ready": bool, "unmet": list[str]}`.
- Consumes: `_stage.stage_entry_requires`, `_stage.predicate_holds`, `_stage.approval_required`, `_stage.artifact_path`, `_lib.file_sha256`, and live `stages.json`.
- `confirm.write_approval` remains the only writer and raises `ValueError("; ".join(readiness["unmet"]))` before any marker/collapse write when readiness is false.

- [ ] **Step 1: Create the focused harness and RED readiness cases**

Create `test_checkpoint_yield.py` using the existing explicit-check style:

```python
#!/usr/bin/env python3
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
    def __init__(self, root): self.root = root
    def __enter__(self):
        self.old = os.environ.get("GIGACODE_ROOT")
        os.environ["GIGACODE_ROOT"] = self.root
        return self.root
    def __exit__(self, *_):
        if self.old is None: os.environ.pop("GIGACODE_ROOT", None)
        else: os.environ["GIGACODE_ROOT"] = self.old
        shutil.rmtree(self.root, ignore_errors=True)

def write(root, rel, value):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(value if isinstance(value, str) else json.dumps(value))
```

Copy the live `stages.json` into each fixture and add checks with these exact expectations:

```python
doc = _stage.load_doc()
feature_ready = _stage.approval_readiness("intake", "card", doc)
check("feature_intake_ready", feature_ready == {"ready": True, "unmet": []}, feature_ready)

feature_bad = _stage.approval_readiness("intake", "card", doc)
check("feature_empty_proposal_not_ready",
      not feature_bad["ready"] and any("proposal.md" in x for x in feature_bad["unmet"]),
      feature_bad)

contract_bad = _stage.approval_readiness("contract", "card", doc)
check("feature_contract_requires_tasks",
      not contract_bad["ready"] and any("tasks.md" in x for x in contract_bad["unmet"]),
      contract_bad)

bug_bad = _stage.approval_readiness("intake", "bug-1", doc)
check("tier0_requires_test_globs_or_exception",
      not bug_bad["ready"] and any("test_globs" in x for x in bug_bad["unmet"]),
      bug_bad)
```

Fixture details:

- ready feature intake: `intake.json = {"task_type":"feature"}` and a proposal with non-empty `## Why` / `## What Changes`;
- incomplete feature: same intake and an empty `## What Changes` body;
- contract: valid `contract.json` with non-empty `scope_globs` / `modules`, first without and then with `tasks.md`;
- Tier 0 bug: use the live required bug fields; omit `quality-gates.json.test_globs` and omit exception for the failing case, then add test globs for the ready case.

- [ ] **Step 2: Run the focused harness and verify RED**

Run:

```powershell
python modules/development/scripts/test_checkpoint_yield.py
```

Expected: exit 1 with `AttributeError: module '_stage' has no attribute 'approval_readiness'` (or the first explicit readiness failure if the harness loads it defensively).

- [ ] **Step 3: Move bug-collapse validation into `_stage.py`**

Move the read-only logic currently in `confirm._bug_scope` into:

```python
def bug_collapse_scope(slug):
    ttype, tier = flow_profile(slug)
    if ttype != "bug" or tier is None or tier > 1:
        return None
    with open(artifact_path("docs/development/<slug>/intake.json", slug),
              "r", encoding="utf-8") as handle:
        data = json.load(handle)
    globs = [g for g in data.get("scope_globs") or []
             if isinstance(g, str) and g.strip()]
    modules = [m for m in data.get("modules") or []
               if isinstance(m, str) and m.strip()]
    if not globs or not modules:
        raise ValueError("bug Tier %d: fill scope_globs and modules in intake.json" % tier)
    test_globs = [g for g in _lib.load_quality_gates().get("test_globs") or []
                  if isinstance(g, str) and g.strip()]
    has_exception = data.get("exception") in BUG_ENUMS["exception"]
    if not test_globs and not has_exception:
        raise ValueError("bug Tier %d: test_globs is not configured" % tier)
    merged = list(globs)
    for glob in test_globs:
        if glob not in merged:
            merged.append(glob)
    return tier, merged, modules
```

Preserve the existing Russian operator-facing detail in the real error strings; the abbreviated strings above define control flow, not final copy.

- [ ] **Step 4: Implement `approval_readiness` in `_stage.py`**

Implement the exact result shape and deterministic de-duplication:

```python
def approval_readiness(stage, slug, doc=None):
    doc = load_doc() if doc is None else doc
    cfg = cfg_from_doc(doc)
    unmet = []

    def add(label):
        if label not in unmet:
            unmet.append(label)

    # Evaluate the non-human predicates adjacent to this approval in the
    # declarative graph. This preserves custom test topologies and makes the
    # live intake_complete predicate the source of truth.
    for target in sorted(doc.get("stages", []), key=lambda s: s.get("order", 0)):
        if not stage_applies(target, slug):
            continue
        predicates = stage_entry_requires(target, slug)
        if not any(p.get("type") == "approval" and p.get("stage") == stage
                   for p in predicates):
            continue
        for pred in predicates:
            if pred.get("type") == "approval":
                continue
            ok, label = predicate_holds(pred, slug, cfg)
            if not ok:
                add(label)

    if stage == "contract":
        ok, label = predicate_holds({"type": "contract_complete"}, slug, cfg)
        if not ok:
            add(label)
        ttype, tier = flow_profile(slug)
        if ttype == "feature" or (ttype == "bug" and tier == 2):
            tasks = artifact_path("openspec/changes/<slug>/tasks.md", slug)
            if not os.path.isfile(tasks):
                add("openspec/changes/%s/tasks.md is missing" % slug)

    for rel in approval_required(stage, slug):
        absolute = os.path.join(_lib.root(), *rel.split("/"))
        if not os.path.isfile(absolute) or _lib.file_sha256(absolute) is None:
            add("required approval artifact is missing or unreadable: " + rel)

    if stage == "intake":
        try:
            bug_collapse_scope(slug)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            add(str(exc))

    return {"ready": not unmet, "unmet": unmet}
```

Do not catch unknown predicate `ValueError` from `predicate_holds`; it must propagate so the safety-critical classifier fails closed.

- [ ] **Step 5: Make `confirm.py` consume the shared contract**

Remove `_bug_scope` from `confirm.py`. At the start of `write_approval`, after stage/slug syntax validation and before any write:

```python
doc = _stage.load_doc()
readiness = _stage.approval_readiness(stage, slug, doc)
if not readiness["ready"]:
    raise ValueError("; ".join(readiness["unmet"]))
collapse = _stage.bug_collapse_scope(slug) if stage == "intake" else None
```

Keep marker hashing, recursive collapsed contract approval, and return values unchanged. Delete the now-duplicate inline tasks-presence block because readiness owns it.

- [ ] **Step 6: Add confirm parity checks and update affected legacy fixtures**

For each focused fixture, assert:

```python
readiness = _stage.approval_readiness(stage, slug, doc)
if readiness["ready"]:
    made = confirm.write_approval(stage, slug, via="test")
    check(name + "_confirm_accepts", bool(made), made)
else:
    try:
        confirm.write_approval(stage, slug, via="test")
        check(name + "_confirm_rejects", False, "confirmation unexpectedly succeeded")
    except ValueError:
        check(name + "_confirm_rejects", True)
```

Update only fixtures in `test_stage_order.py` / `test_bug_flow.py` that call `write_approval` with artifacts that are invalid under the live readiness contract. Do not weaken production readiness to retain synthetic invalid fixtures.

- [ ] **Step 7: Run Task 1 tests and verify GREEN**

Run:

```powershell
python modules/development/scripts/test_checkpoint_yield.py
python modules/development/scripts/test_stage_order.py
python modules/development/scripts/test_bug_flow.py
python modules/development/scripts/test_observer.py
```

Expected: every command exits 0; existing marker binding/collapse assertions remain green.

- [ ] **Step 8: Commit Task 1**

```powershell
git add modules/development/.gigacode/hooks/gates/_stage.py modules/development/.gigacode/hooks/confirm.py modules/development/scripts/test_checkpoint_yield.py modules/development/scripts/test_stage_order.py modules/development/scripts/test_bug_flow.py
git commit -m "refactor(flow): share approval readiness with confirm"
```

---

### Task 2: Stop Checkpoint Classifier

**Files:**
- Create: `modules/development/.gigacode/hooks/gates/gate_checkpoint_yield.py`
- Modify: `modules/development/scripts/test_checkpoint_yield.py`

**Interfaces:**
- Consumes: `_stage.approval_readiness(stage, slug, doc)` from Task 1.
- Produces: `gate_checkpoint_yield.run(event: dict) -> dict`.
- Terminal result shape: `{"decision":"allow", "terminal_yield":True, "flow_status":"waiting_for_human", "checkpoints":list[dict]}`.
- Checkpoint item keys: `slug`, `approval_stage`, `next_stage`, `unmet`, `command`.
- The gate is Stop-only and returns `{"decision":"allow"}` on non-Stop or when no human checkpoint exists.

- [ ] **Step 1: Add RED classifier cases**

Load the not-yet-existing gate through the harness and add these checks:

```python
gate = load_gate("gate_checkpoint_yield")
stop = {"hook_event_name": "Stop", "session_id": "s"}
out = gate.run({"hook_event_name": "Stop", "session_id": "s"})
check("complete_intake_yields",
      out.get("terminal_yield") is True
      and out.get("flow_status") == "waiting_for_human"
      and out["checkpoints"][0]["unmet"] == ["approval:intake"], out)

check("incomplete_intake_no_yield",
      gate.run(stop).get("terminal_yield") is not True)
check("no_active_slug_no_yield",
      gate.run(stop) == {"decision": "allow"})
check("non_stop_no_yield",
      gate.run({"hook_event_name": "PreToolUse"}) == {"decision": "allow"})
```

Add fixtures/checks for:

- complete feature contract + missing `approval:contract` -> checkpoint for `next_stage=implement`;
- missing `tasks.md` -> no contract checkpoint;
- missing red fact or verdict -> no human checkpoint;
- two ready slugs passed from a patched `_stage.active_slugs` -> checkpoint list sorted by slug;
- unknown predicate -> `ValueError` propagates rather than returning a nonfatal allow.

- [ ] **Step 2: Run the classifier tests and verify RED**

Run:

```powershell
python modules/development/scripts/test_checkpoint_yield.py
```

Expected: exit 1 because `gate_checkpoint_yield.py` does not exist.

- [ ] **Step 3: Implement frontier classification**

Create the gate with this structure:

```python
#!/usr/bin/env python3
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _stage

def checkpoint_for_slug(slug, doc):
    cfg = _stage.cfg_from_doc(doc)
    stages = [s for s in sorted(doc.get("stages", []),
                                key=lambda x: x.get("order", 0))
              if _stage.stage_applies(s, slug)]
    evaluated = []
    for stage in stages:
        outcomes = []
        for pred in _stage.stage_entry_requires(stage, slug):
            ok, label = _stage.predicate_holds(pred, slug, cfg)
            outcomes.append((pred, ok, label))
        evaluated.append((stage, outcomes))

    enterable_orders = [s.get("order", 0) for s, outcomes in evaluated
                        if all(ok for _, ok, _ in outcomes)]
    current_order = max(enterable_orders) if enterable_orders else -1

    for next_stage, outcomes in evaluated:
        if next_stage.get("order", 0) <= current_order:
            continue
        unmet = [(pred, label) for pred, ok, label in outcomes if not ok]
        if not unmet:
            continue
        approvals = [(pred, label) for pred, label in unmet
                     if pred.get("type") == "approval"]
        nonhuman = [(pred, label) for pred, label in unmet
                    if pred.get("type") != "approval"]
        if not approvals or nonhuman:
            return []
        records = []
        for pred, label in approvals:
            approval_stage = pred.get("stage", "")
            readiness = _stage.approval_readiness(approval_stage, slug, doc)
            if not readiness["ready"]:
                return []
            records.append({
                "slug": slug,
                "approval_stage": approval_stage,
                "next_stage": next_stage.get("id"),
                "unmet": [label],
                "command": "python .gigacode/hooks/confirm.py %s %s"
                           % (approval_stage, slug),
            })
        return records
    return []

def run(event):
    if event.get("hook_event_name") != "Stop":
        return {"decision": "allow"}
    doc = _stage.load_doc()
    checkpoints = []
    for slug in sorted(_stage.active_slugs()):
        checkpoints.extend(checkpoint_for_slug(slug, doc))
    checkpoints.sort(key=lambda item: (item["slug"], item["approval_stage"],
                                       item["next_stage"] or ""))
    if not checkpoints:
        return {"decision": "allow"}
    return {"decision": "allow", "terminal_yield": True,
            "flow_status": "waiting_for_human",
            "checkpoints": checkpoints}
```

Do not catch `load_doc`, predicate, or readiness exceptions. The route becomes safety-critical in Task 5; propagation is how the router distinguishes broken control state from “not at checkpoint.”

- [ ] **Step 4: Run Task 2 tests and verify GREEN**

Run:

```powershell
python modules/development/scripts/test_checkpoint_yield.py
python modules/development/scripts/test_stage_order.py
```

Expected: exit 0 for both commands.

- [ ] **Step 5: Commit Task 2**

```powershell
git add modules/development/.gigacode/hooks/gates/gate_checkpoint_yield.py modules/development/scripts/test_checkpoint_yield.py
git commit -m "feat(flow): classify human checkpoint terminal yields"
```

---

### Task 3: Router Terminal Precedence and Fatal Boundary

**Files:**
- Modify: `modules/development/.gigacode/hooks/router.py` (`run_gate`, `decide`, new terminal helpers)
- Modify: `modules/development/.gigacode/hooks/gates/gate_integrity.py` (`run` violation result)
- Modify: `modules/development/scripts/test_checkpoint_yield.py`
- Modify: `modules/development/scripts/test_integrity.py`
- Test: `modules/development/scripts/test_router.py`

**Interfaces:**
- Produces internal gate record: `{"gate":str, "result":dict, "error":str, "safety_critical":bool}`.
- Produces: `resolve_terminal(event_name: str, final: dict, records: list[dict], config: dict, event: dict) -> dict`.
- Consumes terminal metadata from Task 2.
- A safety-critical gate execution failure returns a block result with `fatal: True`.
- A positive integrity mismatch returns `{"decision":"block", "fatal":True, "reason":...}`.

- [ ] **Step 1: Add RED precedence-matrix tests**

Load `router.py` as a module and call the wished-for API with synthetic records:

```python
router = load_hook("router")
CHECKPOINT = {
    "slug": "card", "approval_stage": "intake", "next_stage": "contract",
    "unmet": ["approval:intake"],
    "command": "python .gigacode/hooks/confirm.py intake card",
}
enabled = {"checkpoint_yield": {"enabled": True}}
event = {"session_id": "s"}
terminal = {"gate": "gate_checkpoint_yield", "error": "",
            "safety_critical": True,
            "result": {"decision": "allow", "terminal_yield": True,
                       "flow_status": "waiting_for_human",
                       "checkpoints": [CHECKPOINT]}}
normal_block = {"gate": "gate_stage_order", "error": "",
                "safety_critical": False,
                "result": {"decision": "block", "reason": "dirty code"}}
fatal_block = {"gate": "gate_integrity", "error": "tampered",
               "safety_critical": True,
               "result": {"decision": "block", "fatal": True,
                          "reason": "integrity violation"}}

final = router.resolve_terminal(
    "Stop", {"decision": "block", "reason": "dirty code"},
    [terminal, normal_block], {"checkpoint_yield": {"enabled": True}},
    {"session_id": "s"})
check("terminal_overrides_normal_block",
      final["decision"] == "allow"
      and final["flow_status"] == "waiting_for_human"
      and final["diagnostics"] == [{"gate": "gate_stage_order",
                                    "decision": "block",
                                    "reason": "dirty code"}], final)

final = router.resolve_terminal(
    "Stop", {"decision": "block"}, [terminal, fatal_block], enabled, event)
check("fatal_overrides_terminal", final["decision"] == "block", final)
```

Also assert:

- terminal + `ask` -> allow and the ask reason is diagnostic;
- no terminal -> the original aggregate object is unchanged;
- feature flag false -> original aggregate unchanged;
- duplicate `(gate, decision, reason)` records appear once in diagnostics;
- `terminal_yield` on `PreToolUse` -> fatal block;
- malformed checkpoint list -> fatal block;
- repeated terminal result passed through `apply_stop_budget` clears `stop:<session>` rather than incrementing it;
- `SEVERITY` is unchanged.

- [ ] **Step 2: Add RED fatal-integrity assertions**

In `test_integrity.py`, strengthen only positive violations:

```python
absent = gi.run(stop)
check("tamper_block_fatal",
      r["decision"] == "block" and r.get("fatal") is True, r)
check("untracked_block_fatal",
      r["decision"] == "block" and r.get("fatal") is True, r)
check("missing_block_fatal",
      r["decision"] == "block" and r.get("fatal") is True, r)
check("absent_manifest_not_fatal",
      absent["decision"] == "allow" and not absent.get("fatal"), absent)
```

- [ ] **Step 3: Run focused tests and verify RED**

Run:

```powershell
python modules/development/scripts/test_checkpoint_yield.py
python modules/development/scripts/test_integrity.py
```

Expected: `resolve_terminal` missing and integrity fatal assertions failing.

- [ ] **Step 4: Preserve provenance and mark safety failures fatal**

Keep `aggregate(results)` backward-compatible. In `decide`, retain both the raw result list and provenance records:

```python
results = []
records = []
# inside the gate loop
result, error = run_gate(gate_name, event, route.get("safety_critical", False))
records.append({"gate": gate_name, "result": result, "error": error,
                "safety_critical": bool(route.get("safety_critical", False))})
results.append(result)
```

Change the safety-critical exception branch in `run_gate` to include `fatal: True`; keep noncritical crash isolation unchanged.

- [ ] **Step 5: Implement terminal validation and resolution**

Add:

```python
def checkpoint_enabled(config):
    value = config.get("checkpoint_yield")
    return isinstance(value, dict) and value.get("enabled") is True

def _valid_checkpoint(item):
    return (isinstance(item, dict)
            and isinstance(item.get("slug"), str) and bool(item["slug"])
            and isinstance(item.get("approval_stage"), str)
            and isinstance(item.get("next_stage"), str)
            and isinstance(item.get("unmet"), list)
            and all(isinstance(x, str) for x in item["unmet"])
            and isinstance(item.get("command"), str))

def resolve_terminal(event_name, final, records, config, event):
    if not checkpoint_enabled(config):
        return final
    terminal_results = [r["result"] for r in records
                        if r["result"].get("terminal_yield") is True]
    fatal_records = [r for r in records
                     if r["result"].get("fatal") is True]
    if terminal_results and event_name != "Stop":
        return {"decision": "block", "fatal": True,
                "reason": "terminal_yield is legal only on Stop"}
    if fatal_records:
        return final
    if not terminal_results:
        return final

    checkpoints = []
    for result in terminal_results:
        if (result.get("decision") != "allow"
                or result.get("flow_status") != "waiting_for_human"):
            return {"decision": "block", "fatal": True,
                    "reason": "invalid terminal decision or flow_status"}
        batch = result.get("checkpoints")
        if not isinstance(batch, list) or not batch or not all(
                _valid_checkpoint(item) for item in batch):
            return {"decision": "block", "fatal": True,
                    "reason": "invalid terminal checkpoint payload"}
        checkpoints.extend(batch)

    seen = set()
    diagnostics = []
    for record in records:
        result = record["result"]
        if result.get("decision") == "allow":
            continue
        key = (record["gate"], result.get("decision"), result.get("reason", ""))
        if key in seen:
            continue
        seen.add(key)
        diagnostics.append({"gate": key[0], "decision": key[1], "reason": key[2]})

    checkpoints.sort(key=lambda item: (item["slug"], item["approval_stage"],
                                       item["next_stage"]))
    resolved = {"decision": "allow", "terminal_yield": True,
                "flow_status": "waiting_for_human",
                "checkpoints": checkpoints,
                "systemMessage": "WAITING FOR HUMAN: " + "; ".join(
                    item["command"] for item in checkpoints)}
    if diagnostics:
        resolved["diagnostics"] = diagnostics
    journal({"kind": "checkpoint_yield", "session": str(
        event.get("session_id", "default")), "checkpoints": checkpoints,
        "diagnostics": diagnostics})
    return resolved
```

In `decide`, call `resolve_terminal` after `aggregate(results)` and before `apply_stop_budget`.

- [ ] **Step 6: Mark positive integrity violations fatal**

In `gate_integrity.run`, add `"fatal": True` only to the mismatch/missing/extra block return. Keep no-manifest and pristine returns unchanged.

- [ ] **Step 7: Run Task 3 tests and verify GREEN**

Run:

```powershell
python modules/development/scripts/test_checkpoint_yield.py
python modules/development/scripts/test_integrity.py
python modules/development/scripts/test_router.py
```

Expected: all commands exit 0; router wire behavior for ordinary allow/ask/block stays unchanged.

- [ ] **Step 8: Commit Task 3**

```powershell
git add modules/development/.gigacode/hooks/router.py modules/development/.gigacode/hooks/gates/gate_integrity.py modules/development/scripts/test_checkpoint_yield.py modules/development/scripts/test_integrity.py
git commit -m "feat(router): resolve terminal checkpoint precedence"
```

---

### Task 4: Quiescent Latch, Mutating Effects, and Prompt Release

**Files:**
- Modify: `modules/development/.gigacode/hooks/router.py` (state helpers, route matching, PreToolUse/prompt lifecycle)
- Modify: `modules/development/scripts/test_checkpoint_yield.py`
- Test: `modules/development/scripts/test_router.py`

**Interfaces:**
- Produces: `load_checkpoint_state() -> {"version":1, "sessions":dict}`.
- Produces: `_sanitize_checkpoint_state(state: dict) -> dict`.
- Produces: `save_checkpoint_state(state: dict) -> str`, returning `""` on success or a bounded error string on failure.
- Produces: `arm_checkpoint(event: dict, checkpoints: list[dict]) -> str`.
- Produces: `release_checkpoint(event: dict) -> tuple[dict | None, str]`.
- Produces: `has_checkpoint_latch(event: dict) -> bool`.
- Produces: `matching_routes(config, event_name, tool_name, event) -> list[dict]` and `is_mutating_event(...) -> bool`.
- Extends `resolve_terminal` from Task 3 by arming the latch after fatal validation and before returning allow.

- [ ] **Step 1: Add RED state and lifecycle tests**

Point `router.CHECKPOINT_STATE_PATH` at a temporary directory and assert:

```python
error = router.arm_checkpoint({"session_id": "one"}, [CHECKPOINT])
check("arm_success", error == "" and router.has_checkpoint_latch(
      {"session_id": "one"}), error)
check("other_session_unlatched", not router.has_checkpoint_latch(
      {"session_id": "two"}))

prior, error = router.release_checkpoint({"session_id": "one"})
check("prompt_release", prior and error == ""
      and not router.has_checkpoint_latch({"session_id": "one"}), (prior, error))
```

Add cases for malformed JSON -> empty state, 51 sessions -> bounded to 50, overlong strings/checkpoint arrays -> truncated, and simulated `save_checkpoint_state` failure -> terminal result remains allow with a diagnostic.

- [ ] **Step 2: Add RED effect-boundary tests**

Use a synthetic config with `effect` metadata:

```python
cfg = {"checkpoint_yield": {"enabled": True}, "routes": [
    {"event": "PreToolUse", "tool_pattern": "^(Bash|Shell)$",
     "effect": "mutating", "gates": []},
    {"event": "PreToolUse", "tool_pattern": "ReadFile", "gates": []},
]}
check("bash_is_mutating", router.is_mutating_event(
      cfg, "PreToolUse", "Bash", {"tool_name": "Bash"}))
check("read_is_not_mutating", not router.is_mutating_event(
      cfg, "PreToolUse", "ReadFile", {"tool_name": "ReadFile"}))
```

Run `decide` with an armed same-session latch and assert:

- Bash -> top-level `block`, `flow_status=waiting_for_human`;
- WriteFile -> block;
- catch-all `future_patch_tool` -> block when its matching route is tagged mutating;
- ReadFile -> allow;
- same mutator in another session -> ordinary routing, not latch block;
- `UserPromptSubmit` releases latch and returns bounded `additionalContext`;
- the prompt release does not create `.gigacode/approvals/**`.

- [ ] **Step 3: Run focused tests and verify RED**

Run:

```powershell
python modules/development/scripts/test_checkpoint_yield.py
```

Expected: missing state/effect helpers or latch assertions fail.

- [ ] **Step 4: Implement bounded checkpoint state**

Add `import tempfile` beside the existing standard-library imports, then add
constants:

```python
CHECKPOINT_STATE_PATH = os.path.join(LOGS_DIR, "checkpoint-state.json")
CHECKPOINT_SESSION_LIMIT = 50
CHECKPOINT_ITEM_LIMIT = 8
CHECKPOINT_STRING_LIMIT = 500
```

Implement exact sanitization and tolerant loading:

```python
def _bounded_text(value, limit=CHECKPOINT_STRING_LIMIT):
    return value[:limit] if isinstance(value, str) else ""

def _sanitize_checkpoint(item):
    if not isinstance(item, dict):
        return None
    slug = _bounded_text(item.get("slug"))
    approval_stage = _bounded_text(item.get("approval_stage"))
    next_stage = _bounded_text(item.get("next_stage"))
    command = _bounded_text(item.get("command"))
    raw_unmet = item.get("unmet")
    if not (slug and approval_stage and next_stage and command
            and isinstance(raw_unmet, list)):
        return None
    unmet = [_bounded_text(value) for value in raw_unmet
             if isinstance(value, str)][:CHECKPOINT_ITEM_LIMIT]
    if not unmet:
        return None
    return {"slug": slug, "approval_stage": approval_stage,
            "next_stage": next_stage, "unmet": unmet,
            "command": command}

def _sanitize_checkpoint_state(state):
    sessions = state.get("sessions") if isinstance(state, dict) else None
    if not isinstance(sessions, dict):
        return {"version": 1, "sessions": {}}
    clean = {}
    for session_id, value in list(sessions.items())[-CHECKPOINT_SESSION_LIMIT:]:
        if not (isinstance(session_id, str) and isinstance(value, dict)
                and value.get("status") == "yielded"):
            continue
        checkpoints = [_sanitize_checkpoint(item)
                       for item in (value.get("checkpoints") or [])
                       if isinstance(item, dict)]
        checkpoints = [item for item in checkpoints
                       if item is not None][:CHECKPOINT_ITEM_LIMIT]
        if not checkpoints:
            continue
        clean[session_id[:150]] = {
            "status": "yielded",
            "created_at": _bounded_text(value.get("created_at")),
            "checkpoints": checkpoints,
        }
    return {"version": 1, "sessions": clean}

def load_checkpoint_state():
    empty = {"version": 1, "sessions": {}}
    try:
        with open(CHECKPOINT_STATE_PATH, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        return empty
    except (OSError, json.JSONDecodeError) as exc:
        journal({"kind": "checkpoint_state_invalid", "error": str(exc)[:500]})
        return empty
    if not isinstance(raw, dict) or raw.get("version") != 1:
        journal({"kind": "checkpoint_state_invalid",
                 "error": "expected version=1 object"})
        return empty
    return _sanitize_checkpoint_state(raw)
```

Use atomic same-directory replacement:

```python
def save_checkpoint_state(state):
    temp_path = ""
    try:
        state_dir = os.path.dirname(CHECKPOINT_STATE_PATH)
        os.makedirs(state_dir, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(
            prefix="checkpoint-state-", suffix=".tmp", dir=state_dir)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(_sanitize_checkpoint_state(state), handle,
                      ensure_ascii=False)
        os.replace(temp_path, CHECKPOINT_STATE_PATH)
        return ""
    except OSError as exc:
        try:
            if temp_path:
                os.remove(temp_path)
        except OSError:
            pass
        return str(exc)[:CHECKPOINT_STRING_LIMIT]
```

Add the lifecycle functions:

```python
def _checkpoint_session(event):
    return str(event.get("session_id", "default"))[:150]

def has_checkpoint_latch(event):
    state = load_checkpoint_state()
    return _checkpoint_session(event) in state["sessions"]

def arm_checkpoint(event, checkpoints):
    state = load_checkpoint_state()
    state["sessions"][_checkpoint_session(event)] = {
        "status": "yielded",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "checkpoints": checkpoints,
    }
    return save_checkpoint_state(state)

def release_checkpoint(event):
    state = load_checkpoint_state()
    prior = state["sessions"].pop(_checkpoint_session(event), None)
    if prior is None:
        return None, ""
    error = save_checkpoint_state(state)
    if error:
        try:
            os.remove(CHECKPOINT_STATE_PATH)
        except OSError:
            pass
        journal({"kind": "checkpoint_release_failed", "error": error})
    return prior, error
```

Deleting the whole state file after a failed session-specific release is an
intentional fail-open fallback for a defense-in-depth latch; it is safer than
leaving every affected session permanently quiescent and does not alter any
approval or stage predicate.

- [ ] **Step 5: Share route matching and enforce effects once**

Extract the existing event/tool/agent matching conditions from `decide`:

```python
def matching_routes(config, event_name, tool_name, event):
    matched = []
    for route in config.get("routes", []):
        if route.get("event") != event_name:
            continue
        pattern = route.get("tool_pattern")
        if pattern and not re.search(pattern, tool_name):
            continue
        agent_pattern = route.get("agent_pattern")
        if agent_pattern:
            agent = ""
            for key in ("agent_type", "subagent_type", "agent_name"):
                value = event.get(key)
                if isinstance(value, str) and value:
                    agent = value
                    break
            if not re.search(agent_pattern, agent):
                continue
        matched.append(route)
    return matched

def is_mutating_event(config, event_name, tool_name, event):
    return any(route.get("effect") == "mutating"
               for route in matching_routes(
                   config, event_name, tool_name, event))
```

At the beginning of `decide`, after initializing records/results:

```python
if checkpoint_enabled(config) and event_name == "UserPromptSubmit":
    prior, release_error = release_checkpoint(event)
    if prior:
        commands = [item.get("command", "")
                    for item in prior.get("checkpoints", [])
                    if item.get("command")]
        results.append({"decision": "allow", "additionalContext":
            "Previous turn yielded at a human checkpoint; approval is "
            "re-evaluated from durable markers. "
            + "; ".join(commands)[:800]})
    if release_error:
        journal({"kind": "checkpoint_release_failed",
                 "error": release_error})

if (checkpoint_enabled(config) and event_name == "PreToolUse"
        and has_checkpoint_latch(event)
        and is_mutating_event(config, event_name, tool_name, event)):
    final = {"decision": "block", "flow_status": "waiting_for_human",
             "reason": "Human checkpoint is quiescent; wait for a new human prompt."}
    journal({"kind": "checkpoint_mutation_block", "tool": tool_name})
    return final
```

Iterate over `matching_routes(...)` for ordinary gates so effect detection and
actual routing cannot drift.

- [ ] **Step 6: Arm the latch from `resolve_terminal`**

Before returning the terminal allow:

```python
latch_error = arm_checkpoint(event, checkpoints)
if latch_error:
    resolved.setdefault("diagnostics", []).append({
        "gate": "checkpoint_state", "decision": "allow",
        "reason": "checkpoint latch persistence failed: " + latch_error})
    journal({"kind": "checkpoint_latch_write_failed", "error": latch_error})
```

Do not change `resolved["decision"]` on latch failure.

- [ ] **Step 7: Run Task 4 tests and verify GREEN**

Run:

```powershell
python modules/development/scripts/test_checkpoint_yield.py
python modules/development/scripts/test_router.py
python modules/development/scripts/test_projection.py
```

Expected: all commands exit 0; ordinary route matching/journaling remains compatible.

- [ ] **Step 8: Commit Task 4**

```powershell
git add modules/development/.gigacode/hooks/router.py modules/development/scripts/test_checkpoint_yield.py
git commit -m "feat(router): enforce quiescent checkpoint latch"
```

---

### Task 5: Production Wiring and End-to-End Regression

**Files:**
- Modify: `modules/development/.gigacode/hooks/router.config.json`
- Modify: `modules/development/scripts/test_checkpoint_yield.py`
- Test: `modules/development/scripts/test_router.py`
- Test: `modules/development/scripts/test_stage_order.py`
- Test: `modules/development/scripts/test_gates.py`
- Test: `modules/development/scripts/test_integrity.py`
- Test: `modules/development/scripts/test_bug_flow.py`
- Test: `modules/development/scripts/test_scope_guard.py`
- Test: `modules/development/scripts/test_verdict.py`
- Test: `modules/development/scripts/test_observer.py`
- Test: `modules/development/scripts/spike_checkpoint_yield.py`

**Interfaces:**
- Consumes every interface from Tasks 1-4.
- Produces enabled production config: `"checkpoint_yield": {"enabled": true}`.
- Produces a dedicated safety-critical Stop route containing exactly `gate_integrity` and `gate_checkpoint_yield`.
- Produces `effect: mutating` metadata on Bash, canonical writer, and catch-all mutator routes.
- Leaves the ordinary Stop gate order unchanged except removal of `gate_integrity` from its tail.

- [ ] **Step 1: Add a RED copied-hooks end-to-end scenario**

Extend `test_checkpoint_yield.py` with helpers equivalent to the proven spike:

```python
import subprocess

def run_router(router, event_name, payload, fixture):
    env = dict(os.environ)
    env["GIGACODE_ROOT"] = fixture
    proc = subprocess.run(
        [sys.executable, router, "--event", event_name],
        input=json.dumps(payload).encode("utf-8"),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=env, timeout=30)
    if proc.returncode != 0:
        raise SystemExit(proc.stderr.decode("utf-8", errors="replace"))
    return json.loads(proc.stdout.decode("utf-8"))

def make_hooks_copy():
    temp_root = tempfile.mkdtemp(prefix="checkpoint-production-hooks-")
    copied = os.path.join(temp_root, "hooks")
    shutil.copytree(HOOKS, copied)
    return temp_root, os.path.join(copied, "router.py")

def make_e2e_fixture():
    fixture = tempfile.mkdtemp(prefix="checkpoint-production-flow-")
    write(fixture, ".gigacode/stages.json",
          open(os.path.join(ROOT, ".gigacode", "stages.json"),
               encoding="utf-8").read())
    write(fixture, "docs/development/card/intake.json",
          {"task_type": "feature"})
    write(fixture, "openspec/changes/card/proposal.md",
          "# Proposal\n\n## Why\nNeed a checkpoint.\n\n"
          "## What Changes\nExercise terminal yield.\n")
    write(fixture, "src/App.kt", "class App\n")
    subprocess.run(["git", "init", "-q"], cwd=fixture, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return fixture
```

Copy the production hooks into a temporary directory, create a temporary Git
fixture with complete feature intake/proposal, no approval, and dirty product
code, then assert:

```python
hooks_root, router = make_hooks_copy()
fixture = make_e2e_fixture()
stop_payload = {"session_id": "e2e",
                "last_assistant_message": "Waiting for intake approval."}
proposal_write = {
    "session_id": "e2e", "tool_name": "WriteFile",
    "tool_input": {"file_path": "openspec/changes/card/proposal.md"},
}
contract_write = {
    "session_id": "e2e", "tool_name": "WriteFile",
    "tool_input": {"file_path": "docs/development/card/contract.json"},
}
read_payload = {
    "session_id": "e2e", "tool_name": "ReadFile",
    "tool_input": {"file_path": "openspec/changes/card/proposal.md"},
}
correction_prompt = {
    "session_id": "e2e", "prompt": "Revise intake before approval.",
}
stop = run_router(router, "Stop", stop_payload, fixture)
check("e2e_stop_terminal_allow",
      stop["decision"] == "allow"
      and stop["flow_status"] == "waiting_for_human"
      and bool(stop.get("diagnostics")), stop)

mutation = run_router(router, "PreToolUse", proposal_write, fixture)
check("e2e_latched_mutation_denied", mutation["decision"] == "block", mutation)

read = run_router(router, "PreToolUse", read_payload, fixture)
check("e2e_latched_read_allowed", read["decision"] == "allow", read)

run_router(router, "UserPromptSubmit", correction_prompt, fixture)
check("e2e_prompt_releases_intake_edit",
      run_router(router, "PreToolUse", proposal_write, fixture)["decision"] == "allow")
check("e2e_prompt_does_not_open_contract",
      run_router(router, "PreToolUse", contract_write, fixture)["decision"] == "block")
```

Call copied `confirm.py` with the same fixture root:

```python
env = dict(os.environ)
env["GIGACODE_ROOT"] = fixture
confirm = os.path.join(hooks_root, "hooks", "confirm.py")
proc = subprocess.run(
    [sys.executable, confirm, "intake", "card"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=30)
check("e2e_confirm_succeeds", proc.returncode == 0,
      proc.stderr.decode("utf-8", errors="replace"))
check("e2e_contract_after_approval",
      run_router(router, "PreToolUse", contract_write, fixture)["decision"]
      == "allow")
```

Replace the proposal with an incomplete one and assert Stop remains block
without `waiting_for_human`. Insert `try:` immediately after
`fixture = make_e2e_fixture()`, indent every payload/assertion through the
incomplete-Stop check under it, and append:

```python
finally:
    shutil.rmtree(fixture, ignore_errors=True)
    shutil.rmtree(hooks_root, ignore_errors=True)
```

Fixture cleanup is unconditional even when the first check fails.

- [ ] **Step 2: Run the end-to-end test and verify RED**

Run:

```powershell
python modules/development/scripts/test_checkpoint_yield.py
```

Expected: production config does not route the new gate or effect metadata, so `e2e_stop_terminal_allow` fails with the current Stop block.

- [ ] **Step 3: Wire the production config**

Add the top-level flag:

```json
"checkpoint_yield": {"enabled": true}
```

Add `"effect": "mutating"` to:

- the Bash/Shell PreToolUse route;
- every canonical Write/WriteFile/Edit/MultiEdit/NotebookEdit PreToolUse route;
- the catch-all mutator-name PreToolUse route.

Insert before the ordinary Stop route:

```json
{
  "event": "Stop",
  "gates": ["gate_integrity", "gate_checkpoint_yield"],
  "safety_critical": true
}
```

Remove only `gate_integrity` from the ordinary Stop list. Keep this order:

```json
["validate_development_output", "gate_spec_structure", "gate_build",
 "gate_repro", "gate_verdict", "gate_stage_order"]
```

- [ ] **Step 4: Add config invariants to the focused test**

Read live `router.config.json` and assert:

```python
check("config_checkpoint_enabled",
      config.get("checkpoint_yield") == {"enabled": True}, config)
critical = [r for r in config["routes"]
            if r.get("event") == "Stop" and r.get("safety_critical")]
check("config_terminal_critical_route",
      len(critical) == 1 and critical[0]["gates"] ==
      ["gate_integrity", "gate_checkpoint_yield"], critical)
check("config_integrity_runs_once",
      sum(r.get("gates", []).count("gate_integrity")
          for r in config["routes"]) == 1, config)
```

Also assert every route matching Bash, canonical writers, or the catch-all
mutator pattern has `effect == "mutating"`, while the UserPromptSubmit route
does not.

- [ ] **Step 5: Run focused and neighboring suites**

Run:

```powershell
python modules/development/scripts/test_checkpoint_yield.py
python modules/development/scripts/test_router.py
python modules/development/scripts/test_stage_order.py
python modules/development/scripts/test_integrity.py
```

Expected: all commands exit 0.

- [ ] **Step 6: Run the full affected regression matrix**

Run each command and record its exit code/check count:

```powershell
python modules/development/scripts/test_bug_flow.py
python modules/development/scripts/test_gates.py
python modules/development/scripts/test_scope_guard.py
python modules/development/scripts/test_verdict.py
python modules/development/scripts/test_observer.py
python modules/development/scripts/test_projection.py
python modules/development/scripts/test_prompt_consistency.py
python modules/development/scripts/test_preflight.py
python modules/development/scripts/test_quality_gates.py
python modules/development/scripts/test_test_dispatch.py
python modules/development/scripts/test_module_map.py
python modules/development/scripts/spike_checkpoint_yield.py
```

Expected: every command exits 0. The spike remains an isolated protocol proof;
the new end-to-end case is the production-config proof.

- [ ] **Step 7: Verify disabled-feature compatibility**

In a temporary copied config set `checkpoint_yield.enabled=false`, run the same
complete-intake Stop fixture, and assert it returns the legacy normal aggregate
(`block` in the dirty-code fixture) without arming
`logs/checkpoint-state.json`.

- [ ] **Step 8: Verify diff scope and syntax**

Run:

```powershell
git diff --check
git status --short
python -m json.tool modules/development/.gigacode/hooks/router.config.json
```

Expected tracked scope:

```text
modules/development/.gigacode/hooks/router.py
modules/development/.gigacode/hooks/router.config.json
modules/development/.gigacode/hooks/gates/_stage.py
modules/development/.gigacode/hooks/gates/gate_checkpoint_yield.py
modules/development/.gigacode/hooks/gates/gate_integrity.py
modules/development/.gigacode/hooks/confirm.py
modules/development/scripts/test_checkpoint_yield.py
plus only directly required edits to existing affected tests
```

Do not add runtime `logs/checkpoint-state.json`, approvals, temporary fixtures,
or `__pycache__` files.

- [ ] **Step 9: Commit Task 5**

```powershell
git add modules/development/.gigacode/hooks/router.config.json modules/development/scripts/test_checkpoint_yield.py
git commit -m "feat(flow): enable production checkpoint terminal yield"
```

If Task 5 required a direct compatibility edit in an existing test, include
that exact test file in this commit. Production Python changes belong to their
Tasks 1-4 commits and must not be silently mixed here.

---

## Post-Implementation Operator Gate: Integrity Baseline and Live Runtime

This gate requires the human/operator and is not satisfied by offline tests.
Do not claim the live deadlock fixed until it passes.

- [ ] **Operator Step 1: Review intended enforcement diff**

Confirm only the files listed in Task 5’s expected scope changed and review all
new code under `.gigacode/hooks` before regenerating integrity state.

- [ ] **Operator Step 2: Regenerate the integrity manifest out of band**

From the deployed module root, as the human/operator:

```powershell
python .gigacode/hooks/integrity.py generate
python .gigacode/hooks/integrity.py verify
```

Expected: generation names the manifest and file count; verification exits 0.
If the deployment intentionally has no integrity manifest, record that S2 is
inactive and do not represent the live fatal-integrity case as accepted.

- [ ] **Operator Step 3: Reproduce the formerly looping checkpoint**

Use the real Qwen/GigaCode runtime:

1. create a valid feature intake/proposal without approval;
2. retain the dirty-code/stale-task condition from the incident;
3. let the model issue Stop;
4. verify one terminal `allow` with `flow_status=waiting_for_human`;
5. verify control visibly returns to the human with no repeated Stop/UserPrompt cycle.

- [ ] **Operator Step 4: Verify stage lock and correction flow**

Before approval, verify a contract write is denied. Send a human correction
prompt and verify intake edits are allowed on that new turn but the contract
write remains denied. Stop again and verify another terminal yield.

- [ ] **Operator Step 5: Verify real approval flow**

Run:

```powershell
python .gigacode/hooks/confirm.py intake <slug>
```

Send the next prompt and verify the contract stage opens from the durable
marker. Confirm no approval was inferred from prompt text.

- [ ] **Operator Step 6: Verify fatal precedence in a controlled deployment fixture**

Modify one manifested enforcement file in a disposable deployment fixture,
issue Stop at an otherwise ready checkpoint, and verify the result remains
`block` with the integrity reason. Restore the file and verify integrity before
continuing.

- [ ] **Operator Step 7: Record acceptance evidence**

Capture the relevant `decisions.jsonl` records showing:

```text
checkpoint_yield -> final Stop allow
checkpoint_mutation_block -> PreToolUse deny (synthetic or host-emitted)
UserPromptSubmit -> latch release
pre-approval contract write -> deny
post-confirm contract write -> allow
integrity violation -> fatal Stop block
```

The rollout is accepted only when the offline matrix and all applicable live
steps pass.

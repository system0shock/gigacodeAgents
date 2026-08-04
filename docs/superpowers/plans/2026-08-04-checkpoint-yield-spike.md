# Checkpoint Yield Spike Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prove or falsify that a complete intake waiting only for human approval can map Stop to terminal `allow` without opening the contract stage.

**Architecture:** A standalone spike script builds a temporary Git fixture and copies the real development hooks into a temporary hook installation. It first runs the unmodified router to reproduce the Stop block, then adds a temporary checkpoint classifier and a temporary router aggregation overlay that maps `waiting_for_human` to Stop `allow` while retaining block diagnostics.

**Tech Stack:** Python 3 standard library, existing GigaCode Python hooks, temporary Git repositories.

## Global Constraints

- Do not modify the production hook implementation or real flow artifacts.
- Do not depend on native `ask` behavior.
- Derive `waiting_for_human` from complete agent-owned intake predicates plus an unmet human-owned approval predicate.
- Preserve the durable approval marker as the only stage-advancement truth.
- Preserve the original Stop block reasons as diagnostics after terminal yield.

---

### Task 1: Build and Run the Isolated Checkpoint-Yield Experiment

**Files:**
- Create: `modules/development/scripts/spike_checkpoint_yield.py`
- Reference: `modules/development/.gigacode/hooks/router.py`
- Reference: `modules/development/.gigacode/hooks/gates/gate_stage_order.py`
- Reference: `modules/development/.gigacode/hooks/gates/_stage.py`

**Interfaces:**
- Consumes: router CLI JSON protocol (`python router.py --event <event>`), `GIGACODE_ROOT`, `_stage.stage_entry_requires()`, and `_stage.predicate_holds()`.
- Produces: a process exit code of `0` only when all spike assertions pass, plus a JSON summary containing `baseline_stop`, `experimental_stop`, `contract_before_approval`, `contract_after_approval`, and `incomplete_intake_stop`.

- [ ] **Step 1: Write the spike assertions before the experimental overlay**

Create a self-contained script whose fixture uses this stage document and data:

```python
STAGES = {
    "version": 1,
    "intake_required": {"feature": []},
    "contract_required": ["scope_globs", "modules"],
    "stages": [
        {"id": "intake", "order": 0,
         "writes": ["docs/development/*/intake.json",
                    "openspec/changes/*/proposal.md"],
         "entry_requires": []},
        {"id": "contract", "order": 1,
         "writes": ["docs/development/*/contract.json"],
         "entry_requires": [{"type": "intake_complete"},
                            {"type": "approval", "stage": "intake"}]},
    ],
}

INTAKE = {"task_type": "feature"}
PROPOSAL = "# Proposal\n\n## Why\nNeed a mock.\n\n## What Changes\nTest yielding.\n"
```

The script must copy `.gigacode/hooks`, replace the temporary router config with only these routes, and create untracked `src/App.kt` so the real Stop invariant reports the dirty-code violation:

```python
ROUTES = [
    {"event": "PreToolUse", "tool_pattern": "^WriteFile$",
     "gates": ["gate_stage_order"], "safety_critical": True},
    {"event": "Stop", "gates": ["gate_stage_order"]},
]
```

Before installing any overlay, assert:

```python
baseline_stop["decision"] == "block"
contract_before_approval["decision"] == "block"
```

- [ ] **Step 2: Run the baseline to verify the bug is reproduced**

Run:

```powershell
python modules/development/scripts/spike_checkpoint_yield.py --baseline-only
```

Expected: exit `0`, output contains `baseline_stop=block` and `contract_before_approval=block`. The command must not write outside temporary directories.

- [ ] **Step 3: Add the minimal temporary checkpoint classifier and aggregation overlay**

The script must write `gate_checkpoint_yield.py` only into the copied hooks. Its `run(event)` implementation must:

```python
for slug in sorted(_stage.active_slugs()):
    contract = next(stage for stage in doc["stages"]
                    if stage.get("id") == "contract")
    outcomes = [(pred, *_stage.predicate_holds(pred, slug, cfg))
                for pred in _stage.stage_entry_requires(contract, slug)]
    agent_unmet = [label for pred, ok, label in outcomes
                   if not ok and pred.get("type") != "approval"]
    human_unmet = [label for pred, ok, label in outcomes
                   if not ok and pred.get("type") == "approval"]
    if not agent_unmet and human_unmet:
        return {"decision": "allow", "terminal_yield": True,
                "flow_status": "waiting_for_human", "slug": slug,
                "checkpoint": human_unmet}
```

Patch only the copied router so that, after normal aggregation and before `apply_stop_budget`, a `terminal_yield` result on Stop changes the final wire decision to `allow`, copies `flow_status`, `slug`, and `checkpoint`, and stores every original blocking reason in `diagnostics`.

Add the temporary gate to the copied Stop route. Do not add or emit an `ask` decision.

- [ ] **Step 4: Assert experimental liveness and preserved enforcement**

Run two identical Stop events and assert both return:

```python
result["decision"] == "allow"
result["flow_status"] == "waiting_for_human"
result["checkpoint"] == ["approval:intake"]
result["diagnostics"]
```

Assert the contract write still returns `block` before approval and that no result contains `decision == "ask"`.

Create a valid intake approval by invoking the copied `confirm.py` with `GIGACODE_ROOT` pointing at the fixture, then assert the same contract write returns `allow`.

Replace the substantive proposal with an empty `## What Changes` section and assert experimental Stop returns `block` without `flow_status=waiting_for_human`.

- [ ] **Step 5: Run the complete spike and existing focused tests**

Run:

```powershell
python modules/development/scripts/spike_checkpoint_yield.py
python modules/development/scripts/test_stage_order.py
python modules/development/scripts/test_router.py
```

Expected: spike exits `0` with every assertion reported as `ok`; existing stage-order and router suites exit `0`.

- [ ] **Step 6: Commit the spike separately**

```powershell
git add modules/development/scripts/spike_checkpoint_yield.py docs/superpowers/plans/2026-08-04-checkpoint-yield-spike.md
git commit -m "test: spike terminal yield at human checkpoint"
```

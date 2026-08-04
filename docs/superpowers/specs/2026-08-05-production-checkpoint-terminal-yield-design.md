# Production Checkpoint Terminal Yield

## Status

- Date: 2026-08-05
- Scope: `modules/development` production hooks
- Input evidence:
  - repeated Stop loop in `DEBUG/decisions.jsonl` during intake;
  - isolated spike in `modules/development/scripts/spike_checkpoint_yield.py`;
  - current router, stage resolver, approval marker, and integrity contracts.
- Supersedes: the unimplemented `human_wait`-as-severity approach described in
  `docs/superpowers/plans/2026-07-04-human-wait-yield.md`.

## Problem

The development flow currently treats every Stop blocker as evidence that the
agent must continue working. That assumption is false at a human checkpoint.

At the observed intake checkpoint:

1. the agent-owned intake artifacts were complete;
2. the next transition required a human approval marker;
3. the model attempted to end its turn and wait;
4. ordinary Stop gates reported dirty code, stage-order, and other flow
   violations;
5. the router returned `block`, so the runtime resumed the model;
6. the same state produced the same Stop result indefinitely.

The deadlock is not “the flow wants to advance but cannot.” The flow must stay
locked. The deadlock is “the agent needs to yield control to a human but Stop is
also used as the completion gate.”

Native `ask` is not a solution: in the target runtime an `ask` hook can silently
degrade to `deny`. The protocol therefore cannot depend on `ask` for liveness.

## Goals

1. Let a model end its turn when a mechanically verified checkpoint is waiting
   only for a human.
2. Keep the next stage locked until a valid durable approval marker exists.
3. Preserve ordinary Stop violations as diagnostics instead of using them to
   keep the model running.
4. Keep control-plane corruption and safety-critical hook failures as hard
   blockers.
5. Prevent effectful tool calls after a checkpoint yield until a new human
   prompt begins the next turn.
6. Allow the human to request intake/contract corrections on the next turn
   without implicitly approving anything.
7. Keep the design independent of model wording and native `ask` behavior.

## Non-goals

- Redesigning approval UX or replacing `confirm.py`/observer confirmation.
- Treating checkpoint yield as successful completion of the development flow.
- Adding a universal Stop retry circuit breaker or auto-degrading blocks.
- Optimizing or short-circuiting the existing Stop gate suite in this change.
- Solving every stale/multiple-feature cleanup problem.
- Relaxing stage, scope, git, machine-owned artifact, or approval enforcement.

## Decision

Checkpoint yield is a second decision axis, independent from the existing
`allow < ask < block` permission severity.

The router resolves a Stop using this precedence:

1. fatal control-plane failure -> `block`;
2. verified human checkpoint -> terminal `allow` with diagnostics;
3. otherwise -> the existing aggregate decision.

This is intentionally not a new `human_wait` severity. A severity is reduced to
one maximum value, so a mixed result (`human_wait` plus an ordinary `block`)
would still block and reproduce the incident. A terminal axis can allow the
turn to end while retaining all normal flow blockers as data.

## Semantics

The design separates three concepts:

- **Turn termination:** whether the current model turn may end.
- **Stage advancement:** whether writes belonging to the next stage are legal.
- **Flow completion:** whether delivery requirements are satisfied.

At a human checkpoint the state is:

```text
turn termination = yield
stage advancement = blocked
flow completion = false
```

Wire-level `Stop: allow` means only “accept the end of this turn.” It does not
mean “approve,” “advance,” or “complete.” Approval truth remains exclusively a
valid marker under `.gigacode/approvals/<slug>/<stage>.ok`.

## Architecture

### 1. Shared approval readiness

`gates/_stage.py` gains a pure, read-only approval readiness function used by
both the checkpoint classifier and `confirm.py`.

Conceptual contract:

```python
approval_readiness(stage, slug, doc) -> {
    "ready": bool,
    "unmet": [str],
}
```

It must represent the conditions a human-facing confirmation can validate
before writing a marker:

- intake semantic completeness (`intake_complete`);
- contract semantic completeness (`contract_complete`);
- required hash-bound artifacts from `approval_required`;
- `tasks.md` presence for feature and Tier 2 contract confirmation;
- current flow-specific requirements, including collapsed bug intake rules.

`confirm.py` remains the only marker writer. It consumes the shared readiness
result, then performs the existing marker binding and bug-flow collapse writes.
This prevents the classifier from announcing a checkpoint that `confirm.py`
would reject.

### 2. Checkpoint classifier gate

A new safety-critical Stop gate, `gate_checkpoint_yield.py`, derives checkpoint
state only from repository artifacts, `stages.json`, predicates, and approval
markers. It never inspects `last_assistant_message`.

For every slug returned by the existing `active_slugs()` boundary, it finds the
first non-enterable applicable stage after the current stage and evaluates its
entry predicates.

A slug is `waiting_for_human` only when:

1. at least one unmet frontier predicate has type `approval`;
2. every other frontier predicate is satisfied;
3. `approval_readiness` is ready for every missing approval;
4. the corresponding approval marker is absent or invalid.

Missing artifacts, invalid fields, red facts, and verdicts are agent/machine
work, not human checkpoints. An unknown predicate or unreadable stage
configuration is a control-plane error and follows the fatal boundary below.

The gate returns a normal `decision: allow` plus terminal metadata:

```json
{
  "decision": "allow",
  "terminal_yield": true,
  "flow_status": "waiting_for_human",
  "checkpoints": [
    {
      "slug": "feature-slug",
      "approval_stage": "intake",
      "next_stage": "contract",
      "unmet": ["approval:intake"],
      "command": "python .gigacode/hooks/confirm.py intake feature-slug"
    }
  ]
}
```

Checkpoint records are sorted deterministically by slug and stage. If at least
one active slug has a valid human checkpoint, the turn may yield. Violations on
other active/stale slugs remain diagnostics. This liveness choice cannot open a
stage because every write is still checked against its own predicates and
approval markers.

### 3. Router terminal resolution

The Stop route keeps running its current gates. This preserves current
diagnostics, timing behavior, and machine-owned producers; performance
short-circuiting is a separate follow-up.

Internally the router retains gate provenance while aggregating:

```text
gate name + decision + reason + error + fatal flag + terminal metadata
```

After normal aggregation and before `apply_stop_budget`, a new terminal
resolver applies the precedence matrix:

| Fatal result | Terminal checkpoint | Normal aggregate | Final Stop |
|---|---|---|---|
| yes | any | any | `block` |
| no | yes | `allow`/`ask`/`block` | `allow` + `waiting_for_human` |
| no | no | any | unchanged |

On terminal yield the router:

- returns top-level `decision: allow`;
- copies `flow_status` and `checkpoints`;
- emits a concise human handoff in `systemMessage` as best-effort UX;
- places ordinary non-allow gate results in structured `diagnostics` entries
  (`gate`, `decision`, `reason`), deduplicated by the full tuple;
- journals a `checkpoint_yield` record with session and checkpoint identity;
- arms the quiescent latch;
- passes the result to `apply_stop_budget`, which sees `allow` and resets the
  Stop-block counter.

The terminal resolver is legal only for `Stop`. Terminal metadata on any other
event is a programming/configuration error and fails closed.

### 4. Fatal boundary

Terminal yield overrides normal flow and quality blockers, including:

- missing stage approval;
- dirty or premature product code;
- incomplete delivery/build/spec requirements unrelated to checkpoint
  readiness;
- scope and stage-order diagnostics from stale active slugs.

It does not override:

- unreadable/invalid router configuration;
- an internal router exception;
- a crash or invalid result from a route marked `safety_critical`;
- a positive `gate_integrity` control-plane violation;
- an invalid terminal payload from the classifier.

`run_gate` marks safety-critical execution failures as `fatal: true` in its
internal record. `gate_integrity` marks a detected integrity violation fatal.
The config places `gate_integrity` and `gate_checkpoint_yield` in a dedicated
safety-critical Stop route; `gate_integrity` is removed from the ordinary Stop
route to avoid duplicate execution.

An absent integrity manifest keeps its current fail-open behavior and is not a
fatal violation.

### 5. Quiescent checkpoint latch

Terminal Stop should already end runtime activity. A latch adds defense in
depth in case the host emits another tool call after the yield and makes the
handoff state observable across hook processes.

The router stores bounded session state in a separate protected file:

```text
.gigacode/logs/checkpoint-state.json
```

It must not reuse `router-state.json`; that loader intentionally accepts only
small integer counters as an anti-seeding invariant.

State shape:

```json
{
  "version": 1,
  "sessions": {
    "session-id": {
      "status": "yielded",
      "created_at": "ISO-8601",
      "checkpoints": []
    }
  }
}
```

The loader is tolerant and size-bounded. The writer uses same-directory
temporary-file replacement. At most 50 session entries and bounded strings /
checkpoint counts are retained.

Lifecycle:

```text
verified Stop checkpoint
    -> persist latch
    -> Stop allow / turn ends
    -> mutating PreToolUse for same session: deny
    -> next UserPromptSubmit: remove latch
    -> normal gates re-evaluate artifacts and approval markers
```

Latch persistence is defense in depth, not approval truth. Failure to write it
is journaled and attached as a diagnostic but must not convert terminal yield
back to `block`, because that would restore the liveness deadlock. Stage gates
still prevent advancement.

A malformed state file is treated as empty and journaled. It must not brick all
sessions. The protected `.gigacode` path, normal stage gates, and successful
Stop termination remain the primary safety boundaries.

### 6. Mutating tool boundary

Quiescence is enforced once per event in the router, before normal PreToolUse
gate routing. It is not implemented as another gate attached to every write
route, because overlapping canonical and catch-all routes would duplicate the
decision and future routes could omit it.

Relevant PreToolUse routes receive an explicit config attribute:

```json
{"effect": "mutating"}
```

The attribute is applied to:

- Bash/Shell routes (all shell calls are blocked while latched, even if a
  particular command appears read-only);
- canonical Write/Edit/MultiEdit/NotebookEdit routes;
- the catch-all mutator-name route for MCP/Serena and future tools.

If any matching route is marked mutating, an active latch returns `block` /
wire-level `deny` with `flow_status: waiting_for_human`. Read-only tools remain
allowed. This deny is intentional and does not use `ask`.

### 7. New human prompt

At `UserPromptSubmit`, before ordinary prompt gates run, the router removes the
latch for that session and adds bounded context describing the prior
checkpoint.

The prompt itself never:

- writes an approval marker;
- treats “yes” or similar text as approval;
- changes stage predicates;
- assumes the human ran `confirm.py`.

After latch release, the agent may revise artifacts owned by the current stage.
Writes belonging to later stages still hit `gate_stage_order` and remain denied
until a valid marker exists. If the human confirmed out of band, the next
normal gate evaluation observes the marker and permits the transition.

## Event Flows

### Complete intake, no approval

1. Agent writes valid intake artifacts.
2. Stop gates run and may emit ordinary blocks.
3. Classifier verifies that only `approval:intake` is missing at the frontier.
4. No fatal result exists.
5. Router converts Stop to terminal `allow`, preserves blocks as diagnostics,
   stores the latch, and ends the turn.
6. Contract writes remain blocked because the marker does not exist.

### Human requests corrections

1. `UserPromptSubmit` clears the session latch.
2. No approval marker is created.
3. Agent may edit intake-owned artifacts.
4. The changed artifact invalidates any previously bound marker under existing
   rules.
5. A later complete intake Stop yields again.

### Human approves

1. Human runs `confirm.py` or uses the observer confirmation endpoint.
2. The durable marker is written and bound to the reviewed artifacts.
3. Human sends the next prompt.
4. Latch clears; stage predicates observe the valid marker.
5. Contract-stage writes are allowed.

### Incomplete intake

1. `approval_readiness` reports agent-owned unmet requirements.
2. Classifier emits no terminal yield.
3. Existing Stop aggregate remains authoritative and may block the agent.

### Control-plane failure

1. Integrity or safety-critical classifier execution reports fatal.
2. Fatal precedence returns Stop `block`, even if another result contains a
   checkpoint.
3. The reason names the existing human escape hatch.

## Failure and Compatibility Rules

- No checkpoint path emits `ask`.
- Existing `ask` behavior outside this feature is unchanged.
- Existing normal Stop aggregation is unchanged when no terminal checkpoint
  exists.
- Existing approval marker format and hash binding remain unchanged.
- Existing Stop budget never auto-degrades; terminal yield simply does not
  count as a block.
- Repeated identical checkpoint Stops are idempotent terminal allows.
- Checkpoint state is session-keyed; missing session IDs use the router's
  existing `default` convention and are bounded like other state.
- Journal and `systemMessage` are observability/UX, not enforcement truth.

## Configuration and Rollout

`router.config.json` gains a scoped flag:

```json
"checkpoint_yield": {"enabled": true}
```

When disabled, the classifier metadata and latch policy are ignored and the
router uses current Stop behavior. The flag is a deployment rollback lever,
not an agent-accessible bypass; config remains protected by `git_guard` and the
integrity workflow.

Deployment sequence:

1. ship code and config with offline tests;
2. regenerate the integrity manifest out of band after the intended hook
   changes;
3. run the live acceptance scenario below;
4. retain the old Stop behavior behind the scoped flag for one rollout window.

## Test Strategy

### Shared readiness

- complete/incomplete feature intake;
- complete/incomplete bug intake for each tier;
- contract with and without required contract fields/tasks;
- readiness and `confirm.py` accept/reject parity;
- stale/missing approval marker behavior.

### Classifier

- complete intake + missing approval -> checkpoint;
- incomplete intake -> no checkpoint;
- complete contract + missing approval -> checkpoint;
- missing red fact/verdict -> no human checkpoint;
- multiple ready checkpoints -> deterministic list;
- ready checkpoint plus stale slug violation -> checkpoint plus diagnostics;
- no active slug -> no checkpoint;
- malformed stages/predicate -> safety-critical failure.

### Router precedence

- normal block only -> block;
- terminal checkpoint plus normal block -> allow with diagnostics;
- terminal checkpoint plus ask -> allow without invoking native ask;
- terminal checkpoint plus fatal -> block;
- terminal metadata outside Stop -> fail closed;
- repeated terminal Stop -> allow and Stop budget reset;
- diagnostics deduplication for overlapping routes.

### Latch

- Stop yield arms only the matching session;
- same-session mutating PreToolUse -> deny;
- read-only PreToolUse -> allow;
- different session -> unaffected;
- UserPromptSubmit releases latch;
- prompt release does not create approval;
- contract write remains blocked after an unapproved correction prompt;
- corrupt/oversized state is bounded and does not crash routing;
- latch write failure does not turn terminal yield into a Stop loop.

### Regression

- `scripts/test_checkpoint_yield.py` for the new behavior;
- `scripts/test_router.py`;
- `scripts/test_stage_order.py`;
- approval/confirm tests;
- existing bug-flow, verdict, repro, scope, and integrity suites;
- the isolated `scripts/spike_checkpoint_yield.py` scenario.

## Live Acceptance

Run against the real host/runtime, because the offline spike proves hook
protocol semantics but not host end-to-end turn termination.

1. Start a feature intake with valid intake/proposal artifacts and no approval.
2. Retain a dirty-code/stale-task condition that previously caused the loop.
3. Let the model issue Stop.
4. Verify one terminal `allow`, `flow_status=waiting_for_human`, and no repeated
   Stop/UserPrompt loop.
5. Verify the turn visibly returns to the human.
6. Before approval, verify a contract write remains denied.
7. Ask for an intake correction; verify the next prompt releases the latch and
   permits the intake edit without creating approval.
8. Stop again and verify a new checkpoint yield.
9. Confirm intake out of band, send a prompt, and verify contract entry opens.
10. Tamper with an integrity-protected hook in a controlled fixture and verify
    fatal Stop still blocks rather than yielding.

Acceptance fails if the model must retry Stop, if any approval is inferred from
prompt text, if a later stage opens without a marker, or if a fatal
control-plane result is downgraded.

## Expected File Impact

- Modify `modules/development/.gigacode/hooks/router.py`.
- Modify `modules/development/.gigacode/hooks/router.config.json`.
- Modify `modules/development/.gigacode/hooks/gates/_stage.py`.
- Modify `modules/development/.gigacode/hooks/gates/gate_integrity.py`.
- Create `modules/development/.gigacode/hooks/gates/gate_checkpoint_yield.py`.
- Modify `modules/development/.gigacode/hooks/confirm.py` to consume shared
  readiness without changing marker ownership.
- Create `modules/development/scripts/test_checkpoint_yield.py`.
- Extend only directly affected regression tests and generated integrity
  baseline artifacts required by the repository workflow.

No production implementation is part of this specification commit.

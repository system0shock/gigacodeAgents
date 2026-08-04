# Checkpoint Yield Spike

## Goal

Test the narrow hypothesis that a model can safely finish its turn when the
current intake stage is complete and the only remaining transition predicate
requires a human.

The spike does not redesign flow completion, approval UX, or all Stop-loop
handling. It tests whether mapping this specific state to a terminal yield
breaks the deadlock without approving or advancing the flow.

## Hypothesis

When all agent-owned intake predicates hold and the only unmet predicate is a
human-owned approval, the flow state is `waiting_for_human`. In that state:

- stage advancement remains blocked;
- the model's current turn may end;
- Stop must produce wire-level `allow`, because that is the runtime's only
  representation of a completed turn;
- approval truth remains the durable marker under
  `.gigacode/approvals/<slug>/intake.ok`.

## Isolation

The experiment runs against a temporary Git repository and a temporary copy of
the development hooks. It must not modify the installed module hooks, their
router state, or the repository's real flow artifacts.

The baseline run uses the unmodified router and gates. The experimental run
patches only the temporary hook copy.

## Mock Flow

The mock stage machine contains two stages:

1. `intake`, whose agent-owned artifacts are `intake.json` and a substantive
   `proposal.md`;
2. `contract`, whose entry requires both complete intake artifacts and
   `approval:intake`.

The fixture contains:

- complete feature intake data;
- substantive `## Why` and `## What Changes` proposal sections;
- no `approval:intake` marker;
- changed product code, reproducing the conflicting Stop invariant from the
  observed incident;
- a Stop event whose last assistant message hands control to the human.

The scenario does not attempt to write `contract.json`.

## State Classification

The experimental classifier distinguishes predicate ownership:

- incomplete or missing intake artifacts are `agent_action_required`;
- complete intake plus missing approval is `waiting_for_human`;
- a valid approval marker removes the checkpoint.

`waiting_for_human` controls turn termination only. It does not change any
stage predicate and does not create an approval marker.

## Expected Results

Baseline:

- Stop returns `block`, reproducing the deadlock.

Experimental behavior:

- the same Stop returns `allow` with an observable
  `flow_status=waiting_for_human` classification;
- repeated identical Stop events also return `allow` and do not consume a
  retry budget;
- contract-stage entry remains false until a real approval marker exists;
- incomplete intake is not classified as `waiting_for_human`;
- dirty code and other Stop violations remain visible in diagnostics even when
  the turn is allowed to end.

## Falsification Conditions

The hypothesis is rejected if terminal yield:

- makes the contract-stage predicate pass without a durable marker;
- hides the underlying Stop diagnostics;
- classifies incomplete agent-owned artifacts as a human checkpoint;
- depends on native `ask` behavior;
- requires changing the production hook installation to run the experiment.

## Scope After the Spike

If the hypothesis holds, a separate production design will define the typed
gate result and router aggregation contract. A universal Stop circuit breaker,
inline `ask`, observer approval UX, and general flow-completion semantics remain
out of scope.

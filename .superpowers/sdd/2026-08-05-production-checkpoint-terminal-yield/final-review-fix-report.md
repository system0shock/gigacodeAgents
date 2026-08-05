# Final Review Fix Report: Production Checkpoint Terminal Yield

## Scope and outcome

This round addressed all four Important and both Minor findings from the
whole-branch review of `83f72fc`, plus two concurrency races exposed by the
independent follow-up review. The changes remain limited to checkpoint
identity/schema validation, latch persistence and release, disabled-mode
routing, diagnostics, and their tests. Durable approval markers remain the
only stage-transition truth.

The final behavior preserves the required precedence and compatibility:

- fatal gate result > terminal checkpoint yield > unchanged normal aggregate;
- every configured Stop gate still runs, except that disabled mode skips only
  `gate_checkpoint_yield`;
- no `ask`, `human_wait`, prompt-derived approval, or approval-marker write was
  introduced;
- the live operator and integrity-manifest acceptance gate was not run.

## Findings resolved

### Important

1. **Identity parity and command safety.** Slugs and stage identifiers now use
   shared validation in `_stage.py`, including a 150-character bound.
   `confirm.py`, the classifier, readiness resolution, and the terminal
   resolver use the same boundary. Terminal commands must equal the canonical
   `_stage.confirm_command(approval_stage, slug)` result; injected, mismatched,
   unsafe, and overlong identities fail closed.
2. **Terminal schema/persistence parity.** Terminal checkpoint records require
   the exact five-key shape, nonblank bounded strings, 1-8 nonblank bounded
   unmet entries, canonical identities/command, and a combined maximum of eight
   checkpoints. A terminal allow can therefore persist the exact accepted
   record rather than being silently emptied or truncated.
3. **Cross-process transaction safety.** Ordinary arm and release operations
   hold a separate cross-platform interprocess lock across the complete
   load-mutate-save transaction. Deterministic two-process tests cover
   arm/arm lost updates and arm/release resurrection.
4. **Disabled rollback compatibility.** When
   `checkpoint_yield.enabled=false`, routing skips only the classifier before
   import/execution. Integrity and all six legacy Stop gates still execute in
   order, the legacy aggregate is preserved, and no latch is armed.

### Minor

1. **Bounded tolerant loader.** Checkpoint state is capped at 16 MiB before
   UTF-8 decode/JSON parsing and tolerates I/O, Unicode, value, type, and
   recursion failures by journaling and returning empty state. The cap exceeds
   the computed worst-case fully sanitized 50-session state.
2. **Warning diagnostics.** Terminal resolution retains nonblank allow-with-
   warning reasons as bounded, deduplicated diagnostics (maximum eight),
   including the absent-integrity-baseline warning, without changing severity.

## Timeout fencing follow-up

A separate atomic global `checkpoint-state.fence` sidecar now protects the
single version-1 checkpoint state file. State writes embed the captured token;
the loader accepts state only when that token equals the current sidecar. A
missing sidecar deterministically maps to `legacy-v1`, so an existing version-1
state remains readable and is tagged on its next save.

On release lock timeout, the router atomically advances the fence. Writers
recheck the token immediately before publication, and the embedded token keeps
a publication stale even if the fence changes after that check. The timed-out
releaser never deletes or overwrites `checkpoint-state.json` without the lock:
the mismatch already invalidates old state, while a later valid new-token arm
must survive. Tests deterministically cover:

- a paused writer publishing after the timeout and remaining logically empty;
- a pre-publication token mismatch abort;
- the post-check time-of-check/time-of-use stale publication;
- a stale publication followed by a fresh valid arm before the timed-out
  releaser resumes, with the fresh latch preserved;
- corrupt fence input failing open without a descriptor/temp-file leak.

If atomic fence advancement itself fails, a durable fail-open release cannot be
proved safely. The router therefore leaves checkpoint state untouched, returns
a bounded prompt warning, and changes no approval marker. This is the narrow,
explicit degradation chosen over an unlocked delete that could erase a newer
latch or permit stale resurrection.

## Files changed

- `modules/development/.gigacode/hooks/confirm.py`
- `modules/development/.gigacode/hooks/gates/_stage.py`
- `modules/development/.gigacode/hooks/gates/gate_checkpoint_yield.py`
- `modules/development/.gigacode/hooks/router.py`
- `modules/development/scripts/test_checkpoint_yield.py`
- `modules/development/scripts/spike_checkpoint_yield.py`

No plan, spec, ledger, production manifest, approval marker, or runtime log was
modified.

## TDD evidence

All production fixes were preceded by focused failures:

- identity RED accepted overlong classifier/confirm identities and direct
  injected terminal metadata;
- schema RED listed every accepted noncanonical empty, whitespace, wrong-type,
  overlong, oversized-array, unsafe-identity, and command-mismatch case;
- loader RED exposed escaping invalid UTF-8, oversized valid JSON, and decoder
  type failures;
- transaction RED reproduced an arm/arm lost update and arm/release
  resurrection;
- disabled RED executed a deliberately crashing classifier;
- diagnostics RED dropped the absent-integrity-baseline allow warning;
- fence RED showed untagged legacy persistence, late stale resurrection, no
  pre-publish recheck, an unlocked delete erasing a fresh latch, and missing
  prompt context when fence storage failed.

Each focused regression was then rerun GREEN before broader verification.

## Final verification

Fresh final runs after the last concurrency refinement:

~~~text
test_checkpoint_yield.py        95 checks, exit 0
test_router.py                 364 checks, exit 0
test_stage_order.py            134 checks, exit 0
test_integrity.py               11 checks, exit 0
test_bug_flow.py               123 checks, exit 0
test_gates.py                  127 checks, exit 0
test_scope_guard.py             17 checks, exit 0
test_verdict.py                 34 checks, exit 0
test_observer.py               167 checks, exit 0
test_projection.py              53 checks, exit 0
test_prompt_consistency.py     131 checks, exit 0
test_preflight.py               10 checks, exit 0
test_quality_gates.py            8 checks, exit 0
test_test_dispatch.py           22 checks, exit 0
test_module_map.py              11 checks, exit 0
spike_checkpoint_yield.py       21 assertions, exit 0
~~~

Total: **1,328 checks/assertions across 16 scripts**, all exit 0.

`git diff --check` also exited 0 with no whitespace error; it printed only the
repository's existing LF-to-CRLF checkout warnings. The focused checkpoint and
router suites were rerun after the final docstring and behavior patch.

## Independent review

The independent reviewer first found the lock-timeout resurrection and direct
resolver-injection boundaries, then found the unlocked post-fence delete race.
All were converted into deterministic regressions and fixed. Final verdict:

**Ready — Yes** for the offline/code-review scope, with no remaining Critical
or Important findings. The live operator gate remains outside that verdict.

## Operator gate and concerns

**NOT RUN — manual human/operator gate remains required.** No live
Qwen/GigaCode runtime acceptance, deployed integrity-manifest generation or
verification, manifested-file tamper exercise, or live decision-journal
evidence is claimed.

The only documented offline degradation is fence-sidecar storage failure after
a release lock timeout: state remains conservatively untouched and the prompt
receives a bounded warning. Approval truth and stage enforcement remain
unchanged.

## Commits

- Implementation/tests: `7ddf0d7 fix(flow): harden checkpoint terminal yield`
- Report: recorded by the commit containing this file.

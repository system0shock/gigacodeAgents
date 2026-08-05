---
name: openspec-propose
description: Propose a new change with OpenSpec artifacts authored in two phases across this repo's dev-flow stops. Use when the user wants to describe what they want to build and get a proposal (intake) or a design+tasks plan (contract) for implementation.
license: MIT
compatibility: Requires openspec CLI.
metadata:
  author: openspec
  version: "2.0"
  generatedBy: "1.4.1"
---

Propose a new change - author its OpenSpec artifacts in two phases, one per
dev-flow stage:

- **Intake phase** (before `confirm.py intake <slug>`): `proposal.md` +
  spec deltas (`specs/<capability>/spec.md`). STOP after these.
- **Contract phase** (after intake is approved): `tasks.md` (always), plus
  `design.md` (+ `## Test approach`) when the change has a real decision to
  record — see Phase B step 3 for the criteria. STOP after these.

Never write both phases' artifacts in one turn, and never write implementation
code from this skill - the `implement` stage is gated on the contract
approval, not on this skill.

When ready to implement, run /opsx:apply

---

**Input**: The user's request should include a change name (kebab-case) OR a description of what they want to build.

**Steps**

0. **Resolve the change name from the active dev-flow task**

   If `docs/development/<slug>/intake.json` exists for the current task, the
   change name MUST be that task slug — the stage gates key approvals and the
   verdict to it; a different name leaves the current stage blocked. Only when
   no dev-flow task is active, derive a kebab-case name from the description.

0.5. **Determine which phase you're in**

   - No `docs/development/<slug>/contract.json` yet (the injected СТЕЕР says
     you're on stage `intake`) → you're in **Phase A (intake)**.
   - `docs/development/<slug>/contract.json` exists / intake is approved (the
     СТЕЕР says stage `contract`) → you're in **Phase B (contract)**.
   - Still unsure? Run `openspec status --change "<name>" --json` and check
     whether `proposal` is `done`. If it isn't, you're in Phase A —
     regardless of what `design`/`tasks` report (see the warning below).

   **Important**: `openspec status`'s `ready`/`blocked` flags follow
   OpenSpec's own artifact dependency graph, not this repo's stage approvals.
   `design.md` can show `status: "ready"` immediately after `proposal.md` is
   written, well before a human has run `confirm.py intake`. The stage gate
   (not the dependency graph) decides whether you're allowed to write it, and
   it will reject the write until intake is approved. When the two disagree,
   trust the stage.

**Phase A — intake: proposal.md + specs**

1. **If no clear input provided, ask what they want to build**

   Use the **AskUserQuestion tool** (open-ended, no preset options) to ask:
   > "What change do you want to work on? Describe what you want to build or fix."

   From their description, derive a kebab-case name (e.g., "add user authentication" → `add-user-auth`).

   **IMPORTANT**: Do NOT proceed without understanding what the user wants to build.

2. **Create the change directory**
   ```bash
   openspec new change "<name>"
   ```
   This creates a scaffolded change in the planning home resolved by the CLI
   with `.openspec.yaml`. If the change already exists (you're re-entering
   this phase, e.g. after clarifying scope), skip creation and continue with
   the existing change — do not create a duplicate.

3. **Write `proposal.md`**
   ```bash
   openspec instructions proposal --change "<name>" --json
   ```
   Use its `template` (Why / What Changes / Capabilities / Impact) and
   `instruction` to fill in `resolvedOutputPath`. The Capabilities section is
   the contract with the next step — every capability listed there needs a
   matching spec file.

4. **Write the spec delta(s)**
   ```bash
   openspec instructions specs --change "<name>" --json
   ```
   For every capability named in `proposal.md`'s Capabilities section, write
   `specs/<capability>/spec.md` with `## ADDED/MODIFIED/REMOVED Requirements`
   sections. Every requirement needs at least one `#### Scenario` (exactly 4
   hashtags — 3 hashtags or a bullet fails silently).

   For a **NEW capability** (no `openspec/specs/<capability>/spec.md` exists
   yet), use `## ADDED Requirements` — never `MODIFIED`/`RENAMED`, which only
   apply to a capability that already has a current-truth spec. `validate
   --strict` does NOT catch this mistake (it passed live on a MODIFIED-only
   delta for a brand-new capability); `openspec archive` DOES and rejects it
   with "target spec does not exist; only ADDED allowed for new specs".

5. **Validate**
   ```bash
   openspec validate "<name>" --strict
   ```
   Expect this to PASS with only `proposal.md` + spec deltas written —
   `design.md`/`tasks.md` are still missing and that's expected at this phase.

6. **STOP.** Do NOT write `design.md` or `tasks.md` in this turn, even if
   `openspec status` marks them `ready` (see the warning in step 0.5). End
   your turn; a human confirms with:
   ```bash
   python .gigacode/hooks/confirm.py intake <slug>
   ```

**Phase B — contract: design.md + tasks.md**

1. Re-derive `<name>` exactly as in step 0 — it must be the same change
   created in Phase A.

2. **Test-needs fan-out.** Before writing anything, dispatch subagents to
   scope the change: not only "which modules/files does this touch"
   (repo-context, as usual), but ALSO one subagent whose only job is —
   *which existing or new tests cover this change's acceptance criteria, and
   what stubs/fixtures/mocks do those tests need before they can even run?*
   Fold its findings into the two artifacts below.

3. **Decide whether `design.md` is needed**

   Write `design.md` when the change carries a real decision — a choice
   between alternatives, a trade-off, a risk, or an impact on
   architecture/data/security/performance. Skip it for a purely mechanical
   change with an obvious implementation and no alternatives to weigh —
   OpenSpec does not require `design.md` for apply (`applyRequires:
   ["tasks"]`). Never write an empty or template-only `design.md` just to
   have the file exist; that defeats the point of the check.

   When it's needed:
   ```bash
   openspec instructions design --change "<name>" --json
   ```
   Use its `template` (Context / Goals-NonGoals / Decisions / Risks &
   Trade-offs), plus an added `## Test approach` section summarizing the
   fan-out from step 2: which tests exercise the acceptance criteria, and
   which stubs/fixtures/mocks are currently missing.

   When it's skipped, still capture the `## Test approach` findings from
   step 2 — fold them into `tasks.md` as a short note (which tests exercise
   the acceptance criteria, what's missing) so that information isn't lost.

4. **Write `tasks.md`** (always — required for `applyRequires`)
   ```bash
   openspec instructions tasks --change "<name>" --json
   ```
   Numbered task groups, `- [ ]` checkboxes (required — the apply phase
   parses this format to track progress). Include explicit checkbox items
   for creating any stub/fixture/mock the fan-out flagged as missing, ordered
   before the tasks/tests that depend on them.

5. **Validate**
   ```bash
   openspec validate "<name>" --strict
   ```
   `proposal`, `specs`, and `tasks` should be `done` now (and `design` too,
   if step 3 decided one was needed) and `applyRequires` satisfied.

6. **STOP.** Do NOT start writing implementation code in this turn — that's
   the `implement` stage, gated on contract approval, not part of this skill.
   End your turn; a human confirms with:
   ```bash
   python .gigacode/hooks/confirm.py contract <slug>
   ```

**Output**

After Phase A, summarize:
- Change name and location
- `proposal.md` + spec delta(s) created (list capabilities)
- "Intake artifacts ready — waiting on `confirm.py intake <slug>`."

After Phase B, summarize:
- `design.md` (note the Test approach findings), if you wrote one, + the
  always-required `tasks.md`; if `design.md` was skipped, say why (mechanical
  change, no decision to record)
- "Contract artifacts ready — waiting on `confirm.py contract <slug>`."
- Once confirmed: "Run `/opsx:apply` or ask me to implement to start working on the tasks."

**Artifact Creation Guidelines**

- Follow the `instruction` field from `openspec instructions` for each artifact type
- The schema defines what each artifact should contain - follow it
- Read dependency artifacts for context before creating new ones
- Use `template` as the structure for your output file - fill in its sections
- **IMPORTANT**: `context` and `rules` are constraints for YOU, not content for the file
  - Do NOT copy `<context>`, `<rules>`, `<project_context>` blocks into the artifact
  - These guide what you write, but should never appear in the output

**Guardrails**
- Only write the artifacts owned by your current phase (Phase A: proposal +
  specs; Phase B: tasks always, design when step 3's criteria apply) — never
  both phases in one turn
- Always read dependency artifacts before creating a new one
- If context is critically unclear, ask the user - but prefer making reasonable decisions to keep momentum
- If a change with that name already exists when starting Phase A, that usually means you're resuming it - continue, don't recreate
- Verify each artifact file exists after writing before proceeding to next
- Never write `docs/development/<slug>/contract.json` or start implementation from this skill - those belong to the flow, not this skill

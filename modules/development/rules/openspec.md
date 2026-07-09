# OpenSpec Format Rules

GigaCode developer workflows manage their authoritative specifications with
OpenSpec. Agents MUST follow these conventions. Human-facing run notes still go
under `docs/development/<task-slug>/`; the authoritative, validatable spec lives
under `openspec/`.

## Directory layout

```
openspec/
  config.yaml
  specs/<capability>/spec.md        # current truth, per capability
  changes/<change-id>/
    proposal.md                     # why + what
    design.md                       # how
    tasks.md                        # implementation checklist
    specs/<capability>/spec.md      # delta for this change
  changes/archive/                  # completed changes
```

## Spec requirement format

Every requirement MUST have at least one scenario. Use these literal headers:

```markdown
## ADDED Requirements

### Requirement: Short imperative name
The system SHALL ...

#### Scenario: Named scenario
- **WHEN** <condition>
- **THEN** <expected outcome>
```

In a change's delta spec, the top-level section is one of:
`## ADDED Requirements`, `## MODIFIED Requirements`, `## REMOVED Requirements`,
`## RENAMED Requirements`.

For a **NEW capability** (no `openspec/specs/<capability>/spec.md` exists yet),
use `## ADDED Requirements` — `MODIFIED`/`RENAMED` apply only to a capability
that already has a current-truth spec. `validate --strict` does not catch this
mistake; `openspec archive` rejects it ("target spec does not exist; only
ADDED allowed for new specs").

## Change artifacts

- `proposal.md` sections: `## Why`, `## What Changes`, `## Capabilities`
  (`### New Capabilities`, `### Modified Capabilities`), `## Impact`.
- `design.md` sections: `## Context`, `## Goals / Non-Goals`, `## Decisions`,
  `## Risks / Trade-offs`, `## Test approach`.
- `tasks.md`: numbered task groups (`## 1. Group`) with `- [ ]` checkbox items.

`design.md` is optional: write it when the change carries a decision,
trade-off, or risk; skip it for a mechanical change — OpenSpec does not
require it for apply (`applyRequires: ["tasks"]`).

## Validation

A change is not "ready" until `openspec validate <change-id> --strict` passes.
Run `openspec validate --specs` to validate current-truth specs. Treat a
non-zero exit as a blocking failure; fix the structure, do not bypass it.

## Lifecycle

1. `/opsx:propose "<idea>"` — two phases, one per dev-flow stop: intake phase
   writes `proposal.md` + spec deltas (before `confirm.py intake`); contract
   phase writes `tasks.md` (always) and `design.md` (when it carries a
   decision, per above) (before `confirm.py contract`).
2. `/opsx:apply` — implement the tasks.
3. `/opsx:archive` — move the completed change to `changes/archive/` and update
   `openspec/specs/`.

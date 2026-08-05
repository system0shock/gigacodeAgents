#!/usr/bin/env python3
"""confirm.py: out-of-band HUMAN approval recorder for stage transitions.

Writes an approval marker the AGENT cannot create (.gigacode/** is blocked for
agent writes/commands by git_guard), so approval cannot be self-granted (P6).
v1 marker is a timestamped JSON file; for bound stages (see
_stage.APPROVAL_ARTIFACTS) it also carries a sha256_map of every candidate
artifact PRESENT at confirm time (Task 2), so editing any of them — or
reusing the slug for a new task — makes the marker invalid at
_stage.marker_valid without any second write. Which candidates are REQUIRED
(vs. bound-only-if-present) is flow-aware: see _stage.approval_required.

Usage:  python .gigacode/hooks/confirm.py <stage> <slug>
"""
import json
import os
import sys
import time

GATES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gates")
if GATES_DIR not in sys.path:
    sys.path.insert(0, GATES_DIR)
import _lib
import _stage

ROOT = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def _root():
    return os.environ.get("GIGACODE_ROOT") or ROOT


def _bug_scope(slug):
    """Spec §3.5: for a bug Tier 0/1 slug the intake stop also freezes scope.
    Returns (tier, scope_globs, modules) or None when no collapse applies.
    Raises ValueError when the collapse applies but scope fields are empty —
    the confirm must not leave a half-collapsed state.

    C1 (final-review fix): the mandatory repro-stage regression test lives
    under the test tree, outside the intake-declared production scope_globs.
    Left as-is, the generated contract would not cover the test write, and
    gate_scope_guard/gate_stage_order's Stop union check would deadlock the
    repro turn. So the returned scope_globs is intake scope_globs UNION the
    configured test_globs (.gigacode/quality-gates.json), deduped, intake
    globs first. Without test_globs configured AND without a declared
    exception code, the repro test could never be written in-scope — that is
    also a half-collapsed state, so it raises ValueError (same discipline:
    before any marker or contract write)."""
    ttype, tier = _stage.flow_profile(slug)
    if ttype != "bug" or tier is None or tier > 1:
        return None
    with open(_stage.artifact_path("docs/development/<slug>/intake.json", slug),
              "r", encoding="utf-8") as handle:
        data = json.load(handle)
    globs = [g for g in data.get("scope_globs") or [] if isinstance(g, str) and g.strip()]
    mods = [m for m in data.get("modules") or [] if isinstance(m, str) and m.strip()]
    if not globs or not mods:
        raise ValueError("bug Tier %d: заполни scope_globs и modules в intake.json "
                         "— intake-стоп замораживает scope (contract.json "
                         "генерируется из них)" % tier)
    test_globs = [g for g in _lib.load_quality_gates().get("test_globs") or []
                  if isinstance(g, str) and g.strip()]
    exception = data.get("exception")
    has_exception = exception in _stage.BUG_ENUMS["exception"]
    if not test_globs and not has_exception:
        raise ValueError(
            "bug Tier %d: test_globs не настроен в .gigacode/quality-gates.json "
            "— без него обязательный падающий регрессионный тест (repro-стадия) "
            "нельзя записать внутри scope контракта, и флоу зайдёт в тупик. "
            "Настрой test_globs или согласуй exception-код в intake.json" % tier)
    merged = list(globs)
    for g in test_globs:
        if g not in merged:
            merged.append(g)
    return tier, merged, mods


def write_approval(stage, slug, via="cli"):
    """Validate stage/slug and write approvals/<slug>/<stage>.ok.

    Returns a LIST of marker paths relative to the root. Raises ValueError on
    invalid input. The single write point for approvals: the CLI below and
    the observer confirm endpoint both call it.

    Confirming intake for a bug Tier 0/1 slug also generates contract.json
    from the intake scope and stamps approval:contract — the two stops
    collapse into one human action (spec §3.5). The collapse VALIDATION
    (_bug_scope, may raise ValueError on empty scope_globs/modules) runs
    BEFORE the intake marker is written, so a failed collapse leaves no
    half-approved state (no intake marker either)."""
    if not stage.isidentifier() and not stage.replace("-", "").isalnum():
        raise ValueError("invalid stage name")
    if not slug.replace("-", "").replace("_", "").isalnum():
        raise ValueError("invalid slug")
    collapse = _bug_scope(slug) if stage == "intake" else None  # may raise
    # tasks.md: presence-only for an openspec-flow contract (feature OR bug
    # Tier 2). The plan (tasks) must EXIST to confirm the contract, but tasks.md
    # is NOT added to sha_map -- it is unbound/unfrozen so the implement loop can
    # tick its checkboxes. bug Tier 0/1 (collapse path) has no openspec change,
    # so the "feature or Tier 2" guard skips them.
    if stage == "contract":
        ttype, tier = _stage.flow_profile(slug)
        if ttype == "feature" or (ttype == "bug" and tier == 2):
            tasks = _stage.artifact_path("openspec/changes/<slug>/tasks.md", slug)
            if not os.path.isfile(tasks):
                raise ValueError(
                    "нет openspec/changes/%s/tasks.md — план (задачи) не готов, "
                    "подтверждать contract нечего" % slug)
    root = _root()
    # Task 2: the marker binds to a LIST of candidate artifacts. A candidate
    # is bound (hashed into sha256_map) whenever it exists on disk; it is
    # REQUIRED (missing -> ValueError) only when approval_required says so for
    # this slug's flow (feature vs bug, see _stage.approval_required).
    bound = [rel.replace("<slug>", slug)
             for rel in _stage.approval_candidates(stage, slug)]
    required = set(_stage.approval_required(stage, slug))
    sha_map = {}
    for rel in bound:
        abspath = os.path.join(root, *rel.split("/"))
        if os.path.isfile(abspath):
            digest = _lib.file_sha256(abspath)
            if digest is None:
                raise ValueError("артефакт не читается: %s" % rel)
            sha_map[rel] = digest
        elif rel in required:
            raise ValueError(
                "нет обязательного артефакта для подтверждения (%s)" % rel)
    for rel in required:  # safety net: required member outside `bound` (shouldn't happen)
        if rel not in sha_map:
            raise ValueError(
                "нет обязательного артефакта для подтверждения (%s)" % rel)
    out_dir = os.path.join(root, ".gigacode", "approvals", slug)
    os.makedirs(out_dir, exist_ok=True)
    marker = os.path.join(out_dir, stage + ".ok")
    payload = {"stage": stage, "slug": slug,
               "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
               "by": os.environ.get("USER")
               or os.environ.get("USERNAME", "unknown"),
               "via": via}
    if stage in _stage.APPROVAL_ARTIFACTS:
        payload["sha256_map"] = sha_map
    with open(marker, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    made = [os.path.relpath(marker, root)]
    if collapse:
        tier, globs, mods = collapse
        contract_path = _stage.artifact_path(
            "docs/development/<slug>/contract.json", slug)
        # I2 (final-review fix): ALWAYS (re)generate contract.json from the
        # intake-derived scope, overwriting whatever is on disk. A contract
        # planted out-of-band (e.g. shell `echo > contract.json`, invisible to
        # gate_stage_order's PreToolUse) with a wide scope_globs must not
        # survive the collapse and get rubber-stamped with a valid
        # approval:contract marker the human never reviewed. Content stays
        # deterministic (same shape every time), so the regenerated bytes are
        # what the marker below binds to.
        os.makedirs(os.path.dirname(contract_path), exist_ok=True)
        with open(contract_path, "w", encoding="utf-8") as handle:
            json.dump({"scope_globs": globs, "modules": mods,
                       "task_type": "bug", "tier": tier,
                       "generated_from": "intake"},
                      handle, ensure_ascii=False, indent=2)
        made.extend(write_approval("contract", slug, via=via))
    return made


def main(argv):
    if len(argv) != 2:
        sys.stderr.write("usage: confirm.py <stage> <slug>\n")
        return 2
    stage, slug = argv
    try:
        made = write_approval(stage, slug, via="cli")
    except ValueError as exc:
        sys.stderr.write(str(exc) + "\n")
        return 2
    for rel in made:
        sys.stdout.write("approved: %s\n" % rel)
    sys.stdout.write("approved: %s / %s -> %s\n" % (stage, slug, ", ".join(made)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

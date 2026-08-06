#!/usr/bin/env python3
"""Shared stage-resolution helpers.

Single source of truth for "what stage is this slug in, and which entry
predicates hold" — imported by BOTH gate_stage_order (the enforcer) and the
read-only projection (tools/projection.py). Keeping the resolver here is what
stops the gate's idea of "stage" and the projection's idea of "stage" from
drifting apart (the WI-13 open question).

Self-contained except _lib (same gates/ dir). Reads stages.json + artifacts +
approval markers; never writes. predicate_holds raises ValueError on an unknown
predicate type so the enforcer can fail closed; the projection catches it.
"""
import json
import os
import re

import _lib

DEV_SLUG_RE = re.compile(r"(?:^|/)docs/development/([^/]+)/", re.IGNORECASE)
OSX_SLUG_RE = re.compile(r"(?:^|/)openspec/changes/([^/]+)/", re.IGNORECASE)
CHECKPOINT_IDENTITY_LIMIT = 150
CONFIRM_COMMAND_PREFIX = "python .gigacode/hooks/confirm.py"


def validate_slug(slug):
    """Return a safe approval path/shell component or raise ValueError."""
    if (not isinstance(slug, str)
            or len(slug) > CHECKPOINT_IDENTITY_LIMIT
            or not slug.replace("-", "").replace("_", "").isalnum()):
        raise ValueError("invalid slug")
    return slug


def validate_stage(stage):
    """Return a stage accepted by confirm.py without shell metacharacters."""
    if (not isinstance(stage, str)
            or len(stage) > CHECKPOINT_IDENTITY_LIMIT
            or (not stage.isidentifier()
                and not stage.replace("-", "").isalnum())):
        raise ValueError("invalid stage name")
    return stage


def confirm_command(stage, slug):
    """Return the only command accepted in checkpoint terminal metadata."""
    return "%s %s %s" % (
        CONFIRM_COMMAND_PREFIX, validate_stage(stage), validate_slug(slug))


def stages_path():
    return os.path.join(_lib.root(), ".gigacode", "stages.json")


def approvals_dir():
    return os.path.join(_lib.root(), ".gigacode", "approvals")


# P2.1/Task 2: stages whose approval marker is BOUND to a LIST of candidate
# artifacts. A bound marker carries a sha256_map of whichever candidates were
# present at confirm time; it stays valid only while every mapped artifact is
# byte-identical. Editing any bound artifact (or reusing the slug for a new
# task) invalidates the marker -> the checkpoint re-arms. Not every candidate
# is REQUIRED at confirm time (see approval_required) -- e.g. design.md may
# not exist yet when contract is confirmed; it simply isn't bound until it is.
#
# tasks.md is deliberately NOT here: it is presence-only for an openspec-flow
# contract (must exist to confirm -- see confirm.write_approval -- but is not
# hash-bound and not frozen), because the implement loop must tick its
# checkboxes without re-arming the contract checkpoint. contract.json +
# design.md stay bound.
APPROVAL_ARTIFACTS = {
    "intake": ["docs/development/<slug>/intake.json",
               "openspec/changes/<slug>/proposal.md"],
    "contract": ["docs/development/<slug>/contract.json",
                 "openspec/changes/<slug>/design.md"],
}


def approval_artifact(stage, slug):
    """Absolute path of the FIRST required artifact a stage's approval binds
    to, or None for an unbound stage. Compat shim for callers that want "the"
    single artifact; write_approval/marker_valid use the full candidate list
    (APPROVAL_ARTIFACTS) and the flow-aware required set (approval_required)
    instead. `required` is already slug-substituted."""
    required = approval_required(stage, slug)
    if not required:
        return None
    return os.path.join(_lib.root(), *required[0].split("/"))


def proposal_owner_stage(slug):
    """The stage that OWNS writing proposal.md for this slug's flow.

    feature -> intake (proposal is authored before the intake approval, which
    binds it). bug Tier 2 -> contract: a bug intake carries only the triage
    (no proposal.md), and the Tier 2 flow authors the whole openspec set
    (proposal+design+tasks) on the contract phase, reviewed at the contract
    stop. bug Tier 0/1 never write proposal.md; they keep intake as owner so
    the freeze/candidate logic stays inert for them (no behavior change)."""
    ttype, tier = flow_profile(slug)
    return "contract" if (ttype == "bug" and tier == 2) else "intake"


def approval_candidates(stage, slug):
    """Candidate artifacts a stage's approval marker MAY bind for THIS slug's
    flow (superset of approval_required; extras are soft, bound only if present
    at confirm time). Same as APPROVAL_ARTIFACTS except that a bug Tier 2
    binds proposal.md to CONTRACT (its owner stage), so editing the proposal
    after the contract stop re-arms the freeze. Feature/bug Tier 0/1 are
    unchanged -- proposal.md stays a candidate of intake only."""
    base = list(APPROVAL_ARTIFACTS.get(stage, []))
    if stage == "contract" and proposal_owner_stage(slug) == "contract":
        base = base + ["openspec/changes/<slug>/proposal.md"]
    return base


def approval_required(stage, slug):
    """Rel-paths (slug substituted) that MUST exist AND be hash-bound for
    `stage`'s approval to be confirmable for this slug's flow. Flow-aware: a
    feature intake needs proposal.md too; a bug intake needs only intake.json
    (proposal.md is a soft member -- bound only if present). A feature contract
    needs only contract.json; a bug Tier 2 contract needs proposal.md too (it
    authors the openspec set here); a bug Tier 0/1 contract needs only
    contract.json. tasks.md is NOT in this list for any flow -- it is
    presence-only (required to EXIST at confirm time, enforced in
    confirm.write_approval, but never hash-bound/frozen so the implement loop
    can edit it). Candidates in approval_candidates that are NOT in this list
    are soft members: bound only if present at confirm time, never required."""
    ttype, _tier = flow_profile(slug)
    if stage == "intake":
        req = ["docs/development/<slug>/intake.json"]
        if ttype == "feature":
            req.append("openspec/changes/<slug>/proposal.md")
        return [r.replace("<slug>", slug) for r in req]
    if stage == "contract":
        # tasks.md is presence-only (checked in confirm.write_approval), never a
        # HASH-BOUND required member here. A bug Tier 2 still binds proposal.md.
        req = ["docs/development/<slug>/contract.json"]
        if ttype == "bug" and _tier == 2:
            req.append("openspec/changes/<slug>/proposal.md")
        return [r.replace("<slug>", slug) for r in req]
    return []


def marker_valid(slug, stage):
    """THE single definition of "this approval marker counts".

    Bound stages: marker JSON must carry a non-empty sha256_map equal to the
    CURRENT hash of every mapped artifact (pre-list markers carrying a single
    `sha256` field, or no hash at all, are invalid -> one-time re-confirm
    after upgrade). Unbound stages: marker presence suffices."""
    marker = os.path.join(approvals_dir(), slug, stage + ".ok")
    try:
        with open(marker, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict):
        return False  # malformed marker (valid JSON, not an object) -> invalid
    if stage not in APPROVAL_ARTIFACTS:  # unbound stage: presence suffices
        return True
    smap = data.get("sha256_map")
    if not isinstance(smap, dict) or not smap:
        return False  # legacy single-sha256 (or empty map) -> invalid
    for rel, stored in smap.items():
        current = _lib.file_sha256(os.path.join(_lib.root(), *str(rel).split("/")))
        if not isinstance(stored, str) or current != stored:
            return False
    return True


def norm(p):
    p = str(p).replace("\\", "/")
    return p[2:] if p.startswith("./") else p


def load_doc():
    """Parse stages.json. Raises OSError/JSONDecodeError/ValueError on trouble —
    callers decide whether that is fail-closed (gate) or 'no data' (projection)."""
    with open(stages_path(), "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data.get("stages"), list):
        raise ValueError("stages.json: 'stages' must be a list")
    return data


def load_stages():
    return load_doc()["stages"]


def cfg_from_doc(doc):
    """The declarative required-field maps predicate_holds needs."""
    return {"intake_required": doc.get("intake_required", {}),
            "contract_required": doc.get("contract_required", [])}


def _intake_empty(value):
    """A required field counts as MISSING when it is null, a blank/whitespace
    string, or an empty list/dict. Numbers/bools count as set."""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict, tuple)):
        return len(value) == 0
    return False


# Spec 2026-07-05 §3.2: enum vocabularies for the bug triage fields. The tier
# is a PURE function of confirmed intake fields (P4: never the agent's stated
# confidence) — the human confirms the whole triage at the single intake stop.
BUG_ENUMS = {
    "expected_basis": ("test", "docs", "obvious-defect", "de-facto"),
    "root_cause_status": ("identified", "hypothesis"),
    "repro_status": ("reproduced", "needs-info", "not-reproducible"),
    "exception": ("no-runtime-surface", "untestable-surface",
                  "observability-first"),
}


def bug_tier(data):
    """Tier rule, first match: behavior change or ungrounded 'correct' -> 2
    (a human must decide what correct means: full flow); root cause is only a
    hypothesis -> 1 (diagnosis.md required); else 0 (standard fix)."""
    if data.get("behavior_change") is True:
        return 2
    if _intake_empty(data.get("expected_basis")) or _intake_empty(data.get("expected_ref")):
        return 2
    if data.get("root_cause_status") == "hypothesis":
        return 1
    return 0


def flow_profile(slug):
    """(task_type, tier) for a slug from its live intake.json. Tier is only
    ever USED behind approval:intake (hash-bound), so an unconfirmed edit
    cannot unlock anything: it invalidates the marker first."""
    target = artifact_path("docs/development/<slug>/intake.json", slug)
    try:
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return "", None
    ttype = data.get("task_type")
    if ttype != "bug":
        return (ttype if isinstance(ttype, str) else ""), None
    return "bug", bug_tier(data)


def _bug_exception(slug):
    """Approved red-fact substitute (spec §3.6): the exception code counts only
    while the intake approval marker is valid — i.e. the human confirmed THIS
    intake content, exception included. Editing intake voids it (P2.1)."""
    if not marker_valid(slug, "intake"):
        return ""
    target = artifact_path("docs/development/<slug>/intake.json", slug)
    try:
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return ""
    code = data.get("exception")
    return code if code in BUG_ENUMS["exception"] else ""


def slug_from_path(path):
    for rx in (DEV_SLUG_RE, OSX_SLUG_RE):
        m = rx.search(path)
        if m:
            return m.group(1)
    return ""


def in_flow_tree(path):
    return bool(DEV_SLUG_RE.search(path) or OSX_SLUG_RE.search(path))


def _active_slug(rx, path):
    """Map one flow-path regex to its task slug. Underscore-prefixed
    docs/development directories are reserved storage (for example _paused),
    not tasks. OpenSpec names keep their existing behavior."""
    match = rx.search(path)
    if not match:
        return ""
    slug = match.group(1)
    if rx is DEV_SLUG_RE and slug.startswith("_"):
        return ""
    return slug


def slugs_in_paths(paths):
    """Slugs named by dirty paths under docs/development/<slug>/ or
    openspec/changes/<slug>/ (matched anywhere in the path)."""
    slugs = set()
    for p in paths:
        norm_p = p.replace("\\", "/")
        for rx in (DEV_SLUG_RE, OSX_SLUG_RE):
            slug = _active_slug(rx, norm_p)
            if slug:
                slugs.add(slug)
    return slugs


def active_slugs():
    """Slugs with an uncommitted change under docs/development/<slug>/ or
    openspec/changes/<slug>/ — the CURRENT task(s). THE shared definition of
    task activity (gate_stage_order Stop-invariant AND gate_scope_guard arming
    use it; same boundary, no drift). Calls git via _lib.git_changed_paths —
    NEVER call from projection/observer paths (read-only contract)."""
    return slugs_in_paths(_lib.git_changed_paths())


def session_active_slugs(session_id):
    """active_slugs() scoped to THIS session (dirty-tree deadlock fix,
    2026-08-05): a slug counts only when a path under its tree is attributable
    to the session (_lib.session_filter — new dirt, or pre-existing dirt the
    session modified). Pre-existing untouched artifacts of other/stale tasks
    are foreign and must not engage the Stop gates. No baseline ->
    active_slugs() (fail-safe: today's behavior)."""
    if _lib.load_tree_baseline(session_id) is None:
        return active_slugs()
    return slugs_in_paths(
        _lib.session_filter(_lib.git_changed_paths(), session_id))


def stage_applies(st, slug):
    """Optional per-stage `when` clause filters by the slug's flow profile
    (spec §4): {"task_type": [...], "tier_max": N}. Absent clause -> stage
    applies to every flow (feature behavior unchanged)."""
    when = st.get("when")
    if not isinstance(when, dict):
        return True
    ttype, tier = flow_profile(slug)
    types = when.get("task_type")
    if isinstance(types, list) and ttype not in types:
        return False
    tier_max = when.get("tier_max")
    if isinstance(tier_max, int) and (tier is None or tier > tier_max):
        return False
    return True


def stage_entry_requires(st, slug):
    """entry_requires with per-flow overrides: first matching override wins,
    else the base list. This is how implement swaps tasks.md for the red-fact
    on bug Tier 0/1 without forking the canonical stage list."""
    for ov in st.get("entry_requires_overrides", []):
        if isinstance(ov, dict) and stage_applies({"when": ov.get("when")}, slug):
            return ov.get("entry_requires", [])
    return st.get("entry_requires", [])


def target_stage(path, stages, slug=None):
    """First APPLICABLE stage whose writes-glob matches the path; None if
    ungoverned. slug enables the per-flow `when` filter.

    Special-case: a bug Tier 2 OWNS proposal.md on the contract stage, not on
    whichever stage's writes-glob happens to list it (see proposal_owner_stage).
    Only that divergent case is overridden -- resolved by owner-stage id so its
    entry_requires (approval:intake) gate the write. Feature / bug Tier 0/1
    (owner == intake) fall through to the normal writes-glob resolution, which
    already lands proposal.md on its natural owner and keeps synthetic stage
    topologies (e.g. a dedicated plan stage) working unchanged."""
    if slug is not None and _lib.matches_globs(
            path, ["openspec/changes/*/proposal.md"]):
        owner = proposal_owner_stage(slug)
        if owner == "contract":
            for st in stages:
                if st.get("id") == owner and stage_applies(st, slug):
                    return st
            return None
    for st in stages:
        if slug is not None and not stage_applies(st, slug):
            continue
        for glob in st.get("writes", []):
            if _lib.matches_globs(path, [glob]):
                return st
    return None


def artifact_path(rel, slug):
    rel = rel.replace("<slug>", slug)
    return os.path.join(_lib.root(), *rel.split("/"))


def _md_section_nonempty(text, header):
    """True if `text` has a markdown section `## <header>` with non-empty
    content before the next `## ` heading (or EOF). Pure string/regex — no
    subprocess/git (B1: this feeds predicate_holds, called from read-only
    projection/observer paths too)."""
    m = re.search(r"(?m)^##\s+" + re.escape(header) + r"\s*$", text)
    if not m:
        return False
    rest = text[m.end():]
    nxt = re.search(r"(?m)^##\s+", rest)
    body = rest[:nxt.start()] if nxt else rest
    return bool(body.strip())


def predicate_holds(pred, slug, cfg):
    """Return (ok, label). Unknown type raises -> caller fails closed.

    cfg carries the declarative required-field maps from stages.json
    (intake_required per task_type, contract_required flat list)."""
    intake_required = cfg.get("intake_required", {})
    ptype = pred.get("type")
    if ptype == "approval":
        stage = pred.get("stage", "")
        return marker_valid(slug, stage), "approval:" + stage
    if ptype == "file_exists":
        target = artifact_path(pred.get("artifact", ""), slug)
        return os.path.isfile(target), "file_exists:" + pred.get("artifact", "")
    if ptype == "verdict_pass":
        target = artifact_path(pred.get("artifact", ""), slug)
        try:
            with open(target, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return False, "verdict:pass"
        if data.get("result") != "pass":
            return False, "verdict:pass"
        # P2.3 freshness: the verdict binds the code state it tested (a map of
        # changed-file hashes). Re-hash the STORED paths only — no git here
        # (projection/observer call this; read-only contract). A legacy verdict
        # without `tree` is invalid. Residual: a file changed after the verdict
        # that was not in the map is caught at the next Stop, when gate_verdict
        # re-produces the verdict from a real run.
        tree = data.get("tree")
        if not isinstance(tree, dict) or not tree:
            # An empty tree means no production code was tested — a verdict that
            # binds nothing cannot open delivery (a plan-only Stop would otherwise
            # self-grant pass by running tests against unchanged code). Treat it
            # as invalid, same as a missing/legacy tree.
            return False, "verdict:empty-tree"
        for rel, digest in tree.items():
            current = _lib.file_sha256(
                os.path.join(_lib.root(), *str(rel).split("/"))) or "absent"
            if current != digest:
                return False, "verdict:stale"
        return True, "verdict:pass"
    if ptype == "intake_complete":
        # WI-20/ADR-7: the questions are DERIVED from the empty required fields of
        # intake.json (per task_type), not from prompt keyword-sniffing. An absent/
        # unreadable intake, an unknown task_type, or any empty required field
        # blocks the intake->contract transition and names exactly what to fill.
        target = artifact_path("docs/development/<slug>/intake.json", slug)
        try:
            with open(target, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return False, "intake.json отсутствует или не читается — заполни его"
        ttype = data.get("task_type")
        required = intake_required.get(ttype) if isinstance(ttype, str) else None
        if required is None:
            return False, ("intake.json: task_type должен быть одним из %s"
                           % ", ".join(sorted(intake_required)) or "(не задано)")
        missing = [field for field in required if _intake_empty(data.get(field))]
        if missing:
            return False, "заполни required-поля intake.json: " + ", ".join(missing)
        if ttype == "bug":
            bad = [f for f in BUG_ENUMS
                   if not _intake_empty(data.get(f))
                   and data.get(f) not in BUG_ENUMS[f]]
            if bad:
                return False, ("intake.json: недопустимые значения: " + ", ".join(
                    "%s=%r (ожидается %s)" % (f, data.get(f), "|".join(BUG_ENUMS[f]))
                    for f in bad))
            if not isinstance(data.get("behavior_change"), bool):
                return False, "intake.json: behavior_change must be boolean"
            # Tier 0/1 requires a reproduced bug or a human-approved exception
            # (spec §3.6). Tier 2 goes to the full flow where the contract stop
            # carries the decision, so repro_status alone does not block it.
            if (data.get("repro_status") != "reproduced" and bug_tier(data) < 2
                    and _intake_empty(data.get("exception"))):
                return False, ("intake.json: repro_status=%r без exception-кода — "
                               "для Tier 0/1 нужен воспроизводимый баг или "
                               "исключение (%s), подтверждаемое человеком"
                               % (data.get("repro_status"),
                                  "|".join(BUG_ENUMS["exception"])))
        if ttype == "feature":
            # Med-3 fix: Task 1 emptied intake_required.feature (the prose
            # moved into proposal.md), but nothing then validated that
            # prose — an empty proposal.md silently passed intake. Restore
            # the understanding checkpoint as a machine check: proposal.md
            # must exist with non-empty ## Why / ## What Changes (the
            # task's restated understanding + scope), per rules/openspec.md.
            prop_path = artifact_path(
                "openspec/changes/<slug>/proposal.md", slug)
            try:
                with open(prop_path, "r", encoding="utf-8") as handle:
                    prop_text = handle.read()
            except OSError:
                return False, ("openspec/changes/%s/proposal.md отсутствует — "
                               "опиши задачу (## Why / ## What Changes) до "
                               "перехода к contract" % slug)
            missing_sections = [s for s in ("Why", "What Changes")
                                if not _md_section_nonempty(prop_text, s)]
            if missing_sections:
                return False, (
                    "proposal.md: заполни непустые секции " +
                    ", ".join("## " + s for s in missing_sections) +
                    " — это understanding-чекпоинт (рестейт задачи до плана)")
        return True, "intake_complete"
    if ptype == "contract_complete":
        # WI-7/ADR-2: the scope freeze must be substantive before plan. Absent/
        # unreadable contract or an empty required field (scope_globs/modules)
        # blocks plan and names what to fill. The human then confirms the scope
        # (approval:contract) — the second checkpoint, after understanding.
        target = artifact_path("docs/development/<slug>/contract.json", slug)
        try:
            with open(target, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return False, "contract.json отсутствует или не читается — заморозь scope"
        contract_required = cfg.get("contract_required", [])
        missing = [field for field in contract_required if _intake_empty(data.get(field))]
        if missing:
            return False, "заполни поля contract.json: " + ", ".join(missing)
        return True, "contract_complete"
    if ptype == "red_fact":
        # Spec §3.3 red-evidence: machine-owned repro.json must record a RED
        # run of the declared regression test, and the declared test files
        # must be byte-identical NOW (editing the test after red re-arms
        # this). A human-approved exception code substitutes for red (§3.6).
        code = _bug_exception(slug)
        if code:
            return True, "exception:" + code
        target = artifact_path(
            pred.get("artifact", "docs/development/<slug>/repro.json"), slug)
        try:
            with open(target, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            return False, "red_fact:missing"
        if data.get("result") != "red":
            return False, "red_fact:not-red"
        tree = data.get("tree")
        if not isinstance(tree, dict) or not tree:
            return False, "red_fact:empty-tree"
        for rel, digest in tree.items():
            # I1 (final-review fix): a recorded "absent" digest means the
            # declared test file did not exist when the fact was produced. A
            # nonexistent file can never encode a red test, so reject BEFORE
            # (independent of) the stale comparison below -- otherwise a file
            # that is STILL absent now would compute current == "absent" ==
            # the recorded digest and look like a fresh match (ghost red-fact).
            if digest == "absent":
                return False, "red_fact:absent-file"
            current = _lib.file_sha256(
                os.path.join(_lib.root(), *str(rel).split("/"))) or "absent"
            if current != digest:
                return False, "red_fact:stale"
        return True, "red_fact"
    raise ValueError("unknown predicate type: " + repr(ptype))


def bug_collapse_scope(slug):
    ttype, tier = flow_profile(slug)
    if ttype != "bug" or tier is None or tier > 1:
        return None
    with open(artifact_path("docs/development/<slug>/intake.json", slug),
              "r", encoding="utf-8") as handle:
        data = json.load(handle)
    globs = [g for g in data.get("scope_globs") or [] if isinstance(g, str) and g.strip()]
    modules = [m for m in data.get("modules") or [] if isinstance(m, str) and m.strip()]
    if not globs or not modules:
        raise ValueError("bug Tier %d: заполни scope_globs и modules в intake.json "
                         "— intake-стоп замораживает scope (contract.json "
                         "генерируется из них)" % tier)
    test_globs = [g for g in _lib.load_quality_gates().get("test_globs") or []
                  if isinstance(g, str) and g.strip()]
    if not test_globs and data.get("exception") not in BUG_ENUMS["exception"]:
        raise ValueError(
            "bug Tier %d: test_globs не настроен в .gigacode/quality-gates.json "
            "— без него обязательный падающий регрессионный тест (repro-стадия) "
            "нельзя записать внутри scope контракта, и флоу зайдёт в тупик. "
            "Настрой test_globs или согласуй exception-код в intake.json" % tier)
    merged = list(globs)
    for glob in test_globs:
        if glob not in merged:
            merged.append(glob)
    return tier, merged, modules


def approval_readiness(stage, slug, doc=None):
    validate_stage(stage)
    validate_slug(slug)
    doc = load_doc() if doc is None else doc
    cfg, unmet = cfg_from_doc(doc), []

    def add(label):
        if label not in unmet:
            unmet.append(label)

    for target in sorted(doc.get("stages", []), key=lambda s: s.get("order", 0)):
        if not stage_applies(target, slug):
            continue
        predicates = stage_entry_requires(target, slug)
        if not any(p.get("type") == "approval" and p.get("stage") == stage
                   for p in predicates):
            continue
        for pred in predicates:
            if pred.get("type") != "approval":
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


def stage_status(slug, doc):
    """Read-model view of a slug's position in the flow.

    Returns an ordered list of per-stage dicts:
        {id, order, enterable, met:[labels], unmet:[labels]}
    `enterable` is True when every entry_requires predicate holds. The projection
    derives the 'current' stage as the highest-order enterable stage; earlier
    enterable stages are 'done', later ones are 'locked'. An unknown predicate
    type makes that stage not enterable (the projection never raises)."""
    cfg = cfg_from_doc(doc)
    stages = sorted(doc.get("stages", []), key=lambda s: s.get("order", 0))
    out = []
    for st in stages:
        if not stage_applies(st, slug):
            continue
        met, unmet = [], []
        for pred in stage_entry_requires(st, slug):
            try:
                ok, label = predicate_holds(pred, slug, cfg)
            except ValueError as exc:
                ok, label = False, "predicate error: %s" % exc
            (met if ok else unmet).append(label)
        out.append({"id": st.get("id"), "order": st.get("order", 0),
                    "enterable": not unmet, "met": met, "unmet": unmet})
    return out


def current_stage(status):
    """Highest-order enterable stage id from a stage_status() list, or None."""
    enterable = [s for s in status if s["enterable"]]
    if not enterable:
        return None
    return max(enterable, key=lambda s: s["order"])["id"]

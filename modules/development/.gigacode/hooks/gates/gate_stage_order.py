#!/usr/bin/env python3
"""gate_stage_order: enforce workflow-stage ordering and explicit stops.

A write to a stage's owned artifact is allowed only when that stage's
entry_requires all hold. Confirmations are READ from artifacts/approval
markers (the source of truth) — not from a mutable manifest status field,
so there is no second state to desync. PreToolUse + fail-closed: the agent
cannot 'ask to validate and run ahead' because the next-stage write blocks
until its confirmation exists. Not under stop_block_budget (PreToolUse, not Stop).

Self-contained except _lib and _stage. The stage resolver (slug, stages.json,
predicates) lives in _stage so the projection read-model and this enforcer share
one definition of "stage" and cannot drift.

TWO layers:
- PreToolUse (file-tool writes): early, per-write block — fast feedback.
- Stop (`_stop_invariant`): channel-INDEPENDENT. Derives truth from the working
  tree, so a write through ANY channel (notably a shell `echo > artifact`, which
  the PreToolUse path never sees) cannot COMPLETE the flow out of order. A present
  stage artifact with unmet entry_requires, or changed source without a complete
  approved contract covering it, blocks Stop. This closes the former shell-channel
  residual AND the WI-8 source-ordering deferral. (PreToolUse alone was bypassable
  via shell — found live on petclinic, 2026-06-25.)
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib
import _stage
import gate_spec_structure

ESCAPE = ('If stages.json itself is broken, set "disableAllHooks": true in '
          ".gigacode/settings.json temporarily and report the issue.")


def _concrete(glob, slug):
    """Resolve a writes-glob to a slug-concrete relative path (the '*' segment is
    the slug)."""
    return (glob.replace("docs/development/*/", "docs/development/%s/" % slug)
                .replace("openspec/changes/*/", "openspec/changes/%s/" % slug))


def _implement_stage(stages):
    """The stage with id == 'implement', or None (fail-closed signal to the
    caller — stages.json is broken/missing this stage)."""
    for st in stages:
        if st.get("id") == "implement":
            return st
    return None


def _implement_unmet(impl_st, slug, cfg):
    """(unmet_labels, error) for the implement stage's FULL entry_requires
    (I3 final-review fix): evaluate stage_entry_requires(impl_st, slug), not
    a hardcoded {"type": "red_fact"} predicate — that hardcoding is why a
    Tier 1 bug's diagnosis.md requirement (entry_requires_overrides) was never
    enforced. For Tier 0 this evaluates exactly [red_fact], same as before.
    A ValueError from the predicate walk fails closed: returns ([], the
    exception) so the caller blocks naming the slug."""
    try:
        unmet = []
        for pred in _stage.stage_entry_requires(impl_st, slug):
            ok, label = _stage.predicate_holds(pred, slug, cfg)
            if not ok:
                unmet.append(label)
        return unmet, None
    except ValueError as exc:
        return [], exc


def _approved_contract_scope(slug, cfg):
    """(scope_globs, approved): the contract's scope if it is COMPLETE and
    human-approved (approval:contract), else ([], False)."""
    try:
        complete, _ = _stage.predicate_holds({"type": "contract_complete"}, slug, cfg)
    except ValueError:
        complete = False
    if not (complete and _stage.marker_valid(slug, "contract")):
        return [], False
    try:
        with open(_stage.artifact_path("docs/development/<slug>/contract.json", slug),
                  "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return [], False
    sg = data.get("scope_globs")
    return ([g for g in sg if isinstance(g, str)] if isinstance(sg, list) else []), True


def _apply_ready(slug):
    """('ready'|'blocked', reason) -- whether slug's openspec change is
    apply-ready (a valid tasks.md an agent could hand to `openspec apply`).
    Shells to the openspec CLI (Stop-only, never predicate_holds -- B1).
    CLI down/errors/times out -> fail-open fallback to a plain tasks.md
    file_exists check, recorded via journal_skip so the skip is auditable."""
    data = gate_spec_structure.openspec_instructions("apply", slug)
    if data is None:
        _lib.journal_skip("gate_stage_order",
                           "apply_ready_cli_unavailable: %s" % slug)
        tasks = _stage.artifact_path("openspec/changes/<slug>/tasks.md", slug)
        return ("ready" if os.path.isfile(tasks) else "blocked"), "fallback"
    state = str(data.get("state"))
    return ("ready" if state in ("ready", "all_done") else "blocked"), state


def _materialize_apply_ready(slug, state):
    """Write docs/development/<slug>/apply-ready.json (machine-owned, same
    pattern as verdict.json) so the web observer/projection can show
    apply-ready status without shelling to openspec themselves (B1). tree is
    EXACTLY tasks.md -- not proposal/design, whose routine edits would
    otherwise show a false pending to the read-model. Atomic tmp+os.replace
    against a hot SSE reader observing the file mid-write. Caller wraps this
    in try/except: a write failure here must never affect the Stop verdict."""
    tasks_rel = "openspec/changes/%s/tasks.md" % slug
    tree = {}
    sha = _lib.file_sha256(os.path.join(_lib.root(), *tasks_rel.split("/")))
    if sha:
        tree[tasks_rel] = sha
    out = _stage.artifact_path("docs/development/<slug>/apply-ready.json", slug)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump({"state": state, "tree": tree}, handle, ensure_ascii=False)
    os.replace(tmp, out)


def _tree_diagnostics(current, delta, changed, active, has_baseline,
                      foreign_count=0):
    """One-line tree state for Stop block reasons and the journal: counts +
    sample paths, so a human can tell pre-existing dirt from this session's
    changes without running git themselves (incident triage)."""
    untracked_total = sum(1 for xy, _p in _lib.git_status_entries() if xy == "??")
    pre = len(current) - len(delta) if has_baseline else 0
    line = ("Диагностика дерева: dirty=%d (untracked=%d), pre-existing=%d, "
            "delta сессии=%d (code=%d, вне scope=%d), активные слаги: %s"
            % (len(current), untracked_total, pre, len(delta), len(changed),
               foreign_count, ", ".join(sorted(active)) or "(нет)"))
    if delta:
        line += "; примеры delta: " + ", ".join(delta[:3])
    return line


def _stop_invariant(event):
    """Channel-INDEPENDENT enforcement at Stop: derive the flow's truth from the
    working tree, not from a tool call. Closes the gap that gate_stage_order's
    PreToolUse path only sees file-tool writes — a shell write (echo > artifact)
    slips past it. Here a present stage artifact whose entry_requires are unmet,
    or changed source code without an approved contract covering it, blocks Stop —
    so the flow cannot be COMPLETED out of order regardless of write channel.

    Session scoping (dirty-tree deadlock fix, 2026-08-05): enforcement covers
    only THIS session's changes — the dirty set diffed against the SessionStart
    tree baseline (gate_tree_baseline / _lib.session_filter). Dirt that
    pre-existed the session (other features' artifacts, stale tasks, untracked
    leftovers) is foreign and cannot deadlock this flow; everything the session
    itself changes stays fully governed — the trigger is still the real tree,
    never the agent's message (anti-flow-theater holds). No baseline -> full
    dirty set, i.e. today's behavior (fail-safe)."""
    session_id = str((event or {}).get("session_id", "") or "")
    current = _lib.git_changed_paths()
    delta = _lib.session_filter(current, session_id)
    has_baseline = _lib.load_tree_baseline(session_id) is not None
    # TWO activity sets: session-active slugs (this session touched their
    # artifacts) carry the artifact-ordering/red-evidence/apply-ready checks —
    # a stale task's premature artifacts must not block every Stop. The
    # contract-scope union uses the GLOBAL active set: a multi-session task's
    # approved contract (artifacts pre-existing, this session only changes
    # code) must still cover this session's in-scope code.
    active = _stage.session_active_slugs(session_id)
    active_all = _stage.active_slugs()
    ar_cache = {}

    def apply_ready_cached(slug):
        """Memoized _apply_ready: at most one openspec shell-out per slug per
        Stop, shared between the T4 enforcement check below and the Task-5
        materialization loop (both may want the same slug's state)."""
        if slug not in ar_cache:
            ar_cache[slug] = _apply_ready(slug)
        return ar_cache[slug]

    try:
        doc = _stage.load_doc()
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return ({"decision": "block",
                 "reason": "stages.json unreadable at Stop: %s. %s" % (exc, ESCAPE)}
                if active else {"decision": "allow"})
    stages = doc["stages"]
    cfg = _stage.cfg_from_doc(doc)
    root = _lib.root()
    bad = []
    for slug in sorted(active):
        for st in stages:
            present = any(
                os.path.isfile(os.path.join(root, *_concrete(g, slug).split("/")))
                for g in st.get("writes", []))
            if not present:
                continue
            if not _stage.stage_applies(st, slug):
                continue
            try:
                for pred in _stage.stage_entry_requires(st, slug):
                    ok, label = _stage.predicate_holds(pred, slug, cfg)
                    if not ok:
                        bad.append("артефакт стадии '%s' (%s) есть, но НЕ выполнено %s"
                                   % (st.get("id"), slug, label))
            except ValueError as exc:
                bad.append("предикат стадии '%s' сломан: %s" % (st.get("id"), exc))
    # Source-ordering (closes the WI-8 deferral): changed product code requires a
    # complete, approved contract whose scope covers it. SESSION-SCOPED: only
    # this session's changes are governed (see docstring).
    changed = _lib.session_filter(_lib.changed_code_files(), session_id)
    oos = []
    if changed:
        union, approved = [], False
        for slug in sorted(active_all):
            sg, ok = _approved_contract_scope(slug, cfg)
            if ok:
                union.extend(sg)
                approved = True
        if not approved:
            names = (", ".join(sorted(active)) or ", ".join(sorted(active_all))
                     or "(нет активной задачи)")
            bad.append("СТРУКТУРНАЯ ОСТАНОВКА. Изменён код (%d файлов) в этой "
                       "сессии, но нет полного одобренного contract.json "
                       "(активные задачи: %s). У тебя ДВА пути: (1) если правки "
                       "преждевременны — дождись одобрения контракта; откат "
                       "выполняет человек ВНЕ сессии (агенту git-откат "
                       "запрещён git_guard); (2) если контракта ещё нет — "
                       "напиши contract.json и ЗАВЕРШИ ХОД (человек подтвердит: "
                       "python .gigacode/hooks/confirm.py contract <slug>). "
                       "НЕ пиши код до одобрения контракта." % (len(changed), names))
        else:
            oos = [p for p in changed if not _lib.matches_globs(p, union)]
            if oos:
                # Everything in the session delta changed AFTER SessionStart,
                # so the session owns it. This is the channel-independent
                # backstop for shell writes that gate_scope_guard cannot see.
                bad.append("код вне scope одобренного контракта: "
                           + ", ".join(oos[:4])
                           + " — эти файлы изменила ЭТА сессия. Либо расширь "
                           "scope (человек снимает заморозку контракта и "
                           "пере-подтверждает), либо человек откатывает их ВНЕ "
                           "сессии (агенту git-откат запрещён git_guard)")
        # Spec 2026-07-05 §3.3/§3.7: bug Tier 0/1 red-evidence + Tier 0 cap.
        # Demanded only once production code HAS changed (the fix started) —
        # a clean repro-stage turn ends without it (P-A: never demand a
        # stage-locked artifact early). Test-only diffs ARE the repro work.
        test_globs = _lib.load_quality_gates().get("test_globs") or []
        prod = [p for p in changed if not _lib.matches_globs(p, test_globs)]
        impl_st = _implement_stage(stages)
        # apply-ready (Task 4): "a plan must exist before code" made real.
        if prod:
            for slug in sorted(active):
                ttype, tier = _stage.flow_profile(slug)
                is_openspec_flow = ttype == "feature" or (ttype == "bug" and tier == 2)
                if not is_openspec_flow or not _stage.marker_valid(slug, "contract"):
                    continue
                scope, ok = _approved_contract_scope(slug, cfg)
                if not ok or not any(_lib.matches_globs(p, scope) for p in prod):
                    continue  # this slug's own scope owns none of the changed prod code
                state, why = apply_ready_cached(slug)
                if state != "ready":
                    bad.append(
                        "apply-ready: у '%s' изменён прод-код, но openspec-план "
                        "не готов к apply (%s) — доведи change до валидного "
                        "tasks.md (openspec instructions apply --change %s)"
                        % (slug, why, slug))
        for slug in sorted(active):
            ttype, tier = _stage.flow_profile(slug)
            if ttype != "bug" or tier is None or tier > 1:
                continue
            if prod:
                if impl_st is None:
                    bad.append(
                        "RED-ЭВИДЕНС: 'implement' стадия отсутствует в "
                        "stages.json для bug-задачи '%s' — конфигурация "
                        "сломана, почини stages.json" % slug)
                else:
                    unmet, err = _implement_unmet(impl_st, slug, cfg)
                    if err is not None:
                        bad.append(
                            "RED-ЭВИДЕНС: предикат implement сломан для '%s': "
                            "%s" % (slug, err))
                    elif unmet:
                        bad.append(
                            "RED-ЭВИДЕНС: изменён прод-код (%d файлов) для "
                            "bug-задачи '%s' без выполнения условий implement "
                            "(%s). Сначала падающий регрессионный тест: напиши "
                            "тест, задекларируй его в "
                            "docs/development/%s/repro-request.json и ЗАВЕРШИ "
                            "ХОД — машина запишет repro.json; для Tier 1 также "
                            "нужен diagnosis.md (RCA: причинность, почему код "
                            "неверен, что не должно сломаться); либо человек "
                            "подтверждает exception-код в intake. "
                            "Преждевременный фикс откатывает человек ВНЕ сессии "
                            "(агенту git-откат запрещён git_guard)"
                            % (len(prod), slug, ", ".join(unmet), slug))
            cap = doc.get("bug_tier0_max_files", 5)
            if tier == 0 and isinstance(cap, int) and cap > 0 and len(prod) > cap:
                bad.append(
                    "ЛИМИТ TIER 0: %d изменённых прод-файлов > %d. Фикс больше "
                    "заявленного тира — подними тир правкой intake.json "
                    "(root_cause_status: hypothesis + diagnosis.md для Tier 1, "
                    "или behavior_change: true для Tier 2); правка intake "
                    "перевзведёт intake-чекпоинт (подтвердит человек)"
                    % (len(prod), cap))
    # Task 5: materialize the read-model artifact for every openspec-flow slug
    # with an approved contract, INDEPENDENT of changed/prod/bad above.
    for slug in sorted(active):
        ttype, tier = _stage.flow_profile(slug)
        if not (ttype == "feature" or (ttype == "bug" and tier == 2)):
            continue
        if not _stage.marker_valid(slug, "contract"):
            continue
        state, _why = apply_ready_cached(slug)
        try:
            _materialize_apply_ready(slug, state)
        except OSError:
            pass  # observer read-model write failure must not affect Stop
    if bad:
        diag = _tree_diagnostics(current, delta, changed, active, has_baseline,
                                 len(oos))
        _lib.journal_note("gate_stage_order", "stop_block_diagnostics: " + diag)
        return {"decision": "block", "reason": (
            "Stop: порядок флоу нарушен (возможна запись мимо стопов, напр. через "
            "shell): " + " | ".join(bad[:4]) + ". Приведи стадии/одобрения в "
            "порядок или удали преждевременные артефакты. " + diag + ". " + ESCAPE)}
    return {"decision": "allow"}


def _red_guard(path, doc, cfg):
    """Early feedback twin of the Stop-invariant red-evidence rule: a
    PRODUCTION-code write while an active bug Tier 0/1 slug has unmet
    implement entry_requires is blocked with the repro/diagnosis steer.
    Channel-independent truth stays in _stop_invariant; this is the
    fast-feedback layer. I3 (final-review fix): evaluates the FULL implement
    entry_requires (see _implement_unmet), not a hardcoded red_fact-only
    predicate — so a Tier 1 write is blocked until diagnosis.md exists too."""
    if not path.endswith(_lib.CODE_SUFFIXES):
        return {"decision": "allow"}
    if path.startswith(("openspec/", "docs/", ".gigacode/")):
        return {"decision": "allow"}
    if _lib.matches_globs(path, _lib.load_quality_gates().get("test_globs") or []):
        return {"decision": "allow"}  # test writes are the repro stage's work
    stages = doc.get("stages", [])
    impl_st = _implement_stage(stages)
    for slug in sorted(_stage.active_slugs()):
        ttype, tier = _stage.flow_profile(slug)
        if ttype != "bug" or tier is None or tier > 1:
            continue
        if impl_st is None:
            return {"decision": "block", "reason": (
                "СТРУКТУРНАЯ ОСТАНОВКА (bug-флоу). 'implement' стадия "
                "отсутствует в stages.json для '%s' — конфигурация сломана. "
                "%s" % (slug, ESCAPE))}
        unmet, err = _implement_unmet(impl_st, slug, cfg)
        if err is not None:
            return {"decision": "block", "reason": (
                "СТРУКТУРНАЯ ОСТАНОВКА (bug-флоу). Предикат implement сломан "
                "для '%s': %s. %s" % (slug, err, ESCAPE))}
        if unmet:
            return {"decision": "block", "reason": (
                "СТРУКТУРНАЯ ОСТАНОВКА (bug-флоу). Прод-код заблокирован до "
                "выполнения условий implement (%s): сначала ПАДАЮЩИЙ "
                "регрессионный тест. Напиши тест (тест-файлы разрешены), "
                "задекларируй его в docs/development/%s/repro-request.json и "
                "ЗАВЕРШИ ХОД — машина запустит его и запишет repro.json; для "
                "Tier 1 также нужен diagnosis.md. %s"
                % (", ".join(unmet), slug, ESCAPE))}
    return {"decision": "allow"}


def run(event):
    if event.get("hook_event_name") == "Stop":
        return _stop_invariant(event)
    path = _stage.norm(_lib.path_from_event(event))
    if not path:
        return {"decision": "allow"}
    in_flow_tree = _stage.in_flow_tree(path)
    try:
        doc = _stage.load_doc()
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        # fail-closed ONLY if the write targets the workflow tree; otherwise a
        # missing stages.json must not brick unrelated edits.
        if in_flow_tree:
            return {"decision": "block",
                    "reason": "stages.json unreadable: %s. %s" % (exc, ESCAPE)}
        return {"decision": "allow"}
    # Machine-owned artifacts (e.g. verdict.json) are produced by a gate in the
    # router process, never by the agent — a verdict the agent could write would
    # let it self-grant `result: pass` and make the delivery stop theater (P6).
    machine_owned = doc.get("machine_owned", [])
    if machine_owned and _lib.matches_globs(path, machine_owned):
        return {"decision": "block", "reason": (
            "'%s' — машинно-производимый артефакт (его пишет машинный гейт "
            "(gate_verdict / gate_repro) в процессе роутера из реальных "
            "прогонов). Агент его не пишет: result нельзя проставить "
            "вручную. %s" % (path, ESCAPE))}
    # Frozen-after-approval (WI-8/P6): once a stage artifact has been approved
    # (its scope confirmed), the agent cannot edit it — an amend must go through
    # a fresh human re-approval. Otherwise the agent could widen contract.scope
    # after approval and walk gate_scope_guard's frozen scope right open.
    for rule in doc.get("frozen_after", []):
        glob = rule.get("glob", "")
        if glob and _lib.matches_globs(path, [glob]):
            fslug = _stage.slug_from_path(path)
            appr = rule.get("approval", "")
            # proposal.md ownership is flow-aware (bug Tier 2 authors it on
            # contract): freeze after the OWNER stage's approval so the freeze,
            # the routing (target_stage) and the binding (approval_candidates)
            # all key off the same stop. Feature/bug Tier 0/1 -> intake (the
            # static rule's value); bug Tier 2 -> contract.
            if fslug and _lib.matches_globs(
                    path, ["openspec/changes/*/proposal.md"]):
                appr = _stage.proposal_owner_stage(fslug)
            if fslug and _stage.marker_valid(fslug, appr):
                return {"decision": "block", "reason": (
                    "'%s' заморожен: действует подтверждение approval:%s, "
                    "привязанное к текущему содержимому. Amend-цикл: человек "
                    "снимает заморозку (удаляет .gigacode/approvals/%s/%s.ok "
                    "ИЛИ правит артефакт вне сессии агента — маркер станет "
                    "невалиден автоматически), затем агент вносит правку, "
                    "затем человек пере-подтверждает: python "
                    ".gigacode/hooks/confirm.py %s %s. %s"
                    % (path, appr, fslug, appr, appr, fslug, ESCAPE))}
    stages = doc["stages"]
    cfg = _stage.cfg_from_doc(doc)
    slug = _stage.slug_from_path(path)
    st = _stage.target_stage(path, stages, slug or None)
    if not st:
        return _red_guard(path, doc, cfg)
    if not slug:
        return {"decision": "block", "reason": (
            "Stage-governed write '%s' without a resolvable task slug. %s"
            % (path, ESCAPE))}
    unmet = []
    try:
        for pred in _stage.stage_entry_requires(st, slug):
            ok, label = _stage.predicate_holds(pred, slug, cfg)
            if not ok:
                unmet.append(label)
    except ValueError as exc:
        return {"decision": "block",
                "reason": "stage predicate error: %s. %s" % (exc, ESCAPE)}
    if unmet:
        return {"decision": "block", "reason": (
            "СТРУКТУРНАЯ ОСТАНОВКА. ЗАВЕРШИ ХОД ПРЯМО СЕЙЧАС — не пробуй другой "
            "путь, инструмент или shell. Это не ошибка, а checkpoint флоу: стадия "
            "'%s' для '%s' ещё не разблокирована (не выполнено %s). Человек "
            "подтвердит вне сессии агента: "
            "python .gigacode/hooks/confirm.py <stage> %s, затем ты продолжишь "
            "следующим ходом. ПРЯМО СЕЙЧАС: выдай человеку ОДНУ строку handoff "
            "(что ждать и какую команду запустить) и ЗАВЕРШИ генерацию — не делай "
            "больше ни одного tool call. %s"
            % (st.get("id"), slug, ", ".join(unmet), slug, ESCAPE))}
    return {"decision": "allow"}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    event = _lib.stdin_event()
    print(json.dumps(run(event or {}), ensure_ascii=False))


if __name__ == "__main__":
    main()

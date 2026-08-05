#!/usr/bin/env python3
"""Offline unit tests for observer.py. Run from the repo root:
    python scripts/test_observer.py

observer.py is loaded in-process; fixtures point _lib.root() at a temp tree via
the GIGACODE_ROOT env override (same pattern as test_projection.py)."""
import hashlib
import importlib.util
import json
import os
import shutil
import tempfile
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS_DIR = os.path.join(ROOT, ".gigacode", "hooks")
PASSED = 0


def load_mod(name):
    path = os.path.join(HOOKS_DIR, name + ".py")
    spec = importlib.util.spec_from_file_location(name + "_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(name, condition, detail=""):
    global PASSED
    if not condition:
        raise SystemExit(f"FAIL {name}: {detail}")
    PASSED += 1
    print(f"ok: {name}")


class root_at:
    def __init__(self, tmp):
        self.tmp = tmp

    def __enter__(self):
        self._orig = os.environ.get("GIGACODE_ROOT")
        os.environ["GIGACODE_ROOT"] = self.tmp
        return self.tmp

    def __exit__(self, *exc):
        if self._orig is None:
            os.environ.pop("GIGACODE_ROOT", None)
        else:
            os.environ["GIGACODE_ROOT"] = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)
        return False


def _write(tmp, rel, obj):
    dest = os.path.join(tmp, *rel.split("/"))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as h:
        h.write(obj if isinstance(obj, str) else json.dumps(obj))


# Task 2: mirrors _stage.APPROVAL_ARTIFACTS -- candidate paths a stage's
# approval marker MAY bind to; bound (hashed into sha256_map) iff present.
_APPROVAL_CANDIDATES = {
    "intake": ["docs/development/card/intake.json",
               "openspec/changes/card/proposal.md"],
    # tasks.md is presence-only (unbound): not a hash-bound contract candidate.
    "contract": ["docs/development/card/contract.json",
                 "openspec/changes/card/design.md"],
}


def _sha256_map(tmp, stage):
    out = {}
    for rel in _APPROVAL_CANDIDATES.get(stage, []):
        src = os.path.join(tmp, *rel.split("/"))
        if os.path.isfile(src):
            # hash the bytes actually on disk (post-serialization), not the
            # source dict -- marker_valid compares against the file's sha256.
            with open(src, "rb") as h:
                out[rel] = hashlib.sha256(h.read()).hexdigest()
    return out


def make_root(intake=None, verdict=None, contract=None, openspec=None,
              approvals=None, tasks_md=None):
    """Temp root. openspec: dict of relpath-under-openspec/changes/<slug> -> text.
    approvals: list of stage names (writes .gigacode/approvals/<slug>/<stage>.ok)."""
    tmp = tempfile.mkdtemp(prefix="observer-test-")
    with open(os.path.join(ROOT, ".gigacode", "stages.json"), encoding="utf-8") as h:
        _write(tmp, ".gigacode/stages.json", json.load(h))
    if intake is not None:
        _write(tmp, "docs/development/card/intake.json", intake)
    if verdict is not None:
        _write(tmp, "docs/development/card/verdict.json", verdict)
    if contract is not None:
        _write(tmp, "docs/development/card/contract.json", contract)
    for rel, text in (openspec or {}).items():
        _write(tmp, "openspec/changes/card/" + rel, text)
    if tasks_md is not None:
        _write(tmp, "openspec/changes/card/tasks.md", tasks_md)
    for stage in (approvals or []):
        payload = {"stage": stage, "slug": "card", "via": "cli"}
        if stage in _APPROVAL_CANDIDATES:
            payload["sha256_map"] = _sha256_map(tmp, stage)
        _write(tmp, ".gigacode/approvals/card/" + stage + ".ok", payload)
    return tmp


TS = "2026-06-25T15:00:00+0300"
NOW = datetime.strptime("2026-06-25T15:00:30+0300", "%Y-%m-%dT%H:%M:%S%z")


def rec(ts, decision="allow", tool="Edit", kind="gate", gate="g"):
    return {"session_id": "s-1", "feature": "card", "agent": "coder", "kind": kind,
            "gate": gate, "decision": decision, "tool": tool, "ts": ts, "reason": ""}


def test_readers():
    obs = load_mod("observer")
    with root_at(make_root(intake={"task_type": "feature", "scope_intent": "x",
                                   "acceptance": ["a"], "constraints": [],
                                   "understanding": "u"})):
        ik = obs.read_intake("card")
        check("intake_subset", ik["task_type"] == "feature" and ik["understanding"] == "u", ik)
    with root_at(make_root()):
        check("intake_absent_none", obs.read_intake("card") is None)
        check("verdict_absent_none", obs.read_verdict("card") is None)
    with root_at(make_root(verdict={"result": "pass", "risk": {"out_of_contract_files": 0},
                                    "findings": []})):
        vd = obs.read_verdict("card")
        check("verdict_subset", vd["result"] == "pass", vd)


def test_vitals():
    obs = load_mod("observer")
    decisions = [rec("2026-06-25T15:00:00+0300", "allow", "Edit"),
                 rec("2026-06-25T15:00:10+0300", "block", "Bash"),
                 rec("2026-06-25T15:00:20+0300", "allow", "Edit")]
    v = obs.vitals(decisions, NOW)
    check("vitals_total", v["total"] == 3, v)
    check("vitals_counts", v["block"] == 1 and v["allow"] == 2, v)
    check("vitals_idle", v["idle_sec"] == 10, v)         # NOW - last(15:00:20) = 10s
    check("vitals_session", v["session_sec"] == 20, v)   # 15:00:20 - 15:00:00
    check("vitals_tools", v["tools"]["Edit"] == 2 and v["tools"]["Bash"] == 1, v)
    empty = obs.vitals([], NOW)
    check("vitals_empty_total", empty["total"] == 0, empty)
    check("vitals_empty_idle", empty["idle_sec"] is None, empty)
    check("vitals_empty_session", empty["session_sec"] == 0, empty)
    check("vitals_empty_tools", empty["tools"] == {}, empty)


def test_blocker():
    obs = load_mod("observer")
    snap = {"slug": "card", "stage": {"current": "contract", "stages": [
        {"id": "intake", "order": 0, "enterable": True, "met": [], "unmet": []},
        {"id": "implement", "order": 3, "enterable": False, "met": [], "unmet": ["approval:contract"]}]}}
    b = obs.blocker(snap, [rec(TS, "block", "Edit")])
    check("blocker_active", b["active"] is True, b)
    check("blocker_unmet", b["unmet"] == "approval:contract", b)
    check("blocker_command",
          b["command"] == "python .gigacode/hooks/confirm.py contract card", b)
    clear = {"slug": "card", "stage": {"current": "delivery", "stages": [
        {"id": "delivery", "order": 4, "enterable": True, "met": [], "unmet": []}]}}
    check("blocker_none_when_clear", obs.blocker(clear, [rec(TS, "allow")]) is None)


def test_enrich():
    obs = load_mod("observer")
    snap = {"session": "s-1", "slug": "card", "slug_candidates": ["card"],
            "stage": {"current": "contract", "stages": [
                {"id": "implement", "order": 3, "enterable": False, "met": [],
                 "unmet": ["approval:contract"]}]},
            "budget": {"used": 0, "limit": 2}, "scope": None, "decisions": []}
    with root_at(make_root(intake={"task_type": "feature", "scope_intent": "x",
                                   "acceptance": [], "constraints": [], "understanding": "u"})):
        out = obs.enrich(snap, [rec(TS, "block", "Edit")], NOW)
    check("enrich_contract", out["_contract"] == "wi15/1", out.get("_contract"))
    check("enrich_keeps_base", out["budget"] == {"used": 0, "limit": 2})
    check("enrich_intake", out["intake"]["task_type"] == "feature")
    check("enrich_vitals", out["vitals"]["total"] == 1)
    check("enrich_blocker", out["blocker"]["active"] is True)
    check("enrich_verdict_none", out["verdict"] is None)
    check("enrich_implement_key", "implement" in out, out)


def _write_apply_ready(tmp, slug, state, tasks_text="# Tasks\n- [ ] a\n"):
    """Materialize docs/development/<slug>/apply-ready.json the way
    gate_stage_order._materialize_apply_ready does (Task 5): tree is EXACTLY
    tasks.md, keyed by sha256 of the bytes actually on disk (not the source
    string -- text-mode write can translate line endings, e.g. \\n -> \\r\\n
    on Windows, so the hash must be taken post-write like _sha256_map does)."""
    tasks_rel = "openspec/changes/%s/tasks.md" % slug
    _write(tmp, tasks_rel, tasks_text)
    with open(os.path.join(tmp, *tasks_rel.split("/")), "rb") as h:
        sha = hashlib.sha256(h.read()).hexdigest()
    _write(tmp, "docs/development/%s/apply-ready.json" % slug,
           {"state": state, "tree": {tasks_rel: sha}})


def test_implement_status():
    obs = load_mod("observer")
    # no stage "plan" in the new topology -- the snapshot no longer carries
    # such a stage at all; only "slug" + "verdict" drive implement_status now.
    snap_base = {"slug": "card", "verdict": None}
    edits = [rec("2026-06-25T15:00:00+0300", "allow", "Edit", gate="gate_lint"),
             rec("2026-06-25T15:00:20+0300", "ask", "Edit", gate="gate_scope_guard")]

    tmp = make_root()
    _write_apply_ready(tmp, "card", "ready")
    with root_at(tmp):
        im = obs.implement_status(snap_base, edits, NOW)
    check("impl_active", im["active"] is True and im["edits"] == 2, im)
    check("impl_last_sec", im["last_sec"] == 10, im)  # NOW(15:00:30) - 15:00:20
    check("impl_apply_ready_key", im["apply_ready"] == "ready", im)

    # no code-edit gates -> None (checked without any apply-ready fixture)
    with root_at(make_root()):
        check("impl_none_no_edits",
              obs.implement_status(snap_base, [rec(TS, "allow", gate="git_guard")], NOW)
              is None)

    # passing verdict -> past implement -> None
    tmp2 = make_root()
    _write_apply_ready(tmp2, "card", "ready")
    with root_at(tmp2):
        check("impl_none_verdict_pass",
              obs.implement_status({"slug": "card", "verdict": {"result": "pass"}},
                                   edits, NOW) is None)

    # no materialized apply-ready.json at all -> None (plan not confirmed yet)
    with root_at(make_root()):
        check("impl_none_without_apply_ready",
              obs.implement_status(snap_base, edits, NOW) is None)


def test_implement_status_pending_when_contract_approved_no_apply_ready():
    """Live-acceptance finding #2: apply-ready.json is materialized only on
    Stop (gate_stage_order._materialize_apply_ready), so the window between
    "contract approved" and "the first post-contract Stop" had NO apply-ready
    file on disk -> implement_status returned None and the dashboard showed
    implement locked while the agent was actually coding. Fallback: a VALID
    contract marker (_stage.marker_valid -- file read + sha256 only, B1) with
    CODE_GATES edits and no apply-ready.json on disk means the plan is
    approved and apply-ready just hasn't materialized yet -> report "pending"
    instead of going dark."""
    obs = load_mod("observer")
    edits = [rec("2026-06-25T15:00:00+0300", "allow", "Edit", gate="gate_lint"),
             rec("2026-06-25T15:00:20+0300", "ask", "Edit", gate="gate_scope_guard")]
    tmp = make_root(contract={"scope": "x"}, approvals=["contract"])
    with root_at(tmp):
        im = obs.implement_status({"slug": "card", "verdict": None}, edits, NOW)
    check("impl_status_pending_when_contract_approved_no_apply_ready",
          im is not None and im["apply_ready"] == "pending" and im["active"] is True, im)


def test_implement_status_none_without_contract_or_apply_ready():
    """Regression lock: neither apply-ready.json NOR a valid contract marker
    on disk -> stay None (the lock must hold until the contract stage is
    actually approved -- the fallback must not open the panel early)."""
    obs = load_mod("observer")
    edits = [rec("2026-06-25T15:00:00+0300", "allow", "Edit", gate="gate_lint")]
    with root_at(make_root()):
        check("impl_status_none_without_contract_or_apply_ready",
              obs.implement_status({"slug": "card", "verdict": None}, edits, NOW) is None)


def test_implement_status_pending_on_stale_tasks():
    """apply-ready.json says ready, but tasks.md has since changed on disk
    (sha mismatch against the stored tree) -> apply_ready degrades to
    'pending', never lies 'ready' on stale data."""
    obs = load_mod("observer")
    edits = [rec("2026-06-25T15:00:00+0300", "allow", "Edit", gate="gate_lint")]
    tmp = make_root()
    _write_apply_ready(tmp, "card", "ready")
    with root_at(tmp):
        # tasks.md edited after materialization -> stale
        _write(tmp, "openspec/changes/card/tasks.md", "# Tasks\n- [x] a\n- [ ] b\n")
        im = obs.implement_status({"slug": "card", "verdict": None}, edits, NOW)
    check("impl_pending_on_stale_tasks", im is not None and im["apply_ready"] == "pending", im)


def test_implement_status_blocked_state():
    obs = load_mod("observer")
    edits = [rec("2026-06-25T15:00:00+0300", "allow", "Edit", gate="gate_lint")]
    tmp = make_root()
    _write_apply_ready(tmp, "card", "blocked")
    with root_at(tmp):
        im = obs.implement_status({"slug": "card", "verdict": None}, edits, NOW)
    check("impl_blocked_state", im is not None and im["apply_ready"] == "blocked", im)


def test_parse_ts():
    obs = load_mod("observer")
    check("parse_ts_valid", obs.parse_ts("2026-06-25T15:00:00+0300") is not None)
    check("parse_ts_none", obs.parse_ts(None) is None)
    check("parse_ts_int", obs.parse_ts(12345) is None)
    check("parse_ts_garbage", obs.parse_ts("not-a-timestamp") is None)
    check("parse_ts_empty", obs.parse_ts("") is None)


def test_format_sse():
    obs = load_mod("observer")
    msg = obs.format_sse("decision", {"decision": "block", "reason": "стоп"})
    check("sse_event_line", msg.startswith("event: decision\n"), msg)
    check("sse_data_line", "\ndata: " in msg, msg)
    check("sse_terminator", msg.endswith("\n\n"), repr(msg))
    check("sse_utf8", "стоп" in msg, msg)  # ensure_ascii=False keeps Cyrillic
    payload = json.loads(msg.split("data: ", 1)[1].strip())
    check("sse_roundtrip", payload["decision"] == "block", payload)


def test_build_snapshot():
    obs = load_mod("observer")
    # build_snapshot reads the live tree via projection.collect; an empty fixture
    # must still yield a well-formed enriched snapshot (fail-open), not raise.
    with root_at(make_root()):
        snap = obs.build_snapshot(slug="card", now=NOW)
    check("build_contract", snap["_contract"] == "wi15/1", snap.get("_contract"))
    for key in ("session", "slug", "stage", "budget", "scope", "decisions",
                "intake", "verdict", "blocker", "vitals"):
        check("build_has_" + key, key in snap, key)


def _free_server(obs, tmp):
    """Start the observer on an ephemeral 127.0.0.1 port against fixture `tmp`.
    Returns (httpd, thread, port). Caller must httpd.shutdown()."""
    import threading
    os.environ["GIGACODE_ROOT"] = tmp
    httpd = obs.make_server(0, slug="card")          # port 0 -> OS picks a free port
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, t, port


def test_server_routes():
    import urllib.request
    obs = load_mod("observer")
    tmp = make_root(intake={"task_type": "feature", "scope_intent": "x", "acceptance": [],
                            "constraints": [], "understanding": "u"})
    orig = os.environ.get("GIGACODE_ROOT")
    httpd = None
    try:
        httpd, _t, port = _free_server(obs, tmp)
        base = "http://127.0.0.1:%d" % port
        check("server_binds_loopback", httpd.server_address[0] == "127.0.0.1",
              httpd.server_address)
        # /api/snapshot -> JSON
        with urllib.request.urlopen(base + "/api/snapshot?slug=card", timeout=5) as r:
            body = json.loads(r.read().decode("utf-8"))
        check("route_snapshot_json", body["_contract"] == "wi15/1", body.get("_contract"))
        check("route_snapshot_enriched", "vitals" in body and "blocker" in body, list(body))
        # / -> HTML page
        with urllib.request.urlopen(base + "/", timeout=5) as r:
            html = r.read().decode("utf-8")
        check("route_index_html", "<!DOCTYPE html" in html and "EventSource" in html, html[:80])
        # unknown -> 404
        try:
            urllib.request.urlopen(base + "/nope", timeout=5)
            check("route_404", False, "expected 404")
        except urllib.error.HTTPError as e:
            check("route_404", e.code == 404, e.code)
    finally:
        if httpd is not None:
            httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
        if orig is None:
            os.environ.pop("GIGACODE_ROOT", None)
        else:
            os.environ["GIGACODE_ROOT"] = orig


def test_html_zero_external_assets():
    obs_dir = HOOKS_DIR
    with open(os.path.join(obs_dir, "observer.html"), "r", encoding="utf-8") as h:
        html = h.read()
    for needle in ("http://", "https://", "//cdn", "src=\"//", "href=\"//"):
        check("html_no_external_" + needle.strip(":/\"="),
              needle not in html, "external asset reference found: " + needle)
    check("html_has_eventsource", "EventSource" in html, "EventSource wiring missing")
    check("html_has_themes", "ultra-pink" in html and "localStorage" in html, "theme toggle missing")


def test_html_confirm_ui():
    with open(os.path.join(HOOKS_DIR, "observer.html"), "r", encoding="utf-8") as h:
        html = h.read()
    check("html_confirm_btn", 'id="btn-confirm"' in html)
    check("html_copy_btn", 'id="btn-copy"' in html)
    check("html_pin_input", 'id="pin-input"' in html)
    check("html_config_fetch", "/api/confirm" in html and "/api/config" in html)
    check("html_no_inline_onclick_confirm", "onclick=\"confirmNow" not in html)


def _hash_tree(root):
    import hashlib
    digest = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            digest.update(os.path.relpath(full, root).encode("utf-8"))
            with open(full, "rb") as h:
                digest.update(h.read())
    return digest.hexdigest()


def test_html_flow_zones():
    with open(os.path.join(HOOKS_DIR, "observer.html"), "r", encoding="utf-8") as h:
        html = h.read()
    for needle in ("http://", "https://", "//cdn", "src=\"//", "href=\"//"):
        check("flow_no_external_" + needle.strip(":/\"="), needle not in html, needle)
    for marker in ("renderPhases", "renderGates", "renderDocs", "openDoc", "/doc?path="):
        check("flow_has_" + marker.strip("/?=").replace("renderD", "rD"), marker in html, marker + " missing")
    # Doc links carry the path in an esc()-safe data-attribute, never in an inline
    # onclick string (encodeURIComponent does NOT escape "'", so onclick was injectable).
    check("flow_doclink_data_attr", "data-path=" in html, "doc links must use data-path")
    check("flow_doclink_no_onclick_inject", "onclick=\"openDoc(" not in html,
          "doc path must not be built into an inline onclick handler")


def test_read_only_and_loopback():
    import urllib.request
    obs = load_mod("observer")
    # No git repo, no logs dir: the trap a journaling reader would trip.
    tmp = make_root(intake={"task_type": "feature", "scope_intent": "x", "acceptance": [],
                            "constraints": [], "understanding": "u"},
                    openspec={"proposal.md": "body"})
    orig = os.environ.get("GIGACODE_ROOT")
    httpd = None
    try:
        os.environ["GIGACODE_ROOT"] = tmp
        before = _hash_tree(tmp)
        httpd = obs.make_server(0, slug="card")
        check("loopback_only", httpd.server_address[0] == "127.0.0.1", httpd.server_address)
        import threading
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        port = httpd.server_address[1]
        with urllib.request.urlopen("http://127.0.0.1:%d/api/snapshot?slug=card" % port, timeout=5) as r:
            r.read()
        with urllib.request.urlopen("http://127.0.0.1:%d/doc?path=openspec/changes/card/proposal.md" % port, timeout=5) as r2:
            r2.read()
        # let the broadcaster tick at least once (interval 2s)
        import time as _t; _t.sleep(2.5)
        after = _hash_tree(tmp)
        check("read_only_no_writes", before == after,
              "observer mutated the tree (read-only invariant broken)")
    finally:
        if httpd is not None:
            httpd._broadcaster_stop.set(); httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
        if orig is None: os.environ.pop("GIGACODE_ROOT", None)
        else: os.environ["GIGACODE_ROOT"] = orig


def test_tasks_progress():
    obs = load_mod("observer")
    md = "- [x] a\n- [x] b\n- [ ] c\n- [ ] d\n- [ ] e\n"
    with root_at(make_root(tasks_md=md)):
        check("tasks_progress", obs.tasks_progress("card") == "2/5", obs.tasks_progress("card"))
    with root_at(make_root()):
        check("tasks_progress_none", obs.tasks_progress("card") is None)


def _docmap(docs):
    return {d["path"].rsplit("/", 1)[-1]: d for d in docs}


def test_documents():
    obs = load_mod("observer")
    tmp = make_root(intake={"x": 1}, contract={"y": 1},
                    approvals=["intake", "contract"],
                    openspec={"proposal.md": "p", "specs/cards/spec.md": "s"},
                    tasks_md="- [x] a\n- [ ] b\n")
    with root_at(tmp):
        docs = obs.documents("card")
        m = _docmap(docs)
        check("doc_intake_approved", m["intake.json"]["state"] == "approved", m.get("intake.json"))
        check("doc_contract_frozen", m["contract.json"]["state"] == "frozen", m.get("contract.json"))
        check("doc_proposal_present", m["proposal.md"]["state"] == "present", m.get("proposal.md"))
        check("doc_spec_present", any(d["label"] == "spec.md" and d["family"] == "openspec" for d in docs), docs)
        check("doc_tasks_progress", m["tasks.md"]["progress"] == "1/2", m.get("tasks.md"))
        check("doc_design_optional", m["design.md"]["state"] == "optional", m.get("design.md"))
        check("doc_verdict_pending", m["verdict.json"]["state"] == "pending", m.get("verdict.json"))
        check("doc_pr_pending", m["pr-summary.md"]["state"] == "pending", m.get("pr-summary.md"))
        # run-notes + verification cards (live gap 2026-07-05: verification.md
        # existed on disk but the observer index never listed it)
        check("doc_journal_pending", m["journal.md"]["state"] == "pending", m.get("journal.md"))
        check("doc_verification_pending",
              m["verification.md"]["state"] == "pending", m.get("verification.md"))
        for name, content in (("journal.md", "notes\n"),
                              ("verification.md", "command X exit 0\n")):
            with open(os.path.join(tmp, "docs", "development", "card", name),
                      "w", encoding="utf-8") as handle:
                handle.write(content)
        m2 = _docmap(obs.documents("card"))
        check("doc_journal_present", m2["journal.md"]["state"] == "present", m2.get("journal.md"))
        check("doc_verification_present",
              m2["verification.md"]["state"] == "present", m2.get("verification.md"))
        # verification card precedes verdict (evidence -> verdict -> pr-summary)
        order = [d["label"] for d in obs.documents("card") if d["family"] == "flow"]
        check("doc_verification_before_verdict",
              order.index("verification.md") < order.index("verdict.json"), order)
        check("doc_family_split",
              m["proposal.md"]["family"] == "openspec" and m["intake.json"]["family"] == "flow", m)
        # Task 6: re-phase openspec docs -- proposal/specs on intake (authored
        # alongside intake.json), design/tasks on contract (frozen with it).
        check("doc_proposal_phase_intake", m["proposal.md"]["phase"] == "intake", m["proposal.md"])
        check("doc_tasks_phase_contract", m["tasks.md"]["phase"] == "contract", m["tasks.md"])
        check("doc_design_phase_contract", m["design.md"]["phase"] == "contract", m["design.md"])
        specs_doc = next(d for d in docs if d["label"] == "spec.md")
        check("doc_spec_phase_intake", specs_doc["phase"] == "intake", specs_doc)
    check("documents_no_slug", obs.documents(None) == [])


def test_gates():
    obs = load_mod("observer")
    decs = [rec("2026-06-25T15:00:00+0300", "allow", gate="git_guard"),
            rec("2026-06-25T15:00:05+0300", "ask", gate="gate_scope_guard"),
            rec("2026-06-25T15:00:09+0300", "allow", gate="git_guard")]  # git_guard fired twice
    g = obs.gates(decs)
    by = {x["gate"]: x for x in g}
    check("gate_latest_wins", by["git_guard"]["decision"] == "allow", by.get("git_guard"))
    check("gate_scope_ask", by["gate_scope_guard"]["decision"] == "ask", by.get("gate_scope_guard"))
    check("gate_never_fired", by["gate_verdict"]["decision"] is None, by.get("gate_verdict"))
    check("gate_order_first", g[0]["gate"] == obs.GATE_ORDER[0], g[0])


def test_implement_steps():
    obs = load_mod("observer")
    edits = [dict(rec("2026-06-25T15:00:00+0300", "allow", gate="gate_lint"),
                  reason="edited src/cards/CardService.kt"),
             dict(rec("2026-06-25T15:00:20+0300", "ask", gate="gate_scope_guard"),
                  reason="overshoot: src/billing/Fee.kt")]
    tmp = make_root()
    _write_apply_ready(tmp, "card", "ready")
    with root_at(tmp):
        im = obs.implement_status({"slug": "card", "verdict": None}, edits, NOW)
    check("steps_present", len(im["steps"]) == 2, im)
    check("steps_file_parsed", im["steps"][0]["file"].endswith("CardService.kt"), im["steps"][0])
    check("steps_gate", im["steps"][1]["gate"] == "gate_scope_guard", im["steps"][1])


def test_safe_doc_path():
    obs = load_mod("observer")
    with root_at(make_root(openspec={"proposal.md": "hi"})):
        ok = obs.safe_doc_path("openspec/changes/card/proposal.md")
        check("doc_ok", ok is not None and ok.endswith("proposal.md"), ok)
        check("doc_flow_ok", obs.safe_doc_path("docs/development/card/intake.json") is not None)
        check("doc_reject_abs", obs.safe_doc_path("/etc/passwd") is None)
        check("doc_reject_dotdot", obs.safe_doc_path("openspec/changes/card/../../../secret") is None)
        check("doc_reject_outside_prefix", obs.safe_doc_path("src/cards/CardService.kt") is None)
        check("doc_reject_gigacode", obs.safe_doc_path("docs/development/card/../../../.gigacode/settings.json") is None)
        check("doc_reject_empty", obs.safe_doc_path("") is None)


def test_safe_doc_path_hardening():
    obs = load_mod("observer")
    with root_at(make_root()) as tmp:
        # None input
        check("doc_reject_none", obs.safe_doc_path(None) is None)
        # Windows-absolute and UNC paths
        check("doc_reject_win_abs", obs.safe_doc_path("C:/Windows/System32/x") is None)
        check("doc_reject_unc", obs.safe_doc_path("\\\\server\\share\\x") is None)
        # Embedded null byte: reject early (else realpath raises ValueError -> 500)
        check("doc_reject_nullbyte", obs.safe_doc_path("docs/development/card/\x00intake.json") is None)
        # Real symlink escape: symlink inside an allowed prefix → resolves outside root
        card_dir = os.path.join(tmp, "docs", "development", "card")
        os.makedirs(card_dir, exist_ok=True)
        link_path = os.path.join(card_dir, "escape_link")
        try:
            os.symlink(tempfile.gettempdir(), link_path)
            check("doc_reject_symlink_escape",
                  obs.safe_doc_path("docs/development/card/escape_link") is None)
        except OSError:
            # Symlink creation requires elevated privilege on some Windows configs.
            check("doc_reject_symlink_escape", True)  # counted as pass
            print("  (doc_reject_symlink_escape: skipped — symlink privilege not available on this platform)")


def test_doc_route():
    import urllib.request
    obs = load_mod("observer")
    tmp = make_root(openspec={"proposal.md": "PROPOSAL BODY"})
    orig = os.environ.get("GIGACODE_ROOT")
    httpd = None
    try:
        os.environ["GIGACODE_ROOT"] = tmp
        httpd = obs.make_server(0, slug="card")
        import threading
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        port = httpd.server_address[1]
        base = "http://127.0.0.1:%d" % port
        with urllib.request.urlopen(base + "/doc?path=openspec/changes/card/proposal.md", timeout=5) as r:
            body = r.read().decode("utf-8")
        check("doc_route_serves", "PROPOSAL BODY" in body, body)
        try:
            urllib.request.urlopen(base + "/doc?path=src/x.kt", timeout=5); bad = 0
        except urllib.error.HTTPError as e:
            bad = e.code
        check("doc_route_rejects_400", bad == 400, bad)
        try:
            urllib.request.urlopen(base + "/doc?path=docs/development/card/nope.json", timeout=5); nf = 0
        except urllib.error.HTTPError as e:
            nf = e.code
        check("doc_route_404", nf == 404, nf)
    finally:
        if httpd is not None:
            httpd._broadcaster_stop.set(); httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
        if orig is None: os.environ.pop("GIGACODE_ROOT", None)
        else: os.environ["GIGACODE_ROOT"] = orig


def test_confirm_disabled_by_default():
    import urllib.request, urllib.error
    obs = load_mod("observer")
    tmp = make_root(intake={"task_type": "feature", "scope_intent": "x",
                            "acceptance": [], "constraints": [], "understanding": "u"})
    orig = os.environ.get("GIGACODE_ROOT")
    httpd = None
    try:
        httpd, _t, port = _free_server(obs, tmp)
        base = "http://127.0.0.1:%d" % port
        with urllib.request.urlopen(base + "/api/config", timeout=5) as r:
            cfg = json.loads(r.read().decode("utf-8"))
        check("cfg_default_disabled", cfg["confirm_enabled"] is False, cfg)
        req = urllib.request.Request(base + "/api/confirm", method="POST",
                                     data=b'{"stage":"intake","slug":"card","pin":""}',
                                     headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=5)
            check("post_default_405", False, "expected 405")
        except urllib.error.HTTPError as e:
            check("post_default_405", e.code == 405, e.code)
        check("post_default_no_marker",
              not os.path.isfile(os.path.join(tmp, ".gigacode", "approvals", "card", "intake.ok")))
    finally:
        if httpd is not None:
            httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
        if orig is None: os.environ.pop("GIGACODE_ROOT", None)
        else: os.environ["GIGACODE_ROOT"] = orig


def _post(base, payload):
    import urllib.request, urllib.error
    req = urllib.request.Request(base + "/api/confirm", method="POST",
                                 data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, None


def test_confirm_enabled_pin():
    obs = load_mod("observer")
    # Task 2: a FEATURE intake requires proposal.md too (intake now owns it).
    tmp = make_root(intake={"task_type": "feature", "scope_intent": "x",
                            "acceptance": [], "constraints": [], "understanding": "u"},
                    openspec={"proposal.md": "# Proposal\n\n## Why\nNeed approval.\n\n## What Changes\nRecord it.\n"})
    orig = os.environ.get("GIGACODE_ROOT")
    httpd = None
    try:
        os.environ["GIGACODE_ROOT"] = tmp
        httpd = obs.make_server(0, slug="card", confirm=True, pin="123456")
        port = httpd.server_address[1]
        import threading
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % port
        import urllib.request
        with urllib.request.urlopen(base + "/api/config", timeout=5) as r:
            cfg = json.loads(r.read().decode("utf-8"))
        check("cfg_enabled", cfg["confirm_enabled"] is True and cfg["pin_required"] is True, cfg)
        code, _ = _post(base, {"stage": "intake", "slug": "card", "pin": "999999"})
        check("post_wrong_pin_403", code == 403, code)
        marker = os.path.join(tmp, ".gigacode", "approvals", "card", "intake.ok")
        check("post_wrong_pin_no_marker", not os.path.isfile(marker))
        code, body = _post(base, {"stage": "intake", "slug": "card", "pin": "123456"})
        check("post_ok_200", code == 200 and body.get("ok") is True, (code, body))
        check("post_ok_marker", os.path.isfile(marker), marker)
        with open(marker, encoding="utf-8") as h:
            data = json.load(h)
        check("post_marker_via_observer", data.get("via") == "observer", data)
        code, _ = _post(base, {"stage": "in take", "slug": "card", "pin": "123456"})
        check("post_bad_stage_400", code == 400, code)
        journal = os.path.join(tmp, ".gigacode", "logs", "decisions.jsonl")
        with open(journal, encoding="utf-8") as h:
            lines = [json.loads(l) for l in h if l.strip()]
        kinds = [(l.get("kind"), l.get("decision")) for l in lines]
        check("journal_denied_logged", ("confirm_api", "denied") in kinds, kinds)
        check("journal_approved_logged", ("confirm_api", "approved") in kinds, kinds)
        # unicode PIN returns 403 (non-ASCII treated as wrong PIN)
        code, _ = _post(base, {"stage": "intake", "slug": "card", "pin": "café"})
        check("post_unicode_pin_403", code == 403, code)
        # re-read journal to verify unicode attempt was journaled as denied
        with open(journal, encoding="utf-8") as h:
            lines = [json.loads(l) for l in h if l.strip()]
        kinds = [(l.get("kind"), l.get("decision")) for l in lines]
        check("journal_unicode_denied", kinds.count(("confirm_api", "denied")) >= 2, kinds)
        # PIN не утекает ни в один GET
        for route in ("/", "/api/snapshot?slug=card", "/api/config"):
            with urllib.request.urlopen(base + route, timeout=5) as r:
                check("pin_not_in_get:" + route, "123456" not in r.read().decode("utf-8"), route)
    finally:
        if httpd is not None:
            httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
        if orig is None: os.environ.pop("GIGACODE_ROOT", None)
        else: os.environ["GIGACODE_ROOT"] = orig


def test_confirm_default_no_pin_mode():
    obs = load_mod("observer")
    # P2.1: write_approval binds to the artifacts' sha256_map, so a REAL
    # contract.json must exist for a "contract" confirm to succeed (a bound
    # stage with no artifact is refused -- see test_confirm_missing_artifact
    # below). Task 2: a FEATURE contract also requires tasks.md (contract now
    # owns it, Task 1 re-partition) -- provide it or write_approval raises.
    tmp = make_root(intake={"task_type": "feature", "scope_intent": "x",
                            "acceptance": [], "constraints": [], "understanding": "u"},
                    contract={"scope_globs": ["src/**"], "modules": ["c"]},
                    tasks_md="# Tasks\n")
    orig = os.environ.get("GIGACODE_ROOT")
    httpd = None
    try:
        os.environ["GIGACODE_ROOT"] = tmp
        httpd = obs.make_server(0, slug="card", confirm=True, pin=None)
        port = httpd.server_address[1]
        import threading
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % port
        code, body = _post(base, {"stage": "contract", "slug": "card", "pin": ""})
        check("nopin_post_ok", code == 200 and body.get("ok") is True, (code, body))
        check("nopin_marker", os.path.isfile(
            os.path.join(tmp, ".gigacode", "approvals", "card", "contract.ok")))
    finally:
        if httpd is not None:
            httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
        if orig is None: os.environ.pop("GIGACODE_ROOT", None)
        else: os.environ["GIGACODE_ROOT"] = orig


def test_confirm_missing_artifact():
    """Carried fix: write_approval raises ValueError (Russian message) when the
    bound artifact is missing. do_POST must turn that into a clean 400 JSON
    response, not tear down the connection (send_error() puts the message into
    the latin-1-only HTTP status line -> UnicodeEncodeError on Cyrillic text)."""
    import urllib.request
    obs = load_mod("observer")
    # intake exists, but contract.json does NOT -- "contract" is a bound stage.
    tmp = make_root(intake={"task_type": "feature", "scope_intent": "x",
                            "acceptance": [], "constraints": [], "understanding": "u"})
    orig = os.environ.get("GIGACODE_ROOT")
    httpd = None
    try:
        os.environ["GIGACODE_ROOT"] = tmp
        httpd = obs.make_server(0, slug="card", confirm=True, pin=None)
        port = httpd.server_address[1]
        import threading
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % port
        code, body = _post(base, {"stage": "contract", "slug": "card", "pin": ""})
        check("post_missing_artifact_400", code == 400, (code, body))
        check("post_missing_artifact_no_marker", not os.path.isfile(
            os.path.join(tmp, ".gigacode", "approvals", "card", "contract.ok")))
        journal = os.path.join(tmp, ".gigacode", "logs", "decisions.jsonl")
        check("post_missing_artifact_no_journal", not os.path.isfile(journal))
        # the connection must still be usable (no torn-down socket)
        with urllib.request.urlopen(base + "/api/config", timeout=5) as r:
            check("post_missing_artifact_conn_alive", r.status == 200)
    finally:
        if httpd is not None:
            httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
        if orig is None: os.environ.pop("GIGACODE_ROOT", None)
        else: os.environ["GIGACODE_ROOT"] = orig


def test_resolve_pin_default_off():
    """PIN policy (ревизия 2026-07-02): по умолчанию ВЫКЛ, --pin — явный опт-ин."""
    obs = load_mod("observer")
    check("pin_default_off", obs.resolve_pin(True, False) is None)
    check("pin_needs_confirm", obs.resolve_pin(False, True) is None)
    pin = obs.resolve_pin(True, True)
    check("pin_optin_6digits", isinstance(pin, str) and len(pin) == 6 and pin.isdigit(), pin)


def test_confirm_lockout():
    obs = load_mod("observer")
    tmp = make_root(intake={"task_type": "feature", "scope_intent": "x",
                            "acceptance": [], "constraints": [], "understanding": "u"})
    orig = os.environ.get("GIGACODE_ROOT")
    httpd = None
    try:
        os.environ["GIGACODE_ROOT"] = tmp
        httpd = obs.make_server(0, slug="card", confirm=True, pin="123456")
        port = httpd.server_address[1]
        import threading
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % port
        marker = os.path.join(tmp, ".gigacode", "approvals", "card", "intake.ok")
        for i in range(5):
            code, _ = _post(base, {"stage": "intake", "slug": "card", "pin": "000000"})
            check("lockout_wrong_pin_403_%d" % i, code == 403, (i, code))
        code, _ = _post(base, {"stage": "intake", "slug": "card", "pin": "123456"})
        check("lockout_locked_after_5_correct_pin_still_403", code == 403, code)
        check("lockout_no_marker", not os.path.isfile(marker))
        journal = os.path.join(tmp, ".gigacode", "logs", "decisions.jsonl")
        with open(journal, encoding="utf-8") as h:
            lines = [json.loads(l) for l in h if l.strip()]
        kinds = [(l.get("kind"), l.get("decision")) for l in lines]
        check("journal_locked_logged", ("confirm_api", "locked") in kinds, kinds)
    finally:
        if httpd is not None:
            httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
        if orig is None: os.environ.pop("GIGACODE_ROOT", None)
        else: os.environ["GIGACODE_ROOT"] = orig


def test_confirm_origin():
    import urllib.request, urllib.error
    obs = load_mod("observer")
    # Task 2: a FEATURE intake requires proposal.md too (intake now owns it).
    tmp = make_root(intake={"task_type": "feature", "scope_intent": "x",
                            "acceptance": [], "constraints": [], "understanding": "u"},
                    openspec={"proposal.md": "# Proposal\n\n## Why\nNeed approval.\n\n## What Changes\nRecord it.\n"})
    orig = os.environ.get("GIGACODE_ROOT")
    httpd = None
    try:
        os.environ["GIGACODE_ROOT"] = tmp
        httpd = obs.make_server(0, slug="card", confirm=True, pin="123456")
        port = httpd.server_address[1]
        import threading
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % port
        marker = os.path.join(tmp, ".gigacode", "approvals", "card", "intake.ok")

        def post_with_origin(origin, pin):
            req = urllib.request.Request(
                base + "/api/confirm", method="POST",
                data=json.dumps({"stage": "intake", "slug": "card", "pin": pin}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Origin": origin})
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code

        code = post_with_origin("http://evil.example", "123456")
        check("origin_foreign_403", code == 403, code)
        check("origin_foreign_no_marker", not os.path.isfile(marker))
        code = post_with_origin("http://127.0.0.1:9999", "123456")
        check("origin_loopback_allowed", code == 200, code)
        check("origin_loopback_marker", os.path.isfile(marker))
    finally:
        if httpd is not None:
            httpd.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
        if orig is None: os.environ.pop("GIGACODE_ROOT", None)
        else: os.environ["GIGACODE_ROOT"] = orig


if __name__ == "__main__":
    test_readers()
    test_vitals()
    test_blocker()
    test_enrich()
    test_implement_status()
    test_implement_status_pending_when_contract_approved_no_apply_ready()
    test_implement_status_none_without_contract_or_apply_ready()
    test_implement_status_pending_on_stale_tasks()
    test_implement_status_blocked_state()
    test_parse_ts()
    test_format_sse()
    test_build_snapshot()
    test_server_routes()
    test_html_zero_external_assets()
    test_html_flow_zones()
    test_html_confirm_ui()
    test_read_only_and_loopback()
    test_tasks_progress()
    test_documents()
    test_gates()
    test_implement_steps()
    test_safe_doc_path()
    test_safe_doc_path_hardening()
    test_doc_route()
    test_confirm_disabled_by_default()
    test_confirm_enabled_pin()
    test_confirm_default_no_pin_mode()
    test_confirm_missing_artifact()
    test_resolve_pin_default_off()
    test_confirm_lockout()
    test_confirm_origin()
    print(f"\n{PASSED} checks passed")

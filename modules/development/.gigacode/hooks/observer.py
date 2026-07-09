#!/usr/bin/env python3
"""observer.py: read-only web view of the GigaCode flow (SSE).

A MANUAL CLI (not a hook): not registered in router.config.json/settings.json.
Run it in a second terminal; open http://127.0.0.1:<port> in a browser.

READ-ONLY CONTRACT (inherited from projection.py): never writes a file, never
calls _lib.changed_code_files / git_changed_paths / journal_skip. A third reader
over projection.py's pure functions. Wall-clock (datetime.now) is read, not a write.
With --confirm (opt-in) the server additionally writes approval markers via
confirm.write_approval and journals confirm attempts — the sole write paths
(optionally PIN-guarded via --pin).

Usage:
    python .gigacode/hooks/observer.py [--port 8787] [--slug card] [--confirm [--pin]]
"""
import argparse
import glob
import hmac
import json
import os
import queue
import re
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "gates"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import projection  # WI-13: collect / read_decisions / read_from_offset / _read_json
import _lib
import _stage
from confirm import write_approval  # Task 1: single approval write point

CONTRACT = "wi15/1"


def read_intake(slug):
    if not slug:
        return None
    data = projection._read_json(("docs", "development", slug, "intake.json"))
    if not isinstance(data, dict):
        return None
    return {"task_type": data.get("task_type"),
            "scope_intent": data.get("scope_intent"),
            "acceptance": data.get("acceptance", []),
            "constraints": data.get("constraints", []),
            "understanding": data.get("understanding")}


def read_verdict(slug):
    if not slug:
        return None
    data = projection._read_json(("docs", "development", slug, "verdict.json"))
    if not isinstance(data, dict):
        return None
    return {"result": data.get("result"), "risk": data.get("risk", {}),
            "findings": data.get("findings", [])}


def parse_ts(s):
    if not isinstance(s, str):
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z")
    except (ValueError, TypeError):
        return None


def vitals(decisions, now):
    total = len(decisions)
    counts = {"block": 0, "ask": 0, "allow": 0}
    tools = {}
    times = []
    for d in decisions:
        dec = d.get("decision")
        if dec in counts:
            counts[dec] += 1
        tool = d.get("tool")
        if tool and tool != "-":
            tools[tool] = tools.get(tool, 0) + 1
        ts = parse_ts(d.get("ts"))
        if ts:
            times.append(ts)
    session_sec = int((max(times) - min(times)).total_seconds()) if len(times) >= 2 else 0
    idle_sec = int((now - max(times)).total_seconds()) if times else None
    per_min = round(total / (session_sec / 60.0), 1) if session_sec > 0 else float(total)
    return {"total": total, "block": counts["block"], "ask": counts["ask"],
            "allow": counts["allow"], "per_min": per_min, "idle_sec": idle_sec,
            "session_sec": session_sec, "tools": tools}


def blocker(snapshot, decisions):
    """Active blocker derived from stage_status unmet predicates (mechanical).
    An 'approval:<stage>' unmet yields the exact confirm.py command."""
    slug = snapshot.get("slug")
    stage = snapshot.get("stage") or {}
    unmet_all = []
    for st in stage.get("stages", []):
        if not st.get("enterable", True):
            unmet_all.extend(st.get("unmet", []))
    if not unmet_all:
        return None
    unmet = unmet_all[0]
    command = None
    if unmet.startswith("approval:") and slug:
        command = "python .gigacode/hooks/confirm.py %s %s" % (unmet.split(":", 1)[1], slug)
    last_block = next((d for d in reversed(decisions) if d.get("decision") == "block"), None)
    return {"active": True, "stage": stage.get("current"), "unmet": unmet,
            "command": command, "reason": last_block.get("reason") if last_block else None}


# Gates that fire on a source-code edit. stages.json does have an "implement"
# stage, but it carries no artifact/write of its own (entry_requires only) --
# nothing flips the moment coding actually starts, so implement ACTIVITY is
# still inferred from these gates' decisions in the journal.
CODE_GATES = ("gate_lint", "gate_scope_guard", "gate_clean_code",
              "gate_existing_code", "gate_build")


GATE_ORDER = ("git_guard", "gate_scope_guard", "gate_lint", "gate_clean_code",
              "gate_existing_code", "gate_stage_order", "gate_spec_structure",
              "gate_build", "gate_verdict", "validate_development_output")


_FILE_RE = re.compile(r"[\w./-]+\.[A-Za-z0-9]+")


def gates(decisions):
    latest = {}
    for d in decisions:
        g = d.get("gate")
        if g:
            latest[g] = d            # journal is in order → last write wins
    out = [{"gate": g, "decision": latest[g].get("decision") if g in latest else None,
            "ts": latest[g].get("ts") if g in latest else None} for g in GATE_ORDER]
    for g, d in latest.items():
        if g not in GATE_ORDER:
            out.append({"gate": g, "decision": d.get("decision"), "ts": d.get("ts")})
    return out


def _step_file(reason):
    if not isinstance(reason, str):
        return ""
    matches = _FILE_RE.findall(reason)
    return matches[-1] if matches else ""


def implement_status(snapshot, decisions, now):
    """Live 'implement is happening' signal, or None. Active when there are
    code-edit gate decisions, no passing verdict exists yet, and the
    materialized apply-ready.json (Task 5) confirms an openspec plan exists
    for the slug -- reusing projection.read_apply_ready (file read + sha256
    only, no subprocess: B1). There is no artifact that flips the moment
    coding starts, so activity is still inferred from CODE_GATES decisions;
    apply-ready now stands in for the removed 'plan stage reached' check and
    additionally reports ready/blocked/pending for the UI indicator. Note:
    apply-ready.json is only produced for openspec-flow slugs (feature, or
    bug Tier 2) -- bug Tier 0/1 has no openspec change at all, so this panel
    stays dark for them (pre-existing scope, not a regression here).
    Returns {active, edits, last_sec, steps, apply_ready}."""
    edits = [d for d in decisions if d.get("gate") in CODE_GATES]
    if not edits:
        return None
    if (snapshot.get("verdict") or {}).get("result") == "pass":
        return None  # past implement — verdict already green
    slug = snapshot.get("slug")
    ar = projection.read_apply_ready(slug) if slug else None
    if ar is None and slug and _stage.marker_valid(slug, "contract"):
        # contract approved but apply-ready.json is Stop-only (not yet
        # materialized) -> implement is active, just not reflected on disk yet.
        # marker_valid is file-read + sha256 only (B1: no subprocess/git).
        ar = "pending"
    if ar is None:
        return None  # plan not (yet) materialized as apply-ready -> stay conservative
    last_ts = None
    for d in edits:
        ts = parse_ts(d.get("ts"))
        if ts and (last_ts is None or ts > last_ts):
            last_ts = ts
    last_sec = int((now - last_ts).total_seconds()) if last_ts else None
    steps = [{"gate": d.get("gate"), "decision": d.get("decision"),
              "file": _step_file(d.get("reason")), "ts": d.get("ts")} for d in edits[-8:]]
    return {"active": True, "edits": len(edits), "last_sec": last_sec, "steps": steps,
            "apply_ready": ar}


ALLOWED_DOC_PREFIXES = ("docs/development/", "openspec/changes/")


def _root():
    return _lib.root()


def _journal_confirm(decision, stage, slug):
    """Append a confirm_api record so PIN probing/approvals are visible in the
    decisions journal (and thus in this very observer)."""
    stage = str(stage)[:64]
    slug = str(slug)[:64]
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "kind": "confirm_api",
           "decision": decision, "stage": stage, "slug": slug, "via": "observer"}
    path = os.path.join(_root(), ".gigacode", "logs", "decisions.jsonl")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _isfile(rel):
    return os.path.isfile(os.path.join(_root(), *rel.split("/")))


def _approved(slug, stage):
    return _stage.marker_valid(slug, stage)


def tasks_progress(slug):
    target = os.path.join(_root(), "openspec", "changes", slug, "tasks.md")
    try:
        with open(target, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return None
    done = len(re.findall(r"(?m)^\s*[-*]\s*\[[xX]\]", text))
    total = len(re.findall(r"(?m)^\s*[-*]\s*\[[ xX]\]", text))
    return "%d/%d" % (done, total) if total else None


def documents(slug):
    """Both doc families with computed state. Always lists the core expected
    docs (pending/optional when absent) so the index shows what is yet to come."""
    if not slug:
        return []
    docs = []

    def add(family, phase, rel, state, progress=None):
        docs.append({"family": family, "phase": phase, "path": rel,
                     "label": rel.rsplit("/", 1)[-1], "state": state, "progress": progress})

    # flow artifacts
    intake_rel = "docs/development/%s/intake.json" % slug
    add("flow", "intake", intake_rel,
        "approved" if _approved(slug, "intake") else ("present" if _isfile(intake_rel) else "pending"))
    contract_rel = "docs/development/%s/contract.json" % slug
    add("flow", "contract", contract_rel,
        "frozen" if _approved(slug, "contract") else ("present" if _isfile(contract_rel) else "pending"))
    # run notes (start at intake, grow through the whole flow)
    journal_rel = "docs/development/%s/journal.md" % slug
    add("flow", "intake", journal_rel, "present" if _isfile(journal_rel) else "pending")
    # openspec (Task 6 re-phase: proposal/specs are authored alongside intake;
    # design/tasks are authored and frozen with the contract -- there is no
    # "plan" stage in stages.json anymore, see frozen_after in .gigacode/stages.json)
    base = "openspec/changes/%s" % slug
    add("openspec", "intake", base + "/proposal.md", "present" if _isfile(base + "/proposal.md") else "pending")
    for spec in sorted(glob.glob(os.path.join(_root(), "openspec", "changes", slug, "specs", "*", "spec.md"))):
        rel = os.path.relpath(spec, _root()).replace("\\", "/")
        add("openspec", "intake", rel, "present")
    add("openspec", "contract", base + "/tasks.md",
        "present" if _isfile(base + "/tasks.md") else "pending", tasks_progress(slug))
    add("openspec", "contract", base + "/design.md", "present" if _isfile(base + "/design.md") else "optional")
    # delivery flow artifacts (verification comes BEFORE the verdict in the
    # choreography: evidence -> Stop produces verdict -> pr-summary)
    verification_rel = "docs/development/%s/verification.md" % slug
    add("flow", "delivery", verification_rel,
        "present" if _isfile(verification_rel) else "pending")
    verdict_rel = "docs/development/%s/verdict.json" % slug
    add("flow", "delivery", verdict_rel, "present" if _isfile(verdict_rel) else "pending")
    pr_rel = "docs/development/%s/pr-summary.md" % slug
    add("flow", "delivery", pr_rel, "present" if _isfile(pr_rel) else "pending")
    return docs


def safe_doc_path(rel):
    """Absolute path for a /doc request, or None if it escapes the allowlist.
    Rejects absolutes, '..', non-flow-doc prefixes, and symlink escapes out of root."""
    if not rel or rel.startswith("/") or rel.startswith("\\") or "\x00" in rel:
        return None
    norm = os.path.normpath(rel).replace("\\", "/")
    if os.path.isabs(norm) or norm == ".." or norm.startswith("../") or "/../" in norm:
        return None
    if not norm.startswith(ALLOWED_DOC_PREFIXES):
        return None
    root = os.path.realpath(_root())
    full = os.path.realpath(os.path.join(root, *norm.split("/")))
    if os.path.commonpath([root, full]) != root:
        return None
    return full


def enrich(snapshot, decisions, now):
    slug = snapshot.get("slug")
    out = dict(snapshot)
    out["_contract"] = CONTRACT
    out["intake"] = read_intake(slug)
    out["verdict"] = read_verdict(slug)
    out["blocker"] = blocker(snapshot, decisions)
    out["vitals"] = vitals(decisions, now)
    out["implement"] = implement_status(out, decisions, now)
    out["documents"] = documents(slug)
    out["gates"] = gates(decisions)
    return out


def _empty_snapshot(slug):
    return {"_contract": CONTRACT, "session": None, "slug": slug, "slug_candidates": [],
            "stage": {"current": None, "stages": []},
            "budget": {"used": None, "limit": None}, "scope": None, "decisions": [],
            "intake": None, "verdict": None, "blocker": None, "implement": None,
            "documents": [], "gates": [],
            "vitals": {"total": 0, "block": 0, "ask": 0, "allow": 0, "per_min": 0,
                       "idle_sec": None, "session_sec": 0, "tools": {}}}


def build_snapshot(slug=None, tail_n=12, now=None):
    if now is None:
        now = datetime.now().astimezone()
    try:
        snapshot = projection.collect(slug, tail_n)
        decisions = projection.read_decisions(0)   # full journal for vitals/blocker
        return enrich(snapshot, decisions, now)
    except Exception:
        return _empty_snapshot(slug)


def format_sse(event, data):
    return "event: %s\ndata: %s\n\n" % (event, json.dumps(data, ensure_ascii=False))


HTML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "observer.html")


class Observer:
    def __init__(self, slug=None):
        self.slug = slug
        self.confirm_enabled = False  # set in make_server via --confirm
        self.pin = None               # terminal-only secret; never sent to a GET
        self.pin_failures = 0
        self.confirm_locked = False
        self._clients = set()
        self._lock = threading.Lock()

    def register(self):
        q = queue.Queue(maxsize=1000)
        with self._lock:
            self._clients.add(q)
        return q

    def unregister(self, q):
        with self._lock:
            self._clients.discard(q)

    def broadcast(self, msg):
        with self._lock:
            clients = list(self._clients)
        for q in clients:
            try:
                q.put_nowait(msg)
            except queue.Full:
                pass  # slow client: drop, never block the broadcaster


def broadcaster(observer, stop_event, interval=2.0):
    """Tail decisions.jsonl: push `decision` events for new records, and a fresh
    `snapshot` every `interval` seconds so derived panels stay live. Read-only."""
    path = projection.log_path()
    try:
        offset = os.path.getsize(path)
    except OSError:
        offset = 0
    while not stop_event.is_set():
        records, offset = projection.read_from_offset(path, offset)
        for rec in records:
            observer.broadcast(format_sse("decision", rec))
        if observer._clients:
            observer.broadcast(format_sse("snapshot", build_snapshot(observer.slug)))
        stop_event.wait(interval)


def _make_handler(observer):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass  # quiet

        def _slug(self):
            from urllib.parse import urlparse, parse_qs
            q = parse_qs(urlparse(self.path).query)
            return (q.get("slug") or [observer.slug])[0]

        def _send_json(self, obj, status=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            route = self.path.split("?", 1)[0]
            if route == "/":
                try:
                    with open(HTML_PATH, "rb") as h:
                        body = h.read()
                except OSError:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif route == "/api/snapshot":
                self._send_json(build_snapshot(self._slug()))
            elif route == "/api/config":
                self._send_json({"confirm_enabled": bool(observer.confirm_enabled),
                                 "pin_required": observer.pin is not None})
            elif route == "/stream":
                self._serve_stream(self._slug())
            elif route == "/doc":
                from urllib.parse import urlparse, parse_qs
                rel = (parse_qs(urlparse(self.path).query).get("path") or [""])[0]
                target = safe_doc_path(rel)
                if target is None:
                    self.send_error(400)
                    return
                try:
                    with open(target, "rb") as h:
                        body = h.read(512 * 1024)
                except OSError:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_error(404)

        def do_POST(self):
            route = self.path.split("?", 1)[0]
            if not observer.confirm_enabled or route != "/api/confirm":
                self.send_error(405)
                return
            origin = self.headers.get("Origin")
            if origin and not (origin.startswith("http://127.0.0.1:") or
                                origin.startswith("http://localhost:")):
                self.send_error(403)
                return
            if observer.confirm_locked:
                self.send_error(403)
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n < 0 or n > 65536:
                self.send_error(400)
                return
            try:
                data = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
            except (ValueError, json.JSONDecodeError):
                self.send_error(400)
                return
            stage = str(data.get("stage") or "")
            slug = str(data.get("slug") or "")
            pin = str(data.get("pin") or "")
            if observer.pin is not None:
                try:
                    ok = hmac.compare_digest(pin, observer.pin)
                except TypeError:
                    ok = False  # non-ASCII probe: treat as wrong PIN
                if not ok:
                    _journal_confirm("denied", stage, slug)
                    observer.pin_failures += 1
                    if observer.pin_failures >= 5 and not observer.confirm_locked:
                        observer.confirm_locked = True
                        _journal_confirm("locked", stage, slug)
                    self.send_error(403)
                    return
                observer.pin_failures = 0
            try:
                markers = write_approval(stage, slug, via="observer")
            except ValueError as exc:
                # exc text is Russian; send_error() would put it into the HTTP
                # status line (latin-1 only) -> UnicodeEncodeError -> the
                # connection is torn down instead of a clean 400 (carried fix).
                self._send_json({"ok": False, "error": str(exc)}, status=400)
                return
            _journal_confirm("approved", stage, slug)
            # write_approval may return more than one marker (bug Tier 0/1
            # intake collapses the scope freeze -> intake + contract markers).
            self._send_json({"ok": True, "marker": ", ".join(markers)})

        def _serve_stream(self, slug):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = observer.register()
            try:
                self.wfile.write(format_sse("snapshot", build_snapshot(slug)).encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        msg = q.get(timeout=15)
                    except queue.Empty:
                        msg = ": ping\n\n"  # heartbeat
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass  # client disconnected
            finally:
                observer.unregister(q)

    return Handler


def make_server(port=8787, slug=None, confirm=False, pin=None):
    """Build a ThreadingHTTPServer bound to 127.0.0.1 with a started broadcaster.
    The broadcaster runs as a daemon thread; its stop event is attached as
    httpd._broadcaster_stop."""
    observer = Observer(slug=slug)
    observer.confirm_enabled = bool(confirm)
    observer.pin = pin
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(observer))
    stop_event = threading.Event()
    httpd._broadcaster_stop = stop_event
    threading.Thread(target=broadcaster, args=(observer, stop_event), daemon=True).start()
    return httpd


def serve(port=8787, slug=None, confirm=False, pin=None):
    httpd = make_server(port, slug, confirm=confirm, pin=pin)
    host, real = httpd.server_address
    sys.stderr.write("observer on http://%s:%d  (Ctrl-C to stop)\n" % (host, real))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd._broadcaster_stop.set()
        httpd.shutdown()


def resolve_pin(confirm, pin_enabled):
    """PIN policy (ревизия 2026-07-02): выключен по умолчанию, --pin — явный
    опт-ин. Возвращает 6-значный секрет или None."""
    if not (confirm and pin_enabled):
        return None
    import secrets
    return "%06d" % secrets.randbelow(1000000)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only GigaCode flow web observer.")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--slug", default=None)
    parser.add_argument("--confirm", action="store_true",
                        help="enable POST /api/confirm (human approval endpoint)")
    parser.add_argument("--pin", action="store_true",
                        help="with --confirm: require a 6-digit PIN (operator opt-in)")
    args = parser.parse_args(argv)
    pin = resolve_pin(args.confirm, args.pin)
    if pin is not None:
        sys.stdout.write("confirm PIN: %s  (вводится в браузере; агенту не показывать)\n" % pin)
        sys.stdout.flush()
    elif args.confirm:
        sys.stdout.write("confirm: POST /api/confirm без секрета (PIN по умолчанию выключен; "
                         "включить: --pin). Любой локальный процесс, включая агента, "
                         "может подтверждать — см. enforcement-limitations.\n")
        sys.stdout.flush()
    serve(args.port, args.slug, confirm=args.confirm, pin=pin)
    return 0


if __name__ == "__main__":
    sys.exit(main())

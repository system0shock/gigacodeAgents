#!/usr/bin/env python3
"""Hook router: the single dispatcher for all GigaCode hook events.

Registered once per event in .gigacode/settings.json. Matches routes in
router.config.json, runs gate modules from gates/ in-process, aggregates
decisions (block > ask > allow), journals every decision to
.gigacode/logs/decisions.jsonl. Stop blocks are agent-fixable and PERSIST until
fixed (no auto-degrade); a genuinely stuck gate is cleared by the human
disableAllHooks escape hatch, not by outwaiting a budget.
"""
import contextlib
import importlib.util
import json
import os
import re
import secrets
import sys
import tempfile
import time

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
try:
    import msvcrt
except ImportError:  # POSIX
    msvcrt = None

HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HOOKS_DIR, "router.config.json")
GATES_DIR = os.path.join(HOOKS_DIR, "gates")
LOGS_DIR = os.path.normpath(os.path.join(HOOKS_DIR, "..", "logs"))
JOURNAL_PATH = os.path.join(LOGS_DIR, "decisions.jsonl")
STATE_PATH = os.path.join(LOGS_DIR, "router-state.json")
CHECKPOINT_STATE_PATH = os.path.join(LOGS_DIR, "checkpoint-state.json")

if GATES_DIR not in sys.path:
    sys.path.insert(0, GATES_DIR)
import _stage

CHECKPOINT_SESSION_LIMIT = 50
CHECKPOINT_ITEM_LIMIT = 8
CHECKPOINT_STRING_LIMIT = 500
# Covers the worst-case UTF-8 expansion of the already bounded 50-session
# sanitized state while still capping adversarial reads before JSON decoding.
CHECKPOINT_STATE_MAX_BYTES = 16 * 1024 * 1024
CHECKPOINT_LOCK_TIMEOUT_SECONDS = 2.0
CHECKPOINT_LOCK_POLL_SECONDS = 0.01
CHECKPOINT_FENCE_LEGACY_TOKEN = "legacy-v1"
CHECKPOINT_FENCE_MAX_BYTES = 64
CHECKPOINT_FENCE_RE = re.compile(r"^[0-9a-f]{32}$")
TERMINAL_WARNING_LIMIT = 8
TERMINAL_DIAGNOSTIC_STRING_LIMIT = 500

ESCAPE_HATCH = (
    'If the hooks themselves are broken, set "disableAllHooks": true in '
    ".gigacode/settings.json temporarily and report the issue."
)

SEVERITY = {"allow": 0, "ask": 1, "block": 2}

# Qwen/GigaCode hook payloads carry the RAW tool id (run_shell_command,
# write_file, replace, ...), not the canonical Bash/WriteFile/Edit names the
# route tool_patterns match on. Normalize before routing so git_guard et al.
# actually fire. Idempotent: canonical names are not keys, so they pass through.
TOOL_NAME_MAP = {
    "run_shell_command": "Bash",
    "shell": "Bash",
    # MCP servers expose their own shell tool ids (Serena: execute_shell_command).
    # Map them to Bash so the safety_critical git_guard route fires — else a shell
    # command via such a tool runs ZERO gates (force-push, .gigacode write, verdict
    # forge all slip through).
    "execute_shell_command": "Bash",
    "run_command": "Bash",
    "exec_command": "Bash",
    "write_file": "WriteFile",
    "replace": "Edit",
    "edit": "Edit",
    "edit_file": "Edit",
    "notebook_edit": "NotebookEdit",
    # Symbol-level MCP servers (Serena) mutate files through their OWN tool ids,
    # not write_file/replace. Map the MUTATORS to canonical write ids so the same
    # PreToolUse gates (git_guard, gate_stage_order, gate_scope_guard) fire —
    # else the agent could edit .gigacode or forge an approval marker via Serena.
    # Read-only Serena tools (find_symbol, get_symbols_overview, read_file) are
    # deliberately absent so they stay unmatched → allow (no over-block).
    "replace_symbol_body": "Edit",
    "insert_after_symbol": "Edit",
    "insert_before_symbol": "Edit",
    "replace_regex": "Edit",
    "create_text_file": "WriteFile",
}


def normalize_tool_name(raw):
    """Canonicalize a raw tool id. MCP runtimes prefix the id
    (``mcp__serena__replace_symbol_body``, ``serena__...``, ``serena.replace``);
    strip the prefix to the bare tool name before mapping. Unknown ids pass
    through unchanged (unmatched → allow, as before)."""
    raw = str(raw)
    base = raw.split("__")[-1].rsplit(".", 1)[-1] if ("__" in raw or "." in raw) else raw
    return TOOL_NAME_MAP.get(base, TOOL_NAME_MAP.get(raw, raw))


# WI-2: every journal record carries session_id/feature/agent so the read-model
# (projection/observer) can draw swimlanes, attribute per-agent activity, and
# separate fan-out lines. Set once per run in main() from the event; empty
# strings when unknown so the schema is stable. The feature (task slug) is
# derived from the write path via config-declared patterns — the convention is
# module-specific (dev: docs/development/<slug>; analytics: docs/features/<slug>),
# so the shared router stays generic and reads `feature_patterns` from the config.
_IDENTITY = {}
_PATH_KEYS = ("path", "file_path", "filename", "notebook_path")


def _event_path(event):
    for key in _PATH_KEYS:
        value = event.get(key)
        if isinstance(value, str):
            return value.replace("\\", "/")
    tool_input = event.get("tool_input")
    if isinstance(tool_input, dict):
        for key in _PATH_KEYS:
            value = tool_input.get(key)
            if isinstance(value, str):
                return value.replace("\\", "/")
    return ""


def _feature_of(event, feature_patterns):
    path = _event_path(event)
    if not path:
        return ""
    for pattern in feature_patterns or []:
        try:
            match = re.search(pattern, path, re.IGNORECASE)
        except re.error:
            continue  # a broken pattern must not break journaling
        if match and match.groups():
            return match.group(1)
    return ""


def identity_of(event, feature_patterns=()):
    """WI-2 line identifiers: session_id + feature (task slug from the path via
    config patterns) + agent (subagent type). Always present (empty when unknown)."""
    sid = event.get("session_id")
    agent = ""
    for key in ("agent_type", "subagent_type", "agent_name"):
        value = event.get(key)
        if isinstance(value, str) and value:
            agent = value
            break
    return {"session_id": sid if isinstance(sid, str) else "",
            "feature": _feature_of(event, feature_patterns),
            "agent": agent}


def journal(record):
    try:
        os.makedirs(LOGS_DIR, exist_ok=True)
        record = {**_IDENTITY, **record}  # WI-2 identity; record fields win on conflict
        record["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")  # FIX 7: timezone
        with open(JOURNAL_PATH, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass  # journaling must never change a decision


def load_state():
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    # Distrust agent-writable counters: keep only small non-negative ints (0..10).
    # Genuine consecutive-block counts never exceed stop_block_budget + 1 before a
    # budget-exhausted allow resets the key; 10 is well above any realistic budget
    # while rejecting a pre-seeded huge value (e.g. 99) that would otherwise
    # pre-exhaust the budget on the first real block.
    return {k: v for k, v in raw.items() if isinstance(v, int) and 0 <= v <= 10}


def save_state(state):
    try:
        os.makedirs(LOGS_DIR, exist_ok=True)
        # FIX 5: prune to 50 most-recent keys so the file stays bounded
        if len(state) > 50:
            state = dict(list(state.items())[-50:])
        with open(STATE_PATH, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
    except OSError:
        pass


def _bounded_text(value, limit=CHECKPOINT_STRING_LIMIT):
    return value[:limit] if isinstance(value, str) else ""


def _sanitize_checkpoint(item):
    if not isinstance(item, dict):
        return None
    slug = _bounded_text(item.get("slug"))
    approval_stage = _bounded_text(item.get("approval_stage"))
    next_stage = _bounded_text(item.get("next_stage"))
    command = _bounded_text(item.get("command"))
    raw_unmet = item.get("unmet")
    if not (slug.strip() and approval_stage.strip()
            and next_stage.strip() and command.strip()
            and isinstance(raw_unmet, list)):
        return None
    unmet = [_bounded_text(value) for value in raw_unmet
             if isinstance(value, str) and value.strip()][
                 :CHECKPOINT_ITEM_LIMIT]
    if not unmet:
        return None
    return {"slug": slug, "approval_stage": approval_stage,
            "next_stage": next_stage, "unmet": unmet,
            "command": command}


def _sanitize_checkpoint_state(state):
    sessions = state.get("sessions") if isinstance(state, dict) else None
    if not isinstance(sessions, dict):
        return {"version": 1, "sessions": {}}
    clean = {}
    for session_id, value in list(sessions.items())[-CHECKPOINT_SESSION_LIMIT:]:
        if not (isinstance(session_id, str) and isinstance(value, dict)
                and value.get("status") == "yielded"):
            continue
        checkpoints = [_sanitize_checkpoint(item)
                       for item in (value.get("checkpoints") or [])
                       if isinstance(item, dict)]
        checkpoints = [item for item in checkpoints
                       if item is not None][:CHECKPOINT_ITEM_LIMIT]
        if not checkpoints:
            continue
        clean[session_id[:150]] = {
            "status": "yielded",
            "created_at": _bounded_text(value.get("created_at")),
            "checkpoints": checkpoints,
        }
    return {"version": 1, "sessions": clean}


def _checkpoint_fence_path():
    stem, extension = os.path.splitext(CHECKPOINT_STATE_PATH)
    return stem + ".fence" if extension.lower() == ".json" else (
        CHECKPOINT_STATE_PATH + ".fence")


def _valid_checkpoint_fence(token):
    return (token == CHECKPOINT_FENCE_LEGACY_TOKEN
            or (isinstance(token, str)
                and CHECKPOINT_FENCE_RE.fullmatch(token) is not None))


def _read_checkpoint_fence():
    """Read the global fence; no sidecar deterministically means legacy-v1."""
    try:
        with open(_checkpoint_fence_path(), "rb") as handle:
            encoded = handle.read(CHECKPOINT_FENCE_MAX_BYTES + 1)
        if len(encoded) > CHECKPOINT_FENCE_MAX_BYTES:
            raise ValueError("checkpoint fence exceeds byte limit")
        token = encoded.decode("ascii").strip()
        if not _valid_checkpoint_fence(token):
            raise ValueError("invalid checkpoint fence token")
        return token
    except FileNotFoundError:
        return CHECKPOINT_FENCE_LEGACY_TOKEN
    except (OSError, UnicodeError, ValueError) as exc:
        journal({"kind": "checkpoint_fence_invalid", "error": str(exc)[:500]})
        return None


def _write_checkpoint_fence(token):
    """Atomically persist a validated global fence token."""
    if not _valid_checkpoint_fence(token):
        return "invalid checkpoint fence token"
    temp_path = ""
    try:
        fence_path = _checkpoint_fence_path()
        state_dir = os.path.dirname(fence_path)
        os.makedirs(state_dir, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(
            prefix="checkpoint-fence-", suffix=".tmp", dir=state_dir)
        with os.fdopen(fd, "w", encoding="ascii", newline="") as handle:
            handle.write(token)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, fence_path)
        return ""
    except OSError as exc:
        try:
            if temp_path:
                os.remove(temp_path)
        except OSError:
            pass
        return str(exc)[:CHECKPOINT_STRING_LIMIT]


def _advance_checkpoint_fence():
    token = secrets.token_hex(16)
    error = _write_checkpoint_fence(token)
    return (None, error) if error else (token, "")


def load_checkpoint_state():
    empty = {"version": 1, "sessions": {}}
    try:
        with open(CHECKPOINT_STATE_PATH, "rb") as handle:
            encoded = handle.read(CHECKPOINT_STATE_MAX_BYTES + 1)
        if len(encoded) > CHECKPOINT_STATE_MAX_BYTES:
            raise ValueError(
                "checkpoint state exceeds %d bytes"
                % CHECKPOINT_STATE_MAX_BYTES)
        raw = json.loads(encoded.decode("utf-8"))
        if not isinstance(raw, dict) or raw.get("version") != 1:
            raise ValueError("expected version=1 object")
        current_fence = _read_checkpoint_fence()
        if current_fence is None:
            return empty
        embedded_fence = raw.get(
            "fence", CHECKPOINT_FENCE_LEGACY_TOKEN)
        if embedded_fence != current_fence:
            journal({"kind": "checkpoint_state_fenced"})
            return empty
        return _sanitize_checkpoint_state(raw)
    except FileNotFoundError:
        return empty
    except (OSError, UnicodeError, ValueError, TypeError, RecursionError) as exc:
        journal({"kind": "checkpoint_state_invalid", "error": str(exc)[:500]})
        return empty


def save_checkpoint_state(state):
    temp_path = ""
    try:
        state_dir = os.path.dirname(CHECKPOINT_STATE_PATH)
        os.makedirs(state_dir, exist_ok=True)
        fence_token = (state.get("_checkpoint_fence")
                       if isinstance(state, dict) else None)
        current_fence = _read_checkpoint_fence()
        if fence_token is None:
            fence_token = current_fence
        elif fence_token != current_fence:
            return "checkpoint fence changed before state publish"
        if not _valid_checkpoint_fence(fence_token):
            return "checkpoint fence unavailable"
        payload = _sanitize_checkpoint_state(state)
        payload["fence"] = fence_token
        fd, temp_path = tempfile.mkstemp(
            prefix="checkpoint-state-", suffix=".tmp", dir=state_dir)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        os.replace(temp_path, CHECKPOINT_STATE_PATH)
        return ""
    except OSError as exc:
        try:
            if temp_path:
                os.remove(temp_path)
        except OSError:
            pass
        return str(exc)[:CHECKPOINT_STRING_LIMIT]


def _checkpoint_session(event):
    return str(event.get("session_id", "default"))[:150]


def _checkpoint_lock_path():
    return CHECKPOINT_STATE_PATH + ".lock"


@contextlib.contextmanager
def _checkpoint_transaction_lock():
    """Bounded cross-process lock for checkpoint state transactions."""
    state_dir = os.path.dirname(CHECKPOINT_STATE_PATH)
    os.makedirs(state_dir, exist_ok=True)
    handle = open(_checkpoint_lock_path(), "a+b")
    acquired = False
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        deadline = time.monotonic() + CHECKPOINT_LOCK_TIMEOUT_SECONDS
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    if msvcrt is None:
                        raise OSError("msvcrt locking unavailable")
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    if fcntl is None:
                        raise OSError("fcntl locking unavailable")
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        "checkpoint state lock timed out") from exc
                time.sleep(CHECKPOINT_LOCK_POLL_SECONDS)
        yield
    finally:
        if acquired:
            try:
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        handle.close()


def has_checkpoint_latch(event):
    state = load_checkpoint_state()
    return _checkpoint_session(event) in state["sessions"]


def arm_checkpoint(event, checkpoints):
    try:
        with _checkpoint_transaction_lock():
            fence_token = _read_checkpoint_fence()
            if fence_token is None:
                return "checkpoint fence unavailable"
            state = load_checkpoint_state()
            state["sessions"][_checkpoint_session(event)] = {
                "status": "yielded",
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "checkpoints": checkpoints,
            }
            state["_checkpoint_fence"] = fence_token
            return save_checkpoint_state(state)
    except OSError as exc:
        return str(exc)[:CHECKPOINT_STRING_LIMIT]


def release_checkpoint(event):
    """Release one latch, or globally fence stale writers after lock timeout.

    If the fence itself cannot be persisted, concurrency safety takes priority:
    leave state untouched and return a bounded warning instead of attempting an
    unlocked fail-open delete that could erase or resurrect a newer latch.
    """
    try:
        with _checkpoint_transaction_lock():
            fence_token = _read_checkpoint_fence()
            state = load_checkpoint_state()
            prior = state["sessions"].pop(_checkpoint_session(event), None)
            if prior is None:
                return None, ""
            if fence_token is None:
                error = "checkpoint fence unavailable"
                journal({"kind": "checkpoint_release_failed", "error": error})
                return prior, error
            state["_checkpoint_fence"] = fence_token
            error = save_checkpoint_state(state)
            if not error:
                return prior, ""
            try:
                os.remove(CHECKPOINT_STATE_PATH)
            except OSError:
                pass
            journal({"kind": "checkpoint_release_failed", "error": error})
            return prior, error
    except OSError as exc:
        error = str(exc)[:CHECKPOINT_STRING_LIMIT]
        _, fence_error = _advance_checkpoint_fence()
        if fence_error:
            error = (error + "; fence advance failed: " + fence_error)[
                :CHECKPOINT_STRING_LIMIT]
        # Never touch checkpoint-state.json without the transaction lock.
        # A successful sidecar advance logically invalidates every old-token
        # snapshot; leaving the physical file in place also prevents this
        # timed-out releaser from deleting a newer, valid-token arm.
        journal({"kind": "checkpoint_release_failed", "error": error,
                 "fence_advanced": not bool(fence_error)})
        return None, error


def run_gate(name, event, safety_critical):
    try:
        path = os.path.join(GATES_DIR, name + ".py")
        spec = importlib.util.spec_from_file_location("gate_" + name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        result = module.run(event)
        if not isinstance(result, dict) or result.get("decision") not in SEVERITY:
            raise ValueError(f"invalid gate result: {result!r}")
        return result, ""
    except Exception as exc:  # crash isolation: a broken gate must not kill routing
        if safety_critical:
            return {"decision": "block", "fatal": True,
                    "reason": f"Safety gate '{name}' failed: {exc}. {ESCAPE_HATCH}"}, str(exc)
        return {"decision": "allow"}, str(exc)


def aggregate(results):
    final = {"decision": "allow"}
    reasons = []
    contexts = []
    for result in results:
        if SEVERITY[result["decision"]] > SEVERITY[final["decision"]]:
            final["decision"] = result["decision"]
        if result.get("reason"):
            reasons.append(result["reason"])
        if result.get("additionalContext"):
            contexts.append(result["additionalContext"])
    if reasons:
        final["reason"] = " ".join(reasons)
    if contexts:
        final["additionalContext"] = "\n".join(contexts)
    return final


def checkpoint_enabled(config):
    value = config.get("checkpoint_yield")
    return isinstance(value, dict) and value.get("enabled") is True


def _valid_checkpoint(item):
    if (not isinstance(item, dict)
            or set(item) != {
                "slug", "approval_stage", "next_stage", "unmet", "command"}
            or _sanitize_checkpoint(item) != item):
        return False
    try:
        _stage.validate_slug(item["slug"])
        _stage.validate_stage(item["approval_stage"])
        _stage.validate_stage(item["next_stage"])
        return item["command"] == _stage.confirm_command(
            item["approval_stage"], item["slug"])
    except ValueError:
        return False


def resolve_terminal(event_name, final, records, config, event):
    if not checkpoint_enabled(config):
        return final
    terminal_results = [r["result"] for r in records
                        if r["result"].get("terminal_yield") is True]
    fatal_records = [r for r in records
                     if r["result"].get("fatal") is True]
    if terminal_results and event_name != "Stop":
        return {"decision": "block", "fatal": True,
                "reason": "terminal_yield is legal only on Stop"}
    if fatal_records:
        return final
    if not terminal_results:
        return final

    checkpoints = []
    for result in terminal_results:
        if (result.get("decision") != "allow"
                or result.get("flow_status") != "waiting_for_human"):
            return {"decision": "block", "fatal": True,
                    "reason": "invalid terminal decision or flow_status"}
        batch = result.get("checkpoints")
        if (not isinstance(batch, list)
                or not 1 <= len(batch) <= CHECKPOINT_ITEM_LIMIT
                or not all(
                    _valid_checkpoint(item) for item in batch)):
            return {"decision": "block", "fatal": True,
                    "reason": "invalid terminal checkpoint payload"}
        checkpoints.extend(batch)
        if len(checkpoints) > CHECKPOINT_ITEM_LIMIT:
            return {"decision": "block", "fatal": True,
                    "reason": "invalid terminal checkpoint payload"}

    seen = set()
    diagnostics = []
    warning_count = 0
    for record in records:
        result = record["result"]
        decision = result.get("decision")
        reason = result.get("reason", "")
        if decision == "allow":
            if (not isinstance(reason, str) or not reason.strip()
                    or warning_count >= TERMINAL_WARNING_LIMIT):
                continue
            gate = _bounded_text(
                record.get("gate"), TERMINAL_DIAGNOSTIC_STRING_LIMIT)
            reason = _bounded_text(
                reason, TERMINAL_DIAGNOSTIC_STRING_LIMIT)
            if not reason.strip():
                continue
            key = (gate, decision, reason)
        else:
            key = (record["gate"], decision, reason)
        if key in seen:
            continue
        seen.add(key)
        if decision == "allow":
            warning_count += 1
        diagnostics.append({"gate": key[0], "decision": key[1], "reason": key[2]})

    checkpoints.sort(key=lambda item: (item["slug"], item["approval_stage"],
                                       item["next_stage"]))
    resolved = {"decision": "allow", "terminal_yield": True,
                "flow_status": "waiting_for_human",
                "checkpoints": checkpoints,
                "systemMessage": "WAITING FOR HUMAN: " + "; ".join(
                    item["command"] for item in checkpoints)}
    if diagnostics:
        resolved["diagnostics"] = diagnostics
    latch_error = arm_checkpoint(event, checkpoints)
    if latch_error:
        resolved.setdefault("diagnostics", []).append({
            "gate": "checkpoint_state", "decision": "allow",
            "reason": "checkpoint latch persistence failed: " + latch_error})
        journal({"kind": "checkpoint_latch_write_failed", "error": latch_error})
    journal({"kind": "checkpoint_yield", "session": str(
        event.get("session_id", "default")), "checkpoints": checkpoints,
        "diagnostics": diagnostics})
    return resolved


def apply_stop_budget(event_name, final, config, event):
    """Track consecutive Stop-blocks per session.

    The prior count is clamped into [0, budget-1] before incrementing, so
    `min(prior, budget-1) + 1 <= budget`: a block always stays a block. A
    pre-seeded counter in [budget, 10] (which load_state's 0..10 window would
    otherwise admit) therefore cannot skip the first genuine block.

    There is NO auto-degrade-to-allow: a single persisted integer cannot be both
    seed-proof and degrade-after-N (the clamp that defeats a seed also caps the
    count below the degrade threshold). The earlier degrade was itself a soft
    bypass — Stop blocks are agent-fixable, so they now persist until fixed; a
    genuinely stuck/buggy gate is resolved by the human disableAllHooks escape
    hatch, not by the agent outwaiting the budget. git_guard additionally
    write-protects the state file, so seeding requires a separate write bypass."""
    if event_name != "Stop":
        return final
    # sessions without session_id share one budget key — acceptable v1 tradeoff
    key = "stop:" + str(event.get("session_id", "default"))
    state = load_state()
    if final["decision"] != "block":
        if key in state:
            state.pop(key)
            save_state(state)
        return final
    budget = config.get("stop_block_budget", 2)
    count = min(max(state.get(key, 0), 0), max(budget - 1, 0)) + 1
    state[key] = count
    save_state(state)
    journal({"kind": "stop_block", "session": key, "count": count, "budget": budget})
    if count >= budget:
        final["reason"] = (final.get("reason", "") +
            " | Бюджет Stop-блоков исчерпан (%d/%d): контекст мог разрастись — "
            "зафиксируй краткий итог стадии в docs/development/<slug>/journal.md "
            "и продолжай короткими шагами; человек может помочь через observer "
            "(--confirm) или escape hatch." % (count, budget))
    return final


def event_arg(argv):
    """FIX 2: manual scan so unknown args never trigger argparse exit 2."""
    for i, token in enumerate(argv):
        if token == "--event" and i + 1 < len(argv):
            return argv[i + 1]
        if token.startswith("--event="):
            return token.split("=", 1)[1]
    return ""


def matching_routes(config, event_name, tool_name, event):
    matched = []
    for route in config.get("routes", []):
        if route.get("event") != event_name:
            continue
        pattern = route.get("tool_pattern")
        if pattern and not re.search(pattern, tool_name):
            continue
        agent_pattern = route.get("agent_pattern")
        if agent_pattern:
            agent = ""
            for key in ("agent_type", "subagent_type", "agent_name"):
                value = event.get(key)
                if isinstance(value, str) and value:
                    agent = value
                    break
            if not re.search(agent_pattern, agent):
                continue
        matched.append(route)
    return matched


def is_mutating_event(config, event_name, tool_name, event):
    return any(route.get("effect") == "mutating"
               for route in matching_routes(
                   config, event_name, tool_name, event))


def decide(event, event_name, tool_name, config):
    """Core routing logic. Returns the final decision dict."""
    results = []
    records = []
    if checkpoint_enabled(config) and event_name == "UserPromptSubmit":
        prior, release_error = release_checkpoint(event)
        if prior:
            commands = [item.get("command", "")
                        for item in prior.get("checkpoints", [])
                        if item.get("command")]
            results.append({"decision": "allow", "additionalContext":
                "Previous turn yielded at a human checkpoint; approval is "
                "re-evaluated from durable markers. "
                + "; ".join(commands)[:800]})
        if release_error:
            results.append({"decision": "allow", "additionalContext": (
                "Checkpoint release warning: "
                + _bounded_text(release_error, CHECKPOINT_STRING_LIMIT)
                + ". Approval markers were not changed.")[:800]})
            journal({"kind": "checkpoint_release_failed",
                     "error": release_error})

    if (checkpoint_enabled(config) and event_name == "PreToolUse"
            and has_checkpoint_latch(event)
            and is_mutating_event(config, event_name, tool_name, event)):
        final = {"decision": "block", "flow_status": "waiting_for_human",
                 "reason": "Human checkpoint is quiescent; wait for a new human prompt."}
        journal({"kind": "checkpoint_mutation_block", "tool": tool_name})
        return final

    for route in matching_routes(config, event_name, tool_name, event):
        for gate_name in route.get("gates", []):
            if (gate_name == "gate_checkpoint_yield"
                    and not checkpoint_enabled(config)):
                continue
            result, error = run_gate(gate_name, event, route.get("safety_critical", False))
            records.append({"gate": gate_name, "result": result, "error": error,
                            "safety_critical": bool(
                                route.get("safety_critical", False))})
            journal({"kind": "gate", "event": event_name, "tool": tool_name,
                     "gate": gate_name, "decision": result["decision"],
                     "reason": result.get("reason", ""), "error": error})
            if gate_name == "gate_scope_guard" and result["decision"] == "ask":
                # P2.4: cache the overshoot count in router-state so gate_verdict
                # reads a number instead of re-scanning the whole journal. Keyed
                # by session (not feature: overshoot paths are product code where
                # feature_patterns never match). Saturates at 10 — load_state's
                # anti-seeding window drops larger values.
                state = load_state()
                okey = "overshoot:" + str(event.get("session_id", "default"))
                state[okey] = min(state.get(okey, 0) + 1, 10)
                save_state(state)
            results.append(result)
    final = aggregate(results)
    final = resolve_terminal(event_name, final, records, config, event)
    final = apply_stop_budget(event_name, final, config, event)
    journal({"kind": "final", "event": event_name, "tool": tool_name,
             "decision": final["decision"]})
    return final


def to_wire(event_name, final):
    """Add the hookSpecificOutput shape Qwen/GigaCode actually reads, WITHOUT
    dropping the top-level fields (kept for the offline suite and for
    Stop/PostToolUse, which read top-level). Top-level decision stays the source
    of truth; this only re-expresses it where the runtime looks.

    For PreToolUse: emit hookSpecificOutput ONLY when the decision is ask or
    block (deny). On allow, emit nothing extra so the runtime's own permission
    flow applies (respecting the user's settings.json permissions.ask/allow/deny
    config). Emitting permissionDecision:"allow" on every benign call would
    auto-approve the tool call and silently nullify the user's permission config."""
    decision = final.get("decision", "allow")
    if event_name == "PreToolUse":
        if decision in ("ask", "block"):
            final["hookSpecificOutput"] = {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny" if decision == "block" else "ask",
                "permissionDecisionReason": final.get("reason") or "Blocked by GigaCode gate",
            }
        # allow: emit no hookSpecificOutput so the runtime's own permission flow applies
    elif event_name in ("SessionStart", "SubagentStart", "UserPromptSubmit", "PostToolUse"):
        if final.get("additionalContext"):
            final["hookSpecificOutput"] = {
                "hookEventName": event_name,
                "additionalContext": final["additionalContext"],
            }
    return final


def emit(event_name, final):
    print(json.dumps(to_wire(event_name, final), ensure_ascii=False))


def rotate_journal(config):
    """P2.5: size-capped rotation at SessionStart. One archived generation
    (decisions.1.jsonl, overwritten); counters no longer depend on journal
    completeness (P2.4), and projection/observer read only the active file
    (read_from_offset re-reads from 0 on shrink)."""
    cap = config.get("journal_max_bytes", 5 * 1024 * 1024)
    if not isinstance(cap, int) or cap <= 0:
        cap = 5 * 1024 * 1024
    try:
        if os.path.getsize(JOURNAL_PATH) <= cap:
            return
        os.replace(JOURNAL_PATH, os.path.join(LOGS_DIR, "decisions.1.jsonl"))
    except OSError:
        return  # missing/locked journal must never break routing
    journal({"kind": "journal_rotated", "max_bytes": cap})


def main():
    # Ensure UTF-8 output even on Windows where the console codepage may differ
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    # FIX 2: no argparse — unknown args are silently ignored
    ev_name_from_arg = event_arg(sys.argv[1:])

    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", errors="replace"))
    except json.JSONDecodeError as exc:
        journal({"kind": "parse_error", "error": str(exc)})
        emit(ev_name_from_arg, {"decision": "allow"})
        return

    # FIX 1a: non-dict JSON (null, [], "x") treated same as parse error
    if not isinstance(event, dict):
        journal({"kind": "parse_error", "error": f"expected object, got {type(event).__name__}"})
        emit(ev_name_from_arg, {"decision": "allow"})
        return

    event_name = ev_name_from_arg or str(event.get("hook_event_name", ""))
    tool_name = normalize_tool_name(event.get("tool_name", ""))
    event["hook_event_name"] = event_name  # canonical name so gates can branch on it
    event["tool_name"] = tool_name         # canonical tool id for gates that read it

    # FIX 1b: load config, then wrap ALL remaining logic fail-closed
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        journal({"kind": "config_error", "error": str(exc)})
        emit(ev_name_from_arg, {"decision": "block",
                                "reason": f"router.config.json unreadable: {exc}. {ESCAPE_HATCH}"})
        return

    global _IDENTITY  # WI-2: stamp every subsequent journal record for this run
    _IDENTITY = identity_of(event, config.get("feature_patterns", []))

    if event_name == "SessionStart":
        rotate_journal(config)

    try:
        final = decide(event, event_name, tool_name, config)
    except Exception as exc:
        journal({"kind": "router_error", "error": str(exc)})
        emit(ev_name_from_arg, {"decision": "block",
                                "reason": f"Hook router internal error: {exc}. {ESCAPE_HATCH}"})
        return

    emit(event_name, final)


if __name__ == "__main__":
    main()

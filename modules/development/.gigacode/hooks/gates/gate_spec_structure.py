#!/usr/bin/env python3
"""Spec-structure gate: protect openspec/ truth and enforce `openspec validate --strict`.

PreToolUse: deny direct writes to openspec/specs/ and openspec/changes/archive/.
PostToolUse: validate the written change; block only when the change is
structurally complete (otherwise advisory while artifacts are being created).
Stop: validate all active changes at PR-readiness moments."""
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib
import _stage

DENY_RE = re.compile(r"(^|/)openspec/(specs|changes/archive)/", re.IGNORECASE)
CHANGE_RE = re.compile(r"(^|/)openspec/changes/([A-Za-z0-9][A-Za-z0-9._-]*)/", re.IGNORECASE)


def _openspec_bin():
    return os.environ.get("OPENSPEC_BIN") or shutil.which("openspec")


def openspec_validate(args):
    """Returns (ok, detail): ok True/False, or None when the CLI is unavailable."""
    exe = _openspec_bin()
    if not exe:
        return None, "openspec CLI not found on PATH"
    cmd = [exe, "validate"] + args + ["--strict", "--no-interactive"]
    try:
        proc = subprocess.run(
            cmd, cwd=_lib.root(), text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"openspec validate could not run: {exc}"
    if proc.returncode == 0:
        return True, ""
    return False, "\n".join(proc.stdout.splitlines()[-30:])


def openspec_instructions(artifact, slug):
    """Parsed JSON from `openspec instructions <artifact> --change <slug>
    --json`, or None when the CLI is unavailable/errors/times out (the caller
    falls back to a file-presence check). Stop-only: this shells out, so it
    must never be called from predicate_holds (read-only projection/observer
    contract, B1) -- only from gate_stage_order's _stop_invariant."""
    exe = _openspec_bin()
    if not exe:
        return None
    # NOTE: unlike `validate`, the `instructions` subcommand has no
    # --no-interactive flag (openspec CLI 1.4.1) -- passing it makes every
    # call fail with "unknown option", masking the real ready/blocked state
    # behind the fallback path. Confirmed against the installed CLI.
    cmd = [exe, "instructions", artifact, "--change", slug, "--json"]
    try:
        # stderr kept SEPARATE from stdout (unlike openspec_validate above):
        # stdout must be pure JSON here, so any warning on stderr must not
        # get merged in and break json.loads.
        proc = subprocess.run(
            cmd, cwd=_lib.root(), text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout)
    except (ValueError, TypeError):
        return None


def change_complete(change_id):
    base = os.path.join(_lib.root(), "openspec", "changes", change_id)
    has_delta = False
    for _dirpath, _dirs, files in os.walk(os.path.join(base, "specs")):
        if "spec.md" in files:
            has_delta = True
            break
    return (os.path.exists(os.path.join(base, "proposal.md"))
            and os.path.exists(os.path.join(base, "tasks.md"))
            and has_delta)


def active_changes():
    changes_dir = os.path.join(_lib.root(), "openspec", "changes")
    try:
        return [name for name in os.listdir(changes_dir)
                if name != "archive" and os.path.isdir(os.path.join(changes_dir, name))]
    except OSError:
        return []


def _bug_tierless_exempt(session_id=""):
    """True only when EVERY active flow is a bug Tier 0/1 with a CONFIRMED
    intake (valid approval:intake marker). Those tiers create no openspec
    change by design — their guarantee is the machine red-fact (gate_repro)
    plus the red-evidence Stop invariant (gate_stage_order), not an
    openspec/changes/<id>/. For features, bug Tier 2, or code changed with no
    active flow, the anti-flow-theater block below must stay armed.

    Session continuation (dirty-tree deadlock fix): a multi-session bug fix
    touches only code in later sessions (all artifacts pre-existing, no
    session-active slug). That still counts — but ONLY when the session's
    changed code sits inside the confirmed bugs' intake scope_globs; a stale
    confirmed bug intake alone must not exempt a flow-skip session.

    active_slugs() shells out to git — Stop is not the read-only
    projection/observer path, so this call is allowed here."""
    active = sorted(_stage.active_slugs())
    if not active:
        return False

    def _tierless_bug(slug):
        ttype, tier = _stage.flow_profile(slug)
        return (ttype == "bug" and tier is not None and tier <= 1
                and _stage.marker_valid(slug, "intake"))

    if not all(_tierless_bug(s) for s in active):
        return False
    if _stage.session_active_slugs(session_id):
        return True
    code = _lib.session_filter(_lib.changed_code_files(), session_id)
    if not code:
        return True
    union = []
    for slug in active:
        path = os.path.join(_lib.root(), "docs", "development", slug,
                            "intake.json")
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            continue
        sg = data.get("scope_globs")
        if isinstance(sg, list):
            union.extend(g for g in sg if isinstance(g, str))
    return bool(union) and all(_lib.matches_globs(p, union) for p in code)


def run(event):
    name = str(event.get("hook_event_name", ""))
    path = _lib.path_from_event(event)

    if name == "PreToolUse":
        if path and DENY_RE.search(path):
            return {"decision": "ask", "reason": (
                f"Запись в '{path}' меняет авторитетную истину спеки (openspec/specs/ "
                "или openspec/changes/archive/). Это допустимо только в рамках "
                "OpenSpec-lifecycle (`/opsx:sync`, `/opsx:archive`) — подтверди, что "
                "это легитимная синхронизация/архивация, а не прямая правка "
                "(см. rules/openspec.md).")}
        return {"decision": "allow"}

    if name == "PostToolUse":
        match = CHANGE_RE.search(path or "")
        if not match or match.group(2) == "archive":
            return {"decision": "allow"}
        change_id = match.group(2)
        ok, detail = openspec_validate([change_id, "--type", "change"])
        if ok is None:
            _lib.journal_skip("gate_spec_structure", detail)
            return {"decision": "allow", "additionalContext": (
                f"gate_spec_structure: strict-валидация пропущена ({detail}). "
                "Зафиксируй пропуск в verification.md.")}
        if ok:
            return {"decision": "allow"}
        if change_complete(change_id):
            return {"decision": "block", "reason": (
                f"openspec validate {change_id} --type change --strict failed:\n{detail}")}
        return {"decision": "allow", "additionalContext": (
            f"gate_spec_structure: change '{change_id}' ещё не проходит strict-валидацию "
            f"(артефакты не завершены):\n{detail}")}

    if name == "Stop":
        # Trigger from the real working tree, not the agent's message:
        # the message is attacker-controlled and omitting a path used to unlock
        # every Stop guarantee (red-team "flow theater"). If production code
        # changed but no OpenSpec change exists, the flow was skipped -> block.
        # SESSION-SCOPED (dirty-tree deadlock fix): only code changed THIS
        # session engages; pre-existing dirt is foreign. No baseline -> full
        # dirty set (today's behavior).
        session_id = str(event.get("session_id", "") or "")
        code_changed = bool(_lib.session_filter(_lib.changed_code_files(), session_id))
        changes = active_changes()
        if _lib.load_tree_baseline(session_id) is not None:
            # Validate only the changes this session touches: a stale unclosed
            # change (committed/clean) must not block every Stop in the repo.
            session_slugs = _stage.slugs_in_paths(
                _lib.session_filter(_lib.git_changed_paths(), session_id))
            changes = [c for c in changes if c in session_slugs]
        if code_changed and not changes and not _bug_tierless_exempt(session_id):
            return {"decision": "block", "reason": (
                "Stop заблокирован: изменён production-код, но нет активного "
                "openspec/changes/<id>/. Создай и провалидируй OpenSpec change "
                "перед завершением (см. rules/openspec.md).")}
        if not changes:
            return {"decision": "allow"}
        if _lib.load_tree_baseline(session_id) is not None:
            for change_id in changes:
                ok, detail = openspec_validate([change_id, "--type", "change"])
                if ok is None:
                    _lib.journal_skip("gate_spec_structure", detail)
                    return {"decision": "allow"}
                if not ok:
                    return {"decision": "block", "reason": (
                        f"openspec validate {change_id} --type change --strict "
                        f"failed:\n{detail}\n"
                        "Исправь структуру change или заархивируй завершённые "
                        "changes.")}
            return {"decision": "allow"}
        ok, detail = openspec_validate(["--changes"])
        if ok is None:
            _lib.journal_skip("gate_spec_structure", detail)
            return {"decision": "allow"}
        if not ok:
            return {"decision": "block", "reason": (
                f"openspec validate --changes --strict failed:\n{detail}\n"
                "Исправь структуру change или заархивируй завершённые changes.")}
        return {"decision": "allow"}

    return {"decision": "allow"}


def main():
    event = _lib.stdin_event()
    _lib.emit(run(event or {}))


if __name__ == "__main__":
    main()

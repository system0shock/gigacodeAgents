#!/usr/bin/env python3
"""gate_tree_baseline (SessionStart): snapshot the dirty tree BEFORE the
agent's first action (dirty-tree deadlock fix, 2026-08-05).

The Stop gates attribute working-tree changes to the session by diffing
against this baseline (_lib.session_filter): dirt that was already present
when the session started (other features' artifacts, stale tasks, untracked
leftovers) is foreign to this session and cannot deadlock its flow, while
everything the session itself changes stays fully governed — the trigger is
still the real tree, never the agent's message (anti-flow-theater holds).

Machine-owned state under .gigacode/state/ (git_guard-protected from the
agent, gitignored, integrity-excluded). Fail-open: a write failure only means
the session falls back to full-tree enforcement (today's behavior)."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib


def run(event):
    if event.get("hook_event_name") != "SessionStart":
        return {"decision": "allow"}
    session_id = str(event.get("session_id", "") or "")
    if not session_id or session_id == "default":
        return {"decision": "allow"}
    try:
        _lib.write_tree_baseline(session_id)
        _lib.prune_tree_baselines(keep=50)
    except OSError:
        pass
    return {"decision": "allow"}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, OSError):
            pass
    event = _lib.stdin_event()
    print(json.dumps(run(event or {}), ensure_ascii=False))


if __name__ == "__main__":
    main()

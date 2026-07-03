#!/usr/bin/env python3
"""Advisory gate: inject rules, the module map and active OpenSpec changes.

Primary enforcement mechanism (design revision 2026-06-10): ground the agent
before generation. Never blocks."""
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib


def serena_available():
    """True when the declared Serena MCP command (`serena`) resolves on PATH.

    If it does not, the MCP server (settings.json: mcpServers.serena) cannot
    start, so no mcp__serena__* tool ever registers and every such call errors.
    Weak models that were told to "prefer mcp__serena__find_symbol" then retry
    the failing call forever instead of falling back. Detecting availability up
    front lets us inject the right instruction. This mirrors the smoke-check
    probe (`command -v serena`); it reports resolvability, not a live MCP
    handshake — the honest, zero-dependency signal a hook can get."""
    return shutil.which("serena") is not None


def search_line():
    """Existing-code search discipline, branched on Serena availability so the
    coder never chases an absent tool."""
    if serena_available():
        return ("Before creating any function, class or module: search for an existing "
                "implementation first (mcp__serena__find_symbol when available, else "
                "rg / git grep). Reuse or extend matches; record the search result in "
                "docs/development/<task-slug>/journal.md.")
    return ("Serena MCP is NOT available this session — do not call mcp__serena__* "
            "(if such a call errors, do not retry it). Before creating any function, "
            "class or module, search for an existing implementation with rg / git grep. "
            "Reuse or extend matches; record the search result in "
            "docs/development/<task-slug>/journal.md.")

# Rules injected at SessionStart. Project code/test conventions live in
# code-style.md / testing.md (sample templates the team edits); a missing file is
# read as "" and dropped, so trimming this list never breaks the gate.
RULE_FILES = ["development-flow.md", "code-style.md", "testing.md", "openspec.md",
              "language-policy.md"]
# The coder subagent writes code in a fresh context, so it is grounded in the
# code/test conventions directly (the design's "inject rules" for SubagentStart).
CODER_RULE_FILES = ["code-style.md", "testing.md"]
MODULE_MAP = os.path.join(".gigacode", "context", "module-map.md")
# P3.1: the cross-cutting module contract, injected FIRST at SessionStart so the
# main session is oriented before the per-topic rules. Missing file reads as ""
# and is dropped (same convention as RULE_FILES).
AGENTS_FILE = "AGENTS.md"


def read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def active_changes():
    changes_dir = os.path.join(_lib.root(), "openspec", "changes")
    try:
        return sorted(
            name for name in os.listdir(changes_dir)
            if name != "archive" and os.path.isdir(os.path.join(changes_dir, name))
        )
    except OSError:
        return []


def changes_line():
    changes = active_changes()
    return "Active OpenSpec changes: " + (", ".join(changes) if changes else "none") + "."


def run(event):
    name = str(event.get("hook_event_name", ""))
    if name == "SessionStart":
        parts = [read_text(os.path.join(_lib.root(), AGENTS_FILE))]
        parts.extend(read_text(os.path.join(_lib.root(), "rules", rule))
                     for rule in RULE_FILES)
        parts.append(read_text(os.path.join(_lib.root(), MODULE_MAP)))
        parts.append(changes_line())
        # Warn the main session when Serena is down so it does not chase an
        # absent tool (the rules text still mentions it as the accelerator).
        if not serena_available():
            parts.append(search_line())
        return {"decision": "allow",
                "additionalContext": "\n\n".join(part for part in parts if part)}
    if name == "SubagentStart":
        parts = [
            search_line(),
        ]
        parts.extend(read_text(os.path.join(_lib.root(), "rules", rule))
                     for rule in CODER_RULE_FILES)
        parts.append(read_text(os.path.join(_lib.root(), MODULE_MAP)))
        parts.append(changes_line())
        return {"decision": "allow",
                "additionalContext": "\n\n".join(part for part in parts if part)}
    if name == "UserPromptSubmit":
        # lstrip: a slash command preceded by accidental whitespace still counts
        prompt = str(event.get("prompt", "")).lstrip()
        if prompt.startswith(("/develop-feature", "/fix-bug")):
            return {"decision": "allow", "additionalContext": changes_line() + (
                " Каждая фича/багфикс проходит через OpenSpec change "
                "(см. rules/openspec.md): propose -> apply -> archive.")}
    return {"decision": "allow"}


def main():
    event = _lib.stdin_event()
    _lib.emit(run(event or {}))


if __name__ == "__main__":
    main()

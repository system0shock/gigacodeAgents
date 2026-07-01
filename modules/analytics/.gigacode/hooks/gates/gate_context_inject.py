#!/usr/bin/env python3
"""Advisory gate: inject rules, the module map and bootstrapped capabilities.

Primary enforcement mechanism: ground the agent before generation. Never blocks."""
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib

RULE_FILES = ["reverse-analysis.md", "openspec.md"]
MODULE_MAP = os.path.join(".gigacode", "context", "module-map.md")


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
    """Search-discipline instruction, branched on Serena availability so the
    agent never chases an absent tool."""
    if serena_available():
        return ("Перед любым утверждением о поведении кода: найди подтверждение "
                "(mcp__serena__find_symbol когда доступен, иначе rg / git grep) и "
                "зафиксируй путь и символ в docs/features/<feature>/journal.md.")
    return ("Serena MCP в этой сессии НЕДОСТУПНА — не вызывай mcp__serena__* "
            "(если такой вызов всё же вернул ошибку, не повторяй его). Для "
            "подтверждения поведения кода используй rg / git grep и зафиксируй "
            "путь и символ в docs/features/<feature>/journal.md.")


def read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def bootstrapped_capabilities():
    specs_dir = os.path.join(_lib.root(), "openspec", "specs")
    try:
        return sorted(
            name for name in os.listdir(specs_dir)
            if os.path.isdir(os.path.join(specs_dir, name))
        )
    except OSError:
        return []


def specs_line():
    caps = bootstrapped_capabilities()
    return ("Bootstrapped capabilities (openspec/specs): "
            + (", ".join(caps) if caps else "none") + ".")


def run(event):
    name = str(event.get("hook_event_name", ""))
    if name == "SessionStart":
        parts = [read_text(os.path.join(_lib.root(), "rules", rule)) for rule in RULE_FILES]
        parts.append(read_text(os.path.join(_lib.root(), MODULE_MAP)))
        parts.append(specs_line())
        # Warn the main session when Serena is down so it does not chase an
        # absent tool (the rules text still mentions it as the accelerator).
        if not serena_available():
            parts.append(search_line())
        return {"decision": "allow",
                "additionalContext": "\n\n".join(part for part in parts if part)}
    if name == "SubagentStart":
        parts = [
            search_line(),
            read_text(os.path.join(_lib.root(), MODULE_MAP)),
            specs_line(),
        ]
        return {"decision": "allow",
                "additionalContext": "\n\n".join(part for part in parts if part)}
    if name == "UserPromptSubmit":
        # lstrip: a slash command preceded by accidental whitespace still counts
        prompt = str(event.get("prompt", "")).lstrip()
        if prompt.startswith("/reverse-analysis"):
            return {"decision": "allow", "additionalContext": specs_line() + (
                " Реверс-анализ — одноразовый bootstrap: ФТ пишутся в "
                "openspec/specs/<capability>/spec.md только для новой capability; "
                "существующие спеки меняются через OpenSpec change lifecycle.")}
    return {"decision": "allow"}


def main():
    # Match the router's idiom: sys.stdout may use a legacy console code page
    # (e.g. cp1251 on Windows) that cannot encode the Cyrillic strings.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    event = _lib.stdin_event()
    print(json.dumps(run(event or {}), ensure_ascii=False))


if __name__ == "__main__":
    main()

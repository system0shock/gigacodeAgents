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
import _stage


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


def stage_steer(event):
    """Stage-aware steering: detect the active slug's current stage and inject a
    short, directive prompt that names what to do NOW and what NOT to write next.
    Returns "" when there is no active task or stages.json is unreadable. Uses
    _stage.current_stage() (the projection's read-model) so the gate, projection
    and injector share one definition of "current stage". Session-scoped
    (dirty-tree deadlock fix): in a dirty tree the steer sees only the slugs
    THIS session touched — pre-existing stale tasks must not drown the steering
    in a multi-feature warning (and there is no worktree to split into on some
    harnesses)."""
    try:
        session_id = str((event or {}).get("session_id", "") or "")
        slugs = _stage.session_active_slugs(session_id)
    except Exception:
        return ""
    if not slugs:
        return ""
    slug = sorted(slugs)[0]
    if len(slugs) > 1:
        return ("ВНИМАНИЕ: эта сессия задела несколько активных фич (%s). Одна "
                "задача = один флоу: не начинай новую работу — заверши или "
                "приостанови текущую (человек может закоммитить/припарковать "
                "артефакты другой задачи, напр. в docs/development/_paused/)."
                % ", ".join(sorted(slugs)))
    try:
        doc = _stage.load_doc()
    except Exception:
        return ""
    status = _stage.stage_status(slug, doc)
    current = _stage.current_stage(status)
    if current is None:
        # No stage enterable — find the lowest-order locked stage and its unmet.
        locked = [s for s in status if not s["enterable"]]
        if not locked:
            return ""
        nxt = min(locked, key=lambda s: s["order"])
        if nxt["id"] == "contract":
            return ("СТЕЕР: ты на переходе intake → contract для '%s'. Заверши "
                    "intake.json (недостающие поля назовёт гейт) и "
                    "openspec/changes/%s/proposal.md, затем ЗАВЕРШИ ХОД — "
                    "человек подтвердит: python .gigacode/hooks/confirm.py "
                    "intake %s. НЕ пиши contract.json до подтверждения."
                    % (slug, slug, slug))
        return ""
    task_type, tier = _stage.flow_profile(slug)
    if current == "intake" and task_type == "bug" and tier is not None and tier <= 1:
        return ("СТЕЕР: ты на стадии intake для bug Tier %s '%s'. Заполни "
                "docs/development/%s/intake.json (repro, expected, actual, "
                "severity, understanding + expected_basis, expected_ref, "
                "behavior_change, root_cause_status, repro_status, scope_globs, "
                "modules). ПОСЛЕ — ЗАВЕРШИ ХОД — человек подтвердит: python "
                ".gigacode/hooks/confirm.py intake %s. После подтверждения "
                "следующая стадия — repro: напиши падающий регрессионный тест "
                "и docs/development/%s/repro-request.json. НЕ создавай OpenSpec "
                "proposal.md и НЕ трогай прод-код."
                % (tier, slug, slug, slug, slug))
    if current == "intake" and task_type == "bug" and tier == 2:
        return ("СТЕЕР: ты на стадии intake для bug Tier 2 '%s'. Заполни "
                "docs/development/%s/intake.json (repro, expected, actual, "
                "severity, understanding + expected_basis, expected_ref, "
                "behavior_change, root_cause_status, repro_status, scope_globs, "
                "modules). ПОСЛЕ — ЗАВЕРШИ ХОД — человек подтвердит: python "
                ".gigacode/hooks/confirm.py intake %s. После подтверждения "
                "следующая стадия — contract: в новом ходе заморозь scope в "
                "contract.json и создай полный OpenSpec change. До подтверждения "
                "НЕ создавай OpenSpec proposal.md/design.md/tasks.md, "
                "contract.json и НЕ трогай прод-код."
                % (slug, slug, slug))
    steer = {
        "intake": ("СТЕЕР: ты на стадии intake для '%s'. Заполни "
                   "docs/development/%s/intake.json (task_type для feature; "
                   "repro, expected, actual, severity, understanding + "
                   "триаж-поля (expected_basis, expected_ref, behavior_change, "
                   "root_cause_status, repro_status, scope_globs, modules) для "
                   "bug) И напиши openspec/changes/%s/proposal.md (Why / What "
                   "Changes + spec-дельты). ПОСЛЕ — ЗАВЕРШИ ХОД — человек "
                   "подтвердит: python .gigacode/hooks/confirm.py intake %s. "
                   "НЕ пиши contract.json до подтверждения."
                   % (slug, slug, slug, slug)),
        "contract": ("СТЕЕР: ты на стадии contract для '%s' (intake "
                     "подтверждён). Заморозь scope в "
                     "docs/development/%s/contract.json (scope_globs, "
                     "modules) И напиши openspec/changes/%s/tasks.md "
                     "(всегда); design.md — только если есть реальное "
                     "решение/trade-off/риск (иначе openspec его не требует "
                     "для apply — не создавай пустой design.md ради "
                     "галочки); учти тест-инфру (какие тесты покрывают "
                     "acceptance, какие заглушки/фикстуры нужны — фиксируй в "
                     "design.md либо, если его нет, в tasks.md). ПОСЛЕ — "
                     "ЗАВЕРШИ ХОД — человек подтвердит: python "
                     ".gigacode/hooks/confirm.py contract %s."
                     % (slug, slug, slug, slug)),
        "repro": ("СТЕЕР: ты на стадии repro для '%s' (bug Tier 0/1). Напиши "
                  "ПАДАЮЩИЙ регрессионный тест (только тест-файлы), задекларируй "
                  "его в docs/development/%s/repro-request.json (test_id, "
                  "test_files) и ЗАВЕРШИ ХОД — машина запишет red-факт в "
                  "repro.json. Tier 1: плюс diagnosis.md. НЕ трогай прод-код."
                  % (slug, slug)),
        "implement": ("СТЕЕР: ты на стадии implement для '%s' (contract "
                      "подтверждён, план готов). "
                      "Оркестратор-цикл по tasks.md:\n"
                      "1. Прочитай openspec/changes/%s/tasks.md, возьми первую "
                      "ГРУППУ (секция '## N.') с незакрытыми [ ].\n"
                      "2. Запусти ОДНОГО субагента coder на всю группу (передай "
                      "пункты группы + scope_globs из contract.json). НЕ дроби "
                      "на отдельные чекбоксы — один диспатч = одна связная "
                      "группа; только огромную группу (>5 пунктов по разным "
                      "файлам) разбей по смыслу.\n"
                      "3. После coder: проверь результат — compile "
                      "(mvnw compile -q / gradlew compileJava) для структурных "
                      "групп, или targeted test (mvnw test -Dtest=<TestClass>) "
                      "для групп-тестов. НЕ запускай полный test suite — он на "
                      "финальном Stop.\n"
                      "4. Отметь [x] выполненные пункты группы в tasks.md "
                      "(checkbox — это разрешено, tasks.md не frozen).\n"
                      "5. Повторяй 1-4, пока все группы не закрыты.\n"
                      "НЕ пиши код сам в главной сессии. После всех [x] — "
                      "ЗАВЕРШИ ХОД: Stop запустит gate_verdict (полный test "
                      "suite). НЕ пиши pr-summary.md до result:pass." % (slug, slug)),
        "delivery": ("СТЕЕР: ты на стадии delivery для '%s' (verdict:pass есть). "
                     "ЗАПУСТИ субагента verifier — он пишет verification.md "
                     "(command evidence: команда + exit-код из verdict.json) и "
                     "pr-summary.md. НЕ пиши их сам в главной сессии. ПОСЛЕ — "
                     "ЗАВЕРШИ ХОД: финальный Stop проверит полноту артефактов." % slug),
    }
    return steer.get(current, "")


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
        steer = stage_steer(event)
        # lstrip: a slash command preceded by accidental whitespace still counts
        prompt = str(event.get("prompt", "")).lstrip()
        parts = []
        if prompt.startswith(("/develop-feature", "/fix-bug")):
            parts.append(changes_line() + (
                " Каждая фича/багфикс проходит через OpenSpec change "
                "(см. rules/openspec.md): propose -> apply -> archive."))
        if steer:
            parts.append(steer)
        if parts:
            return {"decision": "allow",
                    "additionalContext": "\n\n".join(parts)}
    return {"decision": "allow"}


def main():
    event = _lib.stdin_event()
    _lib.emit(run(event or {}))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Offline unit tests for quality gates. Run from the repo root:
    python scripts/test_gates.py
Gates are loaded in-process; fixtures live in temp dirs pointed at via
the GIGACODE_ROOT env override."""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATES_DIR = os.path.join(ROOT, ".gigacode", "hooks", "gates")
PASSED = 0


def load_gate(name):
    path = os.path.join(GATES_DIR, name + ".py")
    spec = importlib.util.spec_from_file_location("test_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(name, condition, detail=""):
    # explicit raise (not assert) so python -O cannot neuter the suite
    global PASSED
    if not condition:
        raise SystemExit(f"FAIL {name}: {detail}")
    PASSED += 1
    print(f"ok: {name}")


def make_fixture():
    """Temp template root: rules/, openspec/changes/, .gigacode/logs/."""
    tmp = tempfile.mkdtemp(prefix="gates-test-")
    os.makedirs(os.path.join(tmp, "rules"))
    for rule in ("development-flow.md", "code-style.md", "testing.md", "openspec.md", "language-policy.md"):
        shutil.copy(os.path.join(ROOT, "rules", rule), os.path.join(tmp, "rules"))
    os.makedirs(os.path.join(tmp, "openspec", "changes", "archive"))
    src_config = os.path.join(ROOT, "openspec", "config.yaml")
    if os.path.exists(src_config):
        shutil.copy(src_config, os.path.join(tmp, "openspec"))
    os.makedirs(os.path.join(tmp, ".gigacode", "logs"))
    return tmp


class fixture_root:
    """Context manager: point _lib.root() at a fresh fixture tree."""

    def __enter__(self):
        self.tmp = make_fixture()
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


def write_qg(root_dir, config):
    path = os.path.join(root_dir, ".gigacode", "quality-gates.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(config, handle)


def write_script(root_dir, name, exit_code):
    """Tiny python script used as a fake lint/build command."""
    with open(os.path.join(root_dir, name), "w", encoding="utf-8") as handle:
        handle.write(f"import sys\nsys.exit({exit_code})\n")


def test_lib():
    lib = load_gate("_lib")
    check("lib_glob_root_file", lib.matches_globs("Main.kt", ["**/*.kt"]))
    check("lib_glob_nested", lib.matches_globs("src/a/B.kt", ["**/*.kt"]))
    check("lib_glob_nonmatch", not lib.matches_globs("README.md", ["**/*.kt"]))
    rc, tail = lib.run_command("definitely-missing-tool-xyz", 5)
    check("lib_missing_command", rc == -1, (rc, tail))
    with fixture_root() as fix:
        lib.journal_skip("gate_test", "test reason")
        journal = os.path.join(fix, ".gigacode", "logs", "decisions.jsonl")
        with open(journal, "r", encoding="utf-8") as handle:
            line = handle.read()
        check("lib_journal_skip", '"gate_test"' in line and '"skip"' in line, line)

    # REGRESSION (live 2026-07-05): ambient GIT_DIR & co (e.g. from the qwen
    # harness env — qwen strips them for its OWN git spawns, hooks inherited
    # them raw) must not re-aim git_changed_paths at another repo. Every hook
    # git call failed rc=128 for a whole stand session before the env strip.
    with fixture_root() as fix:
        with open(os.path.join(fix, "new.txt"), "w", encoding="utf-8") as h:
            h.write("x\n")
        init_git(fix)
        poisoned = {"GIT_DIR": os.path.join(fix, "nonexistent", ".git"),
                    "GIT_WORK_TREE": os.path.join(fix, "nonexistent"),
                    "GIT_INDEX_FILE": os.path.join(fix, "nonexistent", "index")}
        saved = {k: os.environ.get(k) for k in poisoned}
        os.environ.update(poisoned)
        try:
            changed = lib.git_changed_paths()
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        check("lib_git_env_immune", "new.txt" in changed, changed)

    # Task 3: run_command exe-resolution hardening
    with fixture_root() as fix:
        # (a) planted repo-root script must NOT be auto-resolved as a bare command
        with open(os.path.join(fix, "gradlew.bat"), "w", encoding="utf-8") as h:
            h.write("@echo off\nexit /b 0\n")
        rc, tail = lib.run_command("gradlew", 5)
        check("lib_no_reporoot_exe", rc == -1, (rc, tail))
        # (b) explicit relative path still resolves and runs — use a
        # platform-appropriate executable so smoke-check.sh passes on POSIX too
        # (a .bat is not executable on Linux/macOS).
        if os.name == "nt":
            rel = "ok.bat"
            with open(os.path.join(fix, rel), "w", encoding="utf-8") as h:
                h.write("@echo off\nexit /b 0\n")
        else:
            rel = "ok.sh"
            script = os.path.join(fix, rel)
            with open(script, "w", encoding="utf-8") as h:
                h.write("#!/bin/sh\nexit 0\n")
            os.chmod(script, 0o755)
        rc, tail = lib.run_command("./" + rel, 5)
        check("lib_explicit_relpath_runs", rc == 0, (rc, tail))


def test_context_inject():
    gate = load_gate("gate_context_inject")
    with fixture_root() as fix:
        os.makedirs(os.path.join(fix, "openspec", "changes", "add-sample"))
        os.makedirs(os.path.join(fix, ".gigacode", "context"))
        map_path = os.path.join(fix, ".gigacode", "context", "module-map.md")
        with open(map_path, "w", encoding="utf-8") as handle:
            handle.write("# Module Map\npayments: core/payments\n")
        result = gate.run({"hook_event_name": "SessionStart"})
        ctx = result.get("additionalContext", "")
        check("ci_session_decision", result["decision"] == "allow", result)
        check("ci_session_rules", "Development Flow Rules" in ctx, ctx[:200])
        # project code/test rule injection (the "задел": RULE_FILES extensibility)
        check("ci_session_code_rules", "Code Style Rules" in ctx, ctx[:400])
        check("ci_session_test_rules", "Testing Rules" in ctx, ctx[:400])
        check("ci_session_language_policy", "Language Policy" in ctx, ctx[:600])
        check("ci_session_module_map", "Module Map" in ctx, ctx[-400:])
        check("ci_session_changes", "add-sample" in ctx, ctx[-200:])

        # Serena available: keep the "prefer find_symbol" acceleration.
        gate.serena_available = lambda: True
        result = gate.run({"hook_event_name": "SubagentStart", "agent_type": "coder"})
        ctx = result.get("additionalContext", "")
        check("ci_subagent_search", "find_symbol" in ctx, ctx[:200])
        # the coder writes code -> it must carry the code/test conventions too
        check("ci_subagent_code_rules", "Code Style Rules" in ctx, ctx[:400])
        check("ci_subagent_test_rules", "Testing Rules" in ctx, ctx[:400])
        check("ci_subagent_changes", "add-sample" in ctx, ctx[-200:])
        # Serena UNAVAILABLE (MCP server not started): the coder must go straight
        # to rg and NOT call/retry mcp__serena__* — this is what kept weak models
        # looping on a failing tool call.
        gate.serena_available = lambda: False
        subd = gate.run({"hook_event_name": "SubagentStart",
                         "agent_type": "coder"}).get("additionalContext", "")
        check("ci_subagent_no_serena_rg", "rg" in subd and "do not call mcp__serena__" in subd, subd[:400])
        check("ci_subagent_no_serena_nopref", "find_symbol" not in subd, subd[:400])
        # main session is warned too, so it does not chase an absent Serena
        sess_d = gate.run({"hook_event_name": "SessionStart"}).get("additionalContext", "")
        check("ci_session_no_serena_warn", "NOT available" in sess_d, sess_d[-400:])
        gate.serena_available = lambda: True

        result = gate.run({"hook_event_name": "UserPromptSubmit",
                           "prompt": "/develop-feature implement payment retry"})
        ctx = result.get("additionalContext", "")
        check("ci_prompt_changes", "add-sample" in ctx, result)

        result = gate.run({"hook_event_name": "UserPromptSubmit",
                           "prompt": "/fix-bug payment NPE on empty cart"})
        check("ci_fix_bug_changes",
              "add-sample" in result.get("additionalContext", ""), result)

        result = gate.run({"hook_event_name": "UserPromptSubmit", "prompt": "привет"})
        check("ci_plain_prompt_silent", "additionalContext" not in result, result)


def test_context_inject_agents_md():
    """P3.1: AGENTS.md is the cross-cutting module contract, delivered FIRST at
    SessionStart. It is deliberately absent from SubagentStart (the coder is
    grounded via its role .md + RULE_FILES/CODER_RULE_FILES instead), and a
    missing file must not break the injection (same convention as RULE_FILES)."""
    gate = load_gate("gate_context_inject")
    with fixture_root() as fix:
        with open(os.path.join(fix, "AGENTS.md"), "w", encoding="utf-8") as handle:
            handle.write("# GigaCode contract MARKER-77")
        ctx = gate.run({"hook_event_name": "SessionStart"}).get("additionalContext", "")
        check("agents_md_in_session_ctx", "MARKER-77" in ctx, ctx[:200])
        check("agents_md_first", ctx.startswith("# GigaCode contract MARKER-77"), ctx[:80])
        # SubagentStart намеренно БЕЗ контракта (он для главной сессии)
        ctx2 = gate.run({"hook_event_name": "SubagentStart",
                         "agent_type": "coder"}).get("additionalContext", "")
        check("agents_md_not_in_subagent", "MARKER-77" not in ctx2, ctx2[:200])
        # отсутствие файла не ломает инъекцию
        os.remove(os.path.join(fix, "AGENTS.md"))
        result3 = gate.run({"hook_event_name": "SessionStart"})
        check("agents_md_absent_ok", result3.get("decision") == "allow", result3)


def test_context_inject_steers():
    """Task 7: steer bodies for the 2-gate topology — the `plan` stage is gone
    (stages.json: intake -> contract -> [repro] -> implement -> delivery);
    proposal.md is authored on intake, design.md+tasks.md on contract. Drives
    gate.stage_steer() by monkeypatching the _stage seams (load_doc/
    stage_status/current_stage), same pattern test_bug_flow.py/
    test_stage_order.py use for `_stage.active_slugs` — the resolver itself
    (entry_requires predicates) is exercised elsewhere (test_stage_order.py);
    here we only pin down the STEER TEXT per resolved stage id."""
    gate = load_gate("gate_context_inject")
    with fixture_root():
        orig_active_slugs = gate._stage.active_slugs
        orig_load_doc = gate._stage.load_doc
        orig_stage_status = gate._stage.stage_status
        orig_current_stage = gate._stage.current_stage
        gate._stage.active_slugs = lambda: {"widget"}
        try:
            gate._stage.load_doc = lambda: {"stages": []}
            gate._stage.stage_status = lambda slug, doc: []

            def ctx_for(current):
                gate._stage.current_stage = lambda status: current
                result = gate.run({"hook_event_name": "UserPromptSubmit",
                                   "prompt": "продолжай"})
                return result.get("additionalContext", ""), result

            # intake: proposal.md ownership, slim removed-field mentions gone,
            # bug triage part left untouched.
            ctx, _ = ctx_for("intake")
            check("intake_steer_proposal", "proposal.md" in ctx, ctx)
            check("intake_steer_no_scope_intent", "scope_intent" not in ctx, ctx)
            check("intake_steer_no_acceptance_field", "acceptance" not in ctx, ctx)
            check("intake_steer_no_understanding_feature",
                  "understanding для feature" not in ctx, ctx)
            check("intake_steer_bug_triage_kept",
                  "root_cause_status, repro_status, scope_globs, modules" in ctx, ctx)
            check("intake_steer_confirm_cmd", "confirm.py intake widget" in ctx, ctx)

            # Tier 0/1 bugs continue through repro, not OpenSpec. The intake
            # steer must not ask the model to create a proposal that Stop gates
            # would later treat as an active change.
            orig_flow_profile = gate._stage.flow_profile
            gate._stage.flow_profile = lambda slug: ("bug", 0)
            try:
                ctx, _ = ctx_for("intake")
                check("tier0_intake_steer_no_proposal",
                      "И напиши openspec/changes/" not in ctx, ctx)
                check("tier0_intake_steer_repro", "repro-request.json" in ctx, ctx)

                gate._stage.flow_profile = lambda slug: ("bug", 2)
                ctx, _ = ctx_for("intake")
                check("tier2_intake_steer_no_proposal_now",
                      "И напиши openspec/changes/" not in ctx, ctx)
                check("tier2_intake_steer_defers_contract",
                      "следующая стадия — contract" in ctx, ctx)
            finally:
                gate._stage.flow_profile = orig_flow_profile

            # contract: design+tasks ownership, no more "don't write proposal".
            ctx, _ = ctx_for("contract")
            check("contract_steer_design", "design.md" in ctx, ctx)
            check("contract_steer_tasks", "tasks.md" in ctx, ctx)
            check("contract_steer_no_proposal_ban", "НЕ пиши" not in ctx, ctx)
            check("contract_steer_confirm_cmd", "confirm.py contract widget" in ctx, ctx)

            # plan stage: key removed from the steer dict -> silent no-op, no
            # crash, even if a caller resolves "plan" as current (regression
            # guard for the removed key).
            ctx, result = ctx_for("plan")
            check("no_plan_steer_silent", "additionalContext" not in result, result)

            # implement: no longer claims "(plan готов)" — plan is not a stage.
            ctx, _ = ctx_for("implement")
            check("implement_steer_no_plan_ready", "(plan готов)" not in ctx, ctx)
            check("implement_steer_contract_ready", "contract подтверждён" in ctx, ctx)
        finally:
            gate._stage.load_doc = orig_load_doc
            gate._stage.stage_status = orig_stage_status
            gate._stage.current_stage = orig_current_stage
            gate._stage.active_slugs = orig_active_slugs

        # current-is-None transition branch (locked-stage lookahead): only
        # "contract" gets a dedicated steer now (intake -> contract), any other
        # locked stage id (e.g. after plan's removal) falls through safely.
        gate._stage.active_slugs = lambda: {"widget"}
        gate._stage.load_doc = lambda: {"stages": []}
        try:
            gate._stage.current_stage = lambda status: None
            gate._stage.stage_status = lambda slug, doc: [
                {"id": "contract", "order": 1, "enterable": False}]
            ctx = gate.run({"hook_event_name": "UserPromptSubmit",
                            "prompt": "продолжай"}).get("additionalContext", "")
            check("transition_intake_contract_confirm",
                  "confirm.py intake widget" in ctx, ctx)
            check("transition_intake_contract_proposal",
                  "proposal.md" in ctx, ctx)

            gate._stage.stage_status = lambda slug, doc: [
                {"id": "implement", "order": 3, "enterable": False}]
            result = gate.run({"hook_event_name": "UserPromptSubmit",
                               "prompt": "продолжай"})
            check("transition_other_locked_no_crash",
                  result.get("decision") == "allow", result)
        finally:
            gate._stage.load_doc = orig_load_doc
            gate._stage.stage_status = orig_stage_status
            gate._stage.current_stage = orig_current_stage
            gate._stage.active_slugs = orig_active_slugs


def test_verdict_empty_command():
    gate = load_gate("gate_verdict")
    with fixture_root() as fix:
        write_qg(fix, {"test": {"command": ""}})
        os.makedirs(os.path.join(fix, "docs", "development", "demo"))
        write_change(fix, "demo", complete=True)
        gate._active_slugs = lambda session_id="": ["demo"]
        gate.compute_risk = lambda slug, event: {}
        result = gate.run({"hook_event_name": "Stop"})
        check("verdict_empty_cmd_allow", result["decision"] == "allow", result)
        vpath = os.path.join(fix, "docs", "development", "demo", "verdict.json")
        check("verdict_empty_cmd_written", os.path.isfile(vpath), vpath)
        with open(vpath, encoding="utf-8") as handle:
            v = json.load(handle)
        check("verdict_empty_cmd_fail", v["result"] == "fail", v)
        check("verdict_empty_cmd_reason",
              "test.command" in " ".join(v.get("findings", [])), v)

def test_verdict_empty_command_no_change():
    # без openspec-change (до плана) вердикт по-прежнему не пишется
    gate = load_gate("gate_verdict")
    with fixture_root() as fix:
        write_qg(fix, {"test": {"command": ""}})
        os.makedirs(os.path.join(fix, "docs", "development", "demo"))
        gate._active_slugs = lambda session_id="": ["demo"]
        gate.run({"hook_event_name": "Stop"})
        vpath = os.path.join(fix, "docs", "development", "demo", "verdict.json")
        check("verdict_empty_cmd_pre_plan_silent", not os.path.isfile(vpath), vpath)

def write_change(root_dir, change_id, complete=True, valid=False):
    """OpenSpec change fixture. complete=False omits tasks.md and the delta."""
    base = os.path.join(root_dir, "openspec", "changes", change_id)
    os.makedirs(os.path.join(base, "specs", "sample"), exist_ok=True)
    with open(os.path.join(base, "proposal.md"), "w", encoding="utf-8") as handle:
        handle.write("## Why\nReason.\n\n## What Changes\n- change\n\n## Impact\n- none\n")
    if complete:
        with open(os.path.join(base, "tasks.md"), "w", encoding="utf-8") as handle:
            handle.write("## 1. Group\n- [ ] 1.1 Do it\n")
        if valid:
            spec = ("## ADDED Requirements\n\n### Requirement: Sample\n"
                    "The system SHALL sample.\n\n#### Scenario: Works\n"
                    "- **WHEN** invoked\n- **THEN** it works\n")
        else:
            spec = "## ADDED Requirements\n\n### Requirement: Sample\nNo scenario here.\n"
        with open(os.path.join(base, "specs", "sample", "spec.md"), "w", encoding="utf-8") as handle:
            handle.write(spec)
    return base


def test_spec_structure():
    gate = load_gate("gate_spec_structure")
    with fixture_root() as fix:
        # PreToolUse: spec truth and archive are write-protected
        # spec truth ASKs (not block): the /opsx:sync /opsx:archive lifecycle
        # writes it; a direct edit still needs human confirmation
        result = gate.run({"hook_event_name": "PreToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": "openspec/specs/payments/spec.md"}})
        check("ss_pre_specs_ask", result["decision"] == "ask", result)
        result = gate.run({"hook_event_name": "PreToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": "openspec/changes/archive/old/proposal.md"}})
        check("ss_pre_archive_ask", result["decision"] == "ask", result)
        result = gate.run({"hook_event_name": "PreToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": "openspec/changes/my-change/proposal.md"}})
        check("ss_pre_change_allow", result["decision"] == "allow", result)

        # Path normalization & case-insensitivity: every variant must still be
        # caught (now ASK, not block) — the matcher must not be dodged by case,
        # redundant separators, dot-dot traversal, or a leading ./
        for variant in ("OpenSpec/Specs/payments/spec.md",
                        "openspec//specs/payments/spec.md",
                        "openspec/changes/../specs/payments/spec.md",
                        "./openspec/specs/payments/spec.md"):
            result = gate.run({"hook_event_name": "PreToolUse", "tool_name": "WriteFile",
                               "tool_input": {"file_path": variant}})
            check(f"ss_pre_variant::{variant[:30]}", result["decision"] == "ask", (variant, result))
        # benign nearby path still allowed
        result = gate.run({"hook_event_name": "PreToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": "openspec/changes/my-change/proposal.md"}})
        check("ss_pre_change_still_allow", result["decision"] == "allow", result)

        # Stop on a clean tree (no active change, no changed code) -> allow.
        # Deterministic regardless of whether the openspec CLI is installed.
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("ss_stop_clean_allow", result["decision"] == "allow", result)

        # PostToolUse: CLI unavailable -> skip-with-record + advisory context
        write_change(fix, "my-change", complete=True, valid=False)
        os.environ["OPENSPEC_BIN"] = os.path.join(fix, "missing-openspec")
        try:
            result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                               "tool_input": {"file_path": "openspec/changes/my-change/tasks.md"}})
        finally:
            os.environ.pop("OPENSPEC_BIN", None)
        check("ss_post_cli_missing_allow", result["decision"] == "allow", result)
        check("ss_post_cli_missing_note", "пропущена" in result.get("additionalContext", ""), result)

        # PostToolUse on a non-openspec path: fast allow, no CLI spawn
        result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": "src/main/kotlin/Main.kt"}})
        check("ss_post_non_openspec_allow",
              result["decision"] == "allow" and "additionalContext" not in result, result)

        if shutil.which("openspec"):
            # PostToolUse: complete but invalid change -> block
            result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                               "tool_input": {"file_path": "openspec/changes/my-change/specs/sample/spec.md"}})
            check("ss_post_invalid_block", result["decision"] == "block", result)

            # PostToolUse: incomplete invalid change -> advisory only
            write_change(fix, "draft-change", complete=False)
            result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                               "tool_input": {"file_path": "openspec/changes/draft-change/proposal.md"}})
            check("ss_post_incomplete_advisory",
                  result["decision"] == "allow" and "additionalContext" in result, result)

            # Stop with an active but invalid change -> block (message ignored;
            # the active change on disk is the trigger, not the message text)
            result = gate.run({"hook_event_name": "Stop",
                               "last_assistant_message": "done"})
            check("ss_stop_invalid_block", result["decision"] == "block", result)

            # Valid change passes PostToolUse
            shutil.rmtree(os.path.join(fix, "openspec", "changes", "draft-change"))
            shutil.rmtree(os.path.join(fix, "openspec", "changes", "my-change"))
            write_change(fix, "good-change", complete=True, valid=True)
            result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                               "tool_input": {"file_path": "openspec/changes/good-change/tasks.md"}})
            check("ss_post_valid_allow", result["decision"] == "allow", result)
        else:
            print("SKIP: openspec CLI not on PATH; live validation tests skipped")


def test_lint():
    gate = load_gate("gate_lint")
    with fixture_root() as fix:
        event = {"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                 "tool_input": {"file_path": "src/Main.kt"}}

        # unconfigured -> silent allow (journal-only skip)
        write_qg(fix, {"lint": {"command": "", "applies_to": ["**/*.kt"]}})
        result = gate.run(event)
        check("lint_unconfigured_allow",
              result["decision"] == "allow" and "additionalContext" not in result, result)

        # failing linter blocks
        write_script(fix, "fail.py", 1)
        write_qg(fix, {"lint": {"command": "python fail.py", "applies_to": ["**/*.kt"],
                                "timeout_seconds": 30}})
        result = gate.run(event)
        check("lint_fail_block", result["decision"] == "block", result)
        check("lint_fail_reason", "exit 1" in result.get("reason", ""), result)

        # passing linter allows
        write_script(fix, "pass.py", 0)
        write_qg(fix, {"lint": {"command": "python pass.py", "applies_to": ["**/*.kt"],
                                "timeout_seconds": 30}})
        result = gate.run(event)
        check("lint_pass_allow", result["decision"] == "allow", result)

        # PR review P2: the file path is passed ONLY via a {file} placeholder,
        # never blindly appended (appending breaks Gradle-style task runners).
        with open(os.path.join(fix, "wantfile.py"), "w", encoding="utf-8") as handle:
            handle.write("import sys\nsys.exit(0 if any('Main.kt' in a for a in sys.argv[1:]) else 7)\n")
        write_qg(fix, {"lint": {"command": "python wantfile.py {file}",
                                "applies_to": ["**/*.kt"], "timeout_seconds": 30}})
        result = gate.run(event)
        check("lint_file_placeholder", result["decision"] == "allow", result)

        with open(os.path.join(fix, "noargs.py"), "w", encoding="utf-8") as handle:
            handle.write("import sys\nsys.exit(7 if len(sys.argv) > 1 else 0)\n")
        write_qg(fix, {"lint": {"command": "python noargs.py",
                                "applies_to": ["**/*.kt"], "timeout_seconds": 30}})
        result = gate.run(event)
        check("lint_no_blind_append", result["decision"] == "allow", result)

        # non-matching file skipped even with a failing command
        write_qg(fix, {"lint": {"command": "python fail.py", "applies_to": ["**/*.kt"],
                                "timeout_seconds": 30}})
        result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": "README.md"}})
        check("lint_nonmatching_skip", result["decision"] == "allow", result)

        # configured-but-broken command -> allow with anomaly note
        write_qg(fix, {"lint": {"command": "definitely-missing-tool-xyz",
                                "applies_to": ["**/*.kt"], "timeout_seconds": 30}})
        result = gate.run(event)
        check("lint_broken_command_note",
              result["decision"] == "allow" and "additionalContext" in result, result)

        # hanging linter -> timeout note, allow (costs ~1 s: timeout clamps to 1)
        with open(os.path.join(fix, "hang.py"), "w", encoding="utf-8") as handle:
            handle.write("import time\ntime.sleep(30)\n")
        write_qg(fix, {"lint": {"command": "python hang.py", "applies_to": ["**/*.kt"],
                                "timeout_seconds": 0}})
        result = gate.run(event)
        check("lint_timeout_note",
              result["decision"] == "allow"
              and "таймаут" in result.get("additionalContext", ""), result)

        # list form: kotlin + java linters side by side
        write_script(fix, "fail2.py", 2)
        write_qg(fix, {"lint": [
            {"command": "python pass.py", "applies_to": ["**/*.kt"], "timeout_seconds": 30},
            {"command": "python fail2.py", "applies_to": ["**/*.java"], "timeout_seconds": 30},
        ]})
        result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": "src/Main.java"}})
        check("lint_list_java_block", result["decision"] == "block", result)


def test_build():
    gate = load_gate("gate_build")
    # (1) no changed code -> no build, even with a failing command configured
    with fixture_root() as fix:
        write_script(fix, "fail.py", 1)
        write_qg(fix, {"build": {"command": "python fail.py", "timeout_seconds": 30}})
        # fixture is not a git repo -> changed_code_files() == [] -> allow
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "hi"})
        check("build_no_code_change_allow", result["decision"] == "allow", result)

    # (2..) production code changed -> the build runs; outcome follows the command
    with fixture_root() as fix:
        srcdir = os.path.join(fix, "src")
        os.makedirs(srcdir)
        with open(os.path.join(srcdir, "Foo.kt"), "w", encoding="utf-8") as handle:
            handle.write("class Foo\n")
        init_git(fix)  # Foo.kt is a changed code file -> the build is engaged
        write_script(fix, "fail.py", 1)
        write_script(fix, "pass.py", 0)

        # unconfigured -> silent allow (journal-only skip)
        write_qg(fix, {"build": {"command": ""}})
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("build_unconfigured_allow",
              result["decision"] == "allow" and "additionalContext" not in result, result)

        # failing build blocks
        write_qg(fix, {"build": {"command": "python fail.py", "timeout_seconds": 30}})
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("build_fail_block", result["decision"] == "block", result)

        # passing build allows
        write_qg(fix, {"build": {"command": "python pass.py", "timeout_seconds": 30}})
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("build_pass_allow", result["decision"] == "allow", result)

        # configured-but-broken command -> allow with anomaly note
        write_qg(fix, {"build": {"command": "definitely-missing-tool-xyz"}})
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("build_broken_command_note",
              result["decision"] == "allow" and "additionalContext" in result, result)

        # hanging build -> timeout note, allow (costs ~1 s: timeout clamps to 1)
        with open(os.path.join(fix, "hang.py"), "w", encoding="utf-8") as handle:
            handle.write("import time\ntime.sleep(30)\n")
        write_qg(fix, {"build": {"command": "python hang.py", "timeout_seconds": 0}})
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("build_timeout_note",
              result["decision"] == "allow"
              and "таймаут" in result.get("additionalContext", ""), result)


def test_stop_timeout_budget():
    """The client-level Stop timeout must cover both sequential long gates.

    This validates the parsed hook configuration, rather than a source-text
    fragment: a build at its allowed ceiling is followed by a full verdict
    suite in the same router invocation.
    """
    with open(os.path.join(ROOT, ".gigacode", "settings.json"), encoding="utf-8") as handle:
        settings = json.load(handle)
    stop_hooks = settings.get("hooks", {}).get("Stop", [])
    command_hooks = [hook for group in stop_hooks for hook in group.get("hooks", [])
                     if hook.get("type") == "command"]
    timeout_ms = command_hooks[0].get("timeout", 0) if command_hooks else 0
    sequential_budget_ms = (620 + 620) * 1000
    check("stop_timeout_covers_build_then_verdict",
          isinstance(timeout_ms, int) and timeout_ms > sequential_budget_ms,
          {"timeout_ms": timeout_ms, "required_over": sequential_budget_ms})


def test_clean_code():
    gate = load_gate("gate_clean_code")
    with fixture_root() as fix:
        write_qg(fix, {"clean_code": {"max_file_lines": 400, "max_function_lines": 60,
                                      "placeholder_markers": ["TODO", "FIXME", "XXX"]}})
        src = os.path.join(fix, "src")
        os.makedirs(src)

        def write_kt(name, text):
            path = os.path.join(src, name)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            return path

        # long file warns
        path = write_kt("Big.kt", "\n".join(["// line"] * 450))
        result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": path}})
        check("cc_long_file_warn", "450" in result.get("additionalContext", ""), result)
        check("cc_long_file_allow", result["decision"] == "allow", result)

        # TODO marker warns
        path = write_kt("Todo.kt", "fun a() {\n    // TODO finish\n}\n")
        result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": path}})
        check("cc_todo_warn", "TODO" in result.get("additionalContext", ""), result)

        # long function warns
        body = "fun bigFunction(x: Int) {\n" + "    println(x)\n" * 70 + "}\n"
        path = write_kt("LongFun.kt", body)
        result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": path}})
        check("cc_long_function_warn", "блок" in result.get("additionalContext", ""), result)

        # Thread.sleep in a test file warns
        path = write_kt("PaymentServiceTest.kt",
                        "class PaymentServiceTest {\n    fun t() { Thread.sleep(1000) }\n}\n")
        result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": path}})
        check("cc_sleep_in_test_warn", "Thread.sleep" in result.get("additionalContext", ""), result)

        # clean small file is silent
        path = write_kt("Ok.kt", "fun ok() {\n    println(1)\n}\n")
        result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": path}})
        check("cc_clean_silent", "additionalContext" not in result, result)

        # non-code extension: early exit, no analysis
        md_path = os.path.join(src, "notes.md")
        with open(md_path, "w", encoding="utf-8") as handle:
            handle.write("TODO: write docs\n" * 500)
        result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": md_path}})
        check("cc_non_code_silent", "additionalContext" not in result, result)

        # markers configured as a bare string: fall back to defaults,
        # not char-by-char iteration (which would warn on this clean file)
        write_qg(fix, {"clean_code": {"placeholder_markers": "TODO"}})
        path = write_kt("Str.kt", "fun s() {\n    println(\"D O T\")\n}\n")
        result = gate.run({"hook_event_name": "PostToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": path}})
        check("cc_marker_string_fallback", "additionalContext" not in result, result)


def init_git(root_dir):
    subprocess.run(["git", "init", "-q"], cwd=root_dir, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["git", "add", "-A"], cwd=root_dir, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def test_existing_code():
    gate = load_gate("gate_existing_code")
    with fixture_root() as fix:
        src = os.path.join(fix, "src")
        os.makedirs(src)
        with open(os.path.join(src, "Existing.kt"), "w", encoding="utf-8") as handle:
            handle.write('class PaymentService(\n    @KafkaListener(topics = ["payment-events"])\n)\n')
        init_git(fix)

        # duplicate class name -> advisory context naming the existing file
        result = gate.run({"hook_event_name": "PreToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": "src/new/PaymentService2.kt",
                                          "content": "class PaymentService { }"}})
        check("ec_duplicate_symbol_warn", "Existing.kt" in result.get("additionalContext", ""), result)
        check("ec_advisory_allow", result["decision"] == "allow", result)

        # duplicate Kafka topic literal -> advisory context
        result = gate.run({"hook_event_name": "PreToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": "src/new/AnotherConsumer.kt",
                                          "content": '@KafkaListener(topics = ["payment-events"])\nclass AnotherConsumer { }'}})
        check("ec_topic_warn", "payment-events" in result.get("additionalContext", ""), result)

        # no declarations in content -> silent allow
        result = gate.run({"hook_event_name": "PreToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": "src/notes.txt", "content": "x = 1"}})
        check("ec_no_symbols_silent", "additionalContext" not in result, result)

        # Edit of an existing file is skipped
        result = gate.run({"hook_event_name": "PreToolUse", "tool_name": "Edit",
                           "tool_input": {"file_path": os.path.join(src, "Existing.kt"),
                                          "new_string": "class PaymentService { }"}})
        check("ec_edit_existing_skip", "additionalContext" not in result, result)

        # WriteFile-overwrite of an existing file is skipped too
        result = gate.run({"hook_event_name": "PreToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": os.path.join(src, "Existing.kt"),
                                          "content": "class PaymentService { }"}})
        check("ec_overwrite_existing_skip", "additionalContext" not in result, result)

        # enum class: the enum's NAME is the symbol, not the keyword 'class'
        # (keyword capture would make every repo class a false hit)
        with open(os.path.join(src, "Status.kt"), "w", encoding="utf-8") as handle:
            handle.write("enum class PaymentStatus { PENDING, DONE }\n")
        subprocess.run(["git", "add", "-A"], cwd=fix, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        result = gate.run({"hook_event_name": "PreToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": "src/new/States.kt",
                                          "content": "enum class PaymentStatus { X }"}})
        check("ec_enum_class_warn", "Status.kt" in result.get("additionalContext", ""), result)
        result = gate.run({"hook_event_name": "PreToolUse", "tool_name": "WriteFile",
                           "tool_input": {"file_path": "src/new/Fresh.kt",
                                          "content": "enum class TotallyFreshEnum { X }"}})
        check("ec_enum_unique_silent", "additionalContext" not in result, result)


def write_dev_dir(root_dir, slug, files):
    """Create docs/development/<slug>/ with the given {name: content} files."""
    path = os.path.join(root_dir, "docs", "development", slug)
    os.makedirs(path)
    for name, content in files.items():
        with open(os.path.join(path, name), "w", encoding="utf-8") as handle:
            handle.write(content)
    return path


def test_flow_integrity():
    """gate_spec_structure Stop now triggers from the working tree, not the
    agent's message: changed production code with no active OpenSpec change
    must block regardless of what the final message says."""
    gate = load_gate("gate_spec_structure")
    with fixture_root() as fix:
        srcdir = os.path.join(fix, "src")
        os.makedirs(srcdir)
        with open(os.path.join(srcdir, "Foo.kt"), "w", encoding="utf-8") as handle:
            handle.write("class Foo\n")
        init_git(fix)  # Foo.kt becomes a tracked change; no openspec/changes/<id>
        # message deliberately omits the old trigger paths
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "Done."})
        check("fi_code_without_change_blocks", result["decision"] == "block", result)
    with fixture_root() as fix:
        init_git(fix)  # git repo, no code change, no active change
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "Done."})
        check("fi_no_change_allows", result["decision"] == "allow", result)
    with fixture_root() as fix:
        # a docs-only change is NOT production code -> Stop must allow (the
        # openspec/ docs/ .gigacode/ exclusion must not regress into an over-block)
        os.makedirs(os.path.join(fix, "docs"))
        with open(os.path.join(fix, "docs", "notes.md"), "w", encoding="utf-8") as handle:
            handle.write("notes\n")
        init_git(fix)
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "Done."})
        check("fi_docs_only_allows", result["decision"] == "allow", result)


# Bug-triage intake shape (mirror of test_bug_flow.BUG_INTAKE_OK): all required
# fields present, Tier 0 by default (no behavior change, grounded expected, root
# cause identified). Deriving Tier 1/2 is a single field override.
BUG_INTAKE_TIER0 = {
    "task_type": "bug", "repro": "steps", "expected": "e", "actual": "a",
    "severity": "high", "understanding": "u",
    "expected_basis": "obvious-defect", "expected_ref": "NPE in Cart.total()",
    "behavior_change": False, "root_cause": "null cart passed through",
    "root_cause_status": "identified", "repro_status": "reproduced",
    "scope_globs": ["src/**"], "modules": ["cart"],
}


def _write_bug_slug(fix, slug, intake):
    write_dev_dir(fix, slug, {"intake.json": json.dumps(intake)})


# Mirrors _stage.APPROVAL_ARTIFACTS["intake"] / test_stage_order._APPROVAL_CANDIDATES:
# the candidate paths an intake approval marker MAY bind to. A candidate is
# bound iff present on disk at confirm time (see _stage.marker_valid).
_INTAKE_APPROVAL_CANDIDATES = ["docs/development/%s/intake.json",
                               "openspec/changes/%s/proposal.md"]


def write_intake_marker(root_dir, slug):
    """Write a VALID docs/development/<slug>/intake.ok approval marker: a
    sha256_map keyed by whichever intake candidates exist on disk, hashed to
    their CURRENT bytes (mirrors confirm.write_approval / _stage.marker_valid).
    Must be called AFTER the intake artifact(s) are written on disk."""
    adir = os.path.join(root_dir, ".gigacode", "approvals", slug)
    os.makedirs(adir, exist_ok=True)
    smap = {}
    for tmpl in _INTAKE_APPROVAL_CANDIDATES:
        rel = tmpl % slug
        src = os.path.join(root_dir, *rel.split("/"))
        if os.path.isfile(src):
            with open(src, "rb") as handle:
                smap[rel] = hashlib.sha256(handle.read()).hexdigest()
    payload = {"stage": "intake", "slug": slug, "ts": "2026-07-09T00:00:00+0000",
               "by": "test", "via": "cli", "sha256_map": smap}
    with open(os.path.join(adir, "intake.ok"), "w", encoding="utf-8") as handle:
        json.dump(payload, handle)


def test_spec_structure_stop_bug_exemption():
    """CRITICAL: gate_spec_structure Stop must NOT demand an openspec/changes/
    for bug Tier 0/1 — those tiers create no openspec change by design (their
    guarantee is the machine red-fact + red-evidence Stop in gate_stage_order).
    The anti-flow-theater block MUST stay armed for features, bug Tier 2, and
    code changed outside any flow."""
    gate = load_gate("gate_spec_structure")

    # bug Tier 0 slug + CONFIRMED intake (valid marker) + changed production
    # code + NO openspec change -> allow. The marker reflects the real path:
    # exempt is only ever earned after a human ran confirm on intake.
    with fixture_root() as fix:
        _write_bug_slug(fix, "fix-cart-npe", BUG_INTAKE_TIER0)
        write_intake_marker(fix, "fix-cart-npe")
        write_code_file(fix)  # src/Foo.kt = production-code change
        init_git(fix)
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("ss_stop_exempts_bug_tier0", result["decision"] == "allow", result)

    # bug Tier 1 (root cause is a hypothesis), confirmed intake -> allow
    with fixture_root() as fix:
        _write_bug_slug(fix, "fix-cart-hyp",
                        dict(BUG_INTAKE_TIER0, root_cause_status="hypothesis"))
        write_intake_marker(fix, "fix-cart-hyp")
        write_code_file(fix)
        init_git(fix)
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("ss_stop_exempts_bug_tier1", result["decision"] == "allow", result)

    # SECURITY (defense-in-depth): bug Tier 0 slug but intake was NEVER
    # confirmed (no approvals/<slug>/intake.ok) -> the exemption must NOT
    # fire. A forged/unconfirmed intake.json (task_type=bug, tier<=1) must
    # not be enough to skip the anti-flow-theater block on its own; _stage.py's
    # docstring invariant is "tier used only behind approval:intake" and this
    # gate must honor it independently of gate_stage_order.
    with fixture_root() as fix:
        _write_bug_slug(fix, "fix-cart-unconfirmed", BUG_INTAKE_TIER0)
        write_code_file(fix)
        init_git(fix)
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("spec_structure_stop_no_exempt_when_intake_unconfirmed",
              result["decision"] == "block", result)

    # REGRESSION LOCK: a feature slug with changed code and no openspec change
    # must STILL block (anti-flow-theater guarantee preserved).
    with fixture_root() as fix:
        write_dev_dir(fix, "add-widget", {"intake.json": '{"task_type": "feature"}'})
        write_code_file(fix)
        init_git(fix)
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("ss_stop_blocks_feature_without_change", result["decision"] == "block", result)

    # REGRESSION LOCK: code changed with NO active slug at all -> block.
    with fixture_root() as fix:
        write_code_file(fix)
        init_git(fix)
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("ss_stop_blocks_code_without_flow", result["decision"] == "block", result)

    # bug Tier 2 (behavior change) is a full openspec flow -> block without change
    with fixture_root() as fix:
        _write_bug_slug(fix, "fix-cart-behavior",
                        dict(BUG_INTAKE_TIER0, behavior_change=True))
        write_code_file(fix)
        init_git(fix)
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("ss_stop_blocks_bug_tier2_without_change", result["decision"] == "block", result)

    # MIXED: a tierless bug AND a feature both active -> not all exempt -> block
    with fixture_root() as fix:
        _write_bug_slug(fix, "fix-cart-npe", BUG_INTAKE_TIER0)
        write_dev_dir(fix, "add-widget", {"intake.json": '{"task_type": "feature"}'})
        write_code_file(fix)
        init_git(fix)
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("ss_stop_blocks_mixed_bug_and_feature", result["decision"] == "block", result)


def commit_all(root_dir):
    """git init + add + commit so a dir is 'committed' (not a working-tree
    change) — used to make a dev dir stale relative to the current change."""
    init_git(root_dir)
    subprocess.run(["git", "-c", "user.email=t@t.invalid", "-c", "user.name=t",
                    "commit", "-q", "-m", "init"], cwd=root_dir, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def write_code_file(root_dir):
    """Create src/Foo.kt (a production-code change once init_git runs).
    Returns the file content for verdict-tree hashing."""
    srcdir = os.path.join(root_dir, "src")
    os.makedirs(srcdir, exist_ok=True)
    content = "class Foo\n"
    with open(os.path.join(srcdir, "Foo.kt"), "w", encoding="utf-8") as handle:
        handle.write(content)
    return content


def test_validate_output():
    """validate_development_output triggers from the working tree and validates
    only docs/development/<slug>/ dirs that are part of the CURRENT change.
    Requirements are STAGE-PROGRESSIVE (2026-07-05): journal+verification once
    production code changed, pr-summary once a VALID pass-verdict exists —
    demanding the full set at every Stop deadlocked against gate_stage_order
    at intake (found live on the vets-by-specialty stand run)."""
    gate = load_gate("validate_development_output")
    stop = {"hook_event_name": "Stop", "last_assistant_message": "done"}

    # (a0) REGRESSION (live 2026-07-05): intake-stage Stop — dev dir holds only
    # intake.json, no code change -> must NOT demand delivery artifacts.
    with fixture_root() as fix:
        write_dev_dir(fix, "sample", {"intake.json": '{"task_type": "feature"}'})
        init_git(fix)
        result = gate.run(stop)
        check("vdo_intake_only_allow", result["decision"] == "allow", result)
    # (a) code changed + dev dir missing verification.md -> block
    with fixture_root() as fix:
        write_dev_dir(fix, "sample", {"journal.md": "did work\n"})  # partial
        write_code_file(fix)
        init_git(fix)
        result = gate.run(stop)
        check("vdo_missing_artifacts_block", result["decision"] == "block", result)
    # (a2) code changed + dev dir without journal.md -> block
    with fixture_root() as fix:
        write_dev_dir(fix, "sample", {"intake.json": "{}"})
        write_code_file(fix)
        init_git(fix)
        result = gate.run(stop)
        check("vdo_code_missing_journal_block", result["decision"] == "block", result)
    # (b) a CHANGED complete dev dir with evidence -> allow
    with fixture_root() as fix:
        write_dev_dir(fix, "sample", {
            "journal.md": "did work\n",
            "verification.md": "ran command X\nexit 0\n",
            "pr-summary.md": "summary\n"})
        init_git(fix)
        result = gate.run(stop)
        check("vdo_complete_allow", result["decision"] == "allow", result)
    # (b2) implement-stage Stop: code + journal + evidenced verification, NO
    # pr-summary yet (verdict not produced) -> allow. The old full-set demand
    # here was the other half of the intake/implement deadlock.
    with fixture_root() as fix:
        write_dev_dir(fix, "sample", {
            "journal.md": "did work\n",
            "verification.md": "ran command X\nexit 0\n"})
        write_code_file(fix)
        init_git(fix)
        result = gate.run(stop)
        check("vdo_implement_stop_allow", result["decision"] == "allow", result)
    # (c) placeholder marker in a REQUIRED artifact -> block
    with fixture_root() as fix:
        write_dev_dir(fix, "sample", {
            "journal.md": "TODO finish\n",
            "verification.md": "ran command X\nexit 0\n",
            "pr-summary.md": "summary\n"})
        write_code_file(fix)
        init_git(fix)
        result = gate.run(stop)
        check("vdo_placeholder_block", result["decision"] == "block", result)
    # (c2) placeholder in a not-yet-required artifact (early journal notes,
    # no code change) must not brick every intake/plan Stop.
    with fixture_root() as fix:
        write_dev_dir(fix, "sample", {"journal.md": "TODO ask the team\n"})
        init_git(fix)
        result = gate.run(stop)
        check("vdo_early_todo_journal_allow", result["decision"] == "allow", result)
    # (d) nothing changed, no dev dir -> allow (no false block)
    with fixture_root() as fix:
        init_git(fix)
        result = gate.run(stop)
        check("vdo_nothing_allow", result["decision"] == "allow", result)
    # (e) production code changed but no dev dir at all -> block
    with fixture_root() as fix:
        srcdir = os.path.join(fix, "src")
        os.makedirs(srcdir)
        with open(os.path.join(srcdir, "Foo.kt"), "w", encoding="utf-8") as handle:
            handle.write("class Foo\n")
        init_git(fix)
        result = gate.run(stop)
        check("vdo_code_no_dir_block", result["decision"] == "block", result)
    # (f) #15: a STALE (committed, unchanged) dev dir with a TODO must NOT block
    # the current Stop — only dirs in the current change are validated.
    with fixture_root() as fix:
        write_dev_dir(fix, "old-feature", {
            "journal.md": "TODO leftover\n",
            "verification.md": "ran command X\nexit 0\n",
            "pr-summary.md": "summary\n"})
        commit_all(fix)  # committed -> not a working-tree change
        result = gate.run(stop)
        check("vdo_stale_dir_no_block", result["decision"] == "allow", result)
    # (g) code changed + verification.md present but lacks command/exit evidence
    # -> block. The message still claims "passed" here on purpose: it proves the
    # trigger is disk-only (revision 2026-07-05) — a "passed" claim alone unlocks
    # nothing, only the on-disk production-code change obliges the evidence check.
    with fixture_root() as fix:
        write_dev_dir(fix, "sample", {
            "journal.md": "did work\n",
            "verification.md": "looks good\n",   # no command / exit evidence
            "pr-summary.md": "summary\n"})
        write_code_file(fix)
        init_git(fix)
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "all tests passed"})
        check("vdo_code_changed_no_evidence_block", result["decision"] == "block", result)
    # (h) PR review: production code changed + dev dir but verification.md lacks
    # evidence and the message does NOT say "passed" -> must still block. The old
    # "passed"-word-only check was bypassable by avoiding that word; the disk
    # trigger (code_changed) cannot be talked around.
    with fixture_root() as fix:
        srcdir = os.path.join(fix, "src")
        os.makedirs(srcdir)
        with open(os.path.join(srcdir, "Foo.kt"), "w", encoding="utf-8") as handle:
            handle.write("class Foo\n")
        write_dev_dir(fix, "feat", {
            "journal.md": "did work\n",
            "verification.md": "looks good\n",   # no command / exit evidence
            "pr-summary.md": "summary\n"})
        init_git(fix)
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "done"})
        check("vdo_code_change_no_evidence_block", result["decision"] == "block", result)
    # (i) plan-only (no code change) dev dir whose verification.md legitimately
    # states "not executed", neutral message -> must NOT over-block.
    with fixture_root() as fix:
        write_dev_dir(fix, "planonly", {
            "journal.md": "analysis only\n",
            "verification.md": "verification not executed (plan-only)\n",
            "pr-summary.md": "summary\n"})
        init_git(fix)
        result = gate.run({"hook_event_name": "Stop", "last_assistant_message": "planned"})
        check("vdo_planonly_no_overblock", result["decision"] == "allow", result)
    # (j) code changed + verification.md does not exist -> block. Message still
    # claims "passed" on purpose: that claim alone is no longer load-bearing —
    # only the disk-level production-code change triggers the requirement
    # (revision 2026-07-05: message-word heuristic removed, see module docstring).
    with fixture_root() as fix:
        write_dev_dir(fix, "sample", {"journal.md": "did work\n"})
        write_code_file(fix)
        init_git(fix)
        result = gate.run({"hook_event_name": "Stop",
                           "last_assistant_message": "all tests passed"})
        check("vdo_code_changed_missing_verification_block",
              result["decision"] == "block", result)
    # (k) VALID pass-verdict (tree binds the changed file) -> pr-summary.md
    # becomes required: missing -> block, present -> allow.
    def _pass_verdict_fixture(with_summary):
        fixctx = fixture_root()
        fix = fixctx.__enter__()
        write_code_file(fix)
        # hash the ON-DISK bytes (text-mode write may have produced \r\n)
        with open(os.path.join(fix, "src", "Foo.kt"), "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        files = {
            "journal.md": "did work\n",
            "verification.md": "ran command X\nexit 0\n",
            "verdict.json": json.dumps(
                {"result": "pass", "tree": {"src/Foo.kt": digest}})}
        if with_summary:
            files["pr-summary.md"] = "summary\n"
        write_dev_dir(fix, "sample", files)
        init_git(fix)
        return fixctx
    ctx = _pass_verdict_fixture(with_summary=False)
    try:
        result = gate.run(stop)
        check("vdo_pass_verdict_requires_prsummary",
              result["decision"] == "block" and "pr-summary" in result.get("reason", ""),
              result)
    finally:
        ctx.__exit__(None, None, None)
    ctx = _pass_verdict_fixture(with_summary=True)
    try:
        result = gate.run(stop)
        check("vdo_pass_verdict_with_prsummary_allow",
              result["decision"] == "allow", result)
    finally:
        ctx.__exit__(None, None, None)
    # (l) an INVALID pass-verdict (empty tree — the legacy/self-grant shape) must
    # NOT require pr-summary: gate_stage_order refuses to admit it, and requiring
    # it here would recreate the deadlock from the other side.
    with fixture_root() as fix:
        write_dev_dir(fix, "sample", {
            "journal.md": "did work\n",
            "verification.md": "ran command X\nexit 0\n",
            "verdict.json": '{"result": "pass", "tree": {}}'})
        write_code_file(fix)
        init_git(fix)
        result = gate.run(stop)
        check("vdo_invalid_pass_verdict_no_prsummary_required",
              result["decision"] == "allow", result)


def test_cyrillic():
    """Cyrillic-named code is detected with its real UTF-8 path (not git's
    octal-escaped mojibake), and gate CLIs emit valid UTF-8 JSON."""
    lib = load_gate("_lib")
    with fixture_root() as fix:
        srcdir = os.path.join(fix, "src")
        os.makedirs(srcdir)
        with open(os.path.join(srcdir, "Главный.kt"), "w", encoding="utf-8") as handle:
            handle.write("class Main\n")
        init_git(fix)
        changed = lib.changed_code_files()
        # the real path survives (octal mangling would keep .kt but lose the stem)
        check("cyr_real_path", any(p.endswith("Главный.kt") for p in changed), changed)

    # a gate CLI must emit valid UTF-8 JSON for a Russian reason (defect 2)
    gate_path = os.path.join(GATES_DIR, "validate_development_output.py")
    with fixture_root() as fix:
        # code change + partial dev dir -> stage-progressive block, Russian reason
        write_dev_dir(fix, "sample", {"journal.md": "x\n"})
        write_code_file(fix)
        init_git(fix)
        env = dict(os.environ)
        env["GIGACODE_ROOT"] = fix
        proc = subprocess.run(
            [sys.executable, gate_path],
            input=b'{"hook_event_name":"Stop","last_assistant_message":"done"}',
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        text = proc.stdout.decode("utf-8")  # raises if the gate emitted cp1251 bytes
        obj = json.loads(text)
        check("cyr_cli_utf8",
              obj["decision"] == "block" and "development" in obj.get("reason", ""),
              (text, obj))


def test_git_guard_lifecycle():
    """Task 3: the human-only lifecycle tools (apply_quality_gates.py and
    gigacode_install.py) must be blocked for the agent BY SCRIPT NAME through
    wrappers and Windows backslash paths, while the read-only doctor and
    build_module_map stay allowed."""
    gate = load_gate("git_guard")
    check("ggl_apply_block",
          gate.run({"tool_input": {"command": "python scripts/apply_quality_gates.py --confirm"}})["decision"] == "block")
    check("ggl_apply_backslash_block",
          gate.run({"tool_input": {"command": r"py -3 scripts\apply_quality_gates.py --confirm"}})["decision"] == "block")
    check("ggl_install_wrapped_block",
          gate.run({"tool_input": {"command": "bash -c \"python scripts/gigacode_install.py update development /tmp/x\""}})["decision"] == "block")
    check("ggl_install_doctor_block",
          gate.run({"tool_input": {"command": "python scripts/gigacode_install.py doctor development /tmp/x"}})["decision"] == "block")
    # `python -m` runs the identical module via the namespace path (no .py
    # suffix) — must be blocked just like the basename forms.
    check("ggl_apply_mod_block",
          gate.run({"tool_input": {"command": "python -m scripts.apply_quality_gates --confirm"}})["decision"] == "block")
    check("ggl_install_mod_block",
          gate.run({"tool_input": {"command": "python -m scripts.gigacode_install doctor development /tmp/x"}})["decision"] == "block")
    check("ggl_apply_mod_py3_block",
          gate.run({"tool_input": {"command": "python3 -m scripts.apply_quality_gates"}})["decision"] == "block")
    # interpreter switches/flags before `-m` must not bypass the block (live
    # bypass: python -B -m / python -X utf8 -m / py -3 -m)
    check("ggl_apply_mod_B_block",
          gate.run({"tool_input": {"command": "python -B -m scripts.apply_quality_gates --confirm"}})["decision"] == "block")
    check("ggl_install_mod_py3_block",
          gate.run({"tool_input": {"command": "py -3 -m scripts.gigacode_install doctor development /tmp/x"}})["decision"] == "block")
    check("ggl_apply_mod_X_block",
          gate.run({"tool_input": {"command": "python -X utf8 -m scripts.apply_quality_gates"}})["decision"] == "block")
    # Fix wave 3: enumerate-flag scanning was bypassed by spelling variants, so
    # the rule is now a broad token-content match on any python leaf. B1 glued
    # `-m`+module, B1 short-flag cluster, B2 long-option-with-value, I1 the
    # runpy `-c` one-liner, I2 a versioned interpreter basename.
    check("ggl_b1_glued_block",
          gate.run({"tool_input": {"command": "python -mscripts.apply_quality_gates --confirm"}})["decision"] == "block")
    check("ggl_b1_cluster_block",
          gate.run({"tool_input": {"command": "python -Bm scripts.apply_quality_gates --confirm"}})["decision"] == "block")
    check("ggl_b2_longopt_value_block",
          gate.run({"tool_input": {"command": "python --check-hash-based-pycs always -m scripts.apply_quality_gates --confirm"}})["decision"] == "block")
    check("ggl_i1_runpy_block",
          gate.run({"tool_input": {"command": "python -c \"import runpy; runpy.run_module('scripts.apply_quality_gates', run_name='__main__')\""}})["decision"] == "block")
    check("ggl_i2_py312_block",
          gate.run({"tool_input": {"command": "python3.12 -m scripts.apply_quality_gates --confirm"}})["decision"] == "block")
    # Fix wave 4: short-flag clusters ENDING in `m` glue the module onto the
    # final m (CPython getopt) — spaced (-Bm) and glued (-Bm<module>) forms, a
    # bare cwd-relative run, and the gigacode_install module must all block.
    check("ggl_w4_glued_cluster_block",
          gate.run({"tool_input": {"command": "python -Bmscripts.apply_quality_gates --confirm"}})["decision"] == "block")
    check("ggl_w4_bare_cluster_block",
          gate.run({"tool_input": {"command": "cd scripts && python -Bm apply_quality_gates"}})["decision"] == "block")
    check("ggl_w4_install_cluster_block",
          gate.run({"tool_input": {"command": "python -Om scripts.gigacode_install doctor development /tmp/x"}})["decision"] == "block")
    check("ggl_w4_py3_cluster_block",
          gate.run({"tool_input": {"command": "py -3 -Bmscripts.apply_quality_gates"}})["decision"] == "block")
    # read-only module-map stays agent-runnable even with a switch before -m
    check("ggl_module_map_mod_O_allow",
          gate.run({"tool_input": {"command": "python -O -m scripts.build_module_map"}})["decision"] == "allow")
    check("ggl_w4_module_map_cluster_allow",
          gate.run({"tool_input": {"command": "python -Bm scripts.build_module_map"}})["decision"] == "allow")
    check("ggl_w4_module_map_bare_cluster_allow",
          gate.run({"tool_input": {"command": "python -Bm build_module_map"}})["decision"] == "allow")
    # a bare package name (no scripts prefix) is not a -m lifecycle module run
    check("ggl_pip_install_bare_allow",
          gate.run({"tool_input": {"command": "python -m pip install apply_quality_gates"}})["decision"] == "allow")
    # read-only doctor + module-map stay agent-runnable (incl. the -m form)
    check("ggl_doctor_allow",
          gate.run({"tool_input": {"command": "python scripts/gigacode_doctor.py"}})["decision"] == "allow")
    check("ggl_doctor_json_allow",
          gate.run({"tool_input": {"command": "python scripts/gigacode_doctor.py --json"}})["decision"] == "allow")
    check("ggl_module_map_allow",
          gate.run({"tool_input": {"command": "python scripts/build_module_map.py"}})["decision"] == "allow")
    check("ggl_module_map_mod_allow",
          gate.run({"tool_input": {"command": "python -m scripts.build_module_map"}})["decision"] == "allow")


def main():
    test_lib()
    test_context_inject()
    test_context_inject_agents_md()
    test_context_inject_steers()
    test_spec_structure()
    test_lint()
    test_build()
    test_stop_timeout_budget()
    test_clean_code()
    test_existing_code()
    test_flow_integrity()
    test_spec_structure_stop_bug_exemption()
    test_validate_output()
    test_verdict_empty_command()
    test_verdict_empty_command_no_change()
    test_cyrillic()
    test_git_guard_lifecycle()
    print(f"\nAll {PASSED} gate checks passed")


if __name__ == "__main__":
    main()

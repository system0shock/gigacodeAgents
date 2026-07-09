#!/usr/bin/env python3
"""Shared helpers for quality gates.

Each gate imports this module after putting the gates directory on sys.path:

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _lib
"""
import fnmatch
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import time

GATES_DIR = os.path.dirname(os.path.abspath(__file__))


def root():
    """Template repo root, derived from this file's location (not cwd).

    GIGACODE_ROOT overrides for tests."""
    override = os.environ.get("GIGACODE_ROOT")
    if override:
        return override
    return os.path.normpath(os.path.join(GATES_DIR, "..", "..", ".."))


def journal_skip(gate, reason):
    """Skip-with-record: append a skip entry to the decisions journal."""
    path = os.path.join(root(), ".gigacode", "logs", "decisions.jsonl")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(
                {"kind": "skip", "gate": gate, "reason": reason,
                 "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z")},
                ensure_ascii=False) + "\n")
    except OSError:
        pass  # journaling must never change a decision


def load_quality_gates():
    path = os.path.join(root(), ".gigacode", "quality-gates.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def test_config():
    cfg = load_quality_gates().get("test")
    return cfg if isinstance(cfg, dict) else {}


def reactor_modules(test_cfg):
    reactor = test_cfg.get("reactor")
    mods = reactor.get("modules") if isinstance(reactor, dict) else None
    return [m for m in mods if isinstance(m, dict) and m.get("name")
            and m.get("coordinate")] if mods else []


def module_by_name(test_cfg, name):
    for m in reactor_modules(test_cfg):
        if m.get("name") == name:
            return m
    return None


def module_for_path(path, test_cfg):
    norm = path.replace("\\", "/")
    if norm.startswith("./"):
        norm = norm[2:]
    best = None
    for m in reactor_modules(test_cfg):
        prefix = (m.get("path") or "").replace("\\", "/").rstrip("/") + "/"
        if prefix != "/" and norm.startswith(prefix):
            if best is None or len(prefix) > len(best[0]):
                best = (prefix, m)
    return best[1] if best else None


def _passthrough_names(*cfgs):
    names = []
    for cfg in cfgs:
        for n in (cfg.get("env_passthrough") or []):
            if isinstance(n, str) and n not in names:
                names.append(n)
    return names


def build_test_env(test_cfg, module_cfg=None):
    env = dict(os.environ)
    for source in (test_cfg.get("env"), (module_cfg or {}).get("env")):
        if isinstance(source, dict):
            for k, v in source.items():
                if isinstance(k, str) and isinstance(v, str):
                    env[k] = v
    for name in _passthrough_names(test_cfg, module_cfg or {}):
        if name in os.environ:
            env[name] = os.environ[name]
    return env


def injected_env_keys(test_cfg, module_cfg=None):
    keys = set()
    for source in (test_cfg.get("env"), (module_cfg or {}).get("env")):
        if isinstance(source, dict):
            keys.update(k for k, v in source.items()
                        if isinstance(k, str) and isinstance(v, str))
    keys.update(_passthrough_names(test_cfg, module_cfg or {}))
    return sorted(keys)


def _selected_coordinates(changed_paths, test_cfg):
    """Map changed code paths to module coordinates, adding depends_on closure.
    Returns (coordinates, ok). ok=False -> some code path mapped to no module
    (caller falls back to a full run)."""
    names, ok = [], True
    for p in changed_paths:
        m = module_for_path(p, test_cfg)
        if m is None:
            ok = False
        elif m["name"] not in names:
            names.append(m["name"])
    # depends_on closure over the selected set (edges the reactor cannot see)
    frontier = list(names)
    while frontier:
        cur = module_by_name(test_cfg, frontier.pop())
        for dep in (cur.get("depends_on") or []) if cur else []:
            if dep not in names and module_by_name(test_cfg, dep):
                names.append(dep)
                frontier.append(dep)
    coords = [module_by_name(test_cfg, n)["coordinate"] for n in names
              if module_by_name(test_cfg, n)]
    return sorted(set(coords)), ok


def _reactor_command(test_cfg, coordinates):
    reactor = test_cfg.get("reactor") or {}
    tmpl = (reactor.get("command") or "").strip()
    return tmpl.replace("{modules}", ",".join(coordinates)) if tmpl else ""


def resolve_test_selection(changed_paths, override=None):
    test_cfg = test_config()
    full_cmd = (test_cfg.get("command") or "").strip()
    full = {"mode": "full", "coordinates": [], "command": full_cmd or None,
            "cwd": ".", "env": build_test_env(test_cfg), "note": ""}
    if not full_cmd and not test_cfg.get("reactor"):
        return {**full, "mode": "none", "note": "test.command not configured"}
    if override is None:
        override = os.environ.get("GIGACODE_TEST_MODULES")
    reactor = test_cfg.get("reactor")
    reactor_cmd_ok = isinstance(reactor, dict) and (reactor.get("command") or "").strip()
    # explicit override
    if override:
        if override.strip().lower() == "all":
            return {**full, "note": "override=all"}
        if not reactor_cmd_ok:
            return {**full, "note": "override set but no reactor configured -> full"}
        names = [n.strip() for n in override.split(",") if n.strip()]
        coords, dropped = [], []
        for n in names:
            m = module_by_name(test_cfg, n)
            (coords.append(m["coordinate"]) if m else dropped.append(n))
        if dropped:
            journal_skip("resolve_test_selection",
                         "unknown override modules: %s" % ", ".join(dropped))
        if not coords:
            return {**full, "note": "override modules all unknown -> full"}
        coords = sorted(set(coords))
        return {"mode": "reactor", "coordinates": coords,
                "command": _reactor_command(test_cfg, coords), "cwd": ".",
                "env": build_test_env(test_cfg), "note": "override"}
    # path-based dispatch
    if not reactor_cmd_ok:
        return full
    coords, ok = _selected_coordinates(changed_paths, test_cfg)
    if not ok or not coords:
        return {**full, "note": "unmapped code changed -> full run"}
    return {"mode": "reactor", "coordinates": coords,
            "command": _reactor_command(test_cfg, coords), "cwd": ".",
            "env": build_test_env(test_cfg), "note": "affected+dependents"}


def load_router_config():
    """router.config.json as a dict ({} on any trouble) — for gates that need
    router-level knobs (stop_block_budget) without hardcoding defaults twice."""
    path = os.path.join(root(), ".gigacode", "hooks", "router.config.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def file_sha256(path):
    """Hex sha256 of a file's bytes, or None when it cannot be read."""
    try:
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except OSError:
        return None


def _norm_path(value):
    """Normalize a file path: forward slashes, collapse // and /./, resolve ..,
    strip a leading ./  so regex guards cannot be bypassed by case, redundant
    separators, or dot-dot traversal."""
    p = value.replace("\\", "/")
    p = os.path.normpath(p).replace("\\", "/")
    return p[2:] if p.startswith("./") else p


# notebook_path: NotebookEdit names its target there, not under path/file_path —
# without it a NotebookEdit slips past the write gates with no recognized path.
# relative_path: Serena (symbol-level MCP) names its write target there — without
# it a normalized replace_symbol_body/create_text_file has no recognized path.
_PATH_KEYS = ("path", "file_path", "filename", "notebook_path", "relative_path")


def _rel_to_root(path):
    """Make an absolute in-repo path repo-relative so gates can match it against
    repo-relative globs/prefixes (contract scope_globs, quality-gate globs,
    stage write-globs). Some runtimes (e.g. Qwen on Windows) report tool paths
    as absolute; comparing those against relative patterns silently never
    matches. Paths already relative, or outside the repo, are returned
    unchanged."""
    if not path:
        return path
    base = root().replace("\\", "/").rstrip("/")
    if not base:
        return path
    prefix = base + "/"
    if path.startswith(prefix):
        return path[len(prefix):]
    if os.name == "nt" and path.lower().startswith(prefix.lower()):
        return path[len(prefix):]
    return path


def path_from_event(event):
    for key in _PATH_KEYS:
        value = event.get(key)
        if isinstance(value, str):
            return _rel_to_root(_norm_path(value))
    tool_input = event.get("tool_input")
    if isinstance(tool_input, dict):
        for key in _PATH_KEYS:
            value = tool_input.get(key)
            if isinstance(value, str):
                return _rel_to_root(_norm_path(value))
    return ""


def content_from_event(event):
    tool_input = event.get("tool_input")
    if isinstance(tool_input, dict):
        for key in ("content", "new_string", "text"):
            value = tool_input.get(key)
            if isinstance(value, str):
                return value
    return ""


def message_from_event(event):
    for key in ("last_assistant_message", "message", "response"):
        value = event.get(key)
        if isinstance(value, str):
            return value
    return ""


def matches_globs(path, globs):
    # fnmatch '*' crosses directory separators (unlike POSIX glob), so
    # 'src/*.kt' also matches 'src/a/Main.kt'. Use '**/*.kt' for all depths.
    normalized = path.replace("\\", "/")
    if normalized.startswith("./"):
        normalized = normalized[2:]
    for pattern in globs:
        if fnmatch.fnmatch(normalized, pattern):
            return True
        # fnmatch's '*' crosses '/', but '**/*.kt' still demands one slash;
        # also match root-level files against the suffix.
        if pattern.startswith("**/") and fnmatch.fnmatch(normalized, pattern[3:]):
            return True
    return False


def run_command(command, timeout, extra_args=None, cwd=None, env=None):
    """Run a configured command string.

    cwd=None -> repo root; a relative/absolute cwd is resolved UNDER root() and
    a path escaping root() returns (-1, ...). env=None -> inherit os.environ.
    Returns (rc, output_tail). rc -1 = could not run, -2 = timeout."""
    try:
        tokens = shlex.split(command, posix=False)
    except ValueError:
        tokens = command.split()
    # posix=False keeps Windows backslash paths intact but leaves surrounding
    # quotes on tokens; strip them so quoted space-containing args work.
    tokens = [token[1:-1] if len(token) >= 2 and token[0] == token[-1]
              and token[0] in "\"'" else token for token in tokens]
    if not tokens:
        return -1, "empty command"
    name = tokens[0]
    # Detect whether the token is an explicit path (starts with . / \ or contains a
    # path separator, or is absolute).  Only explicit paths are resolved relative to
    # root() — bare names like "gradlew" or "mvnw" are resolved ONLY against the
    # trusted system PATH (shutil.which) so a planted file at the repo root cannot
    # be elevated to an executable inside the gate process.
    is_explicit = (
        name.startswith((".", "/", "\\"))
        or os.path.isabs(name)
        or ("/" in name)
        or ("\\" in name)
    )
    if is_explicit:
        # explicit path: resolve relative to root(), fall back to PATH
        candidate = name if os.path.isabs(name) else os.path.join(root(), name)
        exe = candidate if os.path.exists(candidate) else shutil.which(name)
    else:
        # bare name: ONLY the trusted system PATH — never the repo root
        exe = shutil.which(name)
    if not exe:
        return -1, f"command not found: {name}"
    if cwd is None:
        run_cwd = root()
    else:
        run_cwd = os.path.normpath(os.path.join(root(), cwd))
        base = os.path.normpath(root())
        if run_cwd != base and not run_cwd.startswith(base + os.sep):
            return -1, "cwd escapes repo root"
        if not os.path.isdir(run_cwd):
            return -1, "cwd does not exist: %s" % cwd
    try:
        proc = subprocess.run(
            [exe] + tokens[1:] + list(extra_args or []),
            cwd=run_cwd, env=env, text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return -2, f"timed out after {timeout}s"
    except OSError as exc:
        return -1, str(exc)
    tail = "\n".join(proc.stdout.splitlines()[-30:])
    return proc.returncode, tail


# Ambient git-redirection vars must never re-aim the hook's git at another
# repo: root() is the authoritative work tree. The qwen harness strips these
# for its OWN git spawns but hook subprocesses inherit its raw process env —
# found live 2026-07-05: every hook git call failed rc=128 for a whole stand
# session ("no git repo?" skip spam), silently disarming scope_guard, the
# stage_order Stop-invariant and verdict production.
GIT_ENV_REDIRECTORS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                       "GIT_COMMON_DIR")


def git_env():
    env = dict(os.environ)
    for key in GIT_ENV_REDIRECTORS:
        env.pop(key, None)
    return env


def git_changed_paths():
    """Tracked+untracked changed paths (forward-slash, repo-relative), or [].

    Stop gates derive their trigger from the real working tree here instead of
    the agent's final message, which is attacker-controlled and was the root of
    the red-team "flow theater" bypass: omitting a path from the message used to
    silently unlock every Stop guarantee.

    core.quotepath=false keeps non-ASCII bytes (e.g. Cyrillic filenames) literal
    instead of octal-escaping them inside quotes, so the returned paths are
    real, usable paths rather than `\\320\\242...`-style mojibake."""
    try:
        proc = subprocess.run(
            ["git", "-c", "core.quotepath=false", "status", "--porcelain",
             "--untracked-files=all"],
            cwd=root(), env=git_env(), text=True, encoding="utf-8",
            errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        journal_skip("git_changed_paths", f"git status could not run: {exc}")
        return []
    if proc.returncode != 0:
        # not a git repository (or a git error): the working-tree Stop guarantees
        # cannot fire — make "no repo => no enforcement" visible, not silent,
        # and carry git's own words so the journal names the real cause.
        detail = " ".join(proc.stderr.split())[:200] if proc.stderr else ""
        journal_skip("git_changed_paths",
                     "git status rc=%d%s" % (proc.returncode,
                                             (": " + detail) if detail else ""))
        return []
    paths = []
    for line in proc.stdout.splitlines():
        # porcelain v1: 2 status chars + 1 space, then the path
        entry = line[3:].strip().strip('"')
        if " -> " in entry:  # rename: keep the destination
            entry = entry.split(" -> ", 1)[1].strip().strip('"')
        if entry:
            paths.append(entry.replace("\\", "/"))
    return paths


# Production-code suffixes whose change should engage the development flow.
# Broad on purpose (red-team #13: a narrow list let whole languages ship with
# every Stop gate green). Markup/data/config (.md/.json/.yaml/.xml) is excluded
# so routine config edits do not force the full flow; enforcement/spec/doc trees
# are excluded by prefix in changed_code_files.
CODE_SUFFIXES = (
    ".kt", ".kts", ".java", ".scala", ".groovy", ".gradle",
    ".py", ".rb", ".php",
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte",
    ".go", ".rs", ".cs",
    ".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".m", ".mm", ".swift",
    ".sh", ".bash", ".ps1", ".sql", ".tf",
)


def changed_code_files():
    """Changed production-code files: code suffix, outside openspec/ docs/
    .gigacode/ (those are spec/doc/enforcement edits, not shipped product code)."""
    return [p for p in git_changed_paths()
            if p.endswith(CODE_SUFFIXES)
            and not p.startswith(("openspec/", "docs/", ".gigacode/"))]


def code_tree():
    """{repo-rel path: sha256|"absent"} over changed_code_files(). The verdict
    stores this map; the verdict_pass predicate re-hashes the STORED paths only
    (pure file reads, no git) so projection/observer stay read-only. Residual:
    a file changed after the verdict that was not in the map escapes the
    predicate until the next Stop re-produces the verdict."""
    tree = {}
    for p in changed_code_files():
        tree[p] = file_sha256(os.path.join(root(), *p.split("/"))) or "absent"
    return tree


def stdin_event():
    """CLI entry helper: parse the hook event from stdin (BOM-safe)."""
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", errors="replace"))
    except json.JSONDecodeError:
        return None
    return event if isinstance(event, dict) else None


def emit(result):
    """CLI exit helper: print a decision dict as one UTF-8 JSON line.

    Reconfigures stdout to UTF-8 so Russian reason strings (and chars like U+2717
    in openspec output) survive a non-UTF-8 Windows console codepage when a gate
    is run standalone (`echo ... | python gate.py`, the smoke-check pipes, any
    direct consumer). The router reconfigures its own stdout; this covers the
    gate CLIs the router never reaches."""
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, OSError):
            pass
    print(json.dumps(result, ensure_ascii=False))

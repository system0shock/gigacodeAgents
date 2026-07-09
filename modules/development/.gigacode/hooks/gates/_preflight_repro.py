#!/usr/bin/env python3
"""--repro mode for test_preflight: run a slug's declared failing test through
the same path gate_repro uses, and classify the outcome — WITHOUT writing the
machine-owned repro.json. Diagnostic only."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib
import gate_repro

CEILING = 620


def repro(args):
    slug = args.repro
    data, exists = gate_repro._load_request(slug)
    if not exists:
        print("MISCONFIG: docs/development/%s/repro-request.json absent" % slug)
        return 2
    req, error_note = gate_repro._validate(slug, data)
    if error_note:
        print("MISCONFIG: %s" % error_note)
        return 2
    test_cfg = _lib.test_config()
    module_cfg = (_lib.module_by_name(test_cfg, req["module"])
                  if req.get("module") else None)
    coordinate = module_cfg["coordinate"] if module_cfg else ""
    cwd = module_cfg.get("path") if module_cfg and module_cfg.get("path") else None
    tmpl = (test_cfg.get("single_command") or "").strip()
    if not tmpl:
        print("MISCONFIG: test.single_command not configured")
        return 2
    cmd = tmpl.replace("{module}", coordinate).replace("{test_id}", req["test_id"])
    print("module: %s (%s)" % (req.get("module"), coordinate or "(none)"))
    print("cwd: %s" % (cwd or "."))
    print("env keys: %s" % (", ".join(
        _lib.injected_env_keys(test_cfg, module_cfg)) or "(none)"))
    print("command: %s" % cmd)
    if args.dry_run:
        return 0
    env = _lib.build_test_env(test_cfg, module_cfg)
    timeout = test_cfg.get("timeout_seconds", 600)
    timeout = min(int(timeout) if isinstance(timeout, (int, float)) else 600, CEILING)
    rc, tail = _lib.run_command(cmd, timeout, cwd=cwd, env=env)
    label = ("would-be-red" if rc > 0 else "not-red" if rc == 0 else "error")
    print("exit: %s -> %s" % (rc, label))
    print(tail)
    # would-be-red is the GOOD outcome for a repro; exit 0 so a human/agent
    # loop treats "the test fails as intended" as success.
    return 0 if rc > 0 else 1

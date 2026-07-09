#!/usr/bin/env python3
"""Runtime preflight for the configured test setup. READ-ONLY: it exercises the
exact resolver + run_command path the gates use, but writes NOTHING machine-owned
(no verdict.json / repro.json). Lets a human confirm module/env/cwd — especially
for remote machines — before the Stop-gate verdict depends on it.

    python .gigacode/hooks/gates/test_preflight.py [--suite] [--all|--modules a,b]
                                                    [--changed] [--dry-run]
Exit 0 = ok / dry-run; non-zero = a run failed or the config is unusable."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib

CEILING = 620


def _emit_env(keys):
    print("env keys: %s" % (", ".join(keys) if keys else "(none)"))


def suite(args):
    override = "all" if args.all else (args.modules or None)
    changed = _lib.git_changed_paths() if (args.changed or not override) else []
    selection = _lib.resolve_test_selection(changed, override=override)
    if selection["mode"] == "none" or not selection["command"]:
        print("MISCONFIG: no test.command/reactor configured")
        return 2
    print("mode: %s" % selection["mode"])
    print("coordinates: %s" % (", ".join(selection["coordinates"]) or "(full)"))
    print("cwd: %s" % selection["cwd"])
    _emit_env(_lib.injected_env_keys(_lib.test_config()))
    print("command: %s" % selection["command"])
    if args.dry_run:
        return 0
    timeout = _lib.test_config().get("timeout_seconds", 600)
    timeout = min(int(timeout) if isinstance(timeout, (int, float)) else 600, CEILING)
    rc, tail = _lib.run_command(selection["command"], timeout,
                                cwd=selection["cwd"], env=selection["env"])
    print("exit: %s" % rc)
    print(tail)
    return 0 if rc == 0 else 1


def build_parser():
    p = argparse.ArgumentParser()
    p.add_argument("--suite", action="store_true")
    p.add_argument("--repro", metavar="SLUG")  # implemented in Task 7
    p.add_argument("--all", action="store_true")
    p.add_argument("--modules")
    p.add_argument("--changed", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.repro:
        from _preflight_repro import repro  # Task 7
        return repro(args)
    return suite(args)


if __name__ == "__main__":
    sys.exit(main())

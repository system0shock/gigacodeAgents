#!/usr/bin/env python3
"""Maintainer guard: committed module baselines must stay Serena-free.

The per-module smoke scripts run ``test_serena_profile.py`` with
``--allow-enabled-profile``, because a copied module may legitimately have
Serena enabled by the user. That flag skips ``test_baseline_has_no_serena_bootstrap``,
so the smoke scripts can no longer catch a Serena-enabled baseline that was
committed by mistake. This root guard is the only check that fails in that
case: it runs each module's profile contract WITHOUT the flag, enforcing that
the committed ``.gigacode/settings.json`` is Serena-free.

Run from the repository root::

    python scripts/check_serena_baselines.py
"""
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MODULES = ("development", "analytics")


def main(argv=None):
    failures = 0
    for module in MODULES:
        script = REPO_ROOT / "modules" / module / "scripts" / "test_serena_profile.py"
        if not script.exists():
            print(f"SKIP {module}: {script} not found", file=sys.stderr)
            continue
        print(f"== {module} Serena-free baseline guard ==")
        result = subprocess.run([sys.executable, str(script)], cwd=str(script.parent))
        if result.returncode != 0:
            print(f"FAIL {module}: committed baseline is not Serena-free", file=sys.stderr)
            failures += 1
    if failures:
        print(f"\n{failures} module(s) violated the Serena-free baseline guard", file=sys.stderr)
        return 1
    print("\nAll module baselines are Serena-free")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

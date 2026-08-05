#!/usr/bin/env python3
"""Lock the shipped quality-gates profile (WI-1). The gates treat an empty
command as silent-allow, so an accidental revert to "" would disable lint/build
enforcement without any signal. This guards against that regression.

Run from the repo root:  python scripts/test_quality_gates.py"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASSED = 0


def check(name, condition, detail=""):
    global PASSED
    if not condition:
        raise SystemExit(f"FAIL {name}: {detail}")
    PASSED += 1
    print(f"ok: {name}")


def main():
    with open(os.path.join(ROOT, ".gigacode", "quality-gates.json"),
              encoding="utf-8") as handle:
        qg = json.load(handle)
    for section in ("lint", "build", "test"):
        cfg = qg.get(section)
        check(f"{section}_section_present", isinstance(cfg, dict), cfg)
        check(f"{section}_command_nonempty",
              bool((cfg.get("command") or "").strip()), section)
    check("lint_applies_to_code",
          any(g.endswith((".kt", ".java")) for g in qg["lint"].get("applies_to", [])),
          qg["lint"].get("applies_to"))

    # Optional module/env-aware fields (WI-module-env-aware-testing): when
    # present, must be well-formed. Not required -- backward compat with a
    # flat single-command config.
    test = qg["test"]
    reactor = test.get("reactor")
    if reactor is not None:
        check("reactor_command_has_modules_token",
              "{modules}" in (reactor.get("command") or ""), reactor.get("command"))
        for m in reactor.get("modules", []):
            check("module_has_name_coord_path",
                  all(m.get(k) for k in ("name", "coordinate", "path")), m)
    if test.get("single_command"):
        check("single_command_has_tokens",
              "{test_id}" in test["single_command"], test["single_command"])

    print(f"\nAll {PASSED} quality-gates checks passed")


if __name__ == "__main__":
    main()

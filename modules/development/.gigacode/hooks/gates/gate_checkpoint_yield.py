#!/usr/bin/env python3
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _stage


def checkpoint_for_slug(slug, doc):
    _stage.validate_slug(slug)
    cfg = _stage.cfg_from_doc(doc)
    stages = [s for s in sorted(doc.get("stages", []),
                                key=lambda x: x.get("order", 0))
              if _stage.stage_applies(s, slug)]
    evaluated = []
    for stage in stages:
        _stage.validate_stage(stage.get("id"))
        outcomes = []
        for pred in _stage.stage_entry_requires(stage, slug):
            if pred.get("type") == "approval":
                _stage.validate_stage(pred.get("stage"))
            ok, label = _stage.predicate_holds(pred, slug, cfg)
            outcomes.append((pred, ok, label))
        evaluated.append((stage, outcomes))

    enterable_orders = [s.get("order", 0) for s, outcomes in evaluated
                        if all(ok for _, ok, _ in outcomes)]
    current_order = max(enterable_orders) if enterable_orders else -1

    for next_stage, outcomes in evaluated:
        if next_stage.get("order", 0) <= current_order:
            continue
        unmet = [(pred, label) for pred, ok, label in outcomes if not ok]
        if not unmet:
            continue
        approvals = [(pred, label) for pred, label in unmet
                     if pred.get("type") == "approval"]
        nonhuman = [(pred, label) for pred, label in unmet
                    if pred.get("type") != "approval"]
        if not approvals or nonhuman:
            return []
        records = []
        for pred, label in approvals:
            approval_stage = pred.get("stage", "")
            readiness = _stage.approval_readiness(approval_stage, slug, doc)
            if not readiness["ready"]:
                return []
            records.append({
                "slug": slug,
                "approval_stage": approval_stage,
                "next_stage": next_stage.get("id"),
                "unmet": [label],
                "command": _stage.confirm_command(approval_stage, slug),
            })
        return records
    return []


def run(event):
    if event.get("hook_event_name") != "Stop":
        return {"decision": "allow"}
    doc = _stage.load_doc()
    checkpoints = []
    slugs = list(_stage.active_slugs())
    for slug in slugs:
        _stage.validate_slug(slug)
    for slug in sorted(slugs):
        checkpoints.extend(checkpoint_for_slug(slug, doc))
    checkpoints.sort(key=lambda item: (item["slug"], item["approval_stage"],
                                       item["next_stage"] or ""))
    if not checkpoints:
        return {"decision": "allow"}
    return {"decision": "allow", "terminal_yield": True,
            "flow_status": "waiting_for_human",
            "checkpoints": checkpoints}

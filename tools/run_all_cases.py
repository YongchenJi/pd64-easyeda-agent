#!/usr/bin/env python3
"""
run_all_cases.py — Single-shot end-to-end runner for all 3 Competition Test Cases + PCB Build + 5-Gate Audit.
Reuses existing project UUIDs when passed via CLI args so re-runs stay clean and idempotent.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "cases"))

from lceda_cli import LcedaCli
from sch_builder import (
    create_project_with_pages,
    finalize_and_check_schematic,
    load_catalog,
    populate_schematic_page,
)
from tc2_asymmetric_power_tree import build_power_tree_components
from tc3_pd64_full_board import build_pd64_schematic
from pcb_builder import build_pd64_pcb
from easyeda_pcb_audit import run_pcb_audit


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tc2-uuid", default=None)
    ap.add_argument("--tc3-uuid", default=None)
    args = ap.parse_args()

    cli = LcedaCli()
    cat = load_catalog()
    doc = cli.doctor()
    print("DOCTOR:", doc)
    if not doc.get("connected"):
        print("ERROR: JLCEDA Pro desktop client not connected.")
        return 1

    # --- TC2: 5-Rail Asymmetric Low-Noise Power Tree ---
    print("\n=== [1/4] Building TC2: 5-Rail Asymmetric Power Tree ===")
    p2 = create_project_with_pages(
        cli,
        friendly_name="TC2_Asymmetric_PowerTree_v1",
        description="Competition Test Case 2: 5-Rail Asymmetric Low-Noise Power Tree + ADR4525 + V_BIAS_MID via JLCEDA Pro CLI",
        page_names=["01_Power_Ref_Bias"],
        existing_project_uuid=args.tc2_uuid,
    )
    actual_p2_name = p2["pages"][0]["name"]
    r2 = populate_schematic_page(cli, p2["projectUuid"], p2["schematicName"], actual_p2_name, build_power_tree_components(), cat)
    c2 = finalize_and_check_schematic(cli, p2["projectUuid"])
    rep2 = {"project": p2, "population": r2, "verification": c2}
    (ROOT / "audits" / "tc2_report.json").write_text(json.dumps(rep2, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"TC2 DONE: page={actual_p2_name}, placed={r2['placed']}, wires={r2['wires']}, errs={len(r2['errors'])}, drc={c2.get('drc')}")

    # --- TC3: Full 64-Channel Optical PD Array Board (6-Sheet Schematic) ---
    print("\n=== [2/4] Building TC3: PD64_EasyEDA_Rev1 (6-Sheet Schematic, ~486 Components) ===")
    rep3_sch = build_pd64_schematic(cli, existing_project_uuid=args.tc3_uuid)
    print("TC3 SCH SUMMARY:", json.dumps(rep3_sch["summary"], ensure_ascii=False))

    # --- TC3 PCB: Import Schematic -> 116x116mm Outline + 4xM6 Holes + Deterministic Placement + Pin-1 Dots ---
    print("\n=== [3/4] Building TC3 PCB: Import + 116x116mm Outline + M6 Holes + 0->1 Placement + Pin-1 Dots ===")
    proj3 = rep3_sch["project"]
    rep3_pcb = build_pd64_pcb(cli, proj3["projectUuid"], proj3["pcbUuid"])
    (ROOT / "audits" / "tc3_pd64_pcb_build.json").write_text(json.dumps(rep3_pcb, ensure_ascii=False, indent=2), encoding="utf-8")
    print("TC3 PCB BUILD:", json.dumps(rep3_pcb, ensure_ascii=False))

    # --- TC3 Audit: Run 5-Gate Programmatic PCB Audit ---
    print("\n=== [4/4] Running 5-Gate Programmatic PCB Audit ===")
    audit3 = run_pcb_audit(cli, ROOT / "audits" / "tc3_pd64_pcb_audit.json")
    print("TC3 PCB AUDIT:", json.dumps(audit3, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

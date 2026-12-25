#!/usr/bin/env python3
"""
run_tc3_complete.py — Single-shot runner for TC3 (PD64_EasyEDA_Rev1):
  1. Populate all 6 schematic sheets (486 components, 100% LCSC official library UUIDs)
  2. Schematic consistency barrier + DRC
  3. PCB importChanges + 116x116mm outline + 4xM6 holes + deterministic 0->1 placement + external Pin-1 dots + Save
  4. Full 5-Gate Programmatic PCB Audit
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "cases"))

from lceda_cli import LcedaCli
from tc3_pd64_full_board import build_pd64_schematic
from pcb_builder import build_pd64_pcb
from easyeda_pcb_audit import run_pcb_audit


def main() -> int:
    cli = LcedaCli()
    print("=== [1/3] Building PD64_EasyEDA_Rev1 6-Sheet Schematic (reusing bb04aace9ec64b5a8f8ceba3a80793b3) ===")
    rep3_sch = build_pd64_schematic(cli, existing_project_uuid="bb04aace9ec64b5a8f8ceba3a80793b3")
    print("TC3 SCH SUMMARY:", json.dumps(rep3_sch["summary"], ensure_ascii=False))

    print("\n=== [2/3] Building PD64_EasyEDA_Rev1 PCB (Import + 116x116mm + M6 + 486-Part Placement + Pin-1 Dots) ===")
    proj3 = rep3_sch["project"]
    rep3_pcb = build_pd64_pcb(cli, proj3["projectUuid"], proj3["pcbUuid"])
    (ROOT / "audits" / "tc3_pd64_pcb_build.json").write_text(json.dumps(rep3_pcb, ensure_ascii=False, indent=2), encoding="utf-8")
    print("TC3 PCB BUILD:", json.dumps(rep3_pcb, ensure_ascii=False))

    print("\n=== [3/3] Running 5-Gate Programmatic PCB Audit ===")
    audit3 = run_pcb_audit(cli, ROOT / "audits" / "tc3_pd64_pcb_audit.json")
    print("TC3 PCB AUDIT:", json.dumps(audit3, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

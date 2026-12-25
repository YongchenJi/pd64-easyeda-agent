#!/usr/bin/env python3
"""Finalize PD64_EasyEDA_Rev1 6-Layer PCB (chunked <30s invokes) + 5-Gate Audit."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from lceda_cli import LcedaCli
from pcb_builder import finalize_pd64_pcb_chunked
from easyeda_pcb_audit import run_pcb_audit


def main() -> int:
    cli = LcedaCli()
    sch_rep = json.loads((ROOT / "audits" / "tc3_pd64_schematic_report.json").read_text(encoding="utf-8"))
    proj_uuid = sch_rep["project"]["projectUuid"]
    pcb_uuid = sch_rep["project"]["pcbUuid"]

    print("=== [1/2] Finalizing PD64_EasyEDA_Rev1 6-Layer PCB (Chunked) ===", flush=True)
    rep_pcb = finalize_pd64_pcb_chunked(cli, proj_uuid, pcb_uuid)
    (ROOT / "audits" / "tc3_pd64_pcb_build.json").write_text(
        json.dumps(rep_pcb, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print("PCB FINALIZE:", json.dumps(rep_pcb, indent=2, ensure_ascii=False), flush=True)

    print("\n=== [2/2] Running 5-Gate Programmatic PCB Audit ===", flush=True)
    rep_audit = run_pcb_audit(cli, ROOT / "audits" / "tc3_pd64_pcb_audit.json")
    (ROOT / "audits" / "tc3_pd64_pcb_audit.json").write_text(
        json.dumps(rep_audit, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print("AUDIT COUNTS:", json.dumps(rep_audit.get("counts"), indent=2), flush=True)
    drc = rep_audit.get("gates", {}).get("GATE-DRC", {}).get("result", [])
    print("DRC SUMMARY:", [(c.get("name"), c.get("count")) for c in drc], flush=True)
    print("GATE-PAD-CLR:", rep_audit.get("gates", {}).get("GATE-PAD-CLR"), flush=True)
    print("GATE-ANGLE-01:", rep_audit.get("gates", {}).get("GATE-ANGLE-01"), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

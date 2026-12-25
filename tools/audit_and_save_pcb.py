#!/usr/bin/env python3
"""Rebuild pours, save PD64_EasyEDA_Rev1 PCB, and run 5-Gate Programmatic PCB Audit."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from lceda_cli import LcedaCli
from easyeda_pcb_audit import run_pcb_audit


def main() -> int:
    cli = LcedaCli()
    sch_rep = json.loads((ROOT / "audits" / "tc3_pd64_schematic_report.json").read_text(encoding="utf-8"))
    pcb_uuid = sch_rep["project"]["pcbUuid"]

    save_res = cli.invoke(f"""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    await eda.dmt_EditorControl.openDocument({json.dumps(pcb_uuid)}).catch(() => null);
    await sleep(1500);
    let rebuilt = false;
    try {{
      if (eda.pcb_PrimitivePour && eda.pcb_PrimitivePour.rebuildAll) {{
        await eda.pcb_PrimitivePour.rebuildAll();
        rebuilt = true;
      }}
    }} catch (e) {{}}
    const saved = await eda.pcb_Document.save().catch(e => ({{ error: String(e) }}));
    await eda.pcb_Document.zoomToBoardOutline().catch(() => null);
    return {{ pcbUuid: {json.dumps(pcb_uuid)}, rebuilt, saved }};
    """, timeout=45)

    rep_audit = run_pcb_audit(cli, ROOT / "audits" / "tc3_pd64_pcb_audit.json")
    summary = {
        "save": save_res,
        "counts": rep_audit.get("counts"),
        "drcSummary": [
            {"name": c.get("name"), "count": c.get("count")}
            for c in rep_audit.get("gates", {}).get("GATE-DRC", {}).get("result", [])
        ],
        "gatePadClr": rep_audit.get("gates", {}).get("GATE-PAD-CLR"),
        "gateAngle01": rep_audit.get("gates", {}).get("GATE-ANGLE-01"),
    }
    (ROOT / "audits" / "tc3_pd64_pcb_build.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

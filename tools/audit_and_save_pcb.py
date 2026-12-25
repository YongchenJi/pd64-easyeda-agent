#!/usr/bin/env python3
"""Rebuild all copper pours, save PD64_EasyEDA_Rev1 PCB, and run 5-Gate Programmatic PCB Audit."""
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

    save_res = cli.invoke("""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    const pcbs = await eda.dmt_Pcb.getAllPcbsInfo().catch(() => []);
    const pcbUuid = (pcbs && pcbs[0]) ? pcbs[0].uuid : null;
    if (pcbUuid) {
      const tab = await eda.dmt_EditorControl.openDocument(pcbUuid).catch(() => null);
      if (tab) await eda.dmt_EditorControl.waitForDocumentReady(tab, 15000).catch(() => null);
      await sleep(800);
    }
    let rebuiltCount = 0;
    let rebuildErr = null;
    try {
      if (eda.pcb_PrimitivePour && eda.pcb_PrimitivePour.rebuildAllCopperRegions) {
        const poured = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
        rebuiltCount = Array.isArray(poured) ? poured.length : (poured ? 1 : 0);
      }
    } catch (e) {
      rebuildErr = String(e);
    }
    const saved = await eda.pcb_Document.save().catch(e => ({ error: String(e) }));
    await eda.pcb_Document.zoomToBoardOutline().catch(() => null);
    return { pcbUuid, rebuiltCount, rebuildErr, saved };
    """, timeout=55)

    rep_audit = run_pcb_audit(cli, ROOT / "audits" / "tc3_pd64_pcb_audit.json")
    drc_raw = rep_audit.get("gates", {}).get("GATE-DRC", {}).get("result", [])
    drc_summary = (
        [{"name": c.get("name"), "count": c.get("count")} for c in drc_raw]
        if isinstance(drc_raw, list)
        else drc_raw
    )
    summary = {
        "layoutMode": "analog_tight_4x4_routed_poured_stars_chamfered",
        "save": save_res,
        "counts": rep_audit.get("counts"),
        "drcSummary": drc_summary,
        "gateDrc": {
            "pass": rep_audit.get("gates", {}).get("GATE-DRC", {}).get("pass"),
            "total_errors": rep_audit.get("gates", {}).get("GATE-DRC", {}).get("total_errors"),
        },
        "gatePadClr": rep_audit.get("gates", {}).get("GATE-PAD-CLR"),
        "gateAngle01": rep_audit.get("gates", {}).get("GATE-ANGLE-01"),
        "gatePin1Dot": rep_audit.get("gates", {}).get("GATE-PIN1-DOT"),
    }
    (ROOT / "audits" / "tc3_pd64_pcb_build.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Rebuild all copper pours, execute save->reload->fresh readback on PD64_EasyEDA_Rev1 PCB,
and run the complete 11-Gate Programmatic PCB Audit."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from lceda_cli import LcedaCli
from easyeda_pcb_audit import run_pcb_audit


def main() -> int:
    cli = LcedaCli(timeout=180)

    save_res = cli.invoke(r"""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    const proj = await eda.dmt_Project.getCurrentProjectInfo().catch(() => null);
    const pcbs = await eda.dmt_Pcb.getAllPcbsInfo().catch(() => []);
    const pcbUuid = (pcbs && pcbs[0]) ? pcbs[0].uuid : null;
    if (pcbUuid) {
      const tab = await eda.dmt_EditorControl.openDocument(pcbUuid).catch(() => null);
      if (tab) await eda.dmt_EditorControl.waitForDocumentReady(tab, 15000).catch(() => null);
      await sleep(600);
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

    // Mandatory save -> reload -> fresh readback barrier
    let reloaded = false;
    if (saved === true && pcbUuid) {
      const tab1 = await eda.dmt_EditorControl.openDocument(pcbUuid).catch(() => null);
      if (tab1) {
        await eda.dmt_EditorControl.closeDocument(tab1).catch(() => null);
        await sleep(500);
      }
      const tab2 = await eda.dmt_EditorControl.openDocument(pcbUuid).catch(() => null);
      if (tab2) {
        await eda.dmt_EditorControl.waitForDocumentReady(tab2, 20000).catch(() => null);
        await sleep(700);
        reloaded = true;
      }
    }
    await eda.pcb_Document.zoomToBoardOutline().catch(() => null);
    return {
      projectUuid: proj?.uuid || null,
      projectName: proj?.friendlyName || proj?.name || null,
      pcbUuid,
      rebuiltCount,
      rebuildErr,
      saved,
      reloaded,
    };
    """, timeout=120)

    rep_audit = run_pcb_audit(cli, ROOT / "audits" / "tc3_pd64_pcb_audit.json")
    gates = rep_audit.get("gates", {})
    drc_raw = gates.get("GATE-DRC", {}).get("result", [])
    drc_summary = (
        [{"name": c.get("name"), "count": c.get("count")} for c in drc_raw]
        if isinstance(drc_raw, list)
        else drc_raw
    )
    summary = {
        "schema_version": rep_audit.get("schema_version"),
        "layoutMode": "analog_tight_4x4_6l_round3_weak_light_tia_signoff",
        "tiaAuditEnabled": rep_audit.get("tia_audit_enabled"),
        "allPass": rep_audit.get("all_pass"),
        "gatesPassed": rep_audit.get("gates_passed"),
        "gatesTotal": rep_audit.get("gates_total"),
        "save": save_res,
        "counts": rep_audit.get("counts"),
        "drcSummary": drc_summary,
        "gateDrc": {
            "pass": gates.get("GATE-DRC", {}).get("pass"),
            "total_errors": gates.get("GATE-DRC", {}).get("total_errors"),
            "ratlines": gates.get("GATE-DRC", {}).get("ratlines"),
        },
        "gatePadClr": gates.get("GATE-PAD-CLR"),
        "gateNetExist": gates.get("GATE-NET-EXIST"),
        "gateAngle01": gates.get("GATE-ANGLE-01"),
        "gateLoop01": gates.get("GATE-LOOP-01"),
        "gatePlane01": gates.get("GATE-PLANE-01"),
        "gatePwrVia01": gates.get("GATE-PWRVIA-01"),
        "gateVia01": gates.get("GATE-VIA-01"),
        "gateDetour01": gates.get("GATE-DETOUR-01"),
        "gateBroadside01": gates.get("GATE-BROADSIDE-01"),
        "gatePin1Dot": gates.get("GATE-PIN1-DOT"),
        "gateTiaSum": gates.get("GATE-TIA-SUM"),
        "gateTiaGuard": gates.get("GATE-TIA-GUARD"),
        "gateTiaKeepout": gates.get("GATE-TIA-KEEPOUT"),
    }
    (ROOT / "audits" / "tc3_pd64_pcb_build.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
    return 0 if rep_audit.get("all_pass") else 1


if __name__ == "__main__":
    raise SystemExit(main())

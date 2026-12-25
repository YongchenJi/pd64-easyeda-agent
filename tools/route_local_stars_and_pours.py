#!/usr/bin/env python3
"""
route_local_stars_and_pours.py — Reproducible JLCEDA Pro CLI finisher for PD64_EasyEDA_Rev1:
  1. Sets JLCPCB 6-layer free via-in-pad DRC via rule (0.20 mm drill / 0.35 mm OD).
  2. Deduplicates stacked 8/14 mil vias and removes any via colliding with other-net pads.
  3. Recreates all 9 solid copper pours with verified schematic net names:
       - Top LDO thermal copper islands (priority 1..5):
           VDD_TIA_2V80, VSS_TIA_N2V10, VDD_BUF_2V74, VDD_3V3_ADC, VDD_1V8_ADC
       - Full-board AGND planes (TOP, BOTTOM, INNER_1, INNER_3)
  4. Rebuilds all 9 copper regions via `eda.pcb_PrimitivePour.rebuildAllCopperRegions()`,
     saves, and runs the 5-gate programmatic PCB audit.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from lceda_cli import LcedaCli
from pcb_builder import mm
from easyeda_pcb_audit import run_pcb_audit


def rect_poly(x_mm: float, y_mm_top: float, w_mm: float, h_mm: float) -> list:
    x_left = mm(x_mm - w_mm / 2.0)
    y_top = mm(116.0 - (y_mm_top - h_mm / 2.0))
    return ["R", x_left, y_top, mm(w_mm), mm(h_mm), 0, 0]


def main() -> int:
    cli = LcedaCli()

    # Verified schematic power net names for all 5 LDOs + 4 full-board AGND planes
    thermal_pours = [
        ("TH_LDO_P_OUT", "VDD_TIA_2V80", "TOP", 46.5, 97.5, 11.0, 9.0, 1),
        ("TH_LDO_N_OUT", "VSS_TIA_N2V10", "TOP", 69.5, 97.5, 11.0, 9.0, 2),
        ("TH_LDO_4V0_OUT", "VDD_BUF_2V74", "TOP", 52.0, 84.5, 10.0, 8.0, 3),
        ("TH_LDO_3V3_OUT", "VDD_3V3_ADC", "TOP", 37.5, 84.5, 9.0, 7.0, 4),
        ("TH_LDO_1V8_OUT", "VDD_1V8_ADC", "TOP", 82.0, 24.5, 9.0, 7.0, 5),
        ("AGND_TOP", "AGND", "TOP", 58.0, 58.0, 114.4, 114.4, 10),
        ("AGND_BOT", "AGND", "BOTTOM", 58.0, 58.0, 114.4, 114.4, 10),
        ("AGND_IN1", "AGND", "INNER_1", 58.0, 58.0, 114.4, 114.4, 1),
        ("AGND_IN3", "AGND", "INNER_3", 58.0, 58.0, 114.4, 114.4, 1),
    ]
    pour_specs = [
        {"name": n, "net": net, "layerKey": lk, "poly": rect_poly(x, y, w, h), "priority": pri}
        for (n, net, lk, x, y, w, h, pri) in thermal_pours
    ]

    print("=== [1/3] Applying JLCPCB 6L 0.20/0.35mm Via Rule, Deduplicating Vias & Creating 9 Verified Pours ===", flush=True)
    res_build = cli.invoke(f"""
    const L = {{
      TOP: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.TOP) ? EPCB_LayerId.TOP : 1,
      BOTTOM: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.BOTTOM) ? EPCB_LayerId.BOTTOM : 2,
      INNER_1: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_1) ? EPCB_LayerId.INNER_1 : 15,
      INNER_2: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_2) ? EPCB_LayerId.INNER_2 : 16,
      INNER_3: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_3) ? EPCB_LayerId.INNER_3 : 17,
      INNER_4: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_4) ? EPCB_LayerId.INNER_4 : 18,
    }};

    // 1. Update active DRC Via Size rule to JLCPCB 6L free via-in-pad (0.20 / 0.35 mm)
    let viaRuleUpdated = false;
    const currRule = await eda.pcb_Drc.getCurrentRuleConfiguration();
    if (currRule && currRule.config && currRule.config.Physics && currRule.config.Physics["Via Size"]) {{
      const cfg = JSON.parse(JSON.stringify(currRule.config));
      cfg.Physics["Via Size"].viaSize.form.viaInnerdiameterMin = 0.20;
      cfg.Physics["Via Size"].viaSize.form.viaOuterdiameterMin = 0.35;
      viaRuleUpdated = await eda.pcb_Drc.overwriteCurrentRuleConfiguration(cfg);
    }}

    // 2. Deduplicate stacked vias and remove any via colliding with other-net pads
    const allVias = (await eda.pcb_PrimitiveVia.getAll()) || [];
    const allPads = (await eda.pcb_PrimitivePad.getAll()) || [];
    const padCoords = allPads.map(p => ({{
      net: String(p.getState_Net ? p.getState_Net() : (p.net || "")),
      x: p.getState_X ? p.getState_X() : p.x,
      y: p.getState_Y ? p.getState_Y() : p.y,
      pad: p.getState_Pad ? p.getState_Pad() : ["RECT", 20, 20],
      rot: p.getState_Rotation ? p.getState_Rotation() : 0,
    }}));

    const seen = new Set();
    const toDelete = [];
    for (const v of allVias) {{
      const vid = v.getState_PrimitiveId();
      const vx = v.getState_X(), vy = v.getState_Y();
      const vnet = String(v.getState_Net ? v.getState_Net() : "");
      const vr = (v.getState_Diameter ? v.getState_Diameter() : 24) / 2.0;
      const k = `${{vnet}}|${{Math.round(vx)}}|${{Math.round(vy)}}`;
      if (seen.has(k)) {{
        toDelete.push(vid);
        continue;
      }}
      let collides = false;
      for (const p of padCoords) {{
        if (p.net === vnet) continue;
        const w0 = Number(p.pad?.[1] || 20), h0 = Number(p.pad?.[2] || w0);
        const rot = ((p.rot % 180) + 180) % 180;
        const w = (rot > 45 && rot < 135) ? h0 : w0;
        const h = (rot > 45 && rot < 135) ? w0 : h0;
        const dx = Math.max(0, Math.abs(vx - p.x) - w / 2.0);
        const dy = Math.max(0, Math.abs(vy - p.y) - h / 2.0);
        if (Math.hypot(dx, dy) < vr + 6.0) {{
          collides = true;
          break;
        }}
      }}
      if (collides) toDelete.push(vid);
      else seen.add(k);
    }}
    if (toDelete.length > 0) {{
      await eda.pcb_PrimitiveVia.delete(toDelete).catch(() => null);
    }}

    // 3. Recreate all 9 Solid Copper Pours (5 LDO thermal islands + 4 AGND planes)
    const oldPourIds = (await eda.pcb_PrimitivePour.getAllPrimitiveId().catch(() => [])) || [];
    if (oldPourIds.length > 0) {{
      await eda.pcb_PrimitivePour.delete(oldPourIds).catch(() => null);
    }}
    const fillSolid = (typeof EPCB_PrimitivePourFillMethod !== "undefined" && EPCB_PrimitivePourFillMethod.SOLID)
      ? EPCB_PrimitivePourFillMethod.SOLID : "solid";
    let poursCreated = 0;
    for (const sp of {json.dumps(pour_specs)}) {{
      const poly = eda.pcb_MathPolygon.createPolygon(sp.poly);
      const p = await eda.pcb_PrimitivePour.create(sp.net, L[sp.layerKey], poly, fillSolid, false, sp.name, sp.priority, 10, false).catch(() => null);
      if (p) poursCreated++;
    }}

    // 4. Verify 4 critical star networks (VREF_2V50, PD_BIAS, VDD_TIA_2V80, VSS_TIA_N2V10)
    const lines = (await eda.pcb_PrimitiveLine.getAll()) || [];
    const starCheck = {{}};
    for (const net of ["VREF_2V50", "PD_BIAS", "VDD_TIA_2V80", "VSS_TIA_N2V10"]) {{
      const nl = lines.filter(l => l.getState_Net?.() === net);
      const wideCount = nl.filter(l => (l.getState_LineWidth?.() || 0) >= 14).length;
      starCheck[net] = {{ totalSegments: nl.length, heavyStarSegments: wideCount }};
    }}

    return {{ viaRuleUpdated, viasCleaned: toDelete.length, poursCreated, starCheck }};
    """, timeout=55)
    print("BUILD:", json.dumps(res_build, indent=2), flush=True)

    print("=== [2/3] Rebuilding ALL 9 copper regions & saving ===", flush=True)
    res_rebuild = cli.invoke("""
    let rebuiltCount = 0, rebuildErr = null;
    try {
      const poured = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
      rebuiltCount = Array.isArray(poured) ? poured.length : (poured ? 1 : 0);
    } catch (e) {
      rebuildErr = String(e);
    }
    const saved = await eda.pcb_Document.save().catch(e => ({ error: String(e) }));
    await eda.pcb_Document.zoomToBoardOutline().catch(() => null);
    return { rebuiltCount, rebuildErr, saved };
    """, timeout=55)
    print("REBUILD:", json.dumps(res_rebuild), flush=True)

    print("=== [3/3] Running 5-Gate Programmatic PCB Audit ===", flush=True)
    rep_audit = run_pcb_audit(cli, ROOT / "audits" / "tc3_pd64_pcb_audit.json")
    drc_raw = rep_audit.get("gates", {}).get("GATE-DRC", {}).get("result", [])
    drc_list = [{"name": c.get("name"), "count": c.get("count")} for c in drc_raw] if isinstance(drc_raw, list) else drc_raw
    summary = {
        "layoutMode": "analog_tight_4x4_routed_poured_stars_chamfered",
        "build": res_build,
        "rebuild": res_rebuild,
        "counts": rep_audit.get("counts", {}),
        "drcSummary": drc_list,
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
    print("SUMMARY:", json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

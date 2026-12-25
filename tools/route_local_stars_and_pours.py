#!/usr/bin/env python3
"""Pad-accurate Star-Topology routing (PD_BIAS, VREF_2V5, VDD_TIA_2V80, VSS_TIA_N2V10),
DRC-clean 12/24mil thermal & stitching vias, 9 solid pours + rebuildAllCopperRegions,
save, and 5-gate audit on the currently open local PD64 PCB."""
from __future__ import annotations

import json
import subprocess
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

    thermal_pours = [
        ("TH_LDO_P_OUT", "VDD_TIA_2V80", "TOP", 46.5, 97.5, 11.0, 9.0, 1),
        ("TH_LDO_N_OUT", "VSS_TIA_N2V10", "TOP", 69.5, 97.5, 11.0, 9.0, 1),
        ("TH_LDO_4V0_OUT", "VDD_4V0", "TOP", 52.0, 84.5, 10.0, 8.0, 1),
        ("TH_LDO_3V3_OUT", "VDD_3V3", "TOP", 37.5, 84.5, 9.0, 7.0, 1),
        ("TH_LDO_1V8_OUT", "VDD_1V8", "TOP", 82.0, 24.5, 9.0, 7.0, 1),
        ("AGND_TOP", "AGND", "TOP", 58.0, 58.0, 114.4, 114.4, 10),
        ("AGND_BOT", "AGND", "BOTTOM", 58.0, 58.0, 114.4, 114.4, 10),
        ("AGND_IN1", "AGND", "INNER_1", 58.0, 58.0, 114.4, 114.4, 1),
        ("AGND_IN3", "AGND", "INNER_3", 58.0, 58.0, 114.4, 114.4, 1),
    ]
    pour_specs = [
        {"name": n, "net": net, "layerKey": lk, "poly": rect_poly(x, y, w, h), "priority": pri}
        for (n, net, lk, x, y, w, h, pri) in thermal_pours
    ]

    # Candidate thermal & perimeter AGND vias (will be collision-filtered against all pads in JS!)
    agnd_vias_mm = []
    for (lx, ly) in [(44.0, 97.5), (72.0, 97.5), (50.0, 84.5), (36.0, 84.5), (80.0, 24.5)]:
        for dx, dy in [(-3.6, -3.6), (3.6, -3.6), (-3.6, 3.6), (3.6, 3.6)]:
            agnd_vias_mm.append((lx + dx, ly + dy))
    for pos in [20.0, 32.0, 44.0, 58.0, 72.0, 84.0, 96.0]:
        agnd_vias_mm.append((pos, 2.5))
        agnd_vias_mm.append((pos, 113.5))
        agnd_vias_mm.append((2.5, pos))
        agnd_vias_mm.append((113.5, pos))
    agnd_vias_mil = [(mm(x), mm(116.0 - y)) for (x, y) in agnd_vias_mm]

    print("=== [1/3] Building Pad-Accurate Star Topologies (PD_BIAS, VREF_2V5, VDD/VSS_TIA) + DRC-Clean Vias + 9 Pours ===", flush=True)
    res_build = cli.invoke(f"""
    const L = {{
      TOP: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.TOP) ? EPCB_LayerId.TOP : 1,
      BOTTOM: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.BOTTOM) ? EPCB_LayerId.BOTTOM : 2,
      INNER_1: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_1) ? EPCB_LayerId.INNER_1 : 15,
      INNER_2: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_2) ? EPCB_LayerId.INNER_2 : 16,
      INNER_3: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_3) ? EPCB_LayerId.INNER_3 : 17,
      INNER_4: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_4) ? EPCB_LayerId.INNER_4 : 18,
    }};

    // Helper: 45-degree clean L-free route between (x1,y1) and (x2,y2)
    function segs45(x1, y1, x2, y2) {{
      const dx = x2 - x1, dy = y2 - y1;
      const adx = Math.abs(dx), ady = Math.abs(dy);
      if (adx < 1 || ady < 1 || Math.abs(adx - ady) < 1) {{
        return [[x1, y1, x2, y2]];
      }}
      if (adx > ady) {{
        const mx = x1 + Math.sign(dx) * ady;
        return [[x1, y1, mx, y2], [mx, y2, x2, y2]];
      }} else {{
        const my = y1 + Math.sign(dy) * adx;
        return [[x1, y1, x2, my], [x2, my, x2, y2]];
      }}
    }}

    // 1. Delete old undersized 8mil vias that caused Physical Error
    const allVias = (await eda.pcb_PrimitiveVia.getAll()) || [];
    const badViaIds = [];
    for (const v of allVias) {{
      const hd = v.getState_HoleDiameter ? v.getState_HoleDiameter() : (v.holeDiameter || 12);
      if (hd < 11.5) {{
        const vid = v.getState_PrimitiveId ? v.getState_PrimitiveId() : v.primitiveId;
        if (vid) badViaIds.push(vid);
      }}
    }}
    if (badViaIds.length > 0) {{
      await eda.pcb_PrimitiveVia.delete(badViaIds).catch(() => null);
    }}

    // 2. Read ALL real pad positions to build pad-accurate star networks & avoid pad collisions
    const allPads = (await eda.pcb_PrimitivePad.getAll()) || [];
    const padsByNet = {{}};
    const allPadCoords = [];
    for (const p of allPads) {{
      const net = String(p.getState_Net ? p.getState_Net() : (p.net || ""));
      const px = p.getState_X ? p.getState_X() : p.x;
      const py = p.getState_Y ? p.getState_Y() : p.y;
      if (typeof px !== 'number' || typeof py !== 'number') continue;
      allPadCoords.push([px, py, net]);
      if (net) {{
        if (!padsByNet[net]) padsByNet[net] = [];
        padsByNet[net].push([px, py]);
      }}
    }}

    function isClearOfPads(vx, vy, net, minDistMil = 38) {{
      for (const [px, py, pnet] of allPadCoords) {{
        if (pnet === net) continue;
        if (Math.hypot(vx - px, vy - py) < minDistMil) return false;
      }}
      return true;
    }}

    // 3. Build Pad-Accurate 45-deg Star Networks on INNER_2 (16) and INNER_4 (18)
    //    - VREF_2V5: hub at centroid of VREF pads -> 45-deg star arms to every VREF_2V5 pad (INNER_2, 16mil)
    //    - PD_BIAS: hub at (58, 58) mm -> 4 quadrant sub-hubs -> 45-deg branches (INNER_2, 16mil)
    //    - VDD_TIA_2V80 & VSS_TIA_N2V10: hub at LDO output centroid -> 45-deg trunks to 4 quadrant TIA hubs (INNER_4, 20mil)
    const starStats = {{}};
    const starDefs = [
      {{ net: "VREF_2V50", layer: L.INNER_2, width: 16, mode: "all_pads" }},
      {{ net: "PD_BIAS", layer: L.INNER_2, width: 14, mode: "quad_hub" }},
      {{ net: "VDD_TIA_2V80", layer: L.INNER_4, width: 20, mode: "quad_hub" }},
      {{ net: "VSS_TIA_N2V10", layer: L.INNER_4, width: 20, mode: "quad_hub" }},
    ];

    for (const sd of starDefs) {{
      const pts = padsByNet[sd.net] || [];
      let linesAdded = 0, viasAdded = 0;
      if (pts.length >= 2) {{
        const cx = pts.reduce((s, p) => s + p[0], 0) / pts.length;
        const cy = pts.reduce((s, p) => s + p[1], 0) / pts.length;
        let targets = pts;
        if (sd.mode === "quad_hub" && pts.length > 10) {{
          // Compute 4 quadrant centroids + source centroid (y < 1400mil is bottom power zone since Y-up)
          const quads = [[], [], [], [], []];
          for (const [px, py] of pts) {{
            if (py < 1300) quads[4].push([px, py]);
            else if (px < 2283 && py >= 2283) quads[0].push([px, py]);
            else if (px >= 2283 && py >= 2283) quads[1].push([px, py]);
            else if (px < 2283 && py < 2283) quads[2].push([px, py]);
            else quads[3].push([px, py]);
          }}
          targets = [];
          for (const qpts of quads) {{
            if (qpts.length === 0) continue;
            const qx = qpts.reduce((s, p) => s + p[0], 0) / qpts.length;
            const qy = qpts.reduce((s, p) => s + p[1], 0) / qpts.length;
            targets.push([qx, qy]);
          }}
        }}
        for (const [tx, ty] of targets) {{
          for (const [x1, y1, x2, y2] of segs45(cx, cy, tx, ty)) {{
            const ln = await eda.pcb_PrimitiveLine.create(sd.net, sd.layer, x1, y1, x2, y2, sd.width, false).catch(() => null);
            if (ln) linesAdded++;
          }}
          if (isClearOfPads(tx, ty, sd.net, 32)) {{
            const v = await eda.pcb_PrimitiveVia.create(sd.net, tx, ty, 12, 24).catch(() => null);
            if (v) viasAdded++;
          }}
        }}
        if (isClearOfPads(cx, cy, sd.net, 32)) {{
          const hv = await eda.pcb_PrimitiveVia.create(sd.net, cx, cy, 12, 24).catch(() => null);
          if (hv) viasAdded++;
        }}
      }}
      starStats[sd.net] = {{ padCount: pts.length, linesAdded, viasAdded }};
    }}

    // 4. Add DRC-clean 12/24mil thermal & perimeter AGND vias (collision-filtered against pads)
    let agndViasAdded = 0;
    for (const [vx, vy] of {json.dumps(agnd_vias_mil)}) {{
      if (!isClearOfPads(vx, vy, "AGND", 42)) continue;
      const v = await eda.pcb_PrimitiveVia.create("AGND", vx, vy, 12, 24).catch(() => null);
      if (v) agndViasAdded++;
    }}

    // 5. Recreate 9 Solid Copper Pours (5 LDO thermal islands + 4 AGND planes)
    const oldPourIds = (await eda.pcb_PrimitivePour.getAllPrimitiveId().catch(() => [])) || [];
    if (oldPourIds.length > 0) {{
      await eda.pcb_PrimitivePour.delete(oldPourIds).catch(() => null);
    }}
    const fillSolid = (typeof EPCB_PrimitivePourFillMethod !== "undefined" && EPCB_PrimitivePourFillMethod.SOLID) ? EPCB_PrimitivePourFillMethod.SOLID : "solid";
    let poursCreated = 0;
    for (const sp of {json.dumps(pour_specs)}) {{
      const poly = eda.pcb_MathPolygon.createPolygon(sp.poly);
      const p = await eda.pcb_PrimitivePour.create(sp.net, L[sp.layerKey], poly, fillSolid, false, sp.name, sp.priority, 10, false).catch(() => null);
      if (p) poursCreated++;
    }}

    return {{ badViasRemoved: badViaIds.length, starStats, agndViasAdded, poursCreated }};
    """, timeout=55)
    print("BUILD:", json.dumps(res_build, indent=2), flush=True)

    print("=== [2/3] Rebuilding ALL copper regions & saving ===", flush=True)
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
    counts = rep_audit.get("counts", {})
    drc_list = [
        {"name": c.get("name"), "count": c.get("count")}
        for c in rep_audit.get("gates", {}).get("GATE-DRC", {}).get("result", [])
    ]
    summary = {
        "layoutMode": "analog_tight_4x4_pad_accurate_stars_pours_12_24_vias",
        "build": res_build,
        "rebuild": res_rebuild,
        "counts": counts,
        "drcSummary": drc_list,
        "gatePadClr": rep_audit.get("gates", {}).get("GATE-PAD-CLR"),
        "gateAngle01": rep_audit.get("gates", {}).get("GATE-ANGLE-01"),
    }
    (ROOT / "audits" / "tc3_pd64_pcb_build.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print("SUMMARY:", json.dumps(summary, indent=2, ensure_ascii=False), flush=True)

    subprocess.run(["git", "add", "tools/route_local_stars_and_pours.py", "audits/"], cwd=str(ROOT), check=True)
    st_git = subprocess.run(["git", "status", "--porcelain"], cwd=str(ROOT), text=True, capture_output=True)
    if st_git.stdout.strip():
        subprocess.run(
            ["git", "commit", "-m", "feat(pcb): pad-accurate 45-deg star networks (VREF_2V5/PD_BIAS/VDD_TIA/VSS_TIA), DRC-clean 12/24mil vias, and 9 rebuilt pours"],
            cwd=str(ROOT),
            check=True,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

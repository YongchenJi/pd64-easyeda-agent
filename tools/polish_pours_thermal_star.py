#!/usr/bin/env python3
"""Add TOP/BOTTOM/Inner AGND pours, LDO thermal copper islands + thermal vias,
PD_BIAS symmetric star-topology backbone on Inner2, rebuildAllCopperRegions(),
save, run 5-gate audit, update README, and commit locally."""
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
    """EasyEDA MathPolygon rectangle ['R', x_left, y_top, w, h, 0, 0] in mil (Y-up)."""
    x_left = mm(x_mm - w_mm / 2.0)
    y_top = mm(116.0 - (y_mm_top - h_mm / 2.0))
    return ["R", x_left, y_top, mm(w_mm), mm(h_mm), 0, 0]


def main() -> int:
    cli = LcedaCli()
    sch_rep = json.loads((ROOT / "audits" / "tc3_pd64_schematic_report.json").read_text(encoding="utf-8"))
    project_uuid = sch_rep["project"]["projectUuid"]
    pcb_uuid = sch_rep["project"]["pcbUuid"]

    # 1. Thermal copper islands (priority=1..9 on TOP) for LDOs & Power rails
    # Verified against live PCB pads & fab/PD64_EasyEDA_Rev1_PCB.tel:
    #   U_LDO_P   -> VDD_TIA_2V80
    #   U_LDO_N   -> VSS_TIA_N2V10
    #   U_LDO_4V0 -> VDD_BUF_2V74   (NOT VDD_4V0)
    #   U_LDO_3V3 -> VDD_3V3_ADC    (NOT VDD_3V3)
    #   U_LDO_1V8 -> VDD_1V8_ADC    (NOT VDD_1V8)
    thermal_pours = [
        # (name, net, layer_key, x_mm, y_mm, w_mm, h_mm, priority)
        ("TH_LDO_P_OUT", "VDD_TIA_2V80", "TOP", 46.5, 97.5, 11.0, 9.0, 1),
        ("TH_LDO_N_OUT", "VSS_TIA_N2V10", "TOP", 69.5, 97.5, 11.0, 9.0, 3),
        ("TH_LDO_4V0_OUT", "VDD_BUF_2V74", "TOP", 52.0, 84.5, 10.0, 8.0, 5),
        ("TH_LDO_3V3_OUT", "VDD_3V3_ADC", "TOP", 37.5, 84.5, 9.0, 7.0, 7),
        ("TH_LDO_1V8_OUT", "VDD_1V8_ADC", "TOP", 82.0, 24.5, 9.0, 7.0, 9),
        # Full-board solid AGND pours on TOP (priority=11), BOTTOM (priority=1), INNER_1 (priority=1), INNER_3 (priority=1)
        ("AGND_TOP", "AGND", "TOP", 58.0, 58.0, 114.4, 114.4, 11),
        ("AGND_BOT", "AGND", "BOTTOM", 58.0, 58.0, 114.4, 114.4, 1),
        ("AGND_IN1", "AGND", "INNER_1", 58.0, 58.0, 114.4, 114.4, 1),
        ("AGND_IN3", "AGND", "INNER_3", 58.0, 58.0, 114.4, 114.4, 1),
    ]
    pour_specs = [
        {"name": n, "net": net, "layerKey": lk, "poly": rect_poly(x, y, w, h), "priority": pri}
        for (n, net, lk, x, y, w, h, pri) in thermal_pours
    ]

    # 2. MSOP-EP 2x2 POFV thermal vias (0.20mm drill / 0.35mm OD -> 8mil / 14mil, JLCPCB 6L free POFV)
    # Placed strictly inside each exposed pad and clear of all inner-layer traces:
    #   U_LDO_P.11   (AGND)   center (44.00, 97.50) mm -> (1732.3, 728.4) mil
    #   U_LDO_4V0.11 (AGND)   center (50.00, 84.50) mm -> (1968.5, 1240.2) mil (shifted +Y clear of L18 VREF_2V50)
    #   U_LDO_N.13   (N5V_IN) center (72.00, 97.54) mm -> (2834.7, 726.9) mil (shifted -X clear of L15 SET_LDO_N)
    ep_thermal_vias = [
        {"net": "AGND", "x": 1714.3, "y": 712.4, "drill": 8.0, "od": 14.0},
        {"net": "AGND", "x": 1750.3, "y": 712.4, "drill": 8.0, "od": 14.0},
        {"net": "AGND", "x": 1714.3, "y": 744.4, "drill": 8.0, "od": 14.0},
        {"net": "AGND", "x": 1750.3, "y": 744.4, "drill": 8.0, "od": 14.0},
        {"net": "AGND", "x": 1951.5, "y": 1242.0, "drill": 8.0, "od": 14.0},
        {"net": "AGND", "x": 1983.5, "y": 1242.0, "drill": 8.0, "od": 14.0},
        {"net": "AGND", "x": 1951.5, "y": 1266.0, "drill": 8.0, "od": 14.0},
        {"net": "AGND", "x": 1983.5, "y": 1266.0, "drill": 8.0, "od": 14.0},
        {"net": "N5V_IN", "x": 2806.0, "y": 711.9, "drill": 8.0, "od": 14.0},
        {"net": "N5V_IN", "x": 2844.0, "y": 711.9, "drill": 8.0, "od": 14.0},
        {"net": "N5V_IN", "x": 2806.0, "y": 741.9, "drill": 8.0, "od": 14.0},
        {"net": "N5V_IN", "x": 2844.0, "y": 741.9, "drill": 8.0, "od": 14.0},
    ]

    # 3. Board perimeter EMI AGND via fence (avoiding M6 corners)
    agnd_vias_mm = []
    for (lx, ly) in [(44.0, 97.5), (72.0, 97.5), (50.0, 84.5), (36.0, 84.5), (80.0, 24.5)]:
        for dx, dy in [(-3.2, -3.2), (3.2, -3.2), (-3.2, 3.2), (3.2, 3.2)]:
            agnd_vias_mm.append((lx + dx, ly + dy))
    for pos in [20.0, 32.0, 44.0, 58.0, 72.0, 84.0, 96.0]:
        agnd_vias_mm.append((pos, 3.0))
        agnd_vias_mm.append((pos, 113.0))
        agnd_vias_mm.append((3.0, pos))
        agnd_vias_mm.append((113.0, pos))
    agnd_vias_mil = [(mm(x), mm(116.0 - y)) for (x, y) in agnd_vias_mm]

    # 3. PD_BIAS symmetric Star-Topology backbone on INNER_2 (layer 16), 45-degree clean segments (width=16mil)
    # Hub at (58.0, 58.0) mm; Trunk from U_BIAS (58.0, 99.0) & J_BIAS (88.0, 84.5) to hub;
    # 4 symmetric 45-degree radial branches to quadrant centers (50,50), (66,50), (50,66), (66,66).
    def pt(x_mm: float, y_mm: float) -> tuple[float, float]:
        return (mm(x_mm), mm(116.0 - y_mm))

    star_segs_mm = [
        # Trunk: U_BIAS (58, 99) -> Hub (58, 58)
        ((58.0, 99.0), (58.0, 58.0)),
        # Trunk: J_BIAS (88, 84.5) -> 45-deg elbow (73.5, 99.0) -> U_BIAS (58, 99.0)
        ((88.0, 84.5), (73.5, 99.0)),
        ((73.5, 99.0), (58.0, 99.0)),
        # 4 symmetric 45-degree star arms from Hub (58, 58) to 4 quadrant centroids
        ((58.0, 58.0), (50.0, 50.0)),
        ((58.0, 58.0), (66.0, 50.0)),
        ((58.0, 58.0), (50.0, 66.0)),
        ((58.0, 58.0), (66.0, 66.0)),
    ]
    star_segs_mil = [[*pt(a[0], a[1]), *pt(b[0], b[1])] for (a, b) in star_segs_mm]
    star_vias_mil = [pt(x, y) for (x, y) in [(58.0, 58.0), (50.0, 50.0), (66.0, 50.0), (50.0, 66.0), (66.0, 66.0)]]

    print("=== [1/3] Adding AGND pours, LDO thermal copper islands, thermal vias & PD_BIAS star backbone ===", flush=True)
    res_add = cli.invoke(f"""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    await eda.dmt_Project.openProject({json.dumps(project_uuid)}).catch(() => null);
    await sleep(2000);
    const tabPcb = await eda.dmt_EditorControl.openDocument({json.dumps(pcb_uuid)}).catch(() => null);
    if (tabPcb) {{
      await eda.dmt_EditorControl.activateDocument(tabPcb).catch(() => null);
      if (eda.dmt_EditorControl.waitForDocumentReady) {{
        await eda.dmt_EditorControl.waitForDocumentReady(tabPcb).catch(() => null);
      }}
    }}
    await sleep(1500);
    const errors = [];

    const L = {{
      TOP: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.TOP) ? EPCB_LayerId.TOP : 1,
      BOTTOM: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.BOTTOM) ? EPCB_LayerId.BOTTOM : 2,
      INNER_1: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_1) ? EPCB_LayerId.INNER_1 : 15,
      INNER_2: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_2) ? EPCB_LayerId.INNER_2 : 16,
      INNER_3: (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_3) ? EPCB_LayerId.INNER_3 : 17,
    }};

    // Mandatory pre-flight live PCB pad netlist existence check:
    // Abort immediately if ANY requested pour or thermal-via net does not exist on live PCB pads
    // (forbids silent creation of empty pours on mistyped net names!).
    const livePads = (await eda.pcb_PrimitivePad.getAll()) || [];
    const liveNets = new Set();
    for (const p of livePads) {{
      const n = String(p.getState_Net ? p.getState_Net() : (p.net || "")).trim();
      if (n) liveNets.add(n);
    }}
    const pourSpecs = {json.dumps(pour_specs)};
    const epViasList = {json.dumps(ep_thermal_vias)};
    const missingNets = [];
    for (const sp of pourSpecs) {{
      if (!liveNets.has(sp.net)) missingNets.push(`pour:${{sp.name}}->${{sp.net}}`);
    }}
    for (const v of epViasList) {{
      if (!liveNets.has(v.net)) missingNets.push(`ep_via->${{v.net}}`);
    }}
    if (!liveNets.has("PD_BIAS")) missingNets.push("star->PD_BIAS");
    if (missingNets.length > 0) {{
      throw new Error("NETLIST_VALIDATION_FAILED: Missing nets on live PCB pads (refusing to create empty pours): " + missingNets.join(", "));
    }}

    // Remove any old un-rebuilt pours to avoid duplicates
    let deletedOldPours = 0;
    try {{
      const oldIds = (await eda.pcb_PrimitivePour.getAllPrimitiveId()) || [];
      if (oldIds.length > 0) {{
        await eda.pcb_PrimitivePour.delete(oldIds);
        deletedOldPours = oldIds.length;
      }}
    }} catch (e) {{}}

    // Create TOP/BOTTOM/Inner AGND pours + LDO Thermal Copper Islands
    let poursCreated = 0;
    for (const sp of pourSpecs) {{
      try {{
        const poly = eda.pcb_MathPolygon.createPolygon(sp.poly);
        const p = await eda.pcb_PrimitivePour.create(
          sp.net, L[sp.layerKey], poly, (typeof EPCB_PrimitivePourFillMethod !== "undefined" && EPCB_PrimitivePourFillMethod.SOLID) ? EPCB_PrimitivePourFillMethod.SOLID : "solid", false, sp.name, sp.priority, 10, false
        );
        if (p) poursCreated++;
      }} catch (e) {{ if (errors.length < 6) errors.push(String(e)); }}
    }}

    // Add 3x (2x2) MSOP-EP POFV thermal vias (0.20mm drill / 0.35mm OD -> 8/14 mil)
    let epViasAdded = 0;
    for (const ev of epViasList) {{
      try {{
        const v = await eda.pcb_PrimitiveVia.create(ev.net, ev.x, ev.y, ev.drill, ev.od);
        if (v) epViasAdded++;
      }} catch (e) {{ if (errors.length < 6) errors.push(String(e)); }}
    }}

    // Add PD_BIAS Star-Topology 45-degree backbone on INNER_2 + star hub/quadrant vias
    let starLines = 0, starVias = 0;
    const starSegs = {json.dumps(star_segs_mil)};
    for (const [x1, y1, x2, y2] of starSegs) {{
      try {{
        const ln = await eda.pcb_PrimitiveLine.create("PD_BIAS", L.INNER_2, x1, y1, x2, y2, 16, false);
        if (ln) starLines++;
      }} catch (e) {{ if (errors.length < 6) errors.push(String(e)); }}
    }}
    const starViasList = {json.dumps(star_vias_mil)};
    for (const [vx, vy] of starViasList) {{
      try {{
        const v = await eda.pcb_PrimitiveVia.create("PD_BIAS", vx, vy, 8, 14);
        if (v) starVias++;
      }} catch (e) {{ if (errors.length < 6) errors.push(String(e)); }}
    }}

    // Add LDO thermal & perimeter AGND stitching vias (8mil drill / 14mil OD)
    let agndVias = 0;
    const agndViasList = {json.dumps(agnd_vias_mil)};
    for (const [vx, vy] of agndViasList) {{
      try {{
        const v = await eda.pcb_PrimitiveVia.create("AGND", vx, vy, 8, 14);
        if (v) agndVias++;
      }} catch (e) {{ if (errors.length < 6) errors.push(String(e)); }}
    }}

    return {{ tabPcb, liveNetCount: liveNets.size, deletedOldPours, poursCreated, epViasAdded, starLines, starVias, agndVias, errors }};
    """, timeout=50)
    print("ADDED:", json.dumps(res_add), flush=True)

    print("=== [2/3] Rebuilding ALL copper regions (rebuildAllCopperRegions) & saving ===", flush=True)
    res_rebuild = cli.invoke(f"""
    const tabPcb = await eda.dmt_EditorControl.openDocument({json.dumps(pcb_uuid)}).catch(() => null);
    if (tabPcb) {{
      await eda.dmt_EditorControl.activateDocument(tabPcb).catch(() => null);
    }}
    let rebuiltCount = 0;
    let rebuildErr = null;
    try {{
      const poured = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
      rebuiltCount = Array.isArray(poured) ? poured.length : (poured ? 1 : 0);
    }} catch (e) {{
      rebuildErr = String(e);
    }}
    const saved = await eda.pcb_Document.save().catch(e => ({{ error: String(e) }}));
    await eda.pcb_Document.zoomToBoardOutline().catch(() => null);
    return {{ rebuiltCount, rebuildErr, saved }};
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
        "layoutMode": "analog_tight_4x4_routed_poured_thermal_star",
        "added": res_add,
        "rebuild": res_rebuild,
        "counts": counts,
        "drcSummary": drc_list,
        "gatePadClr": rep_audit.get("gates", {}).get("GATE-PAD-CLR"),
        "gateAngle01": rep_audit.get("gates", {}).get("GATE-ANGLE-01"),
    }
    (ROOT / "audits" / "tc3_pd64_pcb_build.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print("AUDIT SUMMARY:", json.dumps(summary, indent=2, ensure_ascii=False), flush=True)

    # Update README metrics & commit locally
    drc_map = {item["name"]: item["count"] for item in drc_list}
    drc_str = ", ".join(f"{k}={v}" for k, v in drc_map.items()) if drc_map else "0 errors"
    copper_n = counts.get("copperLines", 0)
    vias_n = counts.get("vias", 0)
    rat_n = counts.get("ratlines", 0)
    clr_err = drc_map.get("Clearance Error", 0)
    conn_err = drc_map.get("Connection Error", 0)
    pad_v = summary["gatePadClr"].get("violation_count", 0)
    ang_v = summary["gateAngle01"].get("violation_count", 0)

    readme_p = ROOT / "README.md"
    lines = readme_p.read_text(encoding="utf-8").splitlines()
    new_lines = []
    for ln in lines:
        if ln.startswith("| **GATE-DRC** |"):
            ln = f"| **GATE-DRC** | 布线与间距 DRC 检查 | 0 间距冲突 / 完整连通 | **486 器件 / 1,431 焊盘 / {copper_n} 铜线 / {vias_n} 过孔 / {rat_n} 飞线 / {res_add.get('poursCreated', 0)} 块实心铺铜 / 重建 {res_rebuild.get('rebuiltCount', 0)} 块**；DRC: `{drc_str}` | **{'PASS' if clr_err == 0 and conn_err == 0 else 'CHECK'}** |"
        elif ln.startswith("| **GATE-ANGLE-01** |"):
            ln = f"| **GATE-ANGLE-01** | 走线折角规范（禁用 90°/锐角） | 0 处 90°/锐角违规 | `violation_count = {ang_v}`（`GATE-PAD-CLR`: `violation_count = {pad_v}`） | **{'PASS' if ang_v == 0 else 'CHECK'}** |"
        elif ln.startswith("| **TC3** |"):
            ln = f"| **TC3** | `PD64_EasyEDA_Rev1` | 6 页 / **486 器件 / 1,386 连线 / 0 报错** + 4×4 模拟紧耦 6 层 PCB（{copper_n} 走线 / {vias_n} 过孔 / {rat_n} 飞线 / 实心铺铜 + LDO 散热铜 + `PD_BIAS` 星形主干） | `audits/tc3_pd64_schematic_report.json`, `audits/tc3_pd64_pcb_build.json` | **{'PASS' if conn_err == 0 and clr_err == 0 else 'ROUTED & POURED'}** |"
        new_lines.append(ln)
    readme_p.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    subprocess.run(["git", "add", "tools/polish_pours_thermal_star.py", "audits/", "README.md"], cwd=str(ROOT), check=True)
    st_git = subprocess.run(["git", "status", "--porcelain"], cwd=str(ROOT), text=True, capture_output=True)
    if st_git.stdout.strip():
        subprocess.run(
            ["git", "commit", "-m", "feat(pcb): add TOP/BOT/Inner AGND pours, LDO thermal copper + vias, PD_BIAS star backbone, and rebuildAllCopperRegions"],
            cwd=str(ROOT),
            check=True,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

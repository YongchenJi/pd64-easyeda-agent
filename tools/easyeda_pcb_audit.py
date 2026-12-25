#!/usr/bin/env python3
"""
easyeda_pcb_audit.py — Programmatic 5-Gate Pre-Fab PCB Audit Suite for JLCEDA Pro CLI.

Implements all 5 mandatory gates defined in skills/easyeda-pcb-audit/SKILL.md:
  1. GATE-DRC      : Native `eda.pcb_Drc.check(true, false, true)`
  2. GATE-PAD-CLR  : Cross-designator same-net/diff-net pad edge-to-edge clearance > 0 (easyeda-api-skill#29 blind spot)
  3. GATE-ANGLE-01 : Zero 90-degree / acute (<90°) trace corners across all copper layers
  4. GATE-PIN1-DOT : External IC Pin-1 silkscreen orientation dot coverage for all active ICs & connectors
  5. GATE-STATS    : Full component, pad, track, via, pour, and ratline summary
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from lceda_cli import LcedaCli


def run_pcb_audit(cli: LcedaCli, out_json: Path | None = None) -> dict:
    js = r"""
    // 1. Native DRC
    let drcPass = null;
    try {
      drcPass = await eda.pcb_Drc.check(true, false, true);
    } catch (e) {
      drcPass = { error: String(e) };
    }

    // 2. Collect all components, pads (mapped to owning designator!), lines, vias, pours, silkscreen polylines, ratlines
    const comps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
    const allPads = (await eda.pcb_PrimitivePad.getAll()) || [];
    const lines = (await eda.pcb_PrimitiveLine.getAll()) || [];
    const vias = (await eda.pcb_PrimitiveVia.getAll()) || [];
    const pours = (await eda.pcb_PrimitivePour?.getAll?.().catch(() => [])) || [];
    const polys = (await eda.pcb_PrimitivePolyline?.getAll?.().catch(() => [])) || [];

    let ratlinesTotal = 0;
    try {
      const r = await eda.pcb_Document.getRatlines();
      if (Array.isArray(r)) ratlinesTotal = r.length;
      else if (r && typeof r.total === "number") ratlinesTotal = r.total;
      else if (r && Array.isArray(r.items)) ratlinesTotal = r.items.length;
    } catch (e) {}

    // Map every component's pads via getAllPinsByPrimitiveId (gives real designator, pad shape, rotation)
    const padList = [];
    const activeICs = [];
    for (const c of comps) {
      const pid = c.getState_PrimitiveId ? c.getState_PrimitiveId() : c.primitiveId;
      const des = String(c.getState_Designator ? c.getState_Designator() : (c.designator || ""));
      const clayer = Number(c.getState_Layer ? c.getState_Layer() : (c.layer || 1));
      const cx = Number(c.getState_X ? c.getState_X() : (c.x || 0));
      const cy = Number(c.getState_Y ? c.getState_Y() : (c.y || 0));
      const cpads = (await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(pid).catch(() => [])) || [];
      let p1x = cx, p1y = cy;
      if (des.startsWith("U_") || des.startsWith("J_")) {
        const pin1 = cpads.find(p => String(p.getState_PadNumber ? p.getState_PadNumber() : (p.padNumber || "")) === "1") || cpads[0];
        if (pin1) {
          p1x = Number(pin1.getState_X ? pin1.getState_X() : cx);
          p1y = Number(pin1.getState_Y ? pin1.getState_Y() : cy);
        }
        activeICs.push({ des, layer: clayer, x: cx, y: cy, p1x, p1y });
      }
      for (const p of cpads) {
        const padShape = p.getState_Pad ? p.getState_Pad() : (p.pad || ["RECT", 20, 20]);
        const w0 = Number(padShape?.[1] || 20);
        const h0 = Number(padShape?.[2] || w0);
        const rot = Number(p.getState_Rotation ? p.getState_Rotation() : (p.rotation || 0));
        const rmod = ((rot % 180) + 180) % 180;
        const w = (rmod > 45 && rmod < 135) ? h0 : w0;
        const h = (rmod > 45 && rmod < 135) ? w0 : h0;
        padList.push({
          des,
          num: String(p.getState_PadNumber ? p.getState_PadNumber() : (p.padNumber || "")),
          net: String(p.getState_Net ? p.getState_Net() : (p.net || "")),
          layer: Number(p.getState_Layer ? p.getState_Layer() : (p.layer || 0)),
          x: Number(p.getState_X ? p.getState_X() : (p.x || 0)),
          y: Number(p.getState_Y ? p.getState_Y() : (p.y || 0)),
          w,
          h,
        });
      }
    }

    // Collect silkscreen markers on TopSilk(3) and BottomSilk(4)
    const silkDots = [];
    for (const pl of polys) {
      const la = Number(pl.getState_Layer ? pl.getState_Layer() : (pl.layer || 0));
      if (la !== 3 && la !== 4) continue;
      const src = pl.getState_Polygon?.()?.getSource?.() || [];
      const nums = src.filter(v => typeof v === "number");
      if (nums.length >= 4) {
        let sx = 0, sy = 0, cnt = 0;
        for (let i = 0; i + 1 < nums.length; i += 2) {
          sx += nums[i];
          sy += nums[i + 1];
          cnt++;
        }
        if (cnt > 0) silkDots.push({ layer: la, x: sx / cnt, y: sy / cnt });
      }
    }

    const lineList = lines.map(l => ({
      net: String(l.getState_Net ? l.getState_Net() : (l.net || "")),
      layer: Number(l.getState_Layer ? l.getState_Layer() : (l.layer || 0)),
      x1: Number(l.getState_StartX ? l.getState_StartX() : (l.startX || 0)),
      y1: Number(l.getState_StartY ? l.getState_StartY() : (l.startY || 0)),
      x2: Number(l.getState_EndX ? l.getState_EndX() : (l.endX || 0)),
      y2: Number(l.getState_EndY ? l.getState_EndY() : (l.endY || 0)),
      w: Number(l.getState_LineWidth ? l.getState_LineWidth() : (l.lineWidth || 10)),
    })).filter(l => l.layer === 1 || l.layer === 2 || (l.layer >= 15 && l.layer <= 46));

    const viaCoords = vias.map(v => ({
      net: String(v.getState_Net ? v.getState_Net() : (v.net || "")),
      x: Number(v.getState_X ? v.getState_X() : (v.x || 0)),
      y: Number(v.getState_Y ? v.getState_Y() : (v.y || 0)),
    }));

    return {
      drcPass,
      counts: {
        components: comps.length,
        pads: allPads.length,
        componentPads: padList.length,
        copperLines: lineList.length,
        vias: vias.length,
        pours: pours.length,
        ratlines: ratlinesTotal,
        activeICsAndConns: activeICs.length,
        pin1SilkDots: silkDots.length,
      },
      pads: padList,
      lines: lineList,
      vias: viaCoords,
      activeICs,
      silkDots,
    };
    """
    raw = cli.invoke(js, timeout=180)

    # --- GATE-PAD-CLR (easyeda-api-skill#29): Cross-designator edge-to-edge clearance > 0 ---
    pads = raw.get("pads", [])
    min_clr_mil = float("inf")
    violations_pad = []
    grid: dict[tuple[int, int], list[int]] = {}
    for idx, p in enumerate(pads):
        gx, gy = int(p["x"] // 200), int(p["y"] // 200)
        grid.setdefault((gx, gy), []).append(idx)

    checked = set()
    for (gx, gy), idxs in grid.items():
        neighbors = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                neighbors.extend(grid.get((gx + dx, gy + dy), []))
        for i in idxs:
            pi = pads[i]
            for j in neighbors:
                if j <= i:
                    continue
                key = (i, j)
                if key in checked:
                    continue
                checked.add(key)
                pj = pads[j]
                if not pi["des"] or not pj["des"] or pi["des"] == pj["des"]:
                    continue
                if pi["layer"] != pj["layer"] and pi["layer"] not in (0, 12) and pj["layer"] not in (0, 12):
                    continue
                dx = abs(pi["x"] - pj["x"]) - 0.5 * (pi["w"] + pj["w"])
                dy = abs(pi["y"] - pj["y"]) - 0.5 * (pi["h"] + pj["h"])
                clr = math.hypot(dx, dy) if (dx > 0 and dy > 0) else max(dx, dy)
                if clr < min_clr_mil:
                    min_clr_mil = clr
                if clr <= 0.0:
                    violations_pad.append({
                        "a": f"{pi['des']}.{pi['num']}({pi['net']})",
                        "b": f"{pj['des']}.{pj['num']}({pj['net']})",
                        "clearance_mil": round(clr, 3),
                        "same_net": pi["net"] == pj["net"],
                    })

    # --- GATE-ANGLE-01: Zero 90-degree / acute corners ---
    lines = raw.get("lines", [])
    pad_set = {(p["net"], p["layer"], round(p["x"]), round(p["y"])) for p in pads}
    via_set = {(v["net"], round(v["x"]), round(v["y"])) for v in raw.get("vias", [])}
    endpoint_map: dict[tuple[str, int, int, int], list[tuple[float, float]]] = {}
    for l in lines:
        vx, vy = l["x2"] - l["x1"], l["y2"] - l["y1"]
        mag = math.hypot(vx, vy)
        if mag < 1e-3:
            continue
        k1 = (l["net"], l["layer"], round(l["x1"]), round(l["y1"]))
        k2 = (l["net"], l["layer"], round(l["x2"]), round(l["y2"]))
        endpoint_map.setdefault(k1, []).append((vx / mag, vy / mag))
        endpoint_map.setdefault(k2, []).append((-vx / mag, -vy / mag))

    angle_violations = []
    free_deg2_count = 0
    sum_tia_count = 0
    for k, vecs in endpoint_map.items():
        if len(vecs) < 2:
            continue
        is_pad_or_via = (k in pad_set) or ((k[0], k[2], k[3]) in via_set)
        for i in range(len(vecs)):
            for j in range(i + 1, len(vecs)):
                dot = max(-1.0, min(1.0, vecs[i][0] * vecs[j][0] + vecs[i][1] * vecs[j][1]))
                deg = math.degrees(math.acos(dot))
                if deg <= 95.0:
                    if len(vecs) == 2 and not is_pad_or_via:
                        free_deg2_count += 1
                    if k[0].startswith("SUM_CH") or k[0].startswith("TIA_OUT"):
                        sum_tia_count += 1
                    angle_violations.append({
                        "net": k[0],
                        "layer": k[1],
                        "x": k[2],
                        "y": k[3],
                        "angle_deg": round(deg, 1),
                        "degree": len(vecs),
                    })

    # --- GATE-PIN1-DOT: External IC Pin-1 silkscreen orientation dot coverage ---
    active_ics = raw.get("activeICs", [])
    silk_dots = raw.get("silkDots", [])
    missing_pin1 = []
    for ic in active_ics:
        target_silk = 4 if ic["layer"] == 2 else 3
        p1x = ic.get("p1x", ic["x"])
        p1y = ic.get("p1y", ic["y"])
        found_dot = any(
            d["layer"] == target_silk and math.hypot(d["x"] - p1x, d["y"] - p1y) <= 180.0
            for d in silk_dots
        )
        if not found_dot:
            missing_pin1.append(ic["des"])

    drc_res = raw.get("drcPass")
    drc_total = sum(int(g.get("count", 0)) for g in drc_res) if isinstance(drc_res, list) else -1

    report = {
        "counts": raw.get("counts"),
        "gates": {
            "GATE-DRC": {
                "pass": drc_total == 0 and raw.get("counts", {}).get("ratlines", 0) == 0,
                "total_errors": drc_total,
                "result": drc_res,
            },
            "GATE-PAD-CLR": {
                "pass": len(violations_pad) == 0 and min_clr_mil < 1e9,
                "pads_checked": len(pads),
                "min_cross_designator_clearance_mil": round(min_clr_mil, 3) if min_clr_mil < 1e9 else None,
                "min_cross_designator_clearance_mm": round(min_clr_mil / 39.3700787, 4) if min_clr_mil < 1e9 else None,
                "violation_count": len(violations_pad),
                "violations_sample": violations_pad[:15],
            },
            "GATE-ANGLE-01": {
                "pass": len(angle_violations) == 0,
                "violation_count": len(angle_violations),
                "free_deg2_bends": free_deg2_count,
                "sum_tia_violations": sum_tia_count,
                "violations_sample": angle_violations[:15],
            },
            "GATE-PIN1-DOT": {
                "pass": len(missing_pin1) == 0 and len(active_ics) > 0,
                "active_ics_checked": len(active_ics),
                "silk_dots_found": len(silk_dots),
                "missing_count": len(missing_pin1),
                "missing_designators": missing_pin1,
            },
        },
    }
    if out_json:
        out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    cli = LcedaCli()
    rep = run_pcb_audit(cli, ROOT / "audits" / "tc3_pd64_pcb_audit.json")
    print(json.dumps(rep, ensure_ascii=False, indent=2))

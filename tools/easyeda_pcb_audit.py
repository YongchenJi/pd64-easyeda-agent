#!/usr/bin/env python3
"""
easyeda_pcb_audit.py — Executable 11-Gate (Auto-Extending to 14-Gate on Weak-Light TIA Boards)
Pre-Fab PCB Audit Engine for EasyEDA Pro (JLCEDA Pro CLI).

Implements the complete 11-gate programmatic signoff suite plus 3 on-demand weak-light TIA
noise gates (activated via `--tia-audit` or automatically when `SUM_CH*` nets are detected,
unified with `pin-pd-tia-pcb` without creating overlapping skills):

  1.  GATE-DRC          : Native `eda.pcb_Drc.check(true, false, true)` + zero ratlines
  2.  GATE-PAD-CLR      : Cross-designator same-net/diff-net pad edge-to-edge clearance > 0 (easyeda-api-skill#29)
  3.  GATE-NET-EXIST    : Live pour netlist existence whitelist (blocks silent empty/phantom EasyEDA pours)
  4.  GATE-ANGLE-01     : Zero <=95 deg corners, acute (<85 deg) acid traps, & micro-chamfer disguised acute folds
  5.  GATE-LOOP-01      : Same-net same-layer 180-deg hairpin foldbacks & collinear self-overlaps
  6.  GATE-PLANE-01     : Outer-layer (F.Cu/B.Cu) redundant bridges (>10 mm) or closed loops on inner-plane nets
  7.  GATE-PWRVIA-01    : Large SMD power/EPAD thermal pad local vias (<=0.8 mm) & decoupling-cap GND via proximity
  8.  GATE-VIA-01       : Same-net non-endpoint via grazing clearance (<0.05 mm on signal nets, 1-hop chamfer exempt)
  9.  GATE-DETOUR-01    : 2-pin/3-pin non-power signal trace length vs Manhattan MST (>2.0x for MST >= 5 mm)
  10. GATE-BROADSIDE-01 : Adjacent unshielded signal-layer parallel overlap (>5.0 mm within 0.25 mm)
  11. GATE-PIN1-DOT     : External IC & connector Pin-1 silkscreen orientation dot coverage
  12. GATE-TIA-SUM      : (On-demand) All SUM_CH* nets: vias==1, 0 in inner layers (In1-In4), median<=14mm, max<=18mm
  13. GATE-TIA-GUARD    : (On-demand) All quad-TIA AD8608 ICs: center V_BIAS_MID star via, 4 radial arms (Pin 3/5/10/12),
                          and dual-side V_BIAS_MID equipotential guard rails isolating SUM_CH from power pins (Pin 4/11)
  14. GATE-TIA-KEEPOUT  : (On-demand) Local NO_POURS keepout regions on B.Cu & In1.Cu over all SUM_CH* nodes
  +   GATE-REGR-01      : Optional pre/post rework regression diff (--snapshot / --regression)
"""
from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from lceda_cli import LcedaCli

MIL_TO_MM = 0.0254

POWER_PAT = re.compile(
    r"(^|[/_\-])(gnd|agnd|dgnd|pgnd|sgnd|vss|vcc|vdd|vdda|vddd|vio|vbus|vbat|vin|vout|pwr|bias|pd_bias|v_bias|vref|ref|sw|ph|boot|bst|[np]\d+v|[+-]?\d+(\.\d+)?v)($|[/_\-])",
    re.I,
)
GND_PAT = re.compile(r"(^|[^A-Z0-9])(GND|AGND|DGND|PGND|SGND|AVSS|DVSS|REFGND)([^A-Z0-9]|$)", re.I)


def _is_gnd_net(net: str) -> bool:
    return bool(GND_PAT.search(net or ""))


def _is_power_net(net: str, plane_nets: set[str]) -> bool:
    if not net or net in plane_nets:
        return True
    short = net.rsplit("/", 1)[-1]
    if short.startswith(("+", "-")) and "V" in short.upper():
        return True
    return bool(POWER_PAT.search(short))


def _pad_edge_dist_mm(px: float, py: float, pw: float, ph: float, x: float, y: float) -> float:
    dx = max(0.0, abs(x - px) - pw * 0.5)
    dy = max(0.0, abs(y - py) - ph * 0.5)
    return math.hypot(dx, dy)


def _dist_pt_seg(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _manhattan_mst(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    if n < 2:
        return 0.0
    used = [False] * n
    dist = [float("inf")] * n
    dist[0] = 0.0
    total = 0.0
    for _ in range(n):
        u = -1
        best = float("inf")
        for i in range(n):
            if not used[i] and dist[i] < best:
                best = dist[i]
                u = i
        if u == -1:
            break
        used[u] = True
        total += best
        ux, uy = pts[u]
        for v in range(n):
            if not used[v]:
                d = abs(ux - pts[v][0]) + abs(uy - pts[v][1])
                if d < dist[v]:
                    dist[v] = d
    return total


def _parallel_overlap(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
    min_cos: float = 0.85,
) -> tuple[float, float]:
    vx, vy = a2[0] - a1[0], a2[1] - a1[1]
    la = math.hypot(vx, vy)
    wx, wy = b2[0] - b1[0], b2[1] - b1[1]
    lb = math.hypot(wx, wy)
    if la < 0.05 or lb < 0.05:
        return (0.0, 999.0)
    ux, uy = vx / la, vy / la
    if abs(ux * (wx / lb) + uy * (wy / lb)) < min_cos:
        return (0.0, 999.0)
    p1 = (b1[0] - a1[0]) * ux + (b1[1] - a1[1]) * uy
    p2 = (b2[0] - a1[0]) * ux + (b2[1] - a1[1]) * uy
    lo = max(0.0, min(p1, p2))
    hi = min(la, max(p1, p2))
    ov = max(0.0, hi - lo)
    if ov <= 1e-4:
        return (0.0, 999.0)
    mid_t = 0.5 * (lo + hi)
    mx, my = a1[0] + mid_t * ux, a1[1] + mid_t * uy
    tb = max(0.0, min(1.0, ((mx - b1[0]) * wx + (my - b1[1]) * wy) / (lb * lb)))
    perp = math.hypot(mx - (b1[0] + tb * wx), my - (b1[1] + tb * wy))
    return (ov, perp)


def extract_live_board(cli: LcedaCli, timeout: int = 180) -> dict[str, Any]:
    """Read live PCB geometry, DRC, pours, pads, vias, lines, silkscreen, and ratlines via JLCEDA Pro CLI."""
    js = r"""
    let drcPass = null;
    try {
      drcPass = await eda.pcb_Drc.check(true, false, true);
    } catch (e) {
      drcPass = { error: String(e) };
    }

    const comps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
    const allPads = (await eda.pcb_PrimitivePad.getAll()) || [];
    const lines = (await eda.pcb_PrimitiveLine.getAll()) || [];
    const vias = (await eda.pcb_PrimitiveVia.getAll()) || [];
    const pours = (await eda.pcb_PrimitivePour?.getAll?.().catch(() => [])) || [];
    const regions = (await eda.pcb_PrimitiveRegion?.getAll?.().catch(() => [])) || [];
    const polys = (await eda.pcb_PrimitivePolyline?.getAll?.().catch(() => [])) || [];

    let ratlinesTotal = 0;
    try {
      const r = await eda.pcb_Document.getRatlines();
      if (Array.isArray(r)) ratlinesTotal = r.length;
      else if (r && typeof r.total === "number") ratlinesTotal = r.total;
      else if (r && Array.isArray(r.items)) ratlinesTotal = r.items.length;
    } catch (e) {}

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
      if (des.startsWith("U_") || des.startsWith("J_") || /^(U|IC|J|CN|P)[0-9]/i.test(des)) {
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

    const viaList = vias.map(v => ({
      net: String(v.getState_Net ? v.getState_Net() : (v.net || "")),
      x: Number(v.getState_X ? v.getState_X() : (v.x || 0)),
      y: Number(v.getState_Y ? v.getState_Y() : (v.y || 0)),
      hole: Number(v.getState_HoleDiameter ? v.getState_HoleDiameter() : (v.holeDiameter || 8)),
      dia: Number(v.getState_Diameter ? v.getState_Diameter() : (v.diameter || 14)),
    }));

    const pourList = pours.map(p => ({
      id: String(p.getState_PrimitiveId ? p.getState_PrimitiveId() : (p.primitiveId || "")),
      name: String(p.getState_Name ? p.getState_Name() : (p.getState_PourName ? p.getState_PourName() : (p.name || ""))),
      net: String(p.getState_Net ? p.getState_Net() : (p.net || "")),
      layer: Number(p.getState_Layer ? p.getState_Layer() : (p.layer || 0)),
      area: p.getState_Area ? Number(p.getState_Area()) : -1,
    }));

    const regionList = regions.map(r => {
      let src = null;
      try { src = r.getState_ComplexPolygon?.()?.getSource?.() || null; } catch (e) {}
      return {
        id: String(r.getState_PrimitiveId ? r.getState_PrimitiveId() : (r.primitiveId || "")),
        name: String(r.getState_RegionName ? r.getState_RegionName() : (r.regionName || "")),
        layer: Number(r.getState_Layer ? r.getState_Layer() : (r.layer || 0)),
        ruleType: Array.isArray(r.getState_RuleType ? r.getState_RuleType() : r.ruleType)
          ? (r.getState_RuleType ? r.getState_RuleType() : r.ruleType).map(Number)
          : [],
        src,
      };
    });

    return {
      units: "mil",
      drcPass,
      counts: {
        components: comps.length,
        pads: allPads.length,
        componentPads: padList.length,
        copperLines: lineList.length,
        vias: viaList.length,
        pours: pourList.length,
        regions: regionList.length,
        ratlines: ratlinesTotal,
        activeICsAndConns: activeICs.length,
        pin1SilkDots: silkDots.length,
      },
      pads: padList,
      lines: lineList,
      vias: viaList,
      pours: pourList,
      regions: regionList,
      activeICs,
      silkDots,
    };
    """
    return cli.invoke(js, timeout=timeout)


def build_snapshot(raw: dict[str, Any]) -> dict[str, Any]:
    scale = 1.0 if raw.get("units") == "mm" else MIL_TO_MM
    net_len: dict[str, float] = defaultdict(float)
    net_min_w: dict[str, float] = {}
    net_vias: dict[str, int] = defaultdict(int)
    for l in raw.get("lines", []):
        net = str(l.get("net", ""))
        if not net:
            continue
        net_len[net] += math.hypot(l["x2"] - l["x1"], l["y2"] - l["y1"]) * scale
        w = float(l.get("w", 10.0)) * scale
        if net not in net_min_w or w < net_min_w[net]:
            net_min_w[net] = w
    for v in raw.get("vias", []):
        net = str(v.get("net", ""))
        if net:
            net_vias[net] += 1
    return {
        "ratlines": int(raw.get("counts", {}).get("ratlines", 0)),
        "nets": {
            n: {
                "length_mm": round(net_len[n], 3),
                "min_width_mm": round(net_min_w.get(n, 0.0), 4),
                "vias": net_vias.get(n, 0),
            }
            for n in sorted(set(net_len) | set(net_vias))
        },
    }


def _region_bbox_mm(src: Any, scale: float) -> tuple[float, float, float, float] | None:
    """Convert EasyEDA MathPolygon source array to (x_min, y_min, x_max, y_max) in mm.
    In EasyEDA Y-up Cartesian coords, ['R', x_left, y_top, w, h, rot, round] spans
    x in [x_left, x_left + w] and y in [y_top - h, y_top]."""
    if not isinstance(src, list) or not src:
        return None
    head = src[0]
    if head == "R" and len(src) >= 5:
        xl, yt, w, h = float(src[1]), float(src[2]), float(src[3]), float(src[4])
        x0, x1 = sorted((xl, xl + w))
        y0, y1 = sorted((yt - h, yt))
        return (x0 * scale, y0 * scale, x1 * scale, y1 * scale)
    if head == "CIRCLE" and len(src) >= 4:
        cx, cy, r = float(src[1]), float(src[2]), abs(float(src[3]))
        return ((cx - r) * scale, (cy - r) * scale, (cx + r) * scale, (cy + r) * scale)
    nums = [float(v) for v in src if isinstance(v, (int, float))]
    if len(nums) >= 4:
        xs = nums[0::2]
        ys = nums[1::2]
        return (min(xs) * scale, min(ys) * scale, max(xs) * scale, max(ys) * scale)
    return None


def _pt_in_bbox(x: float, y: float, bbox: tuple[float, float, float, float], tol: float = 0.05) -> bool:
    return (bbox[0] - tol <= x <= bbox[2] + tol) and (bbox[1] - tol <= y <= bbox[3] + tol)


def evaluate_board(
    raw: dict[str, Any],
    *,
    max_decap_gnd_via_mm: float = 4.0,
    max_detour: float = 2.0,
    outer_plane_max_mm: float = 10.0,
    tia_audit: bool | None = None,
    max_sum_median_mm: float = 14.0,
    max_sum_len_mm: float = 18.0,
    regression_snap: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run all 11 standard gates (+ 3 on-demand weak-light TIA gates + optional REGR-01)."""
    scale = 1.0 if raw.get("units") == "mm" else MIL_TO_MM

    pads_raw = raw.get("pads", [])
    lines_raw = raw.get("lines", [])
    vias_raw = raw.get("vias", [])
    pours_raw = raw.get("pours", [])
    active_ics_raw = raw.get("activeICs", [])
    silk_dots_raw = raw.get("silkDots", [])

    # Normalize to mm for all physical thresholds (1 mil = 0.0254 mm)
    pads_mm = [
        {
            "des": str(p.get("des", "")),
            "num": str(p.get("num", "")),
            "net": str(p.get("net", "")),
            "layer": int(p.get("layer", 1)),
            "x": float(p["x"]) * scale,
            "y": float(p["y"]) * scale,
            "w": float(p.get("w", 20.0)) * scale,
            "h": float(p.get("h", 20.0)) * scale,
        }
        for p in pads_raw
    ]
    lines_mm = [
        {
            "net": str(l.get("net", "")),
            "layer": int(l.get("layer", 1)),
            "x1": float(l["x1"]) * scale,
            "y1": float(l["y1"]) * scale,
            "x2": float(l["x2"]) * scale,
            "y2": float(l["y2"]) * scale,
            "w": float(l.get("w", 10.0)) * scale,
        }
        for l in lines_raw
        if math.hypot(float(l["x2"]) - float(l["x1"]), float(l["y2"]) - float(l["y1"])) > 1e-4
    ]
    vias_mm = [
        {
            "net": str(v.get("net", "")),
            "x": float(v["x"]) * scale,
            "y": float(v["y"]) * scale,
            "hole": float(v.get("hole", 8.0)) * scale,
            "dia": float(v.get("dia", 14.0)) * scale,
        }
        for v in vias_raw
    ]

    pad_nets = {p["net"] for p in pads_mm if p["net"]}
    copper_layers = sorted({l["layer"] for l in lines_mm} | {int(pr.get("layer", 0)) for pr in pours_raw if int(pr.get("layer", 0)) > 0} | {1, 2})
    inner_plane_layers: dict[int, set[str]] = defaultdict(set)
    inner_plane_nets: set[str] = set()
    all_pour_nets: set[str] = set()
    for pr in pours_raw:
        pnet = str(pr.get("net", ""))
        play = int(pr.get("layer", 0))
        if pnet:
            all_pour_nets.add(pnet)
            if play >= 15 and pnet in pad_nets:
                inner_plane_layers[play].add(pnet)
                inner_plane_nets.add(pnet)

    vias_by_net: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for v in vias_mm:
        if v["net"]:
            vias_by_net[v["net"]].append(v)

    pads_by_net: dict[str, list[dict[str, Any]]] = defaultdict(list)
    pads_by_comp: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in pads_mm:
        if p["net"]:
            pads_by_net[p["net"]].append(p)
        if p["des"]:
            pads_by_comp[p["des"]].append(p)

    segs_by_nl: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    segs_by_net: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in lines_mm:
        segs_by_nl[(s["net"], s["layer"])].append(s)
        if s["net"]:
            segs_by_net[s["net"]].append(s)

    def is_inside_pad_mm(x: float, y: float, net: str, layer: int | None = None) -> bool:
        for p in pads_by_net.get(net, ()):
            if layer is not None and p["layer"] not in (0, 12, layer):
                continue
            if abs(x - p["x"]) <= max(0.15, p["w"] * 0.5 + 0.05) and abs(y - p["y"]) <= max(0.15, p["h"] * 0.5 + 0.05):
                return True
        return False

    # -------------------------------------------------------------------------
    # 1. GATE-DRC
    # -------------------------------------------------------------------------
    drc_res = raw.get("drcPass")
    drc_total = sum(int(g.get("count", 0)) for g in drc_res) if isinstance(drc_res, list) else (0 if drc_res is True else -1)
    ratlines = int(raw.get("counts", {}).get("ratlines", 0))
    gate_drc = {
        "pass": drc_total == 0 and ratlines == 0,
        "total_errors": drc_total,
        "ratlines": ratlines,
        "result": drc_res,
    }

    # -------------------------------------------------------------------------
    # 2. GATE-PAD-CLR (easyeda-api-skill#29 blind spot: cross-designator clearance > 0)
    # -------------------------------------------------------------------------
    min_clr_mm = float("inf")
    violations_pad = []
    cell = 5.0
    pgrid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, p in enumerate(pads_mm):
        pgrid[(int(p["x"] // cell), int(p["y"] // cell))].append(idx)
    seen_pairs: set[tuple[int, int]] = set()
    for (gx, gy), idxs in pgrid.items():
        nbrs = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                nbrs.extend(pgrid.get((gx + dx, gy + dy), ()))
        for i in idxs:
            pi = pads_mm[i]
            for j in nbrs:
                if j <= i or (i, j) in seen_pairs:
                    continue
                seen_pairs.add((i, j))
                pj = pads_mm[j]
                if not pi["des"] or not pj["des"] or pi["des"] == pj["des"]:
                    continue
                if pi["layer"] != pj["layer"] and pi["layer"] not in (0, 12) and pj["layer"] not in (0, 12):
                    continue
                dx = abs(pi["x"] - pj["x"]) - 0.5 * (pi["w"] + pj["w"])
                dy = abs(pi["y"] - pj["y"]) - 0.5 * (pi["h"] + pj["h"])
                clr = math.hypot(dx, dy) if (dx > 0 and dy > 0) else max(dx, dy)
                if clr < min_clr_mm:
                    min_clr_mm = clr
                if clr <= 0.0:
                    violations_pad.append({
                        "a": f"{pi['des']}.{pi['num']}({pi['net']})",
                        "b": f"{pj['des']}.{pj['num']}({pj['net']})",
                        "clearance_mm": round(clr, 4),
                        "clearance_mil": round(clr / MIL_TO_MM, 3),
                        "same_net": pi["net"] == pj["net"],
                    })
    gate_pad_clr = {
        "pass": len(violations_pad) == 0 and math.isfinite(min_clr_mm),
        "pads_checked": len(pads_mm),
        "min_cross_designator_clearance_mil": round(min_clr_mm / MIL_TO_MM, 3) if math.isfinite(min_clr_mm) else None,
        "min_cross_designator_clearance_mm": round(min_clr_mm, 4) if math.isfinite(min_clr_mm) else None,
        "violation_count": len(violations_pad),
        "violations_sample": violations_pad[:15],
    }

    # -------------------------------------------------------------------------
    # 3. GATE-NET-EXIST (Live pour netlist existence whitelist — blocks silent phantom pours)
    # -------------------------------------------------------------------------
    pour_violations = []
    pour_summary = []
    for pr in pours_raw:
        pnet = str(pr.get("net", ""))
        play = int(pr.get("layer", 0))
        area = float(pr.get("area", -1.0))
        exists = bool(pnet and pnet in pad_nets)
        pour_summary.append({
            "id": pr.get("id", ""),
            "name": pr.get("name", ""),
            "net": pnet,
            "layer": play,
            "exists_in_pad_netlist": exists,
            "area": area,
        })
        if not pnet:
            pour_violations.append({"id": pr.get("id", ""), "layer": play, "net": pnet, "reason": "empty_net"})
        elif pad_nets and not exists:
            pour_violations.append({"id": pr.get("id", ""), "layer": play, "net": pnet, "reason": "net_not_in_live_pads"})
        if area == 0.0:
            pour_violations.append({"id": pr.get("id", ""), "layer": play, "net": pnet, "reason": "zero_filled_area"})
    gate_net_exist = {
        "pass": len(pour_violations) == 0 and len(pours_raw) > 0,
        "pours_checked": len(pours_raw),
        "live_pad_nets": len(pad_nets),
        "violation_count": len(pour_violations),
        "pours": pour_summary,
        "violations": pour_violations,
    }

    # -------------------------------------------------------------------------
    # 4. GATE-ANGLE-01 (<=95 deg bends + micro-chamfer disguised acute bends)
    # -------------------------------------------------------------------------
    pad_set_mil = {(p["net"], int(p["layer"]), round(float(p["x"])), round(float(p["y"]))) for p in pads_raw}
    via_set_mil = {(v["net"], round(float(v["x"])), round(float(v["y"]))) for v in vias_raw}
    endpoint_map: dict[tuple[str, int, int, int], list[tuple[float, float]]] = {}
    for l in lines_raw:
        vx, vy = float(l["x2"]) - float(l["x1"]), float(l["y2"]) - float(l["y1"])
        mag = math.hypot(vx, vy)
        if mag < 1e-3:
            continue
        k1 = (str(l["net"]), int(l["layer"]), round(float(l["x1"])), round(float(l["y1"])))
        k2 = (str(l["net"]), int(l["layer"]), round(float(l["x2"])), round(float(l["y2"])))
        endpoint_map.setdefault(k1, []).append((vx / mag, vy / mag))
        endpoint_map.setdefault(k2, []).append((-vx / mag, -vy / mag))

    angle_violations = []
    free_deg2_count = 0
    sum_tia_count = 0
    for k, vecs in endpoint_map.items():
        if len(vecs) < 2:
            continue
        is_pv = (k in pad_set_mil) or ((k[0], k[2], k[3]) in via_set_mil)
        for i in range(len(vecs)):
            for j in range(i + 1, len(vecs)):
                dot = max(-1.0, min(1.0, vecs[i][0] * vecs[j][0] + vecs[i][1] * vecs[j][1]))
                deg = math.degrees(math.acos(dot))
                if deg <= 95.0:
                    if len(vecs) == 2 and not is_pv:
                        free_deg2_count += 1
                    if k[0].startswith("SUM_CH") or k[0].startswith("TIA_OUT"):
                        sum_tia_count += 1
                    angle_violations.append({
                        "type": "corner_le_95",
                        "net": k[0],
                        "layer": k[1],
                        "x": k[2],
                        "y": k[3],
                        "angle_deg": round(deg, 1),
                        "degree": len(vecs),
                    })

    # Micro-chamfer folding check (bridge <= max(0.12 mm, 1.0 * W), eff_angle < 85 deg)
    micro_chamfer_violations = []
    for (net, lay), segs in segs_by_nl.items():
        adj: dict[tuple[float, float], list[tuple[float, float]]] = defaultdict(list)
        for s in segs:
            a = (round(s["x1"], 3), round(s["y1"], 3))
            b = (round(s["x2"], 3), round(s["y2"], 3))
            if a != b:
                adj[a].append(b)
                adj[b].append(a)
        seen_e: set[frozenset[tuple[float, float]]] = set()
        for s in segs:
            ak = (round(s["x1"], 3), round(s["y1"], 3))
            bk = (round(s["x2"], 3), round(s["y2"], 3))
            if ak == bk:
                continue
            ek = frozenset((ak, bk))
            if ek in seen_e:
                continue
            seen_e.add(ek)
            if len(adj.get(ak, ())) != 2 or len(adj.get(bk, ())) != 2:
                continue
            seg_len = math.hypot(bk[0] - ak[0], bk[1] - ak[1])
            if seg_len <= 0.001 or seg_len > max(0.12, 1.0 * s["w"]):
                continue
            if is_inside_pad_mm(ak[0], ak[1], net, lay) or is_inside_pad_mm(bk[0], bk[1], net, lay):
                continue
            a_ext = adj[ak][0] if adj[ak][1] == bk else adj[ak][1]
            b_ext = adj[bk][0] if adj[bk][1] == ak else adj[bk][1]
            if a_ext == b_ext or a_ext == bk or b_ext == ak:
                continue
            u1 = (a_ext[0] - ak[0], a_ext[1] - ak[1])
            u2 = (b_ext[0] - bk[0], b_ext[1] - bk[1])
            l1, l2 = math.hypot(*u1), math.hypot(*u2)
            if l1 < 0.08 or l2 < 0.08:
                continue
            cos_t = max(-1.0, min(1.0, (u1[0] * u2[0] + u1[1] * u2[1]) / (l1 * l2)))
            eff_ang = math.degrees(math.acos(cos_t))
            if eff_ang < 85.0:
                micro_chamfer_violations.append({
                    "type": "micro_chamfer_acute",
                    "net": net,
                    "layer": lay,
                    "bridge_mm": round(seg_len, 3),
                    "eff_angle_deg": round(eff_ang, 1),
                    "pos_mm": [round((ak[0] + bk[0]) * 0.5, 3), round((ak[1] + bk[1]) * 0.5, 3)],
                })

    all_angle_v = angle_violations + micro_chamfer_violations
    gate_angle_01 = {
        "pass": len(all_angle_v) == 0,
        "violation_count": len(all_angle_v),
        "corner_le_95_count": len(angle_violations),
        "micro_chamfer_count": len(micro_chamfer_violations),
        "free_deg2_bends": free_deg2_count,
        "sum_tia_violations": sum_tia_count,
        "violations_sample": all_angle_v[:15],
    }

    # -------------------------------------------------------------------------
    # 5. GATE-LOOP-01 (180-deg hairpin foldbacks & same-net collinear self-overlaps)
    # -------------------------------------------------------------------------
    loop_violations = []
    for (net, lay), segs in segs_by_nl.items():
        adj: dict[tuple[float, float], list[tuple[float, float]]] = defaultdict(list)
        for s in segs:
            a = (round(s["x1"], 3), round(s["y1"], 3))
            b = (round(s["x2"], 3), round(s["y2"], 3))
            if a != b:
                adj[a].append(b)
                adj[b].append(a)
        for v, nbrs in adj.items():
            if len(nbrs) < 2:
                continue
            for i in range(len(nbrs)):
                for j in range(i + 1, len(nbrs)):
                    u1 = (nbrs[i][0] - v[0], nbrs[i][1] - v[1])
                    u2 = (nbrs[j][0] - v[0], nbrs[j][1] - v[1])
                    l1, l2 = math.hypot(*u1), math.hypot(*u2)
                    if l1 > 1e-4 and l2 > 1e-4:
                        ang = math.degrees(math.acos(max(-1.0, min(1.0, (u1[0] * u2[0] + u1[1] * u2[1]) / (l1 * l2)))))
                        if ang < 15.0:
                            loop_violations.append({"type": "hairpin_180", "net": net, "layer": lay, "pos_mm": list(v), "angle_deg": round(ang, 1)})
        m = len(segs)
        for i in range(m):
            a1, a2 = (segs[i]["x1"], segs[i]["y1"]), (segs[i]["x2"], segs[i]["y2"])
            for j in range(i + 1, m):
                b1, b2 = (segs[j]["x1"], segs[j]["y1"]), (segs[j]["x2"], segs[j]["y2"])
                if max(a1[0], a2[0]) + 0.06 < min(b1[0], b2[0]) or min(a1[0], a2[0]) - 0.06 > max(b1[0], b2[0]):
                    continue
                if max(a1[1], a2[1]) + 0.06 < min(b1[1], b2[1]) or min(a1[1], a2[1]) - 0.06 > max(b1[1], b2[1]):
                    continue
                ov, perp = _parallel_overlap(a1, a2, b1, b2, min_cos=0.98)
                if ov > 0.06 and perp < 0.05:
                    loop_violations.append({"type": "collinear_overlap", "net": net, "layer": lay, "overlap_mm": round(ov, 3)})
    gate_loop_01 = {
        "pass": len(loop_violations) == 0,
        "violation_count": len(loop_violations),
        "violations_sample": loop_violations[:15],
    }

    # -------------------------------------------------------------------------
    # 6. GATE-PLANE-01 (Outer-layer F.Cu/B.Cu redundant plane-net bridges >10 mm or closed loops)
    # -------------------------------------------------------------------------
    plane_violations = []
    outer_plane_stats = []
    if len(copper_layers) > 2 and inner_plane_nets:
        for net in sorted(inner_plane_nets):
            for lay in (1, 2):
                segs = segs_by_nl.get((net, lay), [])
                if not segs:
                    continue
                nodes_o: list[tuple[float, float]] = []

                def oid(pt: tuple[float, float]) -> int:
                    for idx, np in enumerate(nodes_o):
                        if math.hypot(pt[0] - np[0], pt[1] - np[1]) < 0.12:
                            return idx
                    nodes_o.append(pt)
                    return len(nodes_o) - 1

                adj_o: dict[int, list[tuple[int, float]]] = defaultdict(list)
                edge_set_o: set[tuple[int, int]] = set()
                for s in segs:
                    u, v = oid((s["x1"], s["y1"])), oid((s["x2"], s["y2"]))
                    if u == v:
                        continue
                    seg_l = math.hypot(s["x2"] - s["x1"], s["y2"] - s["y1"])
                    adj_o[u].append((v, seg_l))
                    adj_o[v].append((u, seg_l))
                    edge_set_o.add((min(u, v), max(u, v)))

                visited_o: set[int] = set()
                for u in range(len(nodes_o)):
                    if u in visited_o:
                        continue
                    comp_nodes: set[int] = set()
                    st = [u]
                    visited_o.add(u)
                    while st:
                        cur = st.pop()
                        comp_nodes.add(cur)
                        for nb, _ in adj_o[cur]:
                            if nb not in visited_o:
                                visited_o.add(nb)
                                st.append(nb)
                    comp_edges = [(a, b) for (a, b) in edge_set_o if a in comp_nodes and b in comp_nodes]
                    comp_len = sum(seg_l for a in comp_nodes for b, seg_l in adj_o[a] if a < b)
                    has_loop = len(comp_edges) > len(comp_nodes) - 1
                    outer_plane_stats.append({"net": net, "layer": lay, "branch_len_mm": round(comp_len, 2), "closed_loop": has_loop})
                    if comp_len > outer_plane_max_mm or has_loop:
                        plane_violations.append({
                            "net": net,
                            "layer": lay,
                            "branch_len_mm": round(comp_len, 2),
                            "closed_loop": has_loop,
                            "sample_pos_mm": [round(nodes_o[u][0], 2), round(nodes_o[u][1], 2)],
                        })
    gate_plane_01 = {
        "pass": len(plane_violations) == 0,
        "inner_plane_nets": sorted(inner_plane_nets),
        "outer_branches_checked": len(outer_plane_stats),
        "max_outer_branch_mm": round(max((x["branch_len_mm"] for x in outer_plane_stats), default=0.0), 2),
        "violation_count": len(plane_violations),
        "violations_sample": plane_violations[:15],
    }

    # -------------------------------------------------------------------------
    # 7. GATE-PWRVIA-01 (EPAD / large power SMD local vias & decoupling-cap GND via proximity)
    # -------------------------------------------------------------------------
    pwrvia_errors = []
    pwrvia_warns = []
    epad_report = []
    decap_dists = []
    if len(copper_layers) > 2 and inner_plane_nets:
        gnd_plane_nets = {n for n in inner_plane_nets if _is_gnd_net(n)}
        decap_err_thr = max(6.0, max_decap_gnd_via_mm * 1.5)

        for des, cpads in sorted(pads_by_comp.items()):
            ref_u = des.upper()
            # 7a. Large SMD power/thermal pads (EPAD) on U/Q/D/L — checks BOTH inner-plane EPADs (AGND)
            #     AND non-GND thermal EPADs (e.g. U_LDO_N.13 on N5V_IN)!
            if re.match(r"^(U|Q|D|L)([0-9_]|$)", ref_u):
                for p in cpads:
                    if p["layer"] not in (1, 2) or not p["net"]:
                        continue
                    area = p["w"] * p["h"]
                    if area < 3.0 or min(p["w"], p["h"]) < 1.2:
                        continue
                    if not (_is_power_net(p["net"], inner_plane_nets | all_pour_nets)):
                        continue
                    dists = [_pad_edge_dist_mm(p["x"], p["y"], p["w"], p["h"], v["x"], v["y"]) for v in vias_by_net.get(p["net"], ())]
                    local_cnt = sum(1 for d in dists if d <= 0.8)
                    in_pad_cnt = sum(1 for d in dists if d <= 0.05)
                    nearest = min(dists) if dists else float("inf")
                    entry = {
                        "ref": des,
                        "pad": p["num"],
                        "net": p["net"],
                        "size_mm": [round(p["w"], 2), round(p["h"], 2)],
                        "in_pad_vias": in_pad_cnt,
                        "local_vias_0p8mm": local_cnt,
                        "nearest_via_mm": round(nearest, 3) if math.isfinite(nearest) else None,
                    }
                    epad_report.append(entry)
                    if local_cnt == 0:
                        pwrvia_errors.append({"type": "epad_zero_vias", **entry})

            # 7b. 2-pin SMD decoupling caps GND via proximity
            if gnd_plane_nets and re.match(r"^C([0-9_]|$)", ref_u):
                smd_pads = [p for p in cpads if p["layer"] in (1, 2)]
                if len(smd_pads) == 2:
                    p0, p1 = smd_pads[0], smd_pads[1]
                    gnd_p, pwr_p = None, None
                    if p0["net"] in gnd_plane_nets and p1["net"] and p1["net"] not in gnd_plane_nets:
                        gnd_p, pwr_p = p0, p1
                    elif p1["net"] in gnd_plane_nets and p0["net"] and p0["net"] not in gnd_plane_nets:
                        gnd_p, pwr_p = p1, p0
                    if gnd_p and pwr_p and _is_power_net(pwr_p["net"], inner_plane_nets | all_pour_nets):
                        nearest = min(
                            (_pad_edge_dist_mm(gnd_p["x"], gnd_p["y"], gnd_p["w"], gnd_p["h"], v["x"], v["y"]) for v in vias_by_net.get(gnd_p["net"], ())),
                            default=float("inf"),
                        )
                        decap_dists.append(nearest)
                        if nearest > max_decap_gnd_via_mm:
                            item = {
                                "type": "decap_gnd_via_far",
                                "ref": des,
                                "pad": gnd_p["num"],
                                "rail": pwr_p["net"],
                                "net": gnd_p["net"],
                                "nearest_via_mm": round(nearest, 3) if math.isfinite(nearest) else None,
                            }
                            if nearest >= decap_err_thr:
                                pwrvia_errors.append(item)
                            else:
                                pwrvia_warns.append(item)

    gate_pwrvia_01 = {
        "pass": len(pwrvia_errors) == 0,
        "epads_checked": len(epad_report),
        "epads": epad_report,
        "decaps_checked": len(decap_dists),
        "decaps_le_1p5mm": sum(1 for d in decap_dists if d <= 1.5),
        "max_decap_gnd_via_mm": round(max(decap_dists), 3) if decap_dists else None,
        "error_count": len(pwrvia_errors),
        "warn_count": len(pwrvia_warns),
        "errors": pwrvia_errors[:20],
        "warns": pwrvia_warns[:20],
    }

    # -------------------------------------------------------------------------
    # 8. GATE-VIA-01 (Same-net non-endpoint via grazing, exact 1-hop 0.45 mm exemption)
    # -------------------------------------------------------------------------
    via_errors = []
    via_warns = []
    for (net, lay), lsegs in segs_by_nl.items():
        if not net:
            continue
        is_pwr = _is_power_net(net, inner_plane_nets | all_pour_nets)
        vs = vias_by_net.get(net, [])
        if not vs:
            continue
        v_conn: dict[int, list[tuple[float, float]]] = defaultdict(list)
        for vi, v in enumerate(vs):
            for s in lsegs:
                if math.hypot(s["x1"] - v["x"], s["y1"] - v["y"]) < 0.04:
                    v_conn[vi].append((s["x2"], s["y2"]))
                elif math.hypot(s["x2"] - v["x"], s["y2"] - v["y"]) < 0.04:
                    v_conn[vi].append((s["x1"], s["y1"]))
        for s in lsegs:
            for vi, v in enumerate(vs):
                if is_inside_pad_mm(v["x"], v["y"], net, lay):
                    continue
                if math.hypot(s["x1"] - v["x"], s["y1"] - v["y"]) < 0.04 or math.hypot(s["x2"] - v["x"], s["y2"] - v["y"]) < 0.04:
                    continue
                if any(
                    (math.hypot(s["x1"] - cx, s["y1"] - cy) < 0.02 or math.hypot(s["x2"] - cx, s["y2"] - cy) < 0.02)
                    and math.hypot(cx - v["x"], cy - v["y"]) < 0.45
                    for cx, cy in v_conn.get(vi, ())
                ):
                    continue
                clr = _dist_pt_seg(v["x"], v["y"], s["x1"], s["y1"], s["x2"], s["y2"]) - v["dia"] * 0.5 - s["w"] * 0.5
                if clr < 0.05:
                    item = {"net": net, "layer": lay, "via_mm": [round(v["x"], 2), round(v["y"], 2)], "edge_clr_mm": round(clr, 3)}
                    if not is_pwr:
                        via_errors.append(item)
                    else:
                        via_warns.append(item)
    gate_via_01 = {
        "pass": len(via_errors) == 0,
        "error_count": len(via_errors),
        "warn_count": len(via_warns),
        "errors_sample": via_errors[:15],
    }

    # -------------------------------------------------------------------------
    # 9. GATE-DETOUR-01 (2-pin/3-pin non-power signal nets > 2.0x Manhattan MST for MST >= 5 mm)
    # -------------------------------------------------------------------------
    detour_violations = []
    max_detour_seen = 0.0
    for net, segs in segs_by_net.items():
        if _is_power_net(net, inner_plane_nets | all_pour_nets):
            continue
        npads = pads_by_net.get(net, [])
        if len(npads) not in (2, 3):
            continue
        mst = _manhattan_mst([(p["x"], p["y"]) for p in npads])
        if mst < 5.0:
            continue
        actual_l = sum(math.hypot(s["x2"] - s["x1"], s["y2"] - s["y1"]) for s in segs)
        ratio = actual_l / mst
        if ratio > max_detour_seen:
            max_detour_seen = ratio
        if ratio > max_detour:
            detour_violations.append({
                "net": net,
                "length_mm": round(actual_l, 2),
                "mst_mm": round(mst, 2),
                "ratio": round(ratio, 2),
            })
    gate_detour_01 = {
        "pass": len(detour_violations) == 0,
        "max_ratio_seen": round(max_detour_seen, 2),
        "violation_count": len(detour_violations),
        "violations": detour_violations,
    }

    # -------------------------------------------------------------------------
    # 10. GATE-BROADSIDE-01 (Unshielded adjacent signal layers parallel overlap > 5.0 mm within 0.25 mm)
    # -------------------------------------------------------------------------
    inner_layers = [lay for lay in copper_layers if lay >= 15]
    inner_kind: dict[int, str] = {}
    for lay in inner_layers:
        has_plane = lay in inner_plane_layers
        n_segs = sum(1 for s in lines_mm if s["layer"] == lay)
        inner_kind[lay] = "PLANE" if (has_plane and n_segs < 20) else "SIGNAL"
    adj_sig_pairs = [
        (inner_layers[i], inner_layers[i + 1])
        for i in range(len(inner_layers) - 1)
        if inner_kind.get(inner_layers[i]) == "SIGNAL" and inner_kind.get(inner_layers[i + 1]) == "SIGNAL"
    ]
    broadside_warns = []
    segs_by_layer: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for s in lines_mm:
        if s["net"]:
            segs_by_layer[s["layer"]].append(s)
    for l1, l2 in adj_sig_pairs:
        pair_ov: dict[tuple[str, str], float] = defaultdict(float)
        for sa in segs_by_layer.get(l1, ()):
            for sb in segs_by_layer.get(l2, ()):
                if sa["net"] == sb["net"]:
                    continue
                if max(sa["x1"], sa["x2"]) + 0.5 < min(sb["x1"], sb["x2"]) or min(sa["x1"], sa["x2"]) - 0.5 > max(sb["x1"], sb["x2"]):
                    continue
                if max(sa["y1"], sa["y2"]) + 0.5 < min(sb["y1"], sb["y2"]) or min(sa["y1"], sa["y2"]) - 0.5 > max(sb["y1"], sb["y2"]):
                    continue
                ov, perp = _parallel_overlap((sa["x1"], sa["y1"]), (sa["x2"], sa["y2"]), (sb["x1"], sb["y1"]), (sb["x2"], sb["y2"]))
                if ov > 0.05 and perp <= 0.25:
                    k = (sa["net"], sb["net"]) if sa["net"] < sb["net"] else (sb["net"], sa["net"])
                    pair_ov[k] += ov
        for (na, nb), tot in sorted(pair_ov.items(), key=lambda kv: -kv[1]):
            if tot > 5.0 and not (_is_power_net(na, inner_plane_nets) and _is_power_net(nb, inner_plane_nets)):
                broadside_warns.append({"layers": [l1, l2], "net_a": na, "net_b": nb, "overlap_mm": round(tot, 2)})
    gate_broadside_01 = {
        "pass": True,
        "adj_signal_pairs": adj_sig_pairs,
        "warn_count": len(broadside_warns),
        "warnings": broadside_warns[:15],
    }

    # -------------------------------------------------------------------------
    # 11. GATE-PIN1-DOT (External IC Pin-1 silkscreen orientation dot coverage)
    # -------------------------------------------------------------------------
    missing_pin1 = []
    for ic in active_ics_raw:
        target_silk = 4 if int(ic["layer"]) == 2 else 3
        p1x = float(ic.get("p1x", ic["x"]))
        p1y = float(ic.get("p1y", ic["y"]))
        found_dot = any(
            int(d["layer"]) == target_silk and math.hypot(float(d["x"]) - p1x, float(d["y"]) - p1y) <= 180.0
            for d in silk_dots_raw
        )
        if not found_dot:
            missing_pin1.append(ic["des"])
    gate_pin1_dot = {
        "pass": len(missing_pin1) == 0 and len(active_ics_raw) > 0,
        "active_ics_checked": len(active_ics_raw),
        "silk_dots_found": len(silk_dots_raw),
        "missing_count": len(missing_pin1),
        "missing_designators": missing_pin1,
    }

    gates: dict[str, Any] = {
        "GATE-DRC": gate_drc,
        "GATE-PAD-CLR": gate_pad_clr,
        "GATE-NET-EXIST": gate_net_exist,
        "GATE-ANGLE-01": gate_angle_01,
        "GATE-LOOP-01": gate_loop_01,
        "GATE-PLANE-01": gate_plane_01,
        "GATE-PWRVIA-01": gate_pwrvia_01,
        "GATE-VIA-01": gate_via_01,
        "GATE-DETOUR-01": gate_detour_01,
        "GATE-BROADSIDE-01": gate_broadside_01,
        "GATE-PIN1-DOT": gate_pin1_dot,
    }

    # -------------------------------------------------------------------------
    # On-Demand Weak-Light TIA Gates (12-14): auto-triggered when SUM_CH* nets exist
    # or explicitly enabled via --tia-audit (unified with `pin-pd-tia-pcb`)
    # -------------------------------------------------------------------------
    sum_nets = sorted([n for n in pad_nets if re.match(r"^SUM_CH\d+$", n, re.I)])
    enable_tia = (tia_audit is True) or (tia_audit is None and len(sum_nets) > 0)
    if enable_tia:
        # 12. GATE-TIA-SUM: vias == 1, 0 channels in inner layers (In1-In4), median <= 14 mm, max <= 18 mm
        sum_lengths: list[float] = []
        sum_vias_ne_1 = []
        sum_inner_ch = []
        sum_over_max = []
        for snet in sum_nets:
            segs = segs_by_net.get(snet, [])
            tot_len = sum(math.hypot(s["x2"] - s["x1"], s["y2"] - s["y1"]) for s in segs)
            sum_lengths.append(tot_len)
            vcnt = len(vias_by_net.get(snet, []))
            inner_lays = sorted({s["layer"] for s in segs if s["layer"] >= 15})
            if vcnt != 1:
                sum_vias_ne_1.append({"net": snet, "vias": vcnt, "length_mm": round(tot_len, 2)})
            if inner_lays:
                sum_inner_ch.append({"net": snet, "inner_layers": inner_lays, "length_mm": round(tot_len, 2)})
            if tot_len > max_sum_len_mm:
                sum_over_max.append({"net": snet, "length_mm": round(tot_len, 2)})
        med_len = statistics.median(sum_lengths) if sum_lengths else 0.0
        max_len = max(sum_lengths) if sum_lengths else 0.0
        min_len = min(sum_lengths) if sum_lengths else 0.0
        tia_sum_violations = len(sum_vias_ne_1) + len(sum_inner_ch) + len(sum_over_max) + (1 if med_len > max_sum_median_mm else 0)
        gates["GATE-TIA-SUM"] = {
            "pass": (
                len(sum_nets) > 0
                and len(sum_vias_ne_1) == 0
                and len(sum_inner_ch) == 0
                and med_len <= max_sum_median_mm
                and max_len <= max_sum_len_mm
            ),
            "channels_checked": len(sum_nets),
            "channels_via_eq_1": len(sum_nets) - len(sum_vias_ne_1),
            "channels_entering_inner": len(sum_inner_ch),
            "min_length_mm": round(min_len, 2),
            "median_length_mm": round(med_len, 2),
            "max_length_mm": round(max_len, 2),
            "thresholds_mm": {"median_max": max_sum_median_mm, "single_max": max_sum_len_mm},
            "violation_count": tia_sum_violations,
            "vias_ne_1_sample": sum_vias_ne_1[:10],
            "inner_layer_sample": sum_inner_ch[:10],
            "over_max_sample": sum_over_max[:10],
        }

        # 13. GATE-TIA-GUARD: Every quad-TIA AD8608 (U_TIA_Q*) must have:
        #   (a) >=1 V_BIAS_MID center star via inside package body
        #   (b) 4 symmetric radial routes on IC layer directly linking center via to Pin 3/5/10/12
        #   (c) 4 dual-side V_BIAS_MID equipotential guard rails isolating SUM_CH (Pin 2/6/9/13)
        #       from supply pins (Pin 4/11) between Pin 2/3, 5/6, 9/10, 12/13
        tia_ics = []
        for des, cpads in sorted(pads_by_comp.items()):
            sum_p = [p for p in cpads if re.match(r"^SUM_CH\d+$", p["net"], re.I)]
            vb_p = [p for p in cpads if p["net"] == "V_BIAS_MID"]
            if len(sum_p) >= 4 and len(vb_p) >= 4:
                tia_ics.append((des, cpads, sum_p, vb_p))

        vb_vias = vias_by_net.get("V_BIAS_MID", [])
        guard_violations = []
        ics_with_center_via = 0
        ics_with_4_radial = 0
        ics_with_4_guard_rails = 0

        for des, cpads, sum_p, vb_p in tia_ics:
            ic_lay = cpads[0]["layer"]
            xs = [p["x"] for p in cpads]
            ys = [p["y"] for p in cpads]
            cx = 0.5 * (min(xs) + max(xs))
            cy = 0.5 * (min(ys) + max(ys))
            body_w = max(1.0, max(xs) - min(xs))
            body_h = max(1.0, max(ys) - min(ys))

            # (a) Center V_BIAS_MID star via strictly inside central package cavity
            ctr_vias = [
                v for v in vb_vias
                if abs(v["x"] - cx) <= body_w * 0.38 and abs(v["y"] - cy) <= body_h * 0.42
            ]
            has_ctr_via = len(ctr_vias) >= 1
            if has_ctr_via:
                ics_with_center_via += 1

            # Local V_BIAS_MID copper graph on IC layer within local IC neighborhood
            local_vb_segs = [
                s for s in segs_by_nl.get(("V_BIAS_MID", ic_lay), [])
                if (
                    min(s["x1"], s["x2"]) <= cx + body_w * 0.85
                    and max(s["x1"], s["x2"]) >= cx - body_w * 0.85
                    and min(s["y1"], s["y2"]) <= cy + body_h * 0.95
                    and max(s["y1"], s["y2"]) >= cy - body_h * 0.95
                )
            ]

            # (b) Verify all 4 V_BIAS_MID pins (3, 5, 10, 12) connect on ic_lay to center via
            radial_connected = 0
            if has_ctr_via and local_vb_segs:
                # Build node graph of local_vb_segs
                pts_g: list[tuple[float, float]] = []

                def gid(px: float, py: float) -> int:
                    for idx_g, (gx, gy) in enumerate(pts_g):
                        if math.hypot(px - gx, py - gy) < 0.08:
                            return idx_g
                    pts_g.append((px, py))
                    return len(pts_g) - 1

                adj_g: dict[int, set[int]] = defaultdict(set)
                for s in local_vb_segs:
                    u, v = gid(s["x1"], s["y1"]), gid(s["x2"], s["y2"])
                    if u != v:
                        adj_g[u].add(v)
                        adj_g[v].add(u)
                # Also connect nodes lying on a segment interior (T-junction)
                for s in local_vb_segs:
                    u = gid(s["x1"], s["y1"])
                    for idx_g, (gx, gy) in enumerate(pts_g):
                        if idx_g != u and _dist_pt_seg(gx, gy, s["x1"], s["y1"], s["x2"], s["y2"]) < 0.06:
                            adj_g[u].add(idx_g)
                            adj_g[idx_g].add(u)
                # BFS from center via(s)
                start_nodes = set()
                for cv in ctr_vias:
                    for idx_g, (gx, gy) in enumerate(pts_g):
                        if math.hypot(gx - cv["x"], gy - cv["y"]) <= max(0.25, cv["dia"] * 0.7):
                            start_nodes.add(idx_g)
                visited_g = set(start_nodes)
                stack_g = list(start_nodes)
                while stack_g:
                    cur_g = stack_g.pop()
                    for nb_g in adj_g[cur_g]:
                        if nb_g not in visited_g:
                            visited_g.add(nb_g)
                            stack_g.append(nb_g)
                for vp in vb_p:
                    hit_vp = any(
                        abs(pts_g[idx_g][0] - vp["x"]) <= vp["w"] * 0.5 + 0.12
                        and abs(pts_g[idx_g][1] - vp["y"]) <= vp["h"] * 0.5 + 0.12
                        for idx_g in visited_g
                    )
                    if hit_vp:
                        radial_connected += 1
            has_4_radial = radial_connected >= 4
            if has_4_radial:
                ics_with_4_radial += 1

            # (c) Dual-side V_BIAS_MID equipotential guard rails isolating each SUM_CH pin from supply pin (Pin 4/11)
            # For each of the 4 V_BIAS_MID pins (3, 5, 10, 12), verify a V_BIAS_MID trace extends
            # outward past the pad row (|y - cy| >= |vp.y - cy| + 0.85 mm) on that pin's side,
            # sitting between the supply pin (Pin 4/11 at x≈cx) and the adjacent SUM_CH pin!
            guard_rails_ok = 0
            for vp in vb_p:
                side_y = 1.0 if vp["y"] > cy else -1.0
                side_x = 1.0 if vp["x"] > cx else -1.0
                # Find nearest SUM_CH pin on same row & side
                same_row_sum = [
                    sp for sp in sum_p
                    if (sp["y"] - cy) * side_y > 0 and (sp["x"] - cx) * side_x > 0
                ]
                sum_x = same_row_sum[0]["x"] if same_row_sum else (vp["x"] + side_x * 0.65)
                x_lo = min(cx, sum_x) + 0.10
                x_hi = max(cx, sum_x) - 0.10
                y_target = abs(vp["y"] - cy) + 0.85
                has_rail = False
                for s in local_vb_segs:
                    # Check if either endpoint or interior extends outward >= y_target inside the guard corridor
                    for ex, ey in ((s["x1"], s["y1"]), (s["x2"], s["y2"])):
                        if (ey - cy) * side_y >= y_target and (x_lo - 0.15 <= ex <= x_hi + 0.15):
                            has_rail = True
                            break
                    if has_rail:
                        break
                if has_rail:
                    guard_rails_ok += 1
            has_4_guards = guard_rails_ok >= 4
            if has_4_guards:
                ics_with_4_guard_rails += 1

            if not (has_ctr_via and has_4_radial and has_4_guards):
                guard_violations.append({
                    "ref": des,
                    "center_mm": [round(cx, 2), round(cy, 2)],
                    "center_star_vias": len(ctr_vias),
                    "radial_pins_connected": radial_connected,
                    "guard_rails_found": guard_rails_ok,
                })

        gates["GATE-TIA-GUARD"] = {
            "pass": len(tia_ics) > 0 and len(guard_violations) == 0,
            "tia_ics_checked": len(tia_ics),
            "ics_with_center_star_via": ics_with_center_via,
            "ics_with_4_radial_arms": ics_with_4_radial,
            "ics_with_4_guard_rails": ics_with_4_guard_rails,
            "violation_count": len(guard_violations),
            "violations_sample": guard_violations[:16],
        }

        # 14. GATE-TIA-KEEPOUT: NO_POURS (ruleType 7) keepout regions on B.Cu (L=2) & In1.Cu (L=15)
        # covering every SUM_CH* summing-node pad and short-trace projection
        regions_raw = raw.get("regions", [])
        bcu_keepouts: list[tuple[float, float, float, float]] = []
        in1_keepouts: list[tuple[float, float, float, float]] = []
        for reg in regions_raw:
            rtype = [int(x) for x in (reg.get("ruleType") or [])]
            if 7 not in rtype:  # EPCB_PrimitiveRegionRuleType.NO_POURS == 7
                continue
            bb = _region_bbox_mm(reg.get("src"), scale)
            if not bb:
                continue
            rlay = int(reg.get("layer", 0))
            if rlay in (2, 12):
                bcu_keepouts.append(bb)
            if rlay in (15, 12):
                in1_keepouts.append(bb)

        keepout_violations = []
        bcu_cov = 0
        in1_cov = 0
        for snet in sum_nets:
            bcu_pads = [p for p in pads_by_net.get(snet, []) if p["layer"] == 2]
            check_pts = [(p["x"], p["y"]) for p in bcu_pads]
            if not check_pts:
                check_pts = [(p["x"], p["y"]) for p in pads_by_net.get(snet, [])]
            via_pts = [(v["x"], v["y"]) for v in vias_by_net.get(snet, [])]
            ok_bcu = bool(check_pts) and all(any(_pt_in_bbox(px, py, bb, tol=0.10) for bb in bcu_keepouts) for px, py in check_pts)
            ok_in1 = bool(check_pts) and all(any(_pt_in_bbox(px, py, bb, tol=0.10) for bb in in1_keepouts) for px, py in (check_pts + via_pts))
            if ok_bcu:
                bcu_cov += 1
            if ok_in1:
                in1_cov += 1
            if not (ok_bcu and ok_in1):
                keepout_violations.append({"net": snet, "bcu_keepout": ok_bcu, "in1_keepout": ok_in1})

        gates["GATE-TIA-KEEPOUT"] = {
            "pass": len(sum_nets) > 0 and len(keepout_violations) == 0,
            "channels_checked": len(sum_nets),
            "bcu_keepout_regions": len(bcu_keepouts),
            "in1_keepout_regions": len(in1_keepouts),
            "bcu_channels_covered": bcu_cov,
            "in1_channels_covered": in1_cov,
            "violation_count": len(keepout_violations),
            "violations_sample": keepout_violations[:15],
        }

    # Optional GATE-REGR-01
    if regression_snap is not None:
        cur = build_snapshot(raw)
        regr_errs = []
        if cur["ratlines"] > regression_snap.get("ratlines", 0):
            regr_errs.append(f"ratlines regressed {regression_snap.get('ratlines', 0)} -> {cur['ratlines']}")
        for net, pinfo in regression_snap.get("nets", {}).items():
            cinfo = cur["nets"].get(net)
            if not cinfo:
                regr_errs.append(f"net {net} lost all traces/vias")
            elif pinfo["min_width_mm"] > 0 and cinfo["min_width_mm"] > 0 and cinfo["min_width_mm"] < pinfo["min_width_mm"] * 0.90:
                regr_errs.append(f"net {net} width shrunk {pinfo['min_width_mm']} -> {cinfo['min_width_mm']} mm")
        gates["GATE-REGR-01"] = {"pass": len(regr_errs) == 0, "error_count": len(regr_errs), "errors": regr_errs}

    all_pass = all(bool(g.get("pass")) for g in gates.values())
    schema_ver = "easyeda-pcb-audit/3.0-14gates-tia" if enable_tia else "easyeda-pcb-audit/2.0-11gates"
    return {
        "schema_version": schema_ver,
        "tia_audit_enabled": enable_tia,
        "all_pass": all_pass,
        "gates_passed": sum(1 for g in gates.values() if g.get("pass")),
        "gates_total": len(gates),
        "counts": raw.get("counts"),
        "gates": gates,
    }


def run_pcb_audit(
    cli: LcedaCli,
    out_json: Path | None = None,
    *,
    tia_audit: bool | None = None,
    snapshot_path: Path | None = None,
    regression_path: Path | None = None,
) -> dict[str, Any]:
    raw = extract_live_board(cli)
    if snapshot_path:
        snapshot_path.write_text(json.dumps(build_snapshot(raw), indent=2, ensure_ascii=False), encoding="utf-8")
    regr = json.loads(regression_path.read_text(encoding="utf-8")) if regression_path else None
    report = evaluate_board(raw, tia_audit=tia_audit, regression_snap=regr)
    if out_json:
        out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="EasyEDA Pro 11/14-Gate Pre-Fab PCB Audit Suite")
    ap.add_argument("--json", dest="out_json", type=Path, default=ROOT / "audits" / "tc3_pd64_pcb_audit.json")
    ap.add_argument("--tia-audit", action="store_true", default=None, help="Force-enable 3 weak-light TIA gates (auto-enabled if SUM_CH* nets exist)")
    ap.add_argument("--no-tia-audit", dest="tia_audit", action="store_false", help="Disable weak-light TIA gates (run base 11 gates only)")
    ap.add_argument("--snapshot", type=Path, default=None, help="Write pre-rework baseline snapshot JSON")
    ap.add_argument("--regression", type=Path, default=None, help="Compare against baseline snapshot JSON (GATE-REGR-01)")
    args = ap.parse_args()

    cli = LcedaCli()
    rep = run_pcb_audit(cli, args.out_json, tia_audit=args.tia_audit, snapshot_path=args.snapshot, regression_path=args.regression)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if rep["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

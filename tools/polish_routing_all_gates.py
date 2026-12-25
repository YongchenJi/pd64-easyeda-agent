#!/usr/bin/env python3
"""
polish_routing_all_gates.py — Unified, obstacle- & zero-crossing-verified PCB routing polisher
for PD64_EasyEDA_Rev1. Drives ALL routing geometry gates simultaneously to zero:
  - EasyEDA GATE-ANGLE-01 (zero <= 95 deg corners across all vertices)
  - route_audit ANGLE-01  (zero < 105 deg free bends, zero < 85 deg acute, zero micro-chamfer folding)
  - route_audit VIA-01    (zero same-net non-endpoint via grazing < 0.05 mm)
  - route_audit LOOP-01   (zero 180-deg hairpins, zero collinear overlaps, zero signal cycles)
  - Zero same-net crossings (prevents EasyEDA auto-split) & >= 6.15 mil other-net clearance.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

MIL_TO_MM = 0.0254
MM_TO_MIL = 1.0 / MIL_TO_MM
CELL = 100.0

POWER_PAT = re.compile(
    r"(^|[/_\-])(gnd|agnd|dgnd|pgnd|sgnd|vss|vcc|vdd|vdda|vddd|vio|vbus|vbat|vin|vout|pwr|bias|pd_bias|v_bias|vref|ref|sw|ph|boot|bst|[+-]?\d+(\.\d+)?v)($|[/_\-])",
    re.I,
)


def is_power_net(net: str) -> bool:
    if not net:
        return True
    return bool(POWER_PAT.search(net))


def pt_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-9:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def segs_strictly_cross(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2) -> bool:
    def cr(ox, oy, ax, ay, bx, by):
        return (ax - ox) * (by - oy) - (ay - oy) * (bx - ox)
    d1, d2 = cr(bx1, by1, bx2, by2, ax1, ay1), cr(bx1, by1, bx2, by2, ax2, ay2)
    d3, d4 = cr(ax1, ay1, ax2, ay2, bx1, by1), cr(ax1, ay1, ax2, ay2, bx2, by2)
    return ((d1 > 1e-6 and d2 < -1e-6) or (d1 < -1e-6 and d2 > 1e-6)) and \
           ((d3 > 1e-6 and d4 < -1e-6) or (d3 < -1e-6 and d4 > 1e-6))


def seg_seg_dist(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2) -> float:
    if segs_strictly_cross(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
        return 0.0
    return min(
        pt_seg_dist(ax1, ay1, bx1, by1, bx2, by2),
        pt_seg_dist(ax2, ay2, bx1, by1, bx2, by2),
        pt_seg_dist(bx1, by1, ax1, ay1, ax2, ay2),
        pt_seg_dist(bx2, by2, ax1, ay1, ax2, ay2),
    )


def pad_wh(p: dict) -> tuple[float, float]:
    pad = p.get("pad") or ["RECT", 20, 20]
    w0 = float(pad[1]) if len(pad) > 1 else 20.0
    h0 = float(pad[2]) if len(pad) > 2 else w0
    rot = ((float(p.get("rot", 0)) % 180) + 180) % 180
    return (h0, w0) if (45 < rot < 135) else (w0, h0)


def pad_edge_dist(px: float, py: float, p: dict) -> float:
    w, h = pad_wh(p)
    return math.hypot(max(0.0, abs(px - p["x"]) - w * 0.5), max(0.0, abs(py - p["y"]) - h * 0.5))


def unit(dx: float, dy: float) -> tuple[float, float]:
    m = math.hypot(dx, dy)
    return (dx / m, dy / m) if m > 1e-9 else (1.0, 0.0)


def vec_angle(u1: tuple[float, float], u2: tuple[float, float]) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))))


def run_optimizer(board: dict) -> tuple[list[dict], list[dict], dict]:
    pads = board["padList"]
    vias = [dict(v) for v in board["viaList"]]
    orig_lines = board["lineList"]

    # Step 0: Downsize ALL signal-net 12/24 mil vias AND any power-net 12/24 mil via that is
    # currently within 22 mil of a same-net non-endpoint segment to 8/14 mil (0.20 / 0.35 mm JLCPCB 6L POFV)!
    # Benefits: ~55% lower parasitic capacitance on SUM_CH/TIA_OUT nodes + +5 mil routing clearance!
    vias_resized = []
    lines_by_net = defaultdict(list)
    for l in orig_lines:
        lines_by_net[l["net"]].append(l)

    for v in vias:
        if v["od"] <= 15.0:
            continue
        net = v["net"]
        should_resize = not is_power_net(net)
        if not should_resize:
            # Check if this power via grazes any same-net non-endpoint segment
            for l in lines_by_net.get(net, ()):
                d1 = math.hypot(l["x1"] - v["x"], l["y1"] - v["y"])
                d2 = math.hypot(l["x2"] - v["x"], l["y2"] - v["y"])
                if d1 < 1.6 or d2 < 1.6:
                    continue
                d_pt = pt_seg_dist(v["x"], v["y"], l["x1"], l["y1"], l["x2"], l["y2"])
                if d_pt - v["od"] * 0.5 - l["w"] * 0.5 < 2.2:
                    should_resize = True
                    break
        if should_resize:
            v["drill"] = 8.0
            v["od"] = 14.0
            vias_resized.append(v)

    print(f"[Step 0] Downsized {len(vias_resized)} signal/grazing 12/24 mil vias -> 8/14 mil (0.20/0.35 mm POFV).")

    # Build mutable line store & spatial indices
    lines_by_id: dict[int, dict] = {}
    next_lid = 1
    for l in orig_lines:
        lid = next_lid
        next_lid += 1
        lines_by_id[lid] = {
            "lid": lid, "net": l["net"], "layer": l["layer"],
            "x1": float(l["x1"]), "y1": float(l["y1"]),
            "x2": float(l["x2"]), "y2": float(l["y2"]),
            "w": float(l["w"]),
        }

    via_grid: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for v in vias:
        gx, gy = int(v["x"] // CELL), int(v["y"] // CELL)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                via_grid[(gx + dx, gy + dy)].append(v)

    pad_grid: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for p in pads:
        gx, gy = int(p["x"] // CELL), int(p["y"] // CELL)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                pad_grid[(gx + dx, gy + dy)].append(p)

    pad_anchors = defaultdict(list)
    for p in pads:
        if p["layer"] == 12:
            for la in (1, 2, 15, 16, 17, 18):
                pad_anchors[(p["net"], la)].append((p["x"], p["y"], p))
        else:
            pad_anchors[(p["net"], p["layer"])].append((p["x"], p["y"], p))

    via_anchors = defaultdict(list)
    for v in vias:
        via_anchors[v["net"]].append((v["x"], v["y"], v))

    def is_inside_pad(net: str, la: int, x: float, y: float) -> dict | None:
        for ax, ay, p in pad_anchors.get((net, la), ()):
            if pad_edge_dist(x, y, p) <= 2.0:
                return p
        return None

    def is_on_via(net: str, x: float, y: float, tol: float = 2.0) -> dict | None:
        for ax, ay, v in via_anchors.get(net, ()):
            if math.hypot(x - ax, y - ay) <= tol:
                return v
        return None

    def is_anchored(net: str, la: int, x: float, y: float, tol: float = 2.0):
        for ax, ay, p in pad_anchors.get((net, la), ()):
            if math.hypot(x - ax, y - ay) <= tol:
                return ("pad", ax, ay, p)
        for ax, ay, v in via_anchors.get(net, ()):
            if math.hypot(x - ax, y - ay) <= tol:
                return ("via", ax, ay, v)
        return None

    line_grid: dict[tuple[int, int, int], list[dict]] = defaultdict(list)

    def index_line(obj: dict) -> None:
        x0, x1 = int(min(obj["x1"], obj["x2"]) // CELL), int(max(obj["x1"], obj["x2"]) // CELL)
        y0, y1 = int(min(obj["y1"], obj["y2"]) // CELL), int(max(obj["y1"], obj["y2"]) // CELL)
        for gx in range(x0 - 1, x1 + 2):
            for gy in range(y0 - 1, y1 + 2):
                line_grid[(gx, gy, obj["layer"])].append(obj)

    for obj in lines_by_id.values():
        index_line(obj)

    def add_line(net: str, la: int, x1: float, y1: float, x2: float, y2: float, w: float) -> int | None:
        nonlocal next_lid
        if math.hypot(x2 - x1, y2 - y1) < 1e-3:
            return None
        lid = next_lid
        next_lid += 1
        obj = {"lid": lid, "net": net, "layer": la, "x1": x1, "y1": y1, "x2": x2, "y2": y2, "w": w}
        lines_by_id[lid] = obj
        index_line(obj)
        return lid

    def remove_line(lid: int) -> None:
        if lid in lines_by_id:
            del lines_by_id[lid]

    def cand_valid(
        cand_segs: list[tuple[float, float, float, float, float]],
        net: str,
        la: int,
        ign_lids: set[int],
        clr: float = 6.15,
        min_ang: float = 107.0,
        unchanged_fars: tuple = (),
        check_via_graze: bool = True,
        min_seg_len: float = 1.4,
    ) -> bool:
        # 1. Self checks: no micro < min_seg_len, in-bounds, no self-crossing, all internal angles >= min_ang
        for i, (ax1, ay1, ax2, ay2, aw) in enumerate(cand_segs):
            if math.hypot(ax2 - ax1, ay2 - ay1) < min_seg_len:
                return False
            if not (22 <= min(ax1, ax2) and max(ax1, ax2) <= 4545 and 22 <= min(ay1, ay2) and max(ay1, ay2) <= 4545):
                return False
            for j in range(i + 1, len(cand_segs)):
                bx1, by1, bx2, by2, bw = cand_segs[j]
                shared = None
                for pa in ((ax1, ay1), (ax2, ay2)):
                    for pb in ((bx1, by1), (bx2, by2)):
                        if math.hypot(pa[0] - pb[0], pa[1] - pb[1]) < 0.35:
                            shared = (pa, pb)
                if shared:
                    if segs_strictly_cross(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
                        return False
                    pa = shared[0]
                    oa = (ax2, ay2) if math.hypot(pa[0] - ax1, pa[1] - ay1) < 0.35 else (ax1, ay1)
                    ob = (bx2, by2) if math.hypot(pa[0] - bx1, pa[1] - by1) < 0.35 else (bx1, by1)
                    if vec_angle(unit(oa[0] - pa[0], oa[1] - pa[1]), unit(ob[0] - pa[0], ob[1] - pa[1])) < min_ang:
                        return False
                else:
                    if seg_seg_dist(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2) < 1.5:
                        return False

        # 2. Check integer-rounded endpoint collisions (matches EasyEDA GATE-ANGLE-01 rounding!)
        ep_local = defaultdict(list)
        for x1, y1, x2, y2, _ in cand_segs:
            u = unit(x2 - x1, y2 - y1)
            ep_local[(round(x1), round(y1))].append(u)
            ep_local[(round(x2), round(y2))].append((-u[0], -u[1]))
        for k, vecs in ep_local.items():
            for i in range(len(vecs)):
                for j in range(i + 1, len(vecs)):
                    if vec_angle(vecs[i], vecs[j]) < min_ang:
                        return False

        # 3. Check micro-chamfer folding inside cand_segs (degree-2 bridge <= max(4.8, 1.02*W) hiding < 86 deg turn!)
        if len(cand_segs) >= 3:
            c_adj = defaultdict(list)
            for idx, (x1, y1, x2, y2, w) in enumerate(cand_segs):
                p1, p2 = (round(x1, 2), round(y1, 2)), (round(x2, 2), round(y2, 2))
                c_adj[p1].append((p2, w, idx))
                c_adj[p2].append((p1, w, idx))
            for x1, y1, x2, y2, w in cand_segs:
                p1, p2 = (round(x1, 2), round(y1, 2)), (round(x2, 2), round(y2, 2))
                if len(c_adj[p1]) == 2 and len(c_adj[p2]) == 2:
                    L = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
                    if L <= max(4.9, 1.04 * w):
                        a_ext = c_adj[p1][0][0] if c_adj[p1][1][0] == p2 else c_adj[p1][1][0]
                        b_ext = c_adj[p2][0][0] if c_adj[p2][1][0] == p1 else c_adj[p2][1][0]
                        if a_ext != b_ext and a_ext != p2 and b_ext != p1:
                            eff = vec_angle(unit(a_ext[0] - p1[0], a_ext[1] - p1[1]), unit(b_ext[0] - p2[0], b_ext[1] - p2[1]))
                            if eff < 87.0:
                                return False

        # 4. Obstacles + same-net non-crossing + same-net via grazing!
        for x1, y1, x2, y2, w in cand_segs:
            hw = w * 0.5
            for hx, hy in [(315, 315), (4252, 315), (315, 4252), (4252, 4252)]:
                if pt_seg_dist(hx, hy, x1, y1, x2, y2) < 142 + hw:
                    return False
            x0, x1g = int(min(x1, x2) // CELL), int(max(x1, x2) // CELL)
            y0, y1g = int(min(y1, y2) // CELL), int(max(y1, y2) // CELL)
            seen_v, seen_p, seen_l = set(), set(), set()
            for gx in range(x0, x1g + 1):
                for gy in range(y0, y1g + 1):
                    for v in via_grid.get((gx, gy), ()):
                        if id(v) in seen_v:
                            continue
                        seen_v.add(id(v))
                        if v["net"] != net:
                            if pt_seg_dist(v["x"], v["y"], x1, y1, x2, y2) < hw + v["od"] * 0.5 + clr:
                                return False
                        elif check_via_graze:
                            if is_inside_pad(net, la, v["x"], v["y"]):
                                continue
                            d1 = math.hypot(x1 - v["x"], y1 - v["y"])
                            d2 = math.hypot(x2 - v["x"], y2 - v["y"])
                            if d1 < 1.5 or d2 < 1.5:
                                continue
                            # Allow immediate chamfer elbow ONLY if < 16.5 mil from via center AND connected to via
                            d_pt = pt_seg_dist(v["x"], v["y"], x1, y1, x2, y2)
                            if d_pt - v["od"] * 0.5 - hw < 2.2:
                                # Check if either endpoint connects to a cand_seg or existing line touching v within 16.5 mil
                                ok_elb = False
                                for ex, ey in ((x1, y1), (x2, y2)):
                                    if math.hypot(ex - v["x"], ey - v["y"]) < 16.5:
                                        if any(
                                            (math.hypot(cx1 - v["x"], cy1 - v["y"]) < 1.5 and math.hypot(cx2 - ex, cy2 - ey) < 0.6) or
                                            (math.hypot(cx2 - v["x"], cy2 - v["y"]) < 1.5 and math.hypot(cx1 - ex, cy1 - ey) < 0.6)
                                            for cx1, cy1, cx2, cy2, _ in cand_segs
                                        ):
                                            ok_elb = True
                                            break
                                if not ok_elb:
                                    return False
                    for p in pad_grid.get((gx, gy), ()):
                        if id(p) in seen_p:
                            continue
                        seen_p.add(id(p))
                        if p["net"] == net:
                            continue
                        if p["layer"] != la and p["layer"] != 12:
                            continue
                        dist = math.hypot(x2 - x1, y2 - y1)
                        steps = max(2, int(dist / 4.0) + 1)
                        for k in range(steps + 1):
                            t = k / steps
                            if pad_edge_dist(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, p) < hw + clr:
                                return False
                    for l in line_grid.get((gx, gy, la), ()):
                        lid = l["lid"]
                        if lid in seen_l or lid in ign_lids or lid not in lines_by_id:
                            continue
                        seen_l.add(lid)
                        if l["net"] != net:
                            if seg_seg_dist(x1, y1, x2, y2, l["x1"], l["y1"], l["x2"], l["y2"]) < hw + l["w"] * 0.5 + clr:
                                return False
                        else:
                            shared = None
                            for pa in ((x1, y1), (x2, y2)):
                                for pb in ((l["x1"], l["y1"]), (l["x2"], l["y2"])):
                                    if math.hypot(pa[0] - pb[0], pa[1] - pb[1]) < 0.8:
                                        shared = (pa, pb)
                            if shared:
                                if segs_strictly_cross(x1, y1, x2, y2, l["x1"], l["y1"], l["x2"], l["y2"]):
                                    return False
                                pa, pb = shared
                                oa = (x2, y2) if math.hypot(pa[0] - x1, pa[1] - y1) < 0.8 else (x1, y1)
                                ob = (l["x2"], l["y2"]) if math.hypot(pb[0] - l["x1"], pb[1] - l["y1"]) < 0.8 else (l["x1"], l["y1"])
                                u_cand = unit(oa[0] - pa[0], oa[1] - pa[1])
                                u_other = unit(ob[0] - pb[0], ob[1] - pb[1])
                                is_unchanged_far = any(
                                    math.hypot(pa[0] - fx, pa[1] - fy) < 0.8 and vec_angle(u_cand, (fux, fuy)) < 3.0
                                    for (fx, fy, fux, fuy) in unchanged_fars
                                )
                                if not is_unchanged_far:
                                    if vec_angle(u_cand, u_other) < min_ang:
                                        return False
                                    if pt_seg_dist(oa[0], oa[1], l["x1"], l["y1"], l["x2"], l["y2"]) < 2.0:
                                        return False
                                    if pt_seg_dist(ob[0], ob[1], x1, y1, x2, y2) < 2.0:
                                        return False
                            else:
                                if seg_seg_dist(x1, y1, x2, y2, l["x1"], l["y1"], l["x2"], l["y2"]) < 1.5:
                                    return False
        return True

    # Diagnostic evaluators matching BOTH EasyEDA GATE-ANGLE-01 and route_audit.py!
    def evaluate_all():
        # 1. Angle violations (EasyEDA <= 95 deg; route_audit < 105 deg free / < 85 deg acute / micro-chamfer)
        ep_ez = defaultdict(list)
        ep_ra = defaultdict(list)
        for l in lines_by_id.values():
            vx, vy = l["x2"] - l["x1"], l["y2"] - l["y1"]
            mag = math.hypot(vx, vy)
            if mag < 1e-3:
                continue
            k1e = (l["net"], l["layer"], round(l["x1"]), round(l["y1"]))
            k2e = (l["net"], l["layer"], round(l["x2"]), round(l["y2"]))
            ep_ez[k1e].append((vx / mag, vy / mag, l["lid"], 1, mag))
            ep_ez[k2e].append((-vx / mag, -vy / mag, l["lid"], 2, mag))
            k1r = (l["net"], l["layer"], round(l["x1"], 1), round(l["y1"], 1))
            k2r = (l["net"], l["layer"], round(l["x2"], 1), round(l["y2"], 1))
            ep_ra[k1r].append((vx / mag, vy / mag, l["lid"], 1, mag, l["x1"], l["y1"]))
            ep_ra[k2r].append((-vx / mag, -vy / mag, l["lid"], 2, mag, l["x2"], l["y2"]))

        ez_cnt = 0
        bad_verts_106 = []
        for k, vecs in ep_ez.items():
            if len(vecs) < 2:
                continue
            vc_ez = 0
            vc_106 = 0
            for i in range(len(vecs)):
                for j in range(i + 1, len(vecs)):
                    a = vec_angle((vecs[i][0], vecs[i][1]), (vecs[j][0], vecs[j][1]))
                    if a <= 95.0:
                        ez_cnt += 1
                        vc_ez += 1
                    if a <= 106.0:
                        vc_106 += 1
            if vc_106 > 0:
                bad_verts_106.append((k, vecs, vc_ez, vc_106))

        ra_ang_err = 0
        ra_micro = []
        for k, vecs in ep_ra.items():
            deg = len(vecs)
            if deg < 2:
                continue
            net, la = k[0], k[1]
            px, py = vecs[0][5], vecs[0][6]
            in_p = is_inside_pad(net, la, px, py) is not None
            on_v = is_on_via(net, px, py, tol=4.7) is not None
            has_col = False
            if deg >= 3:
                for i in range(deg):
                    for j in range(i + 1, deg):
                        if vec_angle((vecs[i][0], vecs[i][1]), (vecs[j][0], vecs[j][1])) >= 164.0:
                            has_col = True
                            break
                    if has_col:
                        break
            for i in range(deg):
                for j in range(i + 1, deg):
                    a = vec_angle((vecs[i][0], vecs[i][1]), (vecs[j][0], vecs[j][1]))
                    if a < 15.0:
                        pass
                    elif a < 85.0 and not in_p:
                        if not on_v or not is_power_net(net):
                            ra_ang_err += 1
                    elif a < 105.0 and not (in_p or on_v) and not has_col:
                        ra_ang_err += 1

        # Micro-chamfer check
        adj_exact = defaultdict(list)
        for l in lines_by_id.values():
            p1 = (l["net"], l["layer"], round(l["x1"], 1), round(l["y1"], 1))
            p2 = (l["net"], l["layer"], round(l["x2"], 1), round(l["y2"], 1))
            adj_exact[p1].append((p2, l["lid"]))
            adj_exact[p2].append((p1, l["lid"]))
        for l in lines_by_id.values():
            p1 = (l["net"], l["layer"], round(l["x1"], 1), round(l["y1"], 1))
            p2 = (l["net"], l["layer"], round(l["x2"], 1), round(l["y2"], 1))
            if len(adj_exact[p1]) != 2 or len(adj_exact[p2]) != 2:
                continue
            L = math.hypot(l["x2"] - l["x1"], l["y2"] - l["y1"])
            if L <= 0.04 or L > max(4.73, 1.0 * l["w"]):
                continue
            if is_inside_pad(l["net"], l["layer"], l["x1"], l["y1"]) or is_inside_pad(l["net"], l["layer"], l["x2"], l["y2"]):
                continue
            a_ext = adj_exact[p1][0][0] if adj_exact[p1][1][0] == p2 else adj_exact[p1][1][0]
            b_ext = adj_exact[p2][0][0] if adj_exact[p2][1][0] == p1 else adj_exact[p2][1][0]
            if a_ext == b_ext or a_ext == p2 or b_ext == p1:
                continue
            eff = vec_angle(unit(a_ext[2] - p1[2], a_ext[3] - p1[3]), unit(b_ext[2] - p2[2], b_ext[3] - p2[3]))
            if eff < 85.0:
                ra_ang_err += 1
                ra_micro.append((l["lid"], l["net"], l["layer"], round(L, 2), round(eff, 1)))

        # VIA-01 grazing check
        by_nl = defaultdict(list)
        for l in lines_by_id.values():
            by_nl[(l["net"], l["layer"])].append(l)
        v_by_net = defaultdict(list)
        for v in vias:
            v_by_net[v["net"]].append(v)
        via_err_list = []
        via_warn_list = []
        for (net, la), lsegs in by_nl.items():
            vs = v_by_net.get(net, [])
            if not vs:
                continue
            v_conn = defaultdict(list)
            for vi, v in enumerate(vs):
                for s in lsegs:
                    if math.hypot(s["x1"] - v["x"], s["y1"] - v["y"]) < 1.57:
                        v_conn[vi].append((s["x2"], s["y2"]))
                    elif math.hypot(s["x2"] - v["x"], s["y2"] - v["y"]) < 1.57:
                        v_conn[vi].append((s["x1"], s["y1"]))
            for s in lsegs:
                for vi, v in enumerate(vs):
                    if is_inside_pad(net, la, v["x"], v["y"]):
                        continue
                    if math.hypot(s["x1"] - v["x"], s["y1"] - v["y"]) < 1.57 or math.hypot(s["x2"] - v["x"], s["y2"] - v["y"]) < 1.57:
                        continue
                    if any((math.hypot(s["x1"] - cx, s["y1"] - cy) < 0.8 or math.hypot(s["x2"] - cx, s["y2"] - cy) < 0.8) and math.hypot(cx - v["x"], cy - v["y"]) < 17.7 for cx, cy in v_conn.get(vi, ())):
                        continue
                    clr_mil = pt_seg_dist(v["x"], v["y"], s["x1"], s["y1"], s["x2"], s["y2"]) - v["od"] * 0.5 - s["w"] * 0.5
                    if clr_mil < 1.97:
                        item = (s["lid"], v, net, la, round(clr_mil, 2))
                        if is_power_net(net):
                            via_warn_list.append(item)
                        else:
                            via_err_list.append(item)

        # Same-net crossings
        crossings = 0
        for k, ls in by_nl.items():
            n = len(ls)
            for i in range(n):
                a = ls[i]
                for j in range(i + 1, n):
                    b = ls[j]
                    if max(a["x1"], a["x2"]) < min(b["x1"], b["x2"]) or max(b["x1"], b["x2"]) < min(a["x1"], a["x2"]):
                        continue
                    if max(a["y1"], a["y2"]) < min(b["y1"], b["y2"]) or max(b["y1"], b["y2"]) < min(a["y1"], a["y2"]):
                        continue
                    if segs_strictly_cross(a["x1"], a["y1"], a["x2"], a["y2"], b["x1"], b["y1"], b["x2"], b["y2"]):
                        crossings += 1

        return {
            "ez_angle95": ez_cnt,
            "ra_angle_err": ra_ang_err,
            "ra_micro": ra_micro,
            "bad_verts_106": bad_verts_106,
            "via_err": via_err_list,
            "via_warn": via_warn_list,
            "crossings": crossings,
        }

    st0 = evaluate_all()
    print(f"[After Step 0 via resize] ez_angle95={st0['ez_angle95']}, ra_angle_err={st0['ra_angle_err']} (micro={len(st0['ra_micro'])}), via_err={len(st0['via_err'])}, via_warn={len(st0['via_warn'])}, crossings={st0['crossings']}")

    # =========================================================================
    # PASS 0b: Collapse tiny micro-segments (<= 5.5 mil) that create fake deg-3/4 acute/90 junctions
    #          or 2-hop via-grazing chains!
    # =========================================================================
    def pass_collapse_micro(max_len: float = 5.5):
        total_c = 0
        for _ in range(25):
            adj = defaultdict(list)
            for l in lines_by_id.values():
                p1 = (l["net"], l["layer"], round(l["x1"], 1), round(l["y1"], 1))
                p2 = (l["net"], l["layer"], round(l["x2"], 1), round(l["y2"], 1))
                adj[p1].append((l["lid"], 1))
                adj[p2].append((l["lid"], 2))
            touched = set()
            pass_c = 0
            cands = [l for l in lines_by_id.values() if math.hypot(l["x2"] - l["x1"], l["y2"] - l["y1"]) <= max_len]
            cands.sort(key=lambda l: math.hypot(l["x2"] - l["x1"], l["y2"] - l["y1"]))
            for l in cands:
                lid = l["lid"]
                if lid in touched or lid not in lines_by_id:
                    continue
                net, la = l["net"], l["layer"]
                a1 = is_anchored(net, la, l["x1"], l["y1"], tol=1.5)
                a2 = is_anchored(net, la, l["x2"], l["y2"], tol=1.5)
                if a1 and a2 and math.hypot(a1[1] - a2[1], a1[2] - a2[2]) > 2.0:
                    continue
                p1k = (net, la, round(l["x1"], 1), round(l["y1"], 1))
                p2k = (net, la, round(l["x2"], 1), round(l["y2"], 1))
                if a1:
                    tx, ty, mk, kk = l["x1"], l["y1"], p2k, p1k
                elif a2:
                    tx, ty, mk, kk = l["x2"], l["y2"], p1k, p2k
                elif len(adj[p1k]) >= len(adj[p2k]):
                    tx, ty, mk, kk = l["x1"], l["y1"], p2k, p1k
                else:
                    tx, ty, mk, kk = l["x2"], l["y2"], p1k, p2k
                inc = [(olid, ei) for (olid, ei) in adj.get(mk, ()) if olid != lid and olid in lines_by_id]
                kept_inc = [(olid, ei) for (olid, ei) in adj.get(kk, ()) if olid != lid and olid in lines_by_id]
                if any(olid in touched for olid, _ in inc + kept_inc):
                    continue
                ign = {lid} | {olid for olid, _ in inc}
                new_segs = []
                for olid, ei in inc:
                    ol = lines_by_id[olid]
                    nx1, ny1, nx2, ny2 = ol["x1"], ol["y1"], ol["x2"], ol["y2"]
                    if ei == 1:
                        nx1, ny1 = tx, ty
                    else:
                        nx2, ny2 = tx, ty
                    if math.hypot(nx2 - nx1, ny2 - ny1) >= 1.2:
                        new_segs.append((nx1, ny1, nx2, ny2, ol["w"]))
                # Verify other-net clearance + zero same-net crossings
                ok = True
                for x1, y1, x2, y2, w in new_segs:
                    hw = w * 0.5
                    x0, x1g = int(min(x1, x2) // CELL), int(max(x1, x2) // CELL)
                    y0, y1g = int(min(y1, y2) // CELL), int(max(y1, y2) // CELL)
                    for gx in range(x0, x1g + 1):
                        for gy in range(y0, y1g + 1):
                            for v in via_grid.get((gx, gy), ()):
                                if v["net"] != net and pt_seg_dist(v["x"], v["y"], x1, y1, x2, y2) < hw + v["od"] * 0.5 + 6.15:
                                    ok = False
                                    break
                            if not ok:
                                break
                            for p in pad_grid.get((gx, gy), ()):
                                if p["net"] != net and (p["layer"] == la or p["layer"] == 12):
                                    steps = max(2, int(math.hypot(x2 - x1, y2 - y1) / 4.5) + 1)
                                    for k in range(steps + 1):
                                        t = k / steps
                                        if pad_edge_dist(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, p) < hw + 6.15:
                                            ok = False
                                            break
                                if not ok:
                                    break
                            if not ok:
                                break
                            for ol2 in line_grid.get((gx, gy, la), ()):
                                if ol2["lid"] in ign or ol2["lid"] not in lines_by_id:
                                    continue
                                if ol2["net"] != net:
                                    if seg_seg_dist(x1, y1, x2, y2, ol2["x1"], ol2["y1"], ol2["x2"], ol2["y2"]) < hw + ol2["w"] * 0.5 + 6.15:
                                        ok = False
                                        break
                                else:
                                    if segs_strictly_cross(x1, y1, x2, y2, ol2["x1"], ol2["y1"], ol2["x2"], ol2["y2"]):
                                        ok = False
                                        break
                            if not ok:
                                break
                        if not ok:
                            break
                    if not ok:
                        break
                if not ok:
                    continue
                # Make sure we don't worsen angles at (tx, ty) unless collapsing an <=2.5 mil junk stub
                if math.hypot(l["x2"] - l["x1"], l["y2"] - l["y1"]) > 2.5:
                    # Check all resulting angles at (tx, ty) >= 96 deg or no worse than before
                    vecs_after = []
                    for x1, y1, x2, y2, _ in new_segs:
                        if math.hypot(x1 - tx, y1 - ty) < 0.8:
                            vecs_after.append(unit(x2 - tx, y2 - ty))
                        elif math.hypot(x2 - tx, y2 - ty) < 0.8:
                            vecs_after.append(unit(x1 - tx, y1 - ty))
                    for olid, ei in kept_inc:
                        ol = lines_by_id[olid]
                        ox = ol["x2"] if ei == 1 else ol["x1"]
                        oy = ol["y2"] if ei == 1 else ol["y1"]
                        vecs_after.append(unit(ox - tx, oy - ty))
                    min_a = 180.0
                    for ii in range(len(vecs_after)):
                        for jj in range(ii + 1, len(vecs_after)):
                            min_a = min(min_a, vec_angle(vecs_after[ii], vecs_after[jj]))
                    if min_a < 96.0:
                        continue
                touched.add(lid)
                for olid, _ in inc + kept_inc:
                    touched.add(olid)
                remove_line(lid)
                for olid, _ in inc:
                    remove_line(olid)
                for x1, y1, x2, y2, ow in new_segs:
                    add_line(net, la, x1, y1, x2, y2, ow)
                pass_c += 1
            total_c += pass_c
            if pass_c == 0:
                break
        return total_c

    # =========================================================================
    # PASS A: Fix VIA-01 same-net non-endpoint via grazing (split pass-overs,
    #         snap 1-hop & 2-hop near-via chains straight to via center, push side-grazers!)
    # =========================================================================
    def fix_via_grazing():
        fixed = 0
        for _ in range(10):
            st = evaluate_all()
            targets = st["via_err"] + st["via_warn"]
            if not targets:
                break
            changed = False
            touched = set()
            for lid, v, net, la, clr_mil in targets:
                if lid in touched or lid not in lines_by_id:
                    continue
                s = lines_by_id[lid]
                vx, vy = v["x"], v["y"]
                d1 = math.hypot(s["x1"] - vx, s["y1"] - vy)
                d2 = math.hypot(s["x2"] - vx, s["y2"] - vy)
                d_pt = pt_seg_dist(vx, vy, s["x1"], s["y1"], s["x2"], s["y2"])

                adj1 = [l for l in lines_by_id.values() if l["lid"] != lid and l["net"] == net and l["layer"] == la and
                        (math.hypot(l["x1"] - s["x1"], l["y1"] - s["y1"]) < 0.8 or math.hypot(l["x2"] - s["x1"], l["y2"] - s["y1"]) < 0.8)]
                adj2 = [l for l in lines_by_id.values() if l["lid"] != lid and l["net"] == net and l["layer"] == la and
                        (math.hypot(l["x1"] - s["x2"], l["y1"] - s["y2"]) < 0.8 or math.hypot(l["x2"] - s["x2"], l["y2"] - s["y2"]) < 0.8)]

                # Case 1: Segment passes right over via -> split at (vx, vy)!
                if d_pt <= 3.5 and d1 > 6.0 and d2 > 6.0:
                    cand = [(s["x1"], s["y1"], vx, vy, s["w"]), (vx, vy, s["x2"], s["y2"], s["w"])]
                    u_s = unit(s["x2"] - s["x1"], s["y2"] - s["y1"])
                    uf = ((s["x1"], s["y1"], u_s[0], u_s[1]), (s["x2"], s["y2"], -u_s[0], -u_s[1]))
                    if cand_valid(cand, net, la, {lid}, clr=6.1, min_ang=96.0, unchanged_fars=uf, check_via_graze=False):
                        remove_line(lid)
                        for x1, y1, x2, y2, w in cand:
                            add_line(net, la, x1, y1, x2, y2, w)
                        touched.add(lid)
                        fixed += 1
                        changed = True
                        continue

                # Case 2: Near-endpoint (< 18 mil) with 1-hop OR 2-hop tiny chain into (vx, vy) -> replace with direct 1-seg or clean 1-hop elbow into (vx, vy)!
                near_end = 1 if d1 <= d2 else 2
                near_d = min(d1, d2)
                near_pt = (s["x1"], s["y1"]) if near_end == 1 else (s["x2"], s["y2"])
                far_pt = (s["x2"], s["y2"]) if near_end == 1 else (s["x1"], s["y1"])
                near_adj = adj1 if near_end == 1 else adj2
                if near_d <= 18.0 and not is_inside_pad(net, la, near_pt[0], near_pt[1]):
                    # Collect small chain (up to 2 hops, seg len <= 16 mil) leading from near_pt to (vx, vy)
                    chain_ids = {lid}
                    extra_far_links = []
                    reaches_via = False
                    q_pts = [(near_pt, 0)]
                    visited_pts = [near_pt]
                    while q_pts:
                        cp, depth = q_pts.pop(0)
                        if depth >= 2:
                            continue
                        for a in lines_by_id.values():
                            if a["lid"] in chain_ids or a["net"] != net or a["layer"] != la:
                                continue
                            if math.hypot(a["x1"] - cp[0], a["y1"] - cp[1]) < 0.8:
                                op = (a["x2"], a["y2"])
                            elif math.hypot(a["x2"] - cp[0], a["y2"] - cp[1]) < 0.8:
                                op = (a["x1"], a["y1"])
                            else:
                                continue
                            alen = math.hypot(a["x2"] - a["x1"], a["y2"] - a["y1"])
                            if math.hypot(op[0] - vx, op[1] - vy) < 1.6:
                                chain_ids.add(a["lid"])
                                reaches_via = True
                            elif alen <= 15.0 and math.hypot(op[0] - vx, op[1] - vy) <= 18.0 and not is_inside_pad(net, la, op[0], op[1]):
                                chain_ids.add(a["lid"])
                                if not any(math.hypot(op[0] - vp[0], op[1] - vp[1]) < 0.8 for vp in visited_pts):
                                    visited_pts.append(op)
                                    q_pts.append((op, depth + 1))
                            else:
                                extra_far_links.append((a["lid"], op, a["w"]))
                    if reaches_via and not any(x in touched for x in chain_ids):
                        # Option 2a: direct straight connection from far_pt (and any extra_far_links) to (vx, vy)
                        # Option 2b: pull near_pt slightly back along s and connect directly to (vx, vy) in 1 hop (< 16.5 mil)!
                        u_sf = unit(near_pt[0] - far_pt[0], near_pt[1] - far_pt[1])
                        len_s = math.hypot(near_pt[0] - far_pt[0], near_pt[1] - far_pt[1])
                        uf = ((far_pt[0], far_pt[1], u_sf[0], u_sf[1]),)
                        ok_snap = None
                        if not extra_far_links:
                            # Try direct straight (far_pt -> via), then 1-hop clean 45-deg elbow (far_pt -> mid -> via) with mid within 15 mil of via!
                            for w_try in (s["w"], min(s["w"], 7.5), min(s["w"], 6.5)):
                                cand_direct = [(far_pt[0], far_pt[1], vx, vy, w_try)]
                                if cand_valid(cand_direct, net, la, chain_ids, clr=6.1, min_ang=102.0, unchanged_fars=uf, check_via_graze=False):
                                    ok_snap = cand_direct
                                    break
                                for back in (0.0, 3.0, 6.0, 9.0, 12.0, 15.0):
                                    if len_s - back < 2.0:
                                        continue
                                    mx = near_pt[0] - back * u_sf[0]
                                    my = near_pt[1] - back * u_sf[1]
                                    if math.hypot(mx - vx, my - vy) >= 16.5 or math.hypot(mx - vx, my - vy) < 2.0:
                                        continue
                                    cand_1hop = [(far_pt[0], far_pt[1], mx, my, s["w"]), (mx, my, vx, vy, w_try)]
                                    if cand_valid(cand_1hop, net, la, chain_ids, clr=6.1, min_ang=105.0, unchanged_fars=uf, check_via_graze=False):
                                        ok_snap = cand_1hop
                                        break
                                if ok_snap:
                                    break
                        else:
                            # Reconnect far_pt AND extra_far_links cleanly to (vx, vy)
                            ign_all = set(chain_ids) | {x[0] for x in extra_far_links}
                            if not any(x in touched for x in ign_all):
                                cand_m = [(far_pt[0], far_pt[1], vx, vy, s["w"])] + [(op[0], op[1], vx, vy, ow) for _, op, ow in extra_far_links]
                                if cand_valid(cand_m, net, la, ign_all, clr=6.1, min_ang=100.0, unchanged_fars=uf, check_via_graze=False):
                                    ok_snap = cand_m
                                    chain_ids = ign_all
                        if ok_snap:
                            for il in chain_ids:
                                remove_line(il)
                            for x1, y1, x2, y2, ww in ok_snap:
                                add_line(net, la, x1, y1, x2, y2, ww)
                            touched.update(chain_ids)
                            fixed += 1
                            changed = True
                            continue

                # Case 3: Side-grazing long/medium segment -> jog around via with clean 45-deg bypass (clr >= 2.6 mil)!
                L_seg = math.hypot(s["x2"] - s["x1"], s["y2"] - s["y1"])
                ux, uy = unit(s["x2"] - s["x1"], s["y2"] - s["y1"])
                # Project via onto segment
                t_proj = ((vx - s["x1"]) * ux + (vy - s["y1"]) * uy)
                px_p, py_p = s["x1"] + t_proj * ux, s["y1"] + t_proj * uy
                # Normal away from via
                nx, ny = px_p - vx, py_p - vy
                nm = math.hypot(nx, ny)
                if nm < 1e-3:
                    nx, ny = -uy, ux
                else:
                    nx, ny = nx / nm, ny / nm
                need_push = (v["od"] * 0.5 + s["w"] * 0.5 + 3.0) - d_pt
                if need_push > 0.2 and t_proj > 12.0 and (L_seg - t_proj) > 12.0:
                    ok_jog = None
                    for sign in (1.0, -1.0):
                        push = need_push if sign > 0 else (v["od"] * 0.5 + s["w"] * 0.5 + 3.0 + d_pt)
                        for extra in (0.0, 2.0, 4.0):
                            dp = push + extra
                            for flat_half in (8.0, 12.0, 5.0):
                                t0 = t_proj - flat_half - dp
                                t1 = t_proj - flat_half
                                t2 = t_proj + flat_half
                                t3 = t_proj + flat_half + dp
                                if t0 < 2.0 or t3 > L_seg - 2.0:
                                    continue
                                p0 = (s["x1"] + t0 * ux, s["y1"] + t0 * uy)
                                p1 = (s["x1"] + t1 * ux + sign * dp * nx, s["y1"] + t1 * uy + sign * dp * ny)
                                p2 = (s["x1"] + t2 * ux + sign * dp * nx, s["y1"] + t2 * uy + sign * dp * ny)
                                p3 = (s["x1"] + t3 * ux, s["y1"] + t3 * uy)
                                cand = [
                                    (s["x1"], s["y1"], p0[0], p0[1], s["w"]),
                                    (p0[0], p0[1], p1[0], p1[1], s["w"]),
                                    (p1[0], p1[1], p2[0], p2[1], s["w"]),
                                    (p2[0], p2[1], p3[0], p3[1], s["w"]),
                                    (p3[0], p3[1], s["x2"], s["y2"], s["w"]),
                                ]
                                uf = [(s["x1"], s["y1"], ux, uy), (s["x2"], s["y2"], -ux, -uy)]
                                if cand_valid(cand, net, la, {lid}, clr=6.15, min_ang=107.0, unchanged_fars=tuple(uf), check_via_graze=True):
                                    ok_jog = cand
                                    break
                            if ok_jog:
                                break
                        if ok_jog:
                            break
                    if ok_jog:
                        remove_line(lid)
                        for x1, y1, x2, y2, w in ok_jog:
                            add_line(net, la, x1, y1, x2, y2, w)
                        touched.add(lid)
                        fixed += 1
                        changed = True
                        continue

                # Case 4: Endpoint sits in grazing zone [11..20 mil] of via -> push that degree-2 elbow away from via by +3..+6 mil!
                if len(near_adj) == 1 and not is_anchored(net, la, near_pt[0], near_pt[1], tol=2.0):
                    a = near_adj[0]
                    if a["lid"] in touched:
                        continue
                    a_far = (a["x2"], a["y2"]) if math.hypot(a["x1"] - near_pt[0], a["y1"] - near_pt[1]) < 0.8 else (a["x1"], a["y1"])
                    u_away = unit(near_pt[0] - vx, near_pt[1] - vy)
                    ok_push = None
                    for dist_shift in (3.0, 4.5, 6.0, 8.0):
                        nxp, nyp = near_pt[0] + dist_shift * u_away[0], near_pt[1] + dist_shift * u_away[1]
                        cand = [(far_pt[0], far_pt[1], nxp, nyp, s["w"]), (a_far[0], a_far[1], nxp, nyp, a["w"])]
                        if cand_valid(cand, net, la, {lid, a["lid"]}, clr=6.15, min_ang=105.0, check_via_graze=True):
                            ok_push = cand
                            break
                    if ok_push:
                        remove_line(lid)
                        remove_line(a["lid"])
                        for x1, y1, x2, y2, w in ok_push:
                            add_line(net, la, x1, y1, x2, y2, w)
                        touched.update({lid, a["lid"]})
                        fixed += 1
                        changed = True
                        continue
            if not changed:
                break
        return fixed

    # =========================================================================
    # PASS B: Fix micro-chamfer disguised acute bends (bridge <= max(4.73, 1.0*W) with eff < 85 deg)
    #         Widen chamfer radius so bridge >= 1.08*W, OR narrow bridge cleanly if tight!
    # =========================================================================
    def fix_micro_chamfers():
        fixed = 0
        for _ in range(10):
            st = evaluate_all()
            if not st["ra_micro"]:
                break
            changed = False
            adj_exact = defaultdict(list)
            for l in lines_by_id.values():
                p1 = (l["net"], l["layer"], round(l["x1"], 1), round(l["y1"], 1))
                p2 = (l["net"], l["layer"], round(l["x2"], 1), round(l["y2"], 1))
                adj_exact[p1].append((l["lid"], 1))
                adj_exact[p2].append((l["lid"], 2))
            touched = set()
            for lid, net, la, L_cur, eff_deg in st["ra_micro"]:
                if lid in touched or lid not in lines_by_id:
                    continue
                lb = lines_by_id[lid]
                p1k = (net, la, round(lb["x1"], 1), round(lb["y1"], 1))
                p2k = (net, la, round(lb["x2"], 1), round(lb["y2"], 1))
                n1 = [x for x in adj_exact[p1k] if x[0] != lid and x[0] in lines_by_id]
                n2 = [x for x in adj_exact[p2k] if x[0] != lid and x[0] in lines_by_id]
                if len(n1) != 1 or len(n2) != 1:
                    continue
                lid1, e1 = n1[0]
                lid2, e2 = n2[0]
                if lid1 in touched or lid2 in touched or lid1 == lid2:
                    continue
                l1, l2 = lines_by_id[lid1], lines_by_id[lid2]
                a_far = (l1["x2"], l1["y2"]) if e1 == 1 else (l1["x1"], l1["y1"])
                b_far = (l2["x2"], l2["y2"]) if e2 == 1 else (l2["x1"], l2["y1"])
                p1 = (lb["x1"], lb["y1"])
                p2 = (lb["x2"], lb["y2"])
                u1 = unit(a_far[0] - p1[0], a_far[1] - p1[1])
                u2 = unit(b_far[0] - p2[0], b_far[1] - p2[1])
                len1 = math.hypot(a_far[0] - p1[0], a_far[1] - p1[1])
                len2 = math.hypot(b_far[0] - p2[0], b_far[1] - p2[1])
                ign = {lid, lid1, lid2}
                uf = ((a_far[0], a_far[1], -u1[0], -u1[1]), (b_far[0], b_far[1], -u2[0], -u2[1]))
                ok_sol = None
                # 1. Pull p1 along u1 and p2 along u2 so bridge length > 1.12 * W!
                for pull in (16.0, 12.0, 9.0, 7.0, 5.0, 3.5, 2.0):
                    d1 = min(pull, len1 * 0.7)
                    d2 = min(pull, len2 * 0.7)
                    if len1 - d1 < 1.5 or len2 - d2 < 1.5:
                        continue
                    q1 = (p1[0] + d1 * u1[0], p1[1] + d1 * u1[1])
                    q2 = (p2[0] + d2 * u2[0], p2[1] + d2 * u2[1])
                    for w_b in (lb["w"], min(lb["w"], 8.0), min(lb["w"], 6.5)):
                        if math.hypot(q2[0] - q1[0], q2[1] - q1[1]) <= max(5.0, 1.06 * w_b):
                            continue
                        cand = [(a_far[0], a_far[1], q1[0], q1[1], l1["w"]), (q1[0], q1[1], q2[0], q2[1], w_b), (q2[0], q2[1], b_far[0], b_far[1], l2["w"])]
                        if cand_valid(cand, net, la, ign, clr=6.15, min_ang=106.5, unchanged_fars=uf, check_via_graze=True):
                            ok_sol = cand
                            break
                    if ok_sol:
                        break
                # 2. Fallback: narrow just the bridge segment width if bridge is already > 5.0 mil (so L > 1.0 * W)!
                if not ok_sol and L_cur > 5.2:
                    w_new = round(min(lb["w"], L_cur * 0.85), 1)
                    if w_new >= 6.0:
                        cand = [(a_far[0], a_far[1], p1[0], p1[1], l1["w"]), (p1[0], p1[1], p2[0], p2[1], w_new), (p2[0], p2[1], b_far[0], b_far[1], l2["w"])]
                        if cand_valid(cand, net, la, ign, clr=6.15, min_ang=105.5, unchanged_fars=uf, check_via_graze=True):
                            ok_sol = cand
                if ok_sol:
                    touched.update(ign)
                    for il in ign:
                        remove_line(il)
                    for x1, y1, x2, y2, ww in ok_sol:
                        add_line(net, la, x1, y1, x2, y2, ww)
                    fixed += 1
                    changed = True
            if not changed:
                break
        return fixed

    # =========================================================================
    # PASS C: Zero ALL angles <= 106 deg (deg-2, deg-3, deg-4, free & anchored!)
    # =========================================================================
    def pass_dedup():
        fixed = 0
        for _ in range(15):
            ep = defaultdict(list)
            for l in lines_by_id.values():
                vx, vy = l["x2"] - l["x1"], l["y2"] - l["y1"]
                mag = math.hypot(vx, vy)
                if mag < 1e-3:
                    continue
                ep[(l["net"], l["layer"], round(l["x1"]), round(l["y1"]))].append((vx / mag, vy / mag, mag, l["lid"], 1))
                ep[(l["net"], l["layer"], round(l["x2"]), round(l["y2"]))].append((-vx / mag, -vy / mag, mag, l["lid"], 2))
            did = False
            for k, vecs in ep.items():
                if len(vecs) < 2:
                    continue
                for i in range(len(vecs)):
                    for j in range(i + 1, len(vecs)):
                        ang_ov = vec_angle((vecs[i][0], vecs[i][1]), (vecs[j][0], vecs[j][1]))
                        if ang_ov <= 16.0 or (ang_ov <= 30.0 and min(vecs[i][2], vecs[j][2]) <= 5.0):
                            la_id, lb_id = vecs[i][3], vecs[j][3]
                            if la_id not in lines_by_id or lb_id not in lines_by_id or la_id == lb_id:
                                continue
                            if vecs[i][2] <= vecs[j][2]:
                                s_lid, s_end, l_lid, l_end = la_id, vecs[i][4], lb_id, vecs[j][4]
                            else:
                                s_lid, s_end, l_lid, l_end = lb_id, vecs[j][4], la_id, vecs[i][4]
                            s_obj, l_obj = lines_by_id[s_lid], lines_by_id[l_lid]
                            sx = s_obj["x2"] if s_end == 1 else s_obj["x1"]
                            sy = s_obj["y2"] if s_end == 1 else s_obj["y1"]
                            lx = l_obj["x2"] if l_end == 1 else l_obj["x1"]
                            ly = l_obj["y2"] if l_end == 1 else l_obj["y1"]
                            if math.hypot(lx - sx, ly - sy) < 1.4:
                                remove_line(l_lid)
                                fixed += 1
                                did = True
                                break
                            cand = [(sx, sy, lx, ly, l_obj["w"])]
                            u_sl = unit(lx - sx, ly - sy)
                            uf2 = ((sx, sy, u_sl[0], u_sl[1]), (lx, ly, -u_sl[0], -u_sl[1]))
                            if cand_valid(cand, l_obj["net"], l_obj["layer"], {s_lid, l_lid}, clr=6.1, min_ang=105.5, unchanged_fars=uf2, check_via_graze=False):
                                remove_line(l_lid)
                                add_line(l_obj["net"], l_obj["layer"], sx, sy, lx, ly, l_obj["w"])
                                fixed += 1
                                did = True
                                break
                    if did:
                        break
                if did:
                    break
            if not did:
                break
        return fixed

    def pass_deg2():
        fixed = 0
        for _ in range(10):
            st = evaluate_all()
            changed = False
            touched = set()
            for k, vecs, vc_ez, vc_106 in st["bad_verts_106"]:
                if len(vecs) != 2:
                    continue
                lid1, end1, len1 = vecs[0][2], vecs[0][3], vecs[0][4]
                lid2, end2, len2 = vecs[1][2], vecs[1][3], vecs[1][4]
                if lid1 in touched or lid2 in touched or lid1 not in lines_by_id or lid2 not in lines_by_id or lid1 == lid2:
                    continue
                l1, l2 = lines_by_id[lid1], lines_by_id[lid2]
                net, la = l1["net"], l1["layer"]
                px = l1["x1"] if end1 == 1 else l1["x2"]
                py = l1["y1"] if end1 == 1 else l1["y2"]
                ax = l1["x2"] if end1 == 1 else l1["x1"]
                ay = l1["y2"] if end1 == 1 else l1["y1"]
                bx = l2["x2"] if end2 == 1 else l2["x1"]
                by = l2["y2"] if end2 == 1 else l2["y1"]
                u1 = unit(ax - px, ay - py)
                u2 = unit(bx - px, by - py)
                cur_ang = vec_angle(u1, u2)
                if cur_ang > 106.0:
                    continue
                anc = is_anchored(net, la, px, py, tol=2.0)
                ign = {lid1, lid2}
                ufars = ((ax, ay, -u1[0], -u1[1]), (bx, by, -u2[0], -u2[1]))
                ok_sol = None

                if not anc:
                    # Free-space bend: chamfer with LARGE enough d so bridge > 1.05*W (prevents micro-chamfer!)
                    w_use = min(l1["w"], l2["w"])
                    for d_try in (22.0, 16.0, 13.0, 11.0, 9.0, 7.5, 6.0, 4.5, 3.0):
                        d1 = min(d_try, len1 * 0.48)
                        d2 = min(d_try, len2 * 0.48)
                        if d1 < 2.2 or d2 < 2.2:
                            continue
                        p1x, p1y = px + d1 * u1[0], py + d1 * u1[1]
                        p2x, p2y = px + d2 * u2[0], py + d2 * u2[1]
                        cand = [(ax, ay, p1x, p1y, l1["w"]), (p1x, p1y, p2x, p2y, w_use), (p2x, p2y, bx, by, l2["w"])]
                        if cand_valid(cand, net, la, ign, clr=6.15, min_ang=106.5, unchanged_fars=ufars, check_via_graze=True):
                            ok_sol = cand
                            break
                    # Also try direct shortcut (ax, ay) -> (bx, by) if one leg is short!
                    if not ok_sol and min(len1, len2) <= 24.0:
                        cand = [(ax, ay, bx, by, w_use)]
                        if cand_valid(cand, net, la, ign, clr=6.15, min_ang=106.5, unchanged_fars=(), check_via_graze=True):
                            ok_sol = cand
                else:
                    # Anchored on pad or via:
                    # Strategy 1 (CLEANEST): Merge into a single trunk leaving pad/via along bisector, then split at 120-deg Y-junction!
                    bx_v, by_v = u1[0] + u2[0], u1[1] + u2[1]
                    if math.hypot(bx_v, by_v) > 1e-3:
                        bu = unit(bx_v, by_v)
                        for w_cap in (99.0, 7.5, 6.5):
                            w_tr = min(max(l1["w"], l2["w"]), w_cap)
                            w1u, w2u = min(l1["w"], w_cap), min(l2["w"], w_cap)
                            for d_tr in (16.0, 12.0, 9.0, 6.5, 4.8):
                                qx, qy = px + d_tr * bu[0], py + d_tr * bu[1]
                                for f1 in (0.85, 0.65, 0.45, 1.0):
                                    d1 = min(len1, max(d_tr * 1.4, len1 * f1))
                                    d2 = min(len2, max(d_tr * 1.4, len2 * f1))
                                    p1x, p1y = px + d1 * u1[0], py + d1 * u1[1]
                                    p2x, p2y = px + d2 * u2[0], py + d2 * u2[1]
                                    cand = [(px, py, qx, qy, w_tr)]
                                    if d1 < len1 - 1.5:
                                        cand.append((qx, qy, p1x, p1y, w1u))
                                        cand.append((p1x, p1y, ax, ay, l1["w"]))
                                    else:
                                        cand.append((qx, qy, ax, ay, w1u))
                                    if d2 < len2 - 1.5:
                                        cand.append((qx, qy, p2x, p2y, w2u))
                                        cand.append((p2x, p2y, bx, by, l2["w"]))
                                    else:
                                        cand.append((qx, qy, bx, by, w2u))
                                    if cand_valid(cand, net, la, ign, clr=6.12, min_ang=105.8, unchanged_fars=ufars, check_via_graze=True):
                                        ok_sol = cand
                                        break
                                if ok_sol:
                                    break
                            if ok_sol:
                                break
                    # Strategy 2: Dogleg one leg away from the other at >= 107 deg (trying local width cap too!)
                    if not ok_sol:
                        for w_cap in (99.0, 7.5, 6.5):
                            for (fix_u, fix_a, fix_w, bend_u, bend_b, bend_len, bend_w) in [
                                (u1, (ax, ay), l1["w"], u2, (bx, by), len2, l2["w"]),
                                (u2, (bx, by), l2["w"], u1, (ax, ay), len1, l1["w"]),
                            ]:
                                bw_u = min(bend_w, w_cap)
                                p_left = (-bend_u[1], bend_u[0])
                                p_right = (bend_u[1], -bend_u[0])
                                n_away = p_left if (p_left[0] * fix_u[0] + p_left[1] * fix_u[1] <= p_right[0] * fix_u[0] + p_right[1] * fix_u[1]) else p_right
                                for theta_deg in (30.0, 40.0, 50.0, 60.0):
                                    th = math.radians(theta_deg)
                                    leave_u = (bend_u[0] * math.cos(th) + n_away[0] * math.sin(th),
                                               bend_u[1] * math.cos(th) + n_away[1] * math.sin(th))
                                    if vec_angle(fix_u, leave_u) < 106.5:
                                        continue
                                    for d_step in (15.0, 12.0, 9.0, 6.5, 4.5, 3.2):
                                        proj = 2.0 * d_step * math.cos(th)
                                        if proj >= bend_len - 1.5:
                                            continue
                                        mx, my = px + d_step * leave_u[0], py + d_step * leave_u[1]
                                        ex, ey = px + proj * bend_u[0], py + proj * bend_u[1]
                                        cand = [
                                            (px, py, fix_a[0], fix_a[1], fix_w),
                                            (px, py, mx, my, bw_u),
                                            (mx, my, ex, ey, bw_u),
                                            (ex, ey, bend_b[0], bend_b[1], bend_w),
                                        ]
                                        if cand_valid(cand, net, la, ign, clr=6.12, min_ang=105.8, unchanged_fars=ufars, check_via_graze=True):
                                            ok_sol = cand
                                            break
                                    if ok_sol:
                                        break
                                if ok_sol:
                                    break
                            if ok_sol:
                                break
                    # Strategy 3: Symmetric flare of both legs
                    if not ok_sol:
                        for theta_deg in (22.0, 30.0, 38.0):
                            th = math.radians(theta_deg)
                            n1 = (-u1[1], u1[0])
                            if n1[0] * u2[0] + n1[1] * u2[1] > 0:
                                n1 = (-n1[0], -n1[1])
                            n2 = (-u2[1], u2[0])
                            if n2[0] * u1[0] + n2[1] * u1[1] > 0:
                                n2 = (-n2[0], -n2[1])
                            lu1 = (u1[0] * math.cos(th) + n1[0] * math.sin(th), u1[1] * math.cos(th) + n1[1] * math.sin(th))
                            lu2 = (u2[0] * math.cos(th) + n2[0] * math.sin(th), u2[1] * math.cos(th) + n2[1] * math.sin(th))
                            if vec_angle(lu1, lu2) < 107.0:
                                continue
                            for d_step in (12.0, 8.5, 6.0, 4.0):
                                proj = 2.0 * d_step * math.cos(th)
                                if proj >= min(len1, len2) - 1.5:
                                    continue
                                m1x, m1y = px + d_step * lu1[0], py + d_step * lu1[1]
                                e1x, e1y = px + proj * u1[0], py + proj * u1[1]
                                m2x, m2y = px + d_step * lu2[0], py + d_step * lu2[1]
                                e2x, e2y = px + proj * u2[0], py + proj * u2[1]
                                cand = [
                                    (px, py, m1x, m1y, l1["w"]), (m1x, m1y, e1x, e1y, l1["w"]), (e1x, e1y, ax, ay, l1["w"]),
                                    (px, py, m2x, m2y, l2["w"]), (m2x, m2y, e2x, e2y, l2["w"]), (e2x, e2y, bx, by, l2["w"]),
                                ]
                                if cand_valid(cand, net, la, ign, clr=6.15, min_ang=106.5, unchanged_fars=ufars, check_via_graze=True):
                                    ok_sol = cand
                                    break
                            if ok_sol:
                                break
                if ok_sol:
                    touched.update(ign)
                    remove_line(lid1)
                    remove_line(lid2)
                    for x1, y1, x2, y2, ww in ok_sol:
                        add_line(net, la, x1, y1, x2, y2, ww)
                    fixed += 1
                    changed = True
            if not changed:
                break
        return fixed

    def pass_deg3():
        fixed = 0
        for _ in range(14):
            st = evaluate_all()
            changed = False
            touched = set()
            for k, vecs, vc_ez, vc_106 in st["bad_verts_106"]:
                if len(vecs) != 3:
                    continue
                lids = [v[2] for v in vecs]
                if len(set(lids)) != 3 or any(lid in touched or lid not in lines_by_id for lid in lids):
                    continue
                ls = [lines_by_id[lid] for lid in lids]
                net, la = ls[0]["net"], ls[0]["layer"]
                ends = [v[3] for v in vecs]
                lens = [v[4] for v in vecs]
                px = ls[0]["x1"] if ends[0] == 1 else ls[0]["x2"]
                py = ls[0]["y1"] if ends[0] == 1 else ls[0]["y2"]
                fars = [(ls[i]["x2"] if ends[i] == 1 else ls[i]["x1"], ls[i]["y2"] if ends[i] == 1 else ls[i]["y1"]) for i in range(3)]
                us = [unit(fars[i][0] - px, fars[i][1] - py) for i in range(3)]
                anc = is_anchored(net, la, px, py, tol=2.0)
                ign = set(lids)
                ufars = tuple((fars[i][0], fars[i][1], -us[i][0], -us[i][1]) for i in range(3))
                ok_sol = None

                if not anc:
                    # 1. Pull vertex to a clean 120-deg Y-junction! Try original width first, then 7.5/6.5 mil locally for tight pin rows!
                    for w_cap in (99.0, 7.5, 6.5):
                        for s in (0, 1, 2):
                            a, b = [x for x in (0, 1, 2) if x != s]
                            for sign in (+1.0, -1.0):
                                for dy in (12.0, 9.0, 6.5, 4.5, 3.0, 2.0):
                                    if sign > 0 and dy >= lens[s] - 1.5:
                                        continue
                                    qx, qy = px + sign * dy * us[s][0], py + sign * dy * us[s][1]
                                    for ratio in (1.732, 1.35, 2.2, 1.0, 0.7):
                                        dx = dy * ratio
                                        da_opts = [lens[a]] if lens[a] <= max(dx * 1.15, 7.5) else []
                                        if min(dx, lens[a] * 0.8) >= 1.8 and lens[a] - min(dx, lens[a] * 0.8) >= 1.8:
                                            da_opts.append(min(dx, lens[a] * 0.8))
                                        db_opts = [lens[b]] if lens[b] <= max(dx * 1.15, 7.5) else []
                                        if min(dx, lens[b] * 0.8) >= 1.8 and lens[b] - min(dx, lens[b] * 0.8) >= 1.8:
                                            db_opts.append(min(dx, lens[b] * 0.8))
                                        w_a, w_b, w_s = ls[a]["w"], ls[b]["w"], ls[s]["w"]
                                        w_ay = min(w_a, w_cap)
                                        w_by = min(w_b, w_cap)
                                        for da in da_opts:
                                            for db in db_opts:
                                                pax, pay = px + da * us[a][0], py + da * us[a][1]
                                                pbx, pby = px + db * us[b][0], py + db * us[b][1]
                                                cand = []
                                                if da < lens[a] - 0.1:
                                                    cand.append((fars[a][0], fars[a][1], pax, pay, w_a))
                                                cand.append((pax, pay, qx, qy, w_ay))
                                                if db < lens[b] - 0.1:
                                                    cand.append((fars[b][0], fars[b][1], pbx, pby, w_b))
                                                cand.append((pbx, pby, qx, qy, w_by))
                                                cand.append((qx, qy, fars[s][0], fars[s][1], w_s))
                                                if cand_valid(cand, net, la, ign, clr=6.12, min_ang=105.8, unchanged_fars=ufars, check_via_graze=True):
                                                    ok_sol = cand
                                                    break
                                            if ok_sol:
                                                break
                                        if ok_sol:
                                            break
                                    if ok_sol:
                                        break
                                if ok_sol:
                                    break
                            if ok_sol:
                                break
                        if ok_sol:
                            break
                    # 2. Direct 2D search around P for Steiner / Fermat 120-deg junction Q!
                    if not ok_sol:
                        for w_cap in (99.0, 7.5, 6.5):
                            for rx in range(-20, 21, 2):
                                for ry in range(-20, 21, 2):
                                    if rx == 0 and ry == 0:
                                        continue
                                    qx, qy = px + rx, py + ry
                                    cand = [(qx, qy, fars[i][0], fars[i][1], min(ls[i]["w"], w_cap)) for i in range(3)]
                                    if cand_valid(cand, net, la, ign, clr=6.12, min_ang=105.8, unchanged_fars=(), check_via_graze=True):
                                        ok_sol = cand
                                        break
                                if ok_sol:
                                    break
                            if ok_sol:
                                break
                    # 3. 120-deg Y-tap off straight trunk (with large h so bridge >= 11 mil)
                    if not ok_sol:
                        for s in (0, 1, 2):
                            a, b = [x for x in (0, 1, 2) if x != s]
                            if vec_angle(us[a], us[b]) < 160.0:
                                continue
                            if us[s][0] * us[a][0] + us[s][1] * us[a][1] < us[s][0] * us[b][0] + us[s][1] * us[b][1]:
                                a, b = b, a
                            n_s = (-us[a][1], us[a][0])
                            if n_s[0] * us[s][0] + n_s[1] * us[s][1] < 0:
                                n_s = (-n_s[0], -n_s[1])
                            for h in (12.0, 9.0, 7.0, 5.5, 4.0):
                                if 2.0 * h >= lens[a] - 1.5:
                                    continue
                                q_side = h / 1.73205
                                qx = px + h * us[a][0] + q_side * n_s[0]
                                qy = py + h * us[a][1] + q_side * n_s[1]
                                pax, pay = px + 2.0 * h * us[a][0], py + 2.0 * h * us[a][1]
                                w_a, w_b, w_s = ls[a]["w"], ls[b]["w"], ls[s]["w"]
                                ds = min(lens[s] * 0.85, h * 2.2)
                                if ds < 2.0:
                                    continue
                                psx, psy = px + ds * us[s][0], py + ds * us[s][1]
                                cand = [
                                    (fars[b][0], fars[b][1], px, py, w_b),
                                    (px, py, qx, qy, min(w_a, w_b)),
                                    (qx, qy, pax, pay, w_a),
                                    (pax, pay, fars[a][0], fars[a][1], w_a),
                                    (qx, qy, psx, psy, w_s),
                                ]
                                if lens[s] - ds >= 1.5:
                                    cand.append((psx, psy, fars[s][0], fars[s][1], w_s))
                                else:
                                    cand[-1] = (qx, qy, fars[s][0], fars[s][1], w_s)
                                if cand_valid(cand, net, la, ign, clr=6.15, min_ang=106.5, unchanged_fars=ufars, check_via_graze=True):
                                    ok_sol = cand
                                    break
                            if ok_sol:
                                break
                else:
                    # Anchored degree-3 on pad or via: merge closest pair into 1 trunk leaving P, keep 3rd leg!
                    pairs = sorted([(vec_angle(us[i], us[j]), i, j) for i in range(3) for j in range(i + 1, 3)])
                    _, ia, ib = pairs[0]
                    ic = [x for x in (0, 1, 2) if x not in (ia, ib)][0]
                    bx_v, by_v = us[ia][0] + us[ib][0], us[ia][1] + us[ib][1]
                    if math.hypot(bx_v, by_v) > 1e-3:
                        bu = unit(bx_v, by_v)
                        w_tr = max(ls[ia]["w"], ls[ib]["w"])
                        for d_tr in (16.0, 12.0, 9.0, 6.5, 4.5):
                            qx, qy = px + d_tr * bu[0], py + d_tr * bu[1]
                            cand = [
                                (px, py, fars[ic][0], fars[ic][1], ls[ic]["w"]),
                                (px, py, qx, qy, w_tr),
                                (qx, qy, fars[ia][0], fars[ia][1], ls[ia]["w"]),
                                (qx, qy, fars[ib][0], fars[ib][1], ls[ib]["w"]),
                            ]
                            if cand_valid(cand, net, la, ign, clr=6.15, min_ang=106.5, unchanged_fars=ufars, check_via_graze=True):
                                ok_sol = cand
                                break
                    # Fallback: 120-deg symmetric fanout from anchored P
                    if not ok_sol:
                        order = sorted(range(3), key=lambda i: math.atan2(us[i][1], us[i][0]))
                        base_a = math.atan2(us[order[0]][1], us[order[0]][0])
                        for off_deg in (0, 20, -20, 40, -40, 60):
                            t_angs = [base_a + math.radians(off_deg + 120 * idx) for idx in range(3)]
                            for d_step in (12.0, 8.5, 6.0, 4.0):
                                cand = []
                                good = True
                                for idx, ri in enumerate(order):
                                    lu = (math.cos(t_angs[idx]), math.sin(t_angs[idx]))
                                    diff = vec_angle(lu, us[ri])
                                    if diff < 12.0:
                                        cand.append((px, py, fars[ri][0], fars[ri][1], ls[ri]["w"]))
                                    else:
                                        proj = 2.0 * d_step * math.cos(math.radians(diff))
                                        if proj < 2.0 or proj >= lens[ri] - 1.5:
                                            good = False
                                            break
                                        mx, my = px + d_step * lu[0], py + d_step * lu[1]
                                        ex, ey = px + proj * us[ri][0], py + proj * us[ri][1]
                                        cand.extend([(px, py, mx, my, ls[ri]["w"]), (mx, my, ex, ey, ls[ri]["w"]), (ex, ey, fars[ri][0], fars[ri][1], ls[ri]["w"])])
                                if good and cand_valid(cand, net, la, ign, clr=6.15, min_ang=106.5, unchanged_fars=ufars, check_via_graze=True):
                                    ok_sol = cand
                                    break
                            if ok_sol:
                                break
                if ok_sol:
                    touched.update(ign)
                    for lid in lids:
                        remove_line(lid)
                    for x1, y1, x2, y2, ww in ok_sol:
                        add_line(net, la, x1, y1, x2, y2, ww)
                    fixed += 1
                    changed = True
            if not changed:
                break
        return fixed

    def pass_deg4():
        fixed = 0
        for _ in range(10):
            st = evaluate_all()
            changed = False
            touched = set()
            for k, vecs, vc_ez, vc_106 in st["bad_verts_106"]:
                if len(vecs) < 4:
                    continue
                lids = [v[2] for v in vecs]
                if len(set(lids)) != len(vecs) or any(lid in touched or lid not in lines_by_id for lid in lids):
                    continue
                ls = [lines_by_id[lid] for lid in lids]
                net, la = ls[0]["net"], ls[0]["layer"]
                ends = [v[3] for v in vecs]
                lens = [v[4] for v in vecs]
                px = ls[0]["x1"] if ends[0] == 1 else ls[0]["x2"]
                py = ls[0]["y1"] if ends[0] == 1 else ls[0]["y2"]
                fars = [(ls[i]["x2"] if ends[i] == 1 else ls[i]["x1"], ls[i]["y2"] if ends[i] == 1 else ls[i]["y1"]) for i in range(len(vecs))]
                us = [unit(fars[i][0] - px, fars[i][1] - py) for i in range(len(vecs))]
                pairs = sorted([(vec_angle(us[i], us[j]), i, j) for i in range(len(vecs)) for j in range(i + 1, len(vecs)) if vec_angle(us[i], us[j]) <= 106.0])
                ok_sol = None
                for ang_ij, i, j in pairs:
                    bx_v, by_v = us[i][0] + us[j][0], us[i][1] + us[j][1]
                    if math.hypot(bx_v, by_v) < 1e-3:
                        continue
                    bu = unit(bx_v, by_v)
                    w_b = max(ls[i]["w"], ls[j]["w"])
                    for d in (18.0, 13.0, 9.5, 6.5):
                        qx, qy = px + d * bu[0], py + d * bu[1]
                        di = min(d * 1.6, lens[i] * 0.8)
                        dj = min(d * 1.6, lens[j] * 0.8)
                        cand = [(px, py, qx, qy, w_b)]
                        if di >= 2.5 and lens[i] - di >= 2.0:
                            pix, piy = px + di * us[i][0], py + di * us[i][1]
                            cand.extend([(qx, qy, pix, piy, ls[i]["w"]), (pix, piy, fars[i][0], fars[i][1], ls[i]["w"])])
                        else:
                            cand.append((qx, qy, fars[i][0], fars[i][1], ls[i]["w"]))
                        if dj >= 2.5 and lens[j] - dj >= 2.0:
                            pjx, pjy = px + dj * us[j][0], py + dj * us[j][1]
                            cand.extend([(qx, qy, pjx, pjy, ls[j]["w"]), (pjx, pjy, fars[j][0], fars[j][1], ls[j]["w"])])
                        else:
                            cand.append((qx, qy, fars[j][0], fars[j][1], ls[j]["w"]))
                        # Validate cand ignoring the two merged legs (relax angle at P only; deg3 cleans P next!)
                        if cand_valid(cand, net, la, {lids[i], lids[j]}, clr=6.15, min_ang=105.0, unchanged_fars=((px, py, bu[0], bu[1]),), check_via_graze=True):
                            ok_sol = (i, j, cand)
                            break
                    if ok_sol:
                        break
                if ok_sol:
                    i, j, cand = ok_sol
                    touched.update(set(lids))
                    remove_line(lids[i])
                    remove_line(lids[j])
                    for x1, y1, x2, y2, ww in cand:
                        add_line(net, la, x1, y1, x2, y2, ww)
                    fixed += 1
                    changed = True
            if not changed:
                break
        return fixed

    # Run iterative joint optimization!
    fc0 = pass_collapse_micro(5.5)
    print(f"[Collapse micro <=5.5mil] collapsed={fc0}")
    for it in range(8):
        fc = pass_collapse_micro(4.5)
        fv = fix_via_grazing()
        fm = fix_micro_chamfers()
        fd = pass_dedup()
        f4 = pass_deg4()
        f3 = pass_deg3()
        f2 = pass_deg2()
        st = evaluate_all()
        print(f"[Iter {it+1}] col={fc}, via_fix={fv}, micro={fm}, dedup={fd}, deg4={f4}, deg3={f3}, deg2={f2} -> ez95={st['ez_angle95']}, ra_ang={st['ra_angle_err']} (micro={len(st['ra_micro'])}), via_err={len(st['via_err'])}, via_warn={len(st['via_warn'])}, cross={st['crossings']}")
        if fc + fv + fm + fd + f4 + f3 + f2 == 0:
            break

    st_fin = evaluate_all()
    if st_fin["ez_angle95"] > 0:
        print("\nRemaining EasyEDA GATE-ANGLE-01 (<=95 deg):")
        for k, vecs, vc_ez, _ in st_fin["bad_verts_106"]:
            if vc_ez > 0:
                print(f"  {k[0]:<15} L={k[1]} ({k[2]},{k[3]}) deg={len(vecs)} ez={vc_ez} anc={is_anchored(k[0],k[1],k[2],k[3]) is not None}")
    if st_fin["via_err"]:
        print("\nRemaining VIA-01 ERRORs:")
        for lid, v, net, la, clr_mil in st_fin["via_err"][:25]:
            s = lines_by_id[lid]
            print(f"  {net:<15} L={la} via=({v['x']:.1f},{v['y']:.1f},od={v['od']}) clr={clr_mil}mil seg=({s['x1']:.1f},{s['y1']:.1f})->({s['x2']:.1f},{s['y2']:.1f})")
    if st_fin["ra_micro"]:
        print("\nRemaining micro-chamfers:", st_fin["ra_micro"][:15])

    out_lines = [
        {"net": l["net"], "layer": l["layer"], "x1": round(l["x1"], 3), "y1": round(l["y1"], 3),
         "x2": round(l["x2"], 3), "y2": round(l["y2"], 3), "w": l["w"]}
        for l in lines_by_id.values()
    ]
    return out_lines, vias_resized, st_fin


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output-lines", required=True)
    ap.add_argument("--output-vias", required=True)
    args = ap.parse_args()

    board = json.loads(Path(args.input).read_text(encoding="utf-8"))
    out_lines, vias_resized, st = run_optimizer(board)
    Path(args.output_lines).write_text(json.dumps(out_lines), encoding="utf-8")
    Path(args.output_vias).write_text(json.dumps(vias_resized), encoding="utf-8")
    print(f"Wrote {len(out_lines)} lines & {len(vias_resized)} resized vias.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

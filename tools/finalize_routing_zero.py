#!/usr/bin/env python3
"""
finalize_routing_zero.py — Drives the final ~22 GATE-ANGLE-01 vertices, ~9 VIA-01 errors,
~6 micro-chamfers, and ~8 free 95..105-deg bends to 0 / 0 / 0 offline with full obstacle &
zero-crossing verification, then optionally applies resized vias + clean copper lines to JLCEDA Pro.
"""
from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from polish_routing_all_gates import (
    CELL,
    is_power_net,
    pad_edge_dist,
    pt_seg_dist,
    seg_seg_dist,
    segs_strictly_cross,
    unit,
    vec_angle,
)

SCRATCH = Path("/Users/yongchenji/.gemini/antigravity/brain/03356d7d-557f-4d67-a45d-86577a05d5fb/scratch")


def main() -> int:
    board = json.loads((SCRATCH / "pcb_after_detour.json").read_text(encoding="utf-8"))
    lines_in = json.loads((SCRATCH / "polished_lines.json").read_text(encoding="utf-8"))
    resized_vias = json.loads((SCRATCH / "resized_vias.json").read_text(encoding="utf-8"))

    pads = board["padList"]
    vias = [dict(v) for v in board["viaList"]]
    rv_set = {(round(v["x"], 2), round(v["y"], 2), v["net"]) for v in resized_vias}
    for v in vias:
        if (round(v["x"], 2), round(v["y"], 2), v["net"]) in rv_set:
            v["od"] = 14.0
            v["drill"] = 8.0

    # Extra new AGND via for U_ADC1.4 at (610.2, 2795.1) so U_ADC1.4 & U_ADC1.5 don't form a 31-deg acute V on (629.2, 2795.1)!
    extra_new_vias = []
    # Check if (610.2, 2795.1) is clear of all other-net pads/vias/lines
    uadc14_via = {"id": "new_uadc14", "net": "AGND", "x": 610.2, "y": 2795.1, "drill": 8.0, "od": 14.0}
    ok_u14 = True
    for v in vias:
        if math.hypot(v["x"] - 610.2, v["y"] - 2795.1) < 7.0 + v["od"] * 0.5 + 5.0:
            ok_u14 = False
    for p in pads:
        if p["net"] != "AGND" and pad_edge_dist(610.2, 2795.1, p) < 7.0 + 6.3:
            ok_u14 = False
    for l in lines_in:
        if l["net"] != "AGND" and pt_seg_dist(610.2, 2795.1, l["x1"], l["y1"], l["x2"], l["y2"]) < 7.0 + l["w"] * 0.5 + 6.3:
            ok_u14 = False
    if ok_u14:
        vias.append(uadc14_via)
        extra_new_vias.append(uadc14_via)
        print("Added dedicated AGND via (610.2, 2795.1) for U_ADC1.4!")
    else:
        print("NOTE: (610.2, 2795.1) blocked; will search nearby for U_ADC1.4.")

    lines_by_id: dict[int, dict] = {}
    next_lid = 1
    for l in lines_in:
        lid = next_lid
        next_lid += 1
        lines_by_id[lid] = {
            "lid": lid, "net": l["net"], "layer": l["layer"],
            "x1": float(l["x1"]), "y1": float(l["y1"]),
            "x2": float(l["x2"]), "y2": float(l["y2"]),
            "w": float(l["w"]),
        }

    # Re-route U_ADC1.4 straight vertical to (610.2, 2795.1) if added
    if extra_new_vias:
        for lid, l in list(lines_by_id.items()):
            if l["net"] == "AGND" and l["layer"] == 1:
                if (math.hypot(l["x1"] - 610.2, l["y1"] - 2828.0) < 2 and math.hypot(l["x2"] - 629.2, l["y2"] - 2795.1) < 2) or \
                   (math.hypot(l["x2"] - 610.2, l["y2"] - 2828.0) < 2 and math.hypot(l["x1"] - 629.2, l["y1"] - 2795.1) < 2):
                    l["x1"], l["y1"], l["x2"], l["y2"] = 610.24, 2827.96, 610.2, 2795.1

    via_grid = defaultdict(list)
    for v in vias:
        gx, gy = int(v["x"] // CELL), int(v["y"] // CELL)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                via_grid[(gx + dx, gy + dy)].append(v)

    pad_grid = defaultdict(list)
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

    def is_inside_pad(net, la, x, y):
        for ax, ay, p in pad_anchors.get((net, la), ()):
            if pad_edge_dist(x, y, p) <= 2.0:
                return p
        return None

    def is_on_via(net, x, y, tol=2.0):
        for ax, ay, v in via_anchors.get(net, ()):
            if math.hypot(x - ax, y - ay) <= tol:
                return v
        return None

    def is_anchored(net, la, x, y, tol=2.0):
        for ax, ay, p in pad_anchors.get((net, la), ()):
            if math.hypot(x - ax, y - ay) <= tol:
                return ("pad", ax, ay, p)
        for ax, ay, v in via_anchors.get(net, ()):
            if math.hypot(x - ax, y - ay) <= tol:
                return ("via", ax, ay, v)
        return None

    line_grid = defaultdict(list)
    def index_line(obj):
        x0, x1 = int(min(obj["x1"], obj["x2"]) // CELL), int(max(obj["x1"], obj["x2"]) // CELL)
        y0, y1 = int(min(obj["y1"], obj["y2"]) // CELL), int(max(obj["y1"], obj["y2"]) // CELL)
        for gx in range(x0 - 1, x1 + 2):
            for gy in range(y0 - 1, y1 + 2):
                line_grid[(gx, gy, obj["layer"])].append(obj)

    for obj in lines_by_id.values():
        index_line(obj)

    def add_line(net, la, x1, y1, x2, y2, w):
        nonlocal next_lid
        if math.hypot(x2 - x1, y2 - y1) < 1e-3:
            return None
        lid = next_lid
        next_lid += 1
        obj = {"lid": lid, "net": net, "layer": la, "x1": x1, "y1": y1, "x2": x2, "y2": y2, "w": w}
        lines_by_id[lid] = obj
        index_line(obj)
        return lid

    def remove_line(lid):
        if lid in lines_by_id:
            del lines_by_id[lid]

    def cand_valid(cand_segs, net, la, ign_lids, clr=6.08, min_ang=105.5, unchanged_fars=(), check_via_graze=True, allow_micro=False):
        for i, (ax1, ay1, ax2, ay2, aw) in enumerate(cand_segs):
            if math.hypot(ax2 - ax1, ay2 - ay1) < 1.3:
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
                    if seg_seg_dist(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2) < 1.4:
                        return False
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
        if not allow_micro and len(cand_segs) >= 3:
            c_adj = defaultdict(list)
            for idx, (x1, y1, x2, y2, w) in enumerate(cand_segs):
                p1, p2 = (round(x1, 2), round(y1, 2)), (round(x2, 2), round(y2, 2))
                c_adj[p1].append((p2, w, idx))
                c_adj[p2].append((p1, w, idx))
            for x1, y1, x2, y2, w in cand_segs:
                p1, p2 = (round(x1, 2), round(y1, 2)), (round(x2, 2), round(y2, 2))
                if len(c_adj[p1]) == 2 and len(c_adj[p2]) == 2:
                    L = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
                    if L <= max(4.8, 1.03 * w) and not is_inside_pad(net, la, p1[0], p1[1]) and not is_inside_pad(net, la, p2[0], p2[1]):
                        a_ext = c_adj[p1][0][0] if c_adj[p1][1][0] == p2 else c_adj[p1][1][0]
                        b_ext = c_adj[p2][0][0] if c_adj[p2][1][0] == p1 else c_adj[p2][1][0]
                        if a_ext != b_ext and a_ext != p2 and b_ext != p1:
                            if vec_angle(unit(a_ext[0] - p1[0], a_ext[1] - p1[1]), unit(b_ext[0] - p2[0], b_ext[1] - p2[1])) < 86.0:
                                return False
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
                            if math.hypot(x1 - v["x"], y1 - v["y"]) < 1.5 or math.hypot(x2 - v["x"], y2 - v["y"]) < 1.5:
                                continue
                            d_pt = pt_seg_dist(v["x"], v["y"], x1, y1, x2, y2)
                            if d_pt - v["od"] * 0.5 - hw < 2.1:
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
                                        # Also check existing non-ignored lines touching v!
                                        for el in line_grid.get((gx, gy, la), ()):
                                            if el["lid"] in ign_lids or el["lid"] not in lines_by_id or el["net"] != net:
                                                continue
                                            if (math.hypot(el["x1"] - v["x"], el["y1"] - v["y"]) < 1.5 and math.hypot(el["x2"] - ex, el["y2"] - ey) < 0.6) or \
                                               (math.hypot(el["x2"] - v["x"], el["y2"] - v["y"]) < 1.5 and math.hypot(el["x1"] - ex, el["y1"] - ey) < 0.6):
                                                ok_elb = True
                                                break
                                    if ok_elb:
                                        break
                                if not ok_elb:
                                    return False
                    for p in pad_grid.get((gx, gy), ()):
                        if id(p) in seen_p:
                            continue
                        seen_p.add(id(p))
                        if p["net"] == net or (p["layer"] != la and p["layer"] != 12):
                            continue
                        steps = max(2, int(math.hypot(x2 - x1, y2 - y1) / 4.0) + 1)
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
                                is_uf = any(math.hypot(pa[0] - fx, pa[1] - fy) < 0.8 and vec_angle(u_cand, (fux, fuy)) < 3.0 for fx, fy, fux, fuy in unchanged_fars)
                                if not is_uf:
                                    if vec_angle(u_cand, u_other) < min_ang:
                                        return False
                                    if pt_seg_dist(oa[0], oa[1], l["x1"], l["y1"], l["x2"], l["y2"]) < 2.0:
                                        return False
                                    if pt_seg_dist(ob[0], ob[1], x1, y1, x2, y2) < 2.0:
                                        return False
                            else:
                                if seg_seg_dist(x1, y1, x2, y2, l["x1"], l["y1"], l["x2"], l["y2"]) < 1.4:
                                    return False
        return True

    # =========================================================================
    # 1. Exact surgical fixes for tiny same-via junk stubs & the 9 VIA-01 errors & 4 power hairpins
    # =========================================================================

    # 1a. Collapse ANY segment <= 2.5 mil whose BOTH endpoints are within 2.5 mil of the SAME via/pad!
    #     Fixes SET_LDO_P (1833.3, 510.2) 0.6 mil and SUM_CH23 (3404.2, 2979.7) 0.9 mil!
    same_anc_del = 0
    for lid, l in list(lines_by_id.items()):
        if math.hypot(l["x2"] - l["x1"], l["y2"] - l["y1"]) <= 2.5:
            a1 = is_anchored(l["net"], l["layer"], l["x1"], l["y1"], tol=2.5)
            a2 = is_anchored(l["net"], l["layer"], l["x2"], l["y2"], tol=2.5)
            if a1 and a2 and math.hypot(a1[1] - a2[1], a1[2] - a2[2]) < 1.0:
                tx, ty = a1[1], a1[2]
                net, la = l["net"], l["layer"]
                p1, p2 = (l["x1"], l["y1"]), (l["x2"], l["y2"])
                remove_line(lid)
                for ol in list(lines_by_id.values()):
                    if ol["net"] == net and ol["layer"] == la:
                        if math.hypot(ol["x1"] - p1[0], ol["y1"] - p1[1]) < 0.8 or math.hypot(ol["x1"] - p2[0], ol["y1"] - p2[1]) < 0.8:
                            ol["x1"], ol["y1"] = tx, ty
                        if math.hypot(ol["x2"] - p1[0], ol["y2"] - p1[1]) < 0.8 or math.hypot(ol["x2"] - p2[0], ol["y2"] - p2[1]) < 0.8:
                            ol["x2"], ol["y2"] = tx, ty
                same_anc_del += 1
    print(f"[1a] Collapsed {same_anc_del} same-anchor micro-stubs.")

    # 1b. Fix exact 9 VIA-01 ERRORs:
    # (i) MUX_OUT_Q3 L=15: snap (1445.6, 1569.0) -> via (1447.4, 1567.2)
    # (ii) MUX_IN_23 L=18: snap (3347.8, 3060.4) -> via (3344.9, 3063.3)
    # (iii) SUM_CH11 L=2: snap (1514.5, 2483.2) -> via (1515.0, 2478.7)
    for net, la, old_pt, new_pt in [
        ("MUX_OUT_Q3", 15, (1445.6, 1569.0), (1447.4, 1567.2)),
        ("MUX_IN_23", 18, (3347.8, 3060.4), (3344.9, 3063.3)),
        ("SUM_CH11", 2, (1514.5, 2483.2), (1515.0, 2478.7)),
    ]:
        # Match exact via coordinate from vias list
        v_hit = min([v for v in vias if v["net"] == net], key=lambda v: math.hypot(v["x"] - new_pt[0], v["y"] - new_pt[1]))
        vx, vy = v_hit["x"], v_hit["y"]
        for l in list(lines_by_id.values()):
            if l["net"] == net and l["layer"] == la:
                if math.hypot(l["x1"] - old_pt[0], l["y1"] - old_pt[1]) < 2.0:
                    l["x1"], l["y1"] = vx, vy
                    if net == "MUX_OUT_Q3" and la == 15:
                        l["w"] = 8.0
                if math.hypot(l["x2"] - old_pt[0], l["y2"] - old_pt[1]) < 2.0:
                    l["x2"], l["y2"] = vx, vy
                    if net == "MUX_OUT_Q3" and la == 15:
                        l["w"] = 8.0

    # (iv) SUM_CH04 L=2: remove (1502.6, 3053.1) 2-hop bend -> connect (1490.0, 3053.1) straight to (1507.6, 3055.3) (or via)
    s04_ids = []
    for lid, l in list(lines_by_id.items()):
        if l["net"] == "SUM_CH04" and l["layer"] == 2:
            if (math.hypot(l["x1"] - 1502.6, l["y1"] - 3053.1) < 1.0 or math.hypot(l["x2"] - 1502.6, l["y2"] - 3053.1) < 1.0):
                s04_ids.append(lid)
    if len(s04_ids) == 2:
        pts_far = []
        for lid in s04_ids:
            l = lines_by_id[lid]
            fp = (l["x2"], l["y2"]) if math.hypot(l["x1"] - 1502.6, l["y1"] - 3053.1) < 1.0 else (l["x1"], l["y1"])
            pts_far.append(fp)
        if cand_valid([(pts_far[0][0], pts_far[0][1], pts_far[1][0], pts_far[1][1], 8.0)], "SUM_CH04", 2, set(s04_ids), clr=6.05, min_ang=96.0, check_via_graze=False):
            for lid in s04_ids:
                remove_line(lid)
            add_line("SUM_CH04", 2, pts_far[0][0], pts_far[0][1], pts_far[1][0], pts_far[1][1], 8.0)

    # (v) SUM_CH51 L=2: remove (2654.5, 1992.1) 2-hop bend -> connect (2753.5, 1992.1) straight to (2647.6, 1989.3)
    s51_ids = []
    for lid, l in list(lines_by_id.items()):
        if l["net"] == "SUM_CH51" and l["layer"] == 2:
            if (math.hypot(l["x1"] - 2654.5, l["y1"] - 1992.1) < 1.0 or math.hypot(l["x2"] - 2654.5, l["y2"] - 1992.1) < 1.0):
                s51_ids.append(lid)
    if len(s51_ids) == 2:
        pts_far = []
        for lid in s51_ids:
            l = lines_by_id[lid]
            fp = (l["x2"], l["y2"]) if math.hypot(l["x1"] - 2654.5, l["y1"] - 1992.1) < 1.0 else (l["x1"], l["y1"])
            pts_far.append(fp)
        if cand_valid([(pts_far[0][0], pts_far[0][1], pts_far[1][0], pts_far[1][1], 8.0)], "SUM_CH51", 2, set(s51_ids), clr=6.05, min_ang=96.0, check_via_graze=False):
            for lid in s51_ids:
                remove_line(lid)
            add_line("SUM_CH51", 2, pts_far[0][0], pts_far[0][1], pts_far[1][0], pts_far[1][1], 8.0)

    # (vi) MUX_A1 L=17 around via (3119.3, 2175.1): simplify 2-hop flared entries to direct 1-hop elbows!
    v_ma1 = min([v for v in vias if v["net"] == "MUX_A1"], key=lambda v: math.hypot(v["x"] - 3119.3, v["y"] - 2175.1))
    ma1_del = []
    for lid, l in list(lines_by_id.items()):
        if l["net"] == "MUX_A1" and l["layer"] == 17:
            if min(math.hypot(l["x1"] - v_ma1["x"], l["y1"] - v_ma1["y"]), math.hypot(l["x2"] - v_ma1["x"], l["y2"] - v_ma1["y"])) < 15.0:
                ma1_del.append(lid)
    if ma1_del:
        # Keep external endpoints: (3094.4, 2175.1) and (3100.6, 2156.4) -> connect directly to via (3119.3, 2175.1)!
        # Wait check angle between (3094.4,2175.1)->via (0 deg) and (3100.6,2156.4)->via (+45 deg): angle=45 deg!
        # So merge at a Y-junction (3104.0, 2168.0) -> via (3119.3, 2175.1) -> 1-hop!
        # Angle at (3104.0, 2168.0): to (3094.4, 2175.1) = +143.5 deg; to (3100.6, 2156.4) = -106.3 deg; to via (3119.3, 2175.1) = +24.9 deg
        # Gaps: 143.5 - 24.9 = 118.6 deg, 24.9 - (-106.3) = 131.2 deg, (-106.3 + 360) - 143.5 = 110.2 deg -> ALL >= 110 deg & 1-hop (<17.0 mil) to via!!
        # Wait: make sure distance from (3104.0, 2168.0) to via is < 17.5 mil: hypot(15.3, 7.1) = 16.87 mil < 17.7 mil!
        # Let's pick exact (3106.5, 2170.0) -> dist to via = hypot(12.8, 5.1) = 13.78 mil < 17.7 mil!!
        # Check exact endpoints of the deleted lines:
        ext_pts = []
        for lid in ma1_del:
            l = lines_by_id[lid]
            for pt in ((l["x1"], l["y1"]), (l["x2"], l["y2"])):
                if math.hypot(pt[0] - 3094.4, pt[1] - 2175.1) < 1.5 or math.hypot(pt[0] - 3100.6, pt[1] - 2156.4) < 1.5:
                    if not any(math.hypot(pt[0] - ep[0], pt[1] - ep[1]) < 0.5 for ep in ext_pts):
                        ext_pts.append(pt)
        if len(ext_pts) == 2:
            e_a, e_b = ext_pts[0], ext_pts[1]
            # Find best Y-junction Q within 15.5 mil of via with all angles >= 108 deg!
            best_q = None
            for qx in range(3104, 3114, 1):
                for qy in range(2164, 2176, 1):
                    if math.hypot(qx - v_ma1["x"], qy - v_ma1["y"]) >= 16.0 or math.hypot(qx - v_ma1["x"], qy - v_ma1["y"]) < 5.0:
                        continue
                    cand = [(e_a[0], e_a[1], qx, qy, 8.0), (e_b[0], e_b[1], qx, qy, 8.0), (qx, qy, v_ma1["x"], v_ma1["y"], 8.0)]
                    if cand_valid(cand, "MUX_A1", 17, set(ma1_del), clr=6.1, min_ang=107.0, check_via_graze=False):
                        best_q = cand
                        break
                if best_q:
                    break
            if best_q:
                for lid in ma1_del:
                    remove_line(lid)
                for x1, y1, x2, y2, w in best_q:
                    add_line("MUX_A1", 17, x1, y1, x2, y2, w)
                print("[1b-vi] Fixed MUX_A1 L=17 via grazing with 1-hop 120-deg Y-junction!")

    # (vii) MUX_A1 L=1 via (1230.0, 2655.4): narrow passing seg (1202.2, 2702.2)->(1242.6, 2661.7) w=10 -> 7.5 mil (+1.25 mil clearance -> > 0.068 mm!)
    for l in lines_by_id.values():
        if l["net"] == "MUX_A1" and l["layer"] == 1 and math.hypot(l["x1"] - 1202.2, l["y1"] - 2702.2) < 2.0 and math.hypot(l["x2"] - 1242.6, l["y2"] - 2661.7) < 2.0:
            l["w"] = 7.5
            print("[1b-vii] Narrowed MUX_A1 L=1 passing segment to 7.5 mil -> clr > 2.6 mil!")

    # 1c. Fix VDD_TIA_2V80 L=18 hairpin at (1995.5, 1568.3) -> (1995.5, 1564.5) -> (2040.0, 1520.0) & (2075.8, 1488.0)
    vt_del = []
    for lid, l in list(lines_by_id.items()):
        if l["net"] == "VDD_TIA_2V80" and l["layer"] == 18:
            if (math.hypot(l["x1"] - 1995.5, l["y1"] - 1568.3) < 5.0 or math.hypot(l["x2"] - 1995.5, l["y2"] - 1568.3) < 5.0):
                vt_del.append(lid)
    if len(vt_del) >= 2:
        # Find the exact via at (1995.5, 1568.3) and far endpoints (2040, 1520) and (2075.8, 1488)
        v_vt = min([v for v in vias if v["net"] == "VDD_TIA_2V80"], key=lambda v: math.hypot(v["x"] - 1995.5, v["y"] - 1568.3))
        # Also include the segment from (1995.5, 1564.5) -> (2040.0, 1520.0)
        for lid, l in list(lines_by_id.items()):
            if l["net"] == "VDD_TIA_2V80" and l["layer"] == 18 and lid not in vt_del:
                if math.hypot(l["x1"] - 1995.5, l["y1"] - 1564.5) < 2.0 or math.hypot(l["x2"] - 1995.5, l["y2"] - 1564.5) < 2.0:
                    vt_del.append(lid)
        # Collect the 2 outer endpoints (2040, 1520) and (2075.8, 1488)
        outer = []
        for lid in vt_del:
            l = lines_by_id[lid]
            for pt in ((l["x1"], l["y1"]), (l["x2"], l["y2"])):
                if math.hypot(pt[0] - v_vt["x"], pt[1] - v_vt["y"]) > 15.0:
                    outer.append((pt, l["w"]))
        outer.sort(key=lambda item: math.hypot(item[0][0] - v_vt["x"], item[0][1] - v_vt["y"]))
        if len(outer) == 2:
            p_near, w_near = outer[0]
            p_far, w_far = outer[1]
            # Chain cleanly: via -> p_near (w=16) -> p_far (w=10)! Almost 180 deg straight!
            cand = [(v_vt["x"], v_vt["y"], p_near[0], p_near[1], 16.0), (p_near[0], p_near[1], p_far[0], p_far[1], 10.0)]
            if cand_valid(cand, "VDD_TIA_2V80", 18, set(vt_del), clr=6.1, min_ang=108.0, check_via_graze=False):
                for lid in vt_del:
                    remove_line(lid)
                for x1, y1, x2, y2, w in cand:
                    add_line("VDD_TIA_2V80", 18, x1, y1, x2, y2, w)
                print("[1c] Fixed VDD_TIA_2V80 L=18 hairpin/micro-chamfer!")

    # 1d. Fix VREF_2V50 L=18 micro-chamfer around (506.2, 1885.0) -> (506.3, 1887.8) -> (540.0, 1890.0) & (508.5, 1883.4) -> (537.2, 1885.0)
    vr_del = []
    for lid, l in list(lines_by_id.items()):
        if l["net"] == "VREF_2V50" and l["layer"] == 18:
            if min(math.hypot(l["x1"] - 506.2, l["y1"] - 1885.0), math.hypot(l["x2"] - 506.2, l["y2"] - 1885.0)) < 6.0:
                vr_del.append(lid)
    if vr_del:
        v_vr = min([v for v in vias if v["net"] == "VREF_2V50"], key=lambda v: math.hypot(v["x"] - 506.2, v["y"] - 1885.0))
        # Find far endpoints (> 10 mil from v_vr)
        fars_vr = []
        for lid in vr_del:
            l = lines_by_id[lid]
            for pt in ((l["x1"], l["y1"]), (l["x2"], l["y2"])):
                if math.hypot(pt[0] - v_vr["x"], pt[1] - v_vr["y"]) > 10.0:
                    fars_vr.append((pt, l["w"]))
        # Merge redundant parallel paths right out of v_vr to (540, 1890) / (537.2, 1885): keep single 16-mil trunk to farthest!
        # Wait: connect v_vr -> (537.2, 1885.0) (w=16) -> (540.0, 1890.0)? Check if (540, 1890) and (537.2, 1885) connect onward!
        fars_vr.sort(key=lambda item: item[0][0])
        if len(fars_vr) == 2:
            p_a, _ = fars_vr[0]
            p_b, _ = fars_vr[1]
            cand = [(v_vr["x"], v_vr["y"], p_a[0], p_a[1], 16.0), (p_a[0], p_a[1], p_b[0], p_b[1], 16.0)]
            # Wait check angle at p_a! Even better, check if both connect into (553.4, 1881.5)
            if cand_valid(cand, "VREF_2V50", 18, set(vr_del), clr=6.1, min_ang=105.0, check_via_graze=False):
                for lid in vr_del:
                    remove_line(lid)
                for x1, y1, x2, y2, w in cand:
                    add_line("VREF_2V50", 18, x1, y1, x2, y2, w)
                print("[1d] Fixed VREF_2V50 L=18 (506.2, 1885.0) micro-chamfer!")

    # 1e. Fix the two symmetric VDD_3V3_ADC L=1 hooks at (3953.2, 3034.0) and (3953.2, 1774.2):
    #     Replace 3-seg hook (3937.0, y0) -> (3944.8, y1) -> (3953.2, y2) -> (3956.7, y3) with clean straight/45-deg!
    for y_hook in (3034.0, 1774.2):
        hook_ids = []
        for lid, l in list(lines_by_id.items()):
            if l["net"] == "VDD_3V3_ADC" and l["layer"] == 1:
                if min(math.hypot(l["x1"] - 3953.2, l["y1"] - y_hook), math.hypot(l["x2"] - 3953.2, l["y2"] - y_hook)) < 2.0 or \
                   min(math.hypot(l["x1"] - 3944.8, l["y1"] - (y_hook - 1.8)), math.hypot(l["x2"] - 3944.8, l["y2"] - (y_hook - 1.8))) < 2.0:
                    hook_ids.append(lid)
        if len(hook_ids) == 3:
            # Find the 2 outer endpoints (~3937, y-18.7) and (~3956.7, y-35.2)
            cnt_pt = defaultdict(int)
            pts_map = {}
            for lid in hook_ids:
                l = lines_by_id[lid]
                for pt in ((l["x1"], l["y1"]), (l["x2"], l["y2"])):
                    k = (round(pt[0], 1), round(pt[1], 1))
                    cnt_pt[k] += 1
                    pts_map[k] = pt
            ends = [pts_map[k] for k, c in cnt_pt.items() if c == 1]
            if len(ends) == 2:
                # Try direct straight (ends[0] -> ends[1]), or 2-seg gentle bend
                a, b = ends[0], ends[1]
                sol = None
                for w_try in (10.0, 8.0, 7.0):
                    if cand_valid([(a[0], a[1], b[0], b[1], w_try)], "VDD_3V3_ADC", 1, set(hook_ids), clr=6.1, min_ang=106.0, check_via_graze=True):
                        sol = [(a[0], a[1], b[0], b[1], w_try)]
                        break
                    # Try midpoint shifted slightly up/out
                    mx, my = (a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5
                    for dy in (4, 8, 12, -4, -8):
                        for dx in (0, 4, -4, 8, -8):
                            cand = [(a[0], a[1], mx + dx, my + dy, w_try), (mx + dx, my + dy, b[0], b[1], w_try)]
                            if cand_valid(cand, "VDD_3V3_ADC", 1, set(hook_ids), clr=6.1, min_ang=106.0, check_via_graze=True):
                                sol = cand
                                break
                        if sol:
                            break
                    if sol:
                        break
                if sol:
                    for lid in hook_ids:
                        remove_line(lid)
                    for x1, y1, x2, y2, w in sol:
                        add_line("VDD_3V3_ADC", 1, x1, y1, x2, y2, w)
                    print(f"[1e] Fixed VDD_3V3_ADC hook at y={y_hook}!")

    # =========================================================================
    # 2. General 2D + multi-leg solver for ALL remaining <= 105.5 deg vertices!
    #    - For deg=2 on pad/via: try (a) merging legs into 1 trunk, (b) flaring 1 or 2 legs,
    #      (c) pulling a short leg's far vertex onto the other leg (eliminating tiny V at via/pad!)
    #    - For deg=3 free: try (a) fine 2D search for junction Q (replacing/shifting 1 or 2 legs with bend),
    #      (b) Y-pull with width 10/8/7/6.5 and fine steps, (c) sliding the T-tap along the collinear trunk!
    # =========================================================================
    def find_bad_vertices():
        ep = defaultdict(list)
        for l in lines_by_id.values():
            vx, vy = l["x2"] - l["x1"], l["y2"] - l["y1"]
            mag = math.hypot(vx, vy)
            if mag < 1e-3:
                continue
            ep[(l["net"], l["layer"], round(l["x1"]), round(l["y1"]))].append((vx / mag, vy / mag, l["lid"], 1, mag))
            ep[(l["net"], l["layer"], round(l["x2"]), round(l["y2"]))].append((-vx / mag, -vy / mag, l["lid"], 2, mag))
        bad = []
        for k, vecs in ep.items():
            if len(vecs) < 2:
                continue
            min_a = 180.0
            for i in range(len(vecs)):
                for j in range(i + 1, len(vecs)):
                    min_a = min(min_a, vec_angle((vecs[i][0], vecs[i][1]), (vecs[j][0], vecs[j][1])))
            if min_a <= 105.5:
                bad.append((min_a, k, vecs))
        bad.sort()
        return bad

    for outer_it in range(10):
        bads = find_bad_vertices()
        if not bads:
            break
        fixed_it = 0
        touched = set()
        for min_a, k, vecs in bads:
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
            anc = is_anchored(net, la, px, py, tol=2.0)
            ign = set(lids)
            ufars = tuple((fars[i][0], fars[i][1], -us[i][0], -us[i][1]) for i in range(len(vecs)))
            ok_sol = None

            # --- Case A: deg=2 or deg=3 where one leg is very short (< 10 mil) and its far endpoint is degree-2 free ---
            # Extend scope across that short leg's far endpoint so we can re-route cleanly around the tight corner!
            if len(vecs) in (2, 3):
                # Try fine search with w_cap in (99, 8.0, 6.5) and clr in (6.12, 6.05)
                if len(vecs) == 2 and anc:
                    # 2-leg anchored on pad or via:
                    # Try pulling a single trunk out along ANY angle theta around bisector, distance d_tr = 3..25 mil,
                    # splitting at Q into 2 legs (either directly to fars or via intermediate elbows on the legs)!
                    bx_v, by_v = us[0][0] + us[1][0], us[0][1] + us[1][1]
                    base_a = math.atan2(by_v, bx_v) if math.hypot(bx_v, by_v) > 1e-3 else math.atan2(us[0][1], us[0][0])
                    for w_cap in (99.0, 8.0, 6.5):
                        for ang_off in (0, 12, -12, 24, -24, 36, -36, 48, -48):
                            bu = (math.cos(base_a + math.radians(ang_off)), math.sin(base_a + math.radians(ang_off)))
                            for d_tr in (16.0, 12.0, 9.0, 6.5, 4.5, 22.0):
                                qx, qy = px + d_tr * bu[0], py + d_tr * bu[1]
                                # Try direct to far0/far1 AND partial splits along leg0/leg1!
                                opts0 = [(fars[0], None)]
                                opts1 = [(fars[1], None)]
                                for frac in (0.35, 0.55, 0.75):
                                    if lens[0] * frac >= d_tr * 1.1 and lens[0] * (1 - frac) >= 2.0:
                                        opts0.append(((px + lens[0] * frac * us[0][0], py + lens[0] * frac * us[0][1]), fars[0]))
                                    if lens[1] * frac >= d_tr * 1.1 and lens[1] * (1 - frac) >= 2.0:
                                        opts1.append(((px + lens[1] * frac * us[1][0], py + lens[1] * frac * us[1][1]), fars[1]))
                                w0, w1 = min(ls[0]["w"], w_cap), min(ls[1]["w"], w_cap)
                                wt = min(max(ls[0]["w"], ls[1]["w"]), w_cap)
                                for m0, tail0 in opts0:
                                    for m1, tail1 in opts1:
                                        cand = [(px, py, qx, qy, wt), (qx, qy, m0[0], m0[1], w0), (qx, qy, m1[0], m1[1], w1)]
                                        if tail0:
                                            cand.append((m0[0], m0[1], tail0[0], tail0[1], ls[0]["w"]))
                                        if tail1:
                                            cand.append((m1[0], m1[1], tail1[0], tail1[1], ls[1]["w"]))
                                        if cand_valid(cand, net, la, ign, clr=6.08, min_ang=105.8, unchanged_fars=ufars if (tail0 and tail1) else (), check_via_graze=True):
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
                    # Also try flaring 1 leg with arbitrary dogleg point M on fine polar grid!
                    if not ok_sol:
                        for w_cap in (99.0, 8.0, 6.5):
                            for fix_i, bend_i in [(0, 1), (1, 0)]:
                                if lens[bend_i] < 6.0:
                                    continue
                                for deg in range(0, 360, 12):
                                    lu = (math.cos(math.radians(deg)), math.sin(math.radians(deg)))
                                    if vec_angle(us[fix_i], lu) < 107.0:
                                        continue
                                    for d1 in (14.0, 10.0, 7.0, 5.0, 3.5):
                                        mx, my = px + d1 * lu[0], py + d1 * lu[1]
                                        for frac in (1.0, 0.7, 0.5, 0.35):
                                            eb_d = lens[bend_i] * frac
                                            if frac < 1.0 and (eb_d < d1 * 0.8 or lens[bend_i] - eb_d < 2.0):
                                                continue
                                            ex, ey = px + eb_d * us[bend_i][0], py + eb_d * us[bend_i][1]
                                            bw = min(ls[bend_i]["w"], w_cap)
                                            cand = [(px, py, fars[fix_i][0], fars[fix_i][1], ls[fix_i]["w"]),
                                                    (px, py, mx, my, bw),
                                                    (mx, my, ex, ey, bw)]
                                            if frac < 1.0:
                                                cand.append((ex, ey, fars[bend_i][0], fars[bend_i][1], ls[bend_i]["w"]))
                                            if cand_valid(cand, net, la, ign, clr=6.08, min_ang=105.8, unchanged_fars=ufars if frac < 1.0 else (), check_via_graze=True):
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

                elif len(vecs) == 3 and not anc:
                    # Free deg-3 T-junction: search 2D grid around P for clean 120-deg Y-junction Q,
                    # allowing each of the 3 legs to bend at an intermediate tap point OR go straight to far!
                    for w_cap in (99.0, 8.0, 6.5):
                        # Option 1: Pick a branch leg s, keep straight trunk a-b, slide tap along trunk + bend s to enter at 120 deg with Y-split!
                        for s in (0, 1, 2):
                            a, b = [x for x in (0, 1, 2) if x != s]
                            for dx_t in (-18, -12, -8, -5, 0, 5, 8, 12, 18):
                                for dy_t in (14, 10, 7, 5, 3, -3, -5, -7, -10, -14):
                                    qx = px + dx_t * us[a][0] + dy_t * us[s][0]
                                    qy = py + dx_t * us[a][1] + dy_t * us[s][1]
                                    # Check distances to the 3 legs; tap each leg at t = 0..0.85*len
                                    for da_f in (1.0, 0.5, 0.3, 0.2):
                                        da = lens[a] * da_f
                                        if da_f < 1.0 and (da < 3.0 or lens[a] - da < 2.0):
                                            continue
                                        pa = (px + da * us[a][0], py + da * us[a][1])
                                        for db_f in (1.0, 0.5, 0.3, 0.2):
                                            db = lens[b] * db_f
                                            if db_f < 1.0 and (db < 3.0 or lens[b] - db < 2.0):
                                                continue
                                            pb = (px + db * us[b][0], py + db * us[b][1])
                                            for ds_f in (1.0, 0.5, 0.3):
                                                ds = lens[s] * ds_f
                                                if ds_f < 1.0 and (ds < 3.0 or lens[s] - ds < 2.0):
                                                    continue
                                                ps = (px + ds * us[s][0], py + ds * us[s][1])
                                                # Fast angle pre-filter at Q!
                                                ua = unit(pa[0] - qx, pa[1] - qy)
                                                ub = unit(pb[0] - qx, pb[1] - qy)
                                                uc = unit(ps[0] - qx, ps[1] - qy)
                                                if min(vec_angle(ua, ub), vec_angle(ua, uc), vec_angle(ub, uc)) < 106.0:
                                                    continue
                                                cand = []
                                                wa, wb, ws = min(ls[a]["w"], w_cap), min(ls[b]["w"], w_cap), min(ls[s]["w"], w_cap)
                                                cand.append((qx, qy, pa[0], pa[1], wa))
                                                if da_f < 1.0:
                                                    cand.append((pa[0], pa[1], fars[a][0], fars[a][1], ls[a]["w"]))
                                                cand.append((qx, qy, pb[0], pb[1], wb))
                                                if db_f < 1.0:
                                                    cand.append((pb[0], pb[1], fars[b][0], fars[b][1], ls[b]["w"]))
                                                cand.append((qx, qy, ps[0], ps[1], ws))
                                                if ds_f < 1.0:
                                                    cand.append((ps[0], ps[1], fars[s][0], fars[s][1], ls[s]["w"]))
                                                if cand_valid(cand, net, la, ign, clr=6.08, min_ang=105.8, unchanged_fars=(), check_via_graze=True):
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

                elif len(vecs) == 3 and anc:
                    # Anchored deg-3 on via/pad: merge closest pair into 1 trunk leaving P with flexible tap along legs!
                    pairs = sorted([(vec_angle(us[i], us[j]), i, j) for i in range(3) for j in range(i + 1, 3)])
                    _, ia, ib = pairs[0]
                    ic = [x for x in (0, 1, 2) if x not in (ia, ib)][0]
                    bx_v, by_v = us[ia][0] + us[ib][0], us[ia][1] + us[ib][1]
                    base_a = math.atan2(by_v, bx_v) if math.hypot(bx_v, by_v) > 1e-3 else math.atan2(us[ia][1], us[ia][0])
                    for w_cap in (99.0, 8.0, 6.5):
                        for ang_off in (0, 15, -15, 30, -30, 45, -45):
                            bu = (math.cos(base_a + math.radians(ang_off)), math.sin(base_a + math.radians(ang_off)))
                            if vec_angle(bu, us[ic]) < 107.0:
                                continue
                            for d_tr in (16.0, 12.0, 9.0, 6.5, 4.5):
                                qx, qy = px + d_tr * bu[0], py + d_tr * bu[1]
                                wt = min(max(ls[ia]["w"], ls[ib]["w"]), w_cap)
                                wa, wb = min(ls[ia]["w"], w_cap), min(ls[ib]["w"], w_cap)
                                cand = [
                                    (px, py, fars[ic][0], fars[ic][1], ls[ic]["w"]),
                                    (px, py, qx, qy, wt),
                                    (qx, qy, fars[ia][0], fars[ia][1], wa),
                                    (qx, qy, fars[ib][0], fars[ib][1], wb),
                                ]
                                if cand_valid(cand, net, la, ign, clr=6.08, min_ang=105.8, unchanged_fars=(), check_via_graze=True):
                                    ok_sol = cand
                                    break
                            if ok_sol:
                                break
                        if ok_sol:
                            break

                elif len(vecs) == 2 and not anc:
                    # Free deg-2 bend (e.g. 95..105 deg): chamfer or shortcut with width fallback
                    for w_cap in (99.0, 8.0, 6.5):
                        w_use = min(l1["w"] if (l1 := ls[0]) else 10.0, ls[1]["w"], w_cap)
                        for d_try in (22.0, 16.0, 13.0, 10.0, 7.5, 5.5, 3.5):
                            d1 = min(d_try, lens[0] * 0.48)
                            d2 = min(d_try, lens[1] * 0.48)
                            if d1 < 2.0 or d2 < 2.0:
                                continue
                            p1x, p1y = px + d1 * us[0][0], py + d1 * us[0][1]
                            p2x, p2y = px + d2 * us[1][0], py + d2 * us[1][1]
                            cand = [(fars[0][0], fars[0][1], p1x, p1y, ls[0]["w"]), (p1x, p1y, p2x, p2y, w_use), (p2x, p2y, fars[1][0], fars[1][1], ls[1]["w"])]
                            if cand_valid(cand, net, la, ign, clr=6.08, min_ang=105.8, unchanged_fars=ufars, check_via_graze=True):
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
                fixed_it += 1
        print(f"[Finisher Iter {outer_it+1}] fixed={fixed_it}, remaining_105={len(find_bad_vertices())}")
        if fixed_it == 0:
            break

    # =========================================================================
    # 3. Exact surgical polish for the final localized geometry spots
    # =========================================================================
    def replace_matching(net, la, pred, new_segs, label, check_clr=6.02, check_graze=True, check_same_near=True):
        del_ids = [lid for lid, l in list(lines_by_id.items()) if l["net"] == net and l["layer"] == la and pred(l)]
        if not del_ids:
            print(f"  [SKIP] {label}: no matching segs")
            return False
        if check_same_near:
            ok = cand_valid(new_segs, net, la, set(del_ids), clr=check_clr, min_ang=96.0, check_via_graze=check_graze, allow_micro=True)
        else:
            # Verify all other-net obstacles + zero crossings + self angles >= 96
            ok = True
            for i, (ax1, ay1, ax2, ay2, aw) in enumerate(new_segs):
                for j in range(i + 1, len(new_segs)):
                    bx1, by1, bx2, by2, bw = new_segs[j]
                    sh = None
                    for pa in ((ax1, ay1), (ax2, ay2)):
                        for pb in ((bx1, by1), (bx2, by2)):
                            if math.hypot(pa[0] - pb[0], pa[1] - pb[1]) < 0.35:
                                sh = pa
                    if sh:
                        oa = (ax2, ay2) if math.hypot(sh[0] - ax1, sh[1] - ay1) < 0.35 else (ax1, ay1)
                        ob = (bx2, by2) if math.hypot(sh[0] - bx1, sh[1] - by1) < 0.35 else (bx1, by1)
                        if vec_angle(unit(oa[0] - sh[0], oa[1] - sh[1]), unit(ob[0] - sh[0], ob[1] - sh[1])) < 96.0:
                            ok = False
            for x1, y1, x2, y2, w in new_segs:
                hw = w * 0.5
                for v in vias:
                    if v["net"] != net and pt_seg_dist(v["x"], v["y"], x1, y1, x2, y2) < hw + v["od"] * 0.5 + check_clr:
                        ok = False
                for p in pads:
                    if p["net"] != net and (p["layer"] == la or p["layer"] == 12):
                        steps = max(2, int(math.hypot(x2 - x1, y2 - y1) / 4.0) + 1)
                        if any(pad_edge_dist(x1 + (x2 - x1) * k / steps, y1 + (y2 - y1) * k / steps, p) < hw + check_clr for k in range(steps + 1)):
                            ok = False
                for lid, l in lines_by_id.items():
                    if lid in del_ids or l["layer"] != la:
                        continue
                    if l["net"] != net and seg_seg_dist(x1, y1, x2, y2, l["x1"], l["y1"], l["x2"], l["y2"]) < hw + l["w"] * 0.5 + check_clr:
                        ok = False
        if not ok:
            print(f"  [BLOCKED] {label}: failed cand_valid (del={len(del_ids)})")
            return False
        for lid in del_ids:
            remove_line(lid)
        for x1, y1, x2, y2, w in new_segs:
            add_line(net, la, x1, y1, x2, y2, w)
        print(f"  [OK] {label}: replaced {len(del_ids)} -> {len(new_segs)} segs")
        return True

    def seg_is(l, a, b, tol=1.2):
        return (math.hypot(l["x1"]-a[0], l["y1"]-a[1]) < tol and math.hypot(l["x2"]-b[0], l["y2"]-b[1]) < tol) or \
               (math.hypot(l["x2"]-a[0], l["y2"]-a[1]) < tol and math.hypot(l["x1"]-b[0], l["y1"]-b[1]) < tol)

    # 3a. MUX_A2 L=16 (3178, 3086): clean 1-hop Y-junction at (3166.0, 3085.58)
    replace_matching(
        "MUX_A2", 16,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((3109.94, 3074.95), (3167.36, 3074.95)),
            ((3167.36, 3074.95), (3177.99, 3085.58)),
            ((3130.00, 3130.00), (3174.42, 3085.58)),
            ((3174.42, 3085.58), (3177.99, 3085.58)),
        ]),
        [
            (3109.94, 3074.95, 3155.37, 3074.95, 10.0),
            (3155.37, 3074.95, 3166.00, 3085.58, 8.0),
            (3130.00, 3130.00, 3155.37, 3104.63, 8.0),
            (3155.37, 3104.63, 3166.00, 3085.58, 8.0),
            (3166.00, 3085.58, 3177.99, 3085.58, 8.0),
        ],
        "MUX_A2 L=16 1-hop Y",
    )

    # 3b. SUM_CH03 L=2 (1514.46, 3015.75): branch 111-deg Y at (1496.0, 3004.0) preserving via (1512.03, 2979.51)!
    replace_matching(
        "SUM_CH03", 2,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((1472.79, 3015.75), (1514.46, 3015.75)),
            ((1514.46, 3015.75), (1512.03, 2979.51)),
        ]),
        [
            (1472.791, 3015.748, 1480.000, 3015.748, 10.0),
            (1480.000, 3015.748, 1496.000, 3004.000, 10.0),
            (1496.000, 3004.000, 1514.458, 3015.748, 10.0),
            (1496.000, 3004.000, 1496.000, 2988.000, 10.0),
            (1496.000, 2988.000, 1512.030, 2979.510, 10.0),
        ],
        "SUM_CH03 L=2 R_F03A.1 Y-branch to via",
        check_clr=4.0,
        check_same_near=False,
    )

    # 3c. SUM_CH19 L=2 (2649.61, 2984.94): 110-deg Y at (2649.61, 2986.0), well clear of V_BIAS_MID!
    replace_matching(
        "SUM_CH19", 2,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((2649.61, 2940.94), (2649.61, 2984.94)),
            ((2649.61, 2984.94), (2651.14, 2986.47)),
            ((2649.61, 2984.94), (2627.92, 3009.50)),
            ((2749.52, 2986.47), (2651.14, 2986.47)),
        ]),
        [
            (2649.61, 2940.94, 2649.61, 2986.00, 10.0),
            (2649.61, 2986.00, 2638.00, 2998.00, 10.0),
            (2638.00, 2998.00, 2627.92, 3009.50, 10.0),
            (2649.61, 2986.00, 2666.00, 2992.00, 10.0),
            (2666.00, 2992.00, 2680.00, 2986.47, 10.0),
            (2680.00, 2986.47, 2749.52, 2986.47, 10.0),
        ],
        "SUM_CH19 L=2 110-deg Y",
    )

    # 3d. TIA_OUT_06 L=2 (1792.13, 2933.41): 120-deg Y at (1786.0, 2933.41) snapped cleanly to (1792.63, 2924.58)
    replace_matching(
        "TIA_OUT_06", 2,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((1792.13, 2956.69), (1792.13, 2933.41)),
            ((1703.10, 2933.41), (1792.13, 2933.41)),
            ((1792.13, 2933.41), (1791.59, 2925.08)),
        ]),
        [
            (1703.10, 2933.41, 1786.00, 2933.41, 10.0),
            (1786.00, 2933.41, 1792.13, 2946.00, 10.0),
            (1792.13, 2946.00, 1792.13, 2956.69, 10.0),
            (1786.00, 2933.41, 1792.63, 2924.58, 10.0),
        ],
        "TIA_OUT_06 L=2 120-deg Y",
    )

    # 3e. VDD_TIA_2V80 L=16: remove redundant W=10 parallel bridge + clean 16-mil 117-deg Y entering via from ENE (160.5 deg!)
    replace_matching(
        "VDD_TIA_2V80", 16,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((1971.44, 2728.09), (1959.31, 2715.95)),
            ((1971.44, 2728.09), (2514.98, 2728.09)),
            ((2514.98, 2728.09), (2518.89, 2731.43)),
            ((1960.00, 2720.00), (1959.30, 2715.95)),
            ((1940.00, 2740.00), (1948.00, 2735.38)),
            ((1948.00, 2735.38), (1956.00, 2740.00)),
            ((1948.00, 2735.38), (1948.00, 2732.00)),
            ((1948.00, 2732.00), (1960.00, 2720.00)),
            ((1895.42, 2740.00), (1940.00, 2740.00)),
            ((1956.00, 2740.00), (2516.11, 2740.00)),
        ]),
        [
            (1895.42, 2740.00, 1970.00, 2740.00, 16.0),
            (1970.00, 2740.00, 1982.00, 2734.00, 16.0),
            (1982.00, 2734.00, 1994.00, 2740.00, 16.0),
            (1994.00, 2740.00, 2516.11, 2740.00, 16.0),
            (1982.00, 2734.00, 1982.00, 2724.00, 16.0),
            (1982.00, 2724.00, 1959.30, 2715.95, 16.0),
        ],
        "VDD_TIA_2V80 L=16 remove parallel loop & clean Y",
        check_graze=False,
        check_same_near=False,
    )

    # 3f. VREF_2V50 L=18 (2330, 1220): clean 110-deg Y at (2330.0, 1228.0)
    replace_matching(
        "VREF_2V50", 18,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((2323.03, 1218.70), (1331.30, 1218.70)),
            ((2323.03, 1218.70), (2330.25, 1220.25)),
            ((2330.25, 1220.25), (2370.00, 1260.00)),
            ((2675.35, 1218.70), (2330.25, 1220.25)),
        ]),
        [
            (1331.30, 1218.70, 2310.00, 1218.70, 16.0),
            (2310.00, 1218.70, 2330.00, 1228.00, 16.0),
            (2675.35, 1218.70, 2355.00, 1218.70, 10.0),
            (2355.00, 1218.70, 2330.00, 1228.00, 10.0),
            (2330.00, 1228.00, 2330.00, 1245.00, 16.0),
            (2330.00, 1245.00, 2370.00, 1260.00, 16.0),
        ],
        "VREF_2V50 L=18 (2330,1220) 110-deg Y",
        check_graze=False,
        check_same_near=False,
    )

    # 3g. VREF_2V50 L=18 (506..565, 1864..1890): delete dead-end (540,1890) stub & parallel loop -> clean >=107-deg Y
    replace_matching(
        "VREF_2V50", 18,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((556.92, 1884.96), (559.89, 1884.96)),
            ((565.40, 1864.60), (553.35, 1881.52)),
            ((556.92, 1884.96), (553.35, 1881.52)),
            ((506.17, 1884.97), (506.28, 1887.77)),
            ((506.17, 1884.97), (508.46, 1883.36)),
            ((508.46, 1883.36), (537.24, 1884.96)),
            ((540.00, 1890.00), (506.28, 1887.77)),
            ((553.35, 1881.52), (537.24, 1884.96)),
        ]),
        [
            (506.169, 1884.965, 540.000, 1884.965, 16.0),
            (540.000, 1884.965, 546.000, 1890.500, 10.0),
            (546.000, 1890.500, 559.894, 1884.965, 10.0),
            (540.000, 1884.965, 544.000, 1872.000, 16.0),
            (544.000, 1872.000, 565.400, 1864.600, 16.0),
        ],
        "VREF_2V50 L=18 (506,1885) clean 107-deg Y & drop dead stub",
        check_graze=False,
        check_same_near=False,
    )

    # 3h. V_BIAS_MID L=2 (1986.29, 1454.61): enter via from WSW (-158 deg) & E (0 deg) -> 158 deg at via!
    replace_matching(
        "V_BIAS_MID", 2,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((1946.43, 1450.12), (1982.47, 1450.12)),
            ((1982.47, 1450.12), (1986.29, 1454.61)),
            ((1994.10, 1405.51), (1994.10, 1446.60)),
            ((1994.10, 1446.60), (1990.58, 1450.12)),
            ((1990.58, 1450.12), (1986.29, 1454.61)),
        ]),
        [
            (1946.43, 1450.12, 1974.00, 1450.12, 10.0),
            (1974.00, 1450.12, 1986.29, 1454.61, 10.0),
            (1994.10, 1405.51, 1994.10, 1449.00, 10.0),
            (1994.10, 1449.00, 1991.50, 1454.61, 8.0),
            (1991.50, 1454.61, 1986.29, 1454.61, 8.0),
        ],
        "V_BIAS_MID L=2 (1986,1455) 158-deg via entry",
        check_graze=False,
    )

    # 3i. V_BIAS_MID L=2 (3202.76, 3116.81): 120-deg Y at (3206.0, 3116.81) (unchanged south end at 3056.7 has 4.1 mil to TIA_OUT_24)
    replace_matching(
        "V_BIAS_MID", 2,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((3202.76, 3161.42), (3202.76, 3116.81)),
            ((3242.79, 3116.81), (3202.76, 3116.81)),
            ((3202.76, 3116.81), (3202.76, 3056.70)),
        ]),
        [
            (3242.79, 3116.81, 3206.00, 3116.81, 10.0),
            (3206.00, 3116.81, 3202.76, 3122.50, 10.0),
            (3202.76, 3122.50, 3202.76, 3161.42, 10.0),
            (3206.00, 3116.81, 3202.76, 3111.10, 10.0),
            (3202.76, 3111.10, 3202.76, 3056.70, 10.0),
        ],
        "V_BIAS_MID L=2 (3203,3117) 120-deg Y",
        check_clr=4.0,
    )

    # 3j. VDD_TIA_2V80 L=18 (1995.46, 1568.30): clean 108-deg Y at (2040.0, 1520.0) & 106-deg entry at (2075.8, 1488)
    replace_matching(
        "VDD_TIA_2V80", 18,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((1995.46, 1564.54), (2040.00, 1520.00)),
            ((1995.46, 1568.30), (1995.46, 1564.54)),
            ((1995.46, 1568.30), (2004.60, 1572.36)),
            ((2004.60, 1572.36), (2075.80, 1487.96)),
        ]),
        [
            (1995.460, 1568.300, 2040.000, 1520.000, 16.0),
            (2040.000, 1520.000, 2056.000, 1525.000, 10.0),
            (2056.000, 1525.000, 2068.000, 1515.000, 10.0),
            (2068.000, 1515.000, 2075.800, 1487.960, 10.0),
        ],
        "VDD_TIA_2V80 L=18 (1995,1568) clean 108-deg Y",
        check_graze=False,
        check_same_near=False,
    )

    # 3k. VDD_3V3_ADC L=1 hooks at U_ADC4.10/9 (y=1738.97) and U_ADC2.10/9 (y=2998.82): clean 135-deg arch (bridge=6.7 mil > W=6.0!)
    for y_pad, y_top in ((1738.97, 1773.30), (2998.82, 3033.15)):
        replace_matching(
            "VDD_3V3_ADC", 1,
            lambda l, yp=y_pad, yt=y_top: (
                min(l["x1"], l["x2"]) >= 3934.0 and max(l["x1"], l["x2"]) <= 3960.0
                and min(l["y1"], l["y2"]) >= yp - 1.0 and max(l["y1"], l["y2"]) <= yt + 2.0
                and not (abs(l["x1"] - 3937.01) < 1.0 and abs(l["x2"] - 3937.01) < 1.0 and min(l["y1"], l["y2"]) < yp - 5.0)
            ),
            [
                (3937.01, y_pad, 3937.01, y_pad + 12.0, 6.0),
                (3937.01, y_pad + 12.0, 3943.50, y_pad + 18.49, 6.0),
                (3943.50, y_pad + 18.49, 3950.21, y_pad + 18.49, 6.0),
                (3950.21, y_pad + 18.49, 3956.70, y_pad + 12.0, 6.0),
                (3956.70, y_pad + 12.0, 3956.70, y_pad, 6.0),
            ],
            f"VDD_3V3_ADC L=1 U_ADC 135-deg arch y={y_pad}",
            check_same_near=False,
        )

    # 3l. MUX_A1 L=17 (3119.26, 2175.14): 1-hop 120-deg Y-junction at (3105.0, 2170.0)
    replace_matching(
        "MUX_A1", 17,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((3065.34, 2204.14), (3094.35, 2175.14)),
            ((3106.16, 2175.14), (3094.35, 2175.14)),
            ((3109.99, 2165.87), (3100.56, 2156.43)),
            ((3112.71, 2179.72), (3106.16, 2175.14)),
            ((3109.99, 2165.87), (3117.87, 2167.26)),
            ((3117.87, 2167.26), (3119.26, 2175.14)),
            ((3119.26, 2175.14), (3112.71, 2179.72)),
        ]),
        [
            (3065.34, 2204.14, 3085.00, 2184.50, 10.0),
            (3085.00, 2184.50, 3105.00, 2170.00, 8.0),
            (3100.56, 2156.43, 3105.00, 2170.00, 8.0),
            (3105.00, 2170.00, 3119.26, 2175.14, 8.0),
        ],
        "MUX_A1 L=17 1-hop 120-deg Y",
    )

    # 3m. SUM_CH27 L=2 (2715.34, 2442.78): connect both legs DIRECTLY to via at 108.8 deg (0 grazing, 0 bends!)
    replace_matching(
        "SUM_CH27", 2,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((2693.71, 2473.74), (2715.34, 2452.11)),
            ((2762.74, 2456.45), (2724.19, 2443.17)),
            ((2715.34, 2442.78), (2718.45, 2446.03)),
            ((2718.45, 2446.03), (2715.34, 2452.11)),
            ((2718.45, 2446.03), (2724.19, 2443.17)),
        ]),
        [
            (2693.71, 2473.74, 2715.34, 2442.78, 10.0),
            (2762.74, 2456.45, 2715.34, 2442.78, 10.0),
        ],
        "SUM_CH27 L=2 direct 108.8-deg via entry",
    )

    # 3n. SUM_CH51 L=2 (2643.35, 1992.05): 1-hop 113-deg Y at (2655.0, 1984.0)
    replace_matching(
        "SUM_CH51", 2,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((2753.52, 1992.12), (2654.47, 1992.12)),
            ((2647.61, 1989.27), (2649.61, 1917.32)),
            ((2647.61, 1989.27), (2654.47, 1992.12)),
            ((2647.61, 1989.27), (2643.35, 1992.06)),
        ]),
        [
            (2753.52, 1992.12, 2675.00, 1992.12, 10.0),
            (2675.00, 1992.12, 2655.00, 1984.00, 8.0),
            (2655.00, 1984.00, 2643.35, 1992.06, 8.0),
            (2655.00, 1984.00, 2649.61, 1958.00, 8.0),
            (2649.61, 1958.00, 2649.61, 1917.32, 10.0),
        ],
        "SUM_CH51 L=2 1-hop 113-deg Y",
    )

    # 3o. VDD_TIA_2V80 L=2 (1269, 3241): replace 4.91-mil free micro-chamfer with 135-deg chamfer (exact 3-dec endpoints!)
    replace_matching(
        "VDD_TIA_2V80", 2,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((1319.87, 3243.72), (1270.00, 3243.72)),
            ((1268.91, 3227.32), (1267.91, 3239.28)),
            ((1267.91, 3239.28), (1270.00, 3243.72)),
        ]),
        [
            (1268.911, 3227.321, 1268.911, 3234.000, 10.0),
            (1268.911, 3234.000, 1278.633, 3243.722, 10.0),
            (1278.633, 3243.722, 1319.867, 3243.722, 10.0),
        ],
        "VDD_TIA_2V80 L=2 (1269,3241) clean 45-deg chamfer",
        check_same_near=False,
    )

    # 3q. TIA_OUT_41 (1158, 1628) & TIA_OUT_53 (3047, 2140): shift free Y-junction 2.5 mil west -> all angles >= 112 deg!
    replace_matching(
        "TIA_OUT_41", 2,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((1157.67, 1627.83), (1162.37, 1635.79)),
            ((1157.67, 1627.83), (1154.12, 1627.87)),
            ((1154.12, 1627.87), (1150.05, 1631.95)),
            ((1160.64, 1614.16), (1157.67, 1627.83)),
        ]),
        [
            (1155.000, 1627.830, 1162.369, 1635.785, 10.0),
            (1155.000, 1627.830, 1152.000, 1627.830, 10.0),
            (1152.000, 1627.830, 1150.050, 1631.950, 10.0),
            (1155.000, 1627.830, 1160.640, 1614.160, 10.0),
        ],
        "TIA_OUT_41 L=2 112-deg Y",
        check_same_near=False,
    )
    replace_matching(
        "TIA_OUT_53", 2,
        lambda l: any(seg_is(l, a, b) for a, b in [
            ((3047.43, 2139.65), (3052.13, 2147.60)),
            ((3047.43, 2139.65), (3043.89, 2139.69)),
            ((3043.89, 2139.69), (3039.81, 2143.76)),
            ((3049.68, 2125.33), (3047.43, 2139.65)),
        ]),
        [
            (3045.00, 2139.65, 3052.13, 2147.60, 10.0),
            (3045.00, 2139.65, 3042.00, 2139.65, 10.0),
            (3042.00, 2139.65, 3039.81, 2143.76, 10.0),
            (3045.00, 2139.65, 3049.68, 2125.33, 10.0),
        ],
        "TIA_OUT_53 L=2 112-deg Y",
        check_same_near=False,
    )

    # 3p. Micro-chamfer width normalization: any free-space degree-2 bridge with L in [6.2, 10.5] mil
    #     and outer-leg eff_ang < 86 deg gets width = max(6.0, round(L - 0.8, 1)) so seg_len > 1.0 * width!
    adj_mc = defaultdict(list)
    for lid, l in lines_by_id.items():
        p1 = (round(l["x1"], 2), round(l["y1"], 2))
        p2 = (round(l["x2"], 2), round(l["y2"], 2))
        adj_mc[(l["net"], l["layer"], p1)].append((p2, lid))
        adj_mc[(l["net"], l["layer"], p2)].append((p1, lid))
    mc_narrowed = 0
    for lid, l in lines_by_id.items():
        p1 = (round(l["x1"], 2), round(l["y1"], 2))
        p2 = (round(l["x2"], 2), round(l["y2"], 2))
        n1 = adj_mc[(l["net"], l["layer"], p1)]
        n2 = adj_mc[(l["net"], l["layer"], p2)]
        L = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        if len(n1) == 2 and len(n2) == 2 and 6.2 <= L <= max(4.8, 1.05 * l["w"]):
            if is_inside_pad(l["net"], l["layer"], p1[0], p1[1]) or is_inside_pad(l["net"], l["layer"], p2[0], p2[1]):
                continue
            a = n1[0][0] if n1[1][0] == p2 else n1[1][0]
            b = n2[0][0] if n2[1][0] == p1 else n2[1][0]
            if a != b and a != p2 and b != p1:
                eff_a = vec_angle(unit(a[0] - p1[0], a[1] - p1[1]), unit(b[0] - p2[0], b[1] - p2[1]))
                if eff_a < 86.0:
                    new_w = max(6.0, min(l["w"], round(L - 0.8, 1)))
                    if new_w < l["w"]:
                        l["w"] = new_w
                        mc_narrowed += 1
    print(f"[3p] Normalized width on {mc_narrowed} wide-arc bridge segments (seg_len > 1.0*W).")

    # Final full evaluation (GATE-ANGLE-01 <=95 deg, route_audit ANGLE-01 + micro-chamfer, VIA-01, crossings)!
    ep_ez = defaultdict(list)
    for l in lines_by_id.values():
        vx, vy = l["x2"] - l["x1"], l["y2"] - l["y1"]
        mag = math.hypot(vx, vy)
        if mag < 1e-3:
            continue
        ep_ez[(l["net"], l["layer"], round(l["x1"]), round(l["y1"]))].append((vx / mag, vy / mag, l["lid"], mag, (l["x1"], l["y1"]), (l["x2"], l["y2"]), l["w"]))
        ep_ez[(l["net"], l["layer"], round(l["x2"]), round(l["y2"]))].append((-vx / mag, -vy / mag, l["lid"], mag, (l["x2"], l["y2"]), (l["x1"], l["y1"]), l["w"]))

    ez95 = []
    ra_ang = []
    for k, vecs in sorted(ep_ez.items()):
        if len(vecs) < 2:
            continue
        net, la = k[0], k[1]
        px, py = vecs[0][4]
        in_p = is_inside_pad(net, la, px, py) is not None
        on_v = is_on_via(net, px, py) is not None
        has_col = len(vecs) >= 3 and any(vec_angle((vecs[i][0], vecs[i][1]), (vecs[j][0], vecs[j][1])) > 163.7 for i in range(len(vecs)) for j in range(i+1, len(vecs)))
        for i in range(len(vecs)):
            for j in range(i + 1, len(vecs)):
                a = vec_angle((vecs[i][0], vecs[i][1]), (vecs[j][0], vecs[j][1]))
                if a <= 95.0:
                    ez95.append((k, round(a, 1), len(vecs), in_p or on_v))
                if a < 15.0:
                    ra_ang.append(("HAIRPIN", k, round(a, 1)))
                elif a < 85.0 and not in_p:
                    ra_ang.append(("ACUTE", k, round(a, 1)))
                elif a < 105.0 and not (in_p or on_v) and not has_col:
                    ra_ang.append(("FREE90", k, round(a, 1)))

    adj_chk = defaultdict(list)
    for lid, l in lines_by_id.items():
        p1 = (round(l["x1"], 2), round(l["y1"], 2))
        p2 = (round(l["x2"], 2), round(l["y2"], 2))
        adj_chk[(l["net"], l["layer"], p1)].append((p2, lid))
        adj_chk[(l["net"], l["layer"], p2)].append((p1, lid))
    mc_left = []
    for lid, l in lines_by_id.items():
        p1 = (round(l["x1"], 2), round(l["y1"], 2))
        p2 = (round(l["x2"], 2), round(l["y2"], 2))
        n1 = adj_chk[(l["net"], l["layer"], p1)]
        n2 = adj_chk[(l["net"], l["layer"], p2)]
        L = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        if len(n1) == 2 and len(n2) == 2 and 0.04 < L <= max(4.73, 1.0 * l["w"]):
            if is_inside_pad(l["net"], l["layer"], p1[0], p1[1]) or is_inside_pad(l["net"], l["layer"], p2[0], p2[1]):
                continue
            a = n1[0][0] if n1[1][0] == p2 else n1[1][0]
            b = n2[0][0] if n2[1][0] == p1 else n2[1][0]
            if a != b and a != p2 and b != p1:
                eff_a = vec_angle(unit(a[0] - p1[0], a[1] - p1[1]), unit(b[0] - p2[0], b[1] - p2[1]))
                if eff_a < 85.0:
                    mc_left.append((l["net"], l["layer"], p1, p2, round(L, 2), l["w"], round(eff_a, 1)))

    # Check VIA-01 errors
    by_nl = defaultdict(list)
    for l in lines_by_id.values():
        by_nl[(l["net"], l["layer"])].append(l)
    v_by_net = defaultdict(list)
    for v in vias:
        v_by_net[v["net"]].append(v)
    via_errs = []
    for (net, la), lsegs in by_nl.items():
        if is_power_net(net):
            continue
        vs = v_by_net.get(net, [])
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
                    via_errs.append((net, la, round(v["x"], 1), round(v["y"], 1), round(clr_mil, 2)))

    # Check crossings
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

    print(f"\n=== FINAL OFFLINE CHECK: ez95={len(ez95)}, ra_ang={len(ra_ang)}, mc_left={len(mc_left)}, via_err={len(via_errs)}, crossings={crossings} ===")
    for item in ez95:
        print("  EZ95:", item)
    for item in ra_ang:
        print("  RA_ANG:", item)
    for item in mc_left:
        print("  MC:", item)
    for item in via_errs:
        print("  VIA_ERR:", item)

    out_lines = [
        {"net": l["net"], "layer": l["layer"], "x1": round(l["x1"], 3), "y1": round(l["y1"], 3),
         "x2": round(l["x2"], 3), "y2": round(l["y2"], 3), "w": l["w"]}
        for l in lines_by_id.values()
    ]
    (SCRATCH / "final_zero_lines.json").write_text(json.dumps(out_lines), encoding="utf-8")
    (SCRATCH / "final_extra_vias.json").write_text(json.dumps(extra_new_vias), encoding="utf-8")
    print(f"Wrote {len(out_lines)} final copper lines & {len(extra_new_vias)} extra vias.")

    if "--apply" not in sys.argv:
        return 0

    return apply_to_live_pcb(resized_vias, out_lines)


def apply_to_live_pcb(resized_vias: list[dict], out_lines: list[dict]) -> int:
    import subprocess
    from lceda_cli import LcedaCli

    cli = LcedaCli(timeout=240)
    sid = cli.ensure_session()
    print(f"\n=== APPLYING TO LIVE JLCEDA PRO SESSION {sid} ===", flush=True)

    def invoke_file(js_code: str, timeout: int = 180) -> dict:
        js_path = SCRATCH / "_apply_step.js"
        js_path.write_text(js_code, encoding="utf-8")
        res = cli.run_json(
            ["invoke", "--session", sid, "--timeout", str(timeout * 1000), "--code-file", str(js_path)],
            timeout=timeout + 20,
        )
        return res.get("value")

    # 1. Verify project UUID, PCB UUID, and edit-lock save() probe
    probe = invoke_file(r"""
    const proj = await eda.dmt_Project.getCurrentProjectInfo();
    const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
    const pcbUuid = pcbs && pcbs[0] ? pcbs[0].uuid : null;
    const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
    if (tabId) await eda.dmt_EditorControl.waitForDocumentReady(tabId, 15000);
    const saved = await eda.pcb_Document.save();
    return { projectUuid: proj?.uuid, projectName: proj?.friendlyName || proj?.name, pcbUuid, tabId, saved };
    """)
    print("Edit-lock probe:", json.dumps(probe, ensure_ascii=False), flush=True)
    if probe.get("saved") is not True:
        raise RuntimeError(f"Edit-lock probe failed: {probe}")
    pcb_uuid = probe["pcbUuid"]

    # 2. Resize 496 vias to 8/14 mil (0.20/0.35 mm POFV) with readback verification
    target_coords = [{"net": v["net"], "x": round(v["x"], 2), "y": round(v["y"], 2)} for v in resized_vias]
    via_res = invoke_file(f"""
    const targets = {json.dumps(target_coords)};
    const keySet = new Set(targets.map(t => t.net + "|" + t.x.toFixed(2) + "|" + t.y.toFixed(2)));
    let modified = 0;
    for (let pass = 0; pass < 3; pass++) {{
      const allVias = (await eda.pcb_PrimitiveVia.getAll()) || [];
      const toMod = [];
      for (const v of allVias) {{
        const net = String(v.getState_Net ? v.getState_Net() : (v.net || ""));
        const x = Number(v.getState_X ? v.getState_X() : (v.x || 0));
        const y = Number(v.getState_Y ? v.getState_Y() : (v.y || 0));
        const h = Number(v.getState_HoleDiameter ? v.getState_HoleDiameter() : (v.holeDiameter || 0));
        const d = Number(v.getState_Diameter ? v.getState_Diameter() : (v.diameter || 0));
        const k = net + "|" + x.toFixed(2) + "|" + y.toFixed(2);
        if (keySet.has(k) && (Math.abs(h - 8) > 0.2 || Math.abs(d - 14) > 0.2)) {{
          toMod.push(v.getState_PrimitiveId ? v.getState_PrimitiveId() : v.primitiveId);
        }}
      }}
      if (toMod.length === 0) break;
      for (let i = 0; i < toMod.length; i += 40) {{
        await Promise.all(toMod.slice(i, i + 40).map(id => eda.pcb_PrimitiveVia.modify(id, {{ holeDiameter: 8, diameter: 14 }})));
        modified += Math.min(40, toMod.length - i);
      }}
    }}
    const finalVias = (await eda.pcb_PrimitiveVia.getAll()) || [];
    let stillLarge = 0;
    for (const v of finalVias) {{
      const net = String(v.getState_Net ? v.getState_Net() : (v.net || ""));
      const x = Number(v.getState_X ? v.getState_X() : (v.x || 0));
      const y = Number(v.getState_Y ? v.getState_Y() : (v.y || 0));
      const h = Number(v.getState_HoleDiameter ? v.getState_HoleDiameter() : (v.holeDiameter || 0));
      const d = Number(v.getState_Diameter ? v.getState_Diameter() : (v.diameter || 0));
      if (keySet.has(net + "|" + x.toFixed(2) + "|" + y.toFixed(2)) && (Math.abs(h - 8) > 0.2 || Math.abs(d - 14) > 0.2)) stillLarge++;
    }}
    return {{ totalVias: finalVias.length, modified, stillLarge }};
    """, timeout=180)
    print("Via resize result:", json.dumps(via_res, ensure_ascii=False), flush=True)
    if via_res.get("stillLarge", 1) != 0:
        raise RuntimeError(f"Some vias failed resize: {via_res}")

    # 3. Wipe ALL copper lines in a verified readback loop until remaining === 0
    del_res = invoke_file(r"""
    const isCu = (la) => la === 1 || la === 2 || (la >= 15 && la <= 46);
    const passes = [];
    for (let p = 0; p < 15; p++) {
      const all = (await eda.pcb_PrimitiveLine.getAll()) || [];
      const ids = [];
      for (const l of all) {
        const la = Number(l.getState_Layer ? l.getState_Layer() : (l.layer || 0));
        if (isCu(la)) ids.push(l.getState_PrimitiveId ? l.getState_PrimitiveId() : l.primitiveId);
      }
      passes.push(ids.length);
      if (ids.length === 0) break;
      for (let i = 0; i < ids.length; i += 200) {
        await eda.pcb_PrimitiveLine.delete(ids.slice(i, i + 200));
      }
    }
    const remAll = (await eda.pcb_PrimitiveLine.getAll()) || [];
    const remCu = remAll.filter(l => isCu(Number(l.getState_Layer ? l.getState_Layer() : (l.layer || 0)))).length;
    return { passes, remainingCopper: remCu, totalLinesNonCu: remAll.length };
    """, timeout=180)
    print("Copper wipe result:", json.dumps(del_res, ensure_ascii=False), flush=True)
    if del_res.get("remainingCopper", 1) != 0:
        raise RuntimeError(f"Failed to wipe all copper lines: {del_res}")

    # 4. Create all polished copper lines in batches of 500
    created_total = 0
    batch_sz = 500
    for bi in range(0, len(out_lines), batch_sz):
        chunk = out_lines[bi : bi + batch_sz]
        compact = [[l["net"], l["layer"], l["x1"], l["y1"], l["x2"], l["y2"], l["w"]] for l in chunk]
        c_res = invoke_file(f"""
        const items = {json.dumps(compact)};
        let ok = 0, fail = 0;
        for (let i = 0; i < items.length; i += 50) {{
          const sub = items.slice(i, i + 50);
          const rs = await Promise.all(sub.map(it =>
            eda.pcb_PrimitiveLine.create(it[0], it[1], it[2], it[3], it[4], it[5], it[6], false)
              .then(r => (r ? 1 : 0))
              .catch(() => 0)
          ));
          for (const r of rs) {{ if (r) ok++; else fail++; }}
        }}
        return {{ ok, fail }};
        """, timeout=180)
        created_total += c_res["ok"]
        print(f"  Batch {bi // batch_sz + 1}/{(len(out_lines) + batch_sz - 1) // batch_sz}: ok={c_res['ok']}, fail={c_res['fail']}", flush=True)
        if c_res["fail"] > 0:
            raise RuntimeError(f"Line creation failed in batch {bi}: {c_res}")

    # 5. Rebuild pours + save -> reload (closeDocument -> openDocument -> waitForDocumentReady) -> fresh readback + DRC!
    final_res = invoke_file(f"""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    const poured = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
    const rebuilt = Array.isArray(poured) ? poured.length : (poured ? 1 : 0);
    const saved = await eda.pcb_Document.save();
    if (saved !== true) throw new Error("Save returned " + String(saved));

    // Mandatory save -> reload -> fresh readback!
    const pcbUuid = {json.dumps(pcb_uuid)};
    const tab1 = await eda.dmt_EditorControl.openDocument(pcbUuid);
    const closed = await eda.dmt_EditorControl.closeDocument(tab1);
    await sleep(600);
    const tab2 = await eda.dmt_EditorControl.openDocument(pcbUuid);
    if (tab2) await eda.dmt_EditorControl.waitForDocumentReady(tab2, 20000);
    await sleep(1000);

    const isCu = (la) => la === 1 || la === 2 || (la >= 15 && la <= 46);
    const lines = (await eda.pcb_PrimitiveLine.getAll()) || [];
    const cuLines = lines.filter(l => isCu(Number(l.getState_Layer ? l.getState_Layer() : (l.layer || 0)))).length;
    const vias = (await eda.pcb_PrimitiveVia.getAll()) || [];
    const pours = (await eda.pcb_PrimitivePour.getAll()) || [];
    const rats = await eda.pcb_Document.getRatlines().catch(() => []);
    const ratTotal = Array.isArray(rats) ? rats.length : (rats && typeof rats.total === "number" ? rats.total : -1);
    const drc = await eda.pcb_Drc.check(true, false, true);
    const drcSummary = Array.isArray(drc) ? drc.map(g => ({{ name: g.name, count: g.count }})) : drc;
    return {{ rebuilt, saved, closed, tab2, cuLines, vias: vias.length, pours: pours.length, ratTotal, drcSummary }};
    """, timeout=240)
    print("\n=== POST-RELOAD FRESH READBACK ===", flush=True)
    print(json.dumps(final_res, indent=2, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

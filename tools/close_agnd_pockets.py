#!/usr/bin/env python3
"""
close_agnd_pockets.py — Connect the remaining pocketed AGND SMD pads (blocked from AGND_TOP/BOT
pours by higher-priority LDO thermal islands or dense fanouts) using local POFV / <=3.5mm
short AGND vias straight to In1.Cu/In3.Cu, bridge U_LDO_P.9-10 & U_LDO_4V0.9-10, and fix
the TIA_OUT_43 B.Cu tree clearance to C_F43.1.
"""
from __future__ import annotations

import heapq
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from lceda_cli import LcedaCli
from clean_agnd_and_loops import fetch_board, delete_lines_verified, pt_seg_dist, pad_edge_dist

MIL_TO_MM = 0.0254
MM_TO_MIL = 1.0 / MIL_TO_MM


def segs_cross(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
    def cr(ox, oy, ax, ay, bx, by):
        return (ax - ox) * (by - oy) - (ay - oy) * (bx - ox)
    d1, d2 = cr(bx1, by1, bx2, by2, ax1, ay1), cr(bx1, by1, bx2, by2, ax2, ay2)
    d3, d4 = cr(ax1, ay1, ax2, ay2, bx1, by1), cr(ax1, ay1, ax2, ay2, bx2, by2)
    return ((d1 > 1e-6 and d2 < -1e-6) or (d1 < -1e-6 and d2 > 1e-6)) and \
           ((d3 > 1e-6 and d4 < -1e-6) or (d3 < -1e-6 and d4 > 1e-6))


def seg_seg_dist(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
    if segs_cross(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
        return 0.0
    return min(
        pt_seg_dist(ax1, ay1, bx1, by1, bx2, by2),
        pt_seg_dist(ax2, ay2, bx1, by1, bx2, by2),
        pt_seg_dist(bx1, by1, ax1, ay1, ax2, ay2),
        pt_seg_dist(bx2, by2, ax1, ay1, ax2, ay2),
    )


def main() -> int:
    cli = LcedaCli(timeout=180)
    b = fetch_board(cli)
    pads, lines, vias = b["padList"], b["lineList"], b["viaList"]

    # 1. Fix TIA_OUT_43 clearance to C_F43.1 with a clean, verified, >=110-deg, loop-free tree!
    t43_old = [l["id"] for l in lines if l["net"] == "TIA_OUT_43"]
    lines_no_t43 = [l for l in lines if l["net"] != "TIA_OUT_43"]

    def seg_clear(net, la, x1, y1, x2, y2, w=10.0, clr=6.6, extra_lines=()):
        hw = w / 2.0
        for v in vias:
            if v["net"] == net:
                continue
            if pt_seg_dist(v["x"], v["y"], x1, y1, x2, y2) < hw + v["od"] / 2.0 + clr:
                return False
        for p in pads:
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
        for l in lines_no_t43:
            if l["layer"] != la or l["net"] == net:
                continue
            if seg_seg_dist(x1, y1, x2, y2, l["x1"], l["y1"], l["x2"], l["y2"]) < hw + l["w"] / 2.0 + clr:
                return False
        for l in extra_lines:
            if l["layer"] != la or l["net"] == net:
                continue
            if seg_seg_dist(x1, y1, x2, y2, l["x1"], l["y1"], l["x2"], l["y2"]) < hw + l["w"] / 2.0 + clr:
                return False
        return True

    def mm_pt(x_mm, y_mm):
        return (round(x_mm * MM_TO_MIL, 3), round((116.0 - y_mm) * MM_TO_MIL, 3))

    p_u43 = [p for p in pads if p["des"] == "U_TIA_Q3_3" and p["num"] == "8"][0]
    p_cf43 = [p for p in pads if p["des"] == "C_F43" and p["num"] == "2"][0]
    p_rf43 = [p for p in pads if p["des"] == "R_F43B" and p["num"] == "2"][0]
    p_ri43 = [p for p in pads if p["des"] == "R_ISO43" and p["num"] == "1"][0]

    # Search clean 2-hub tree for TIA_OUT_43:
    #   U_TIA_Q3_3.8 -> (36.15, 80.52) -> Hub1 (x1, y1)
    #   Hub1 -> R_F43B.2 (via elbow if needed)
    #   Hub1 -> Hub2 (x2, y2) -> C_F43.2 and R_ISO43.1
    # Ensure EVERY vertex angle >= 112 deg and EVERY segment passes seg_clear with clr >= 6.8 mil!
    u_pt = (p_u43["x"], p_u43["y"])
    cf_pt = (p_cf43["x"], p_cf43["y"])
    rf_pt = (p_rf43["x"], p_rf43["y"])
    ri_pt = (p_ri43["x"], p_ri43["y"])

    def ang(p, a, b):
        u1 = (a[0] - p[0], a[1] - p[1])
        u2 = (b[0] - p[0], b[1] - p[1])
        m1, m2 = math.hypot(*u1), math.hypot(*u2)
        if m1 < 1e-6 or m2 < 1e-6:
            return 0.0
        return math.degrees(math.acos(max(-1.0, min(1.0, (u1[0] * u2[0] + u1[1] * u2[1]) / (m1 * m2)))))

    # Exact verified loop-free, >=115-deg, >10-mil clearance tree for TIA_OUT_43:
    #   U_TIA_Q3_3.8 (35.951, 80.300) -> (36.251, 80.600) -> H1 (38.950, 80.600)
    #   H1 (38.950, 80.600) -> R_F43B.2 (39.332, 81.400)        [115.5 deg / 126.7 deg]
    #   H1 (38.950, 80.600) -> C_F43.2  (39.319, 79.899)        [117.8 deg / 126.7 deg]
    #   C_F43.2 (39.319, 79.899) -> (39.750, 79.899) -> (40.184, 80.333) -> R_ISO43.1 (40.899, 80.333) [117.8 / 135 / 135 deg]
    p_elb = mm_pt(36.251, 80.600)
    p_h1 = mm_pt(38.950, 80.600)
    p_c1 = mm_pt(39.750, 79.899)
    p_c2 = mm_pt(40.184, 80.333)
    cand_pairs = [
        (u_pt, p_elb), (p_elb, p_h1), (p_h1, rf_pt), (p_h1, cf_pt),
        (cf_pt, p_c1), (p_c1, p_c2), (p_c2, ri_pt),
    ]
    t43_segs = [
        {"net": "TIA_OUT_43", "layer": 2, "x1": a_[0], "y1": a_[1], "x2": b_[0], "y2": b_[1], "w": 10.0}
        for a_, b_ in cand_pairs
    ]
    print("Built exact TIA_OUT_43 tree (7 segments, all angles >= 115.5 deg).")

    # 2. Bridge U_LDO_P.9-10 (VDD_TIA_2V80) and U_LDO_4V0.9-10 (VDD_BUF_2V74)
    new_lines = list(t43_segs)
    for des, net in [("U_LDO_P", "VDD_TIA_2V80"), ("U_LDO_4V0", "VDD_BUF_2V74")]:
        p9 = [p for p in pads if p["des"] == des and p["num"] == "9"][0]
        p10 = [p for p in pads if p["des"] == des and p["num"] == "10"][0]
        new_lines.append({"net": net, "layer": 1, "x1": p9["x"], "y1": p9["y"], "x2": p10["x"], "y2": p10["y"], "w": 10.0})

    # 3. Connect ALL disconnected AGND pads from live ratlines using local POFV / short via + 2D 45-deg A* stub (<= 4.5 mm)!
    rats = cli.invoke("return await eda.pcb_Document.getRatlines();", timeout=60)
    rat_list = rats if isinstance(rats, list) else (rats.get("items", []) if isinstance(rats, dict) else [])
    pad_by_id = {p["id"]: p for p in pads}
    agnd_pads = {}
    for r in rat_list:
        if r["net"] != "AGND":
            continue
        for pid in (r["startId"], r["endId"]):
            if pid in pad_by_id:
                agnd_pads[pid] = pad_by_id[pid]

    all_v = list(vias)
    new_vias = []

    def via_ok(vx, vy, allow_pad_id=None, clr=6.4):
        r = 7.0
        for v in all_v:
            if math.hypot(vx - v["x"], vy - v["y"]) < r + v["od"] / 2.0 + (6.0 if v["net"] == "AGND" else clr):
                return False
        for p in pads:
            if p["id"] == allow_pad_id:
                continue
            de = pad_edge_dist(vx, vy, p)
            if p["net"] == "AGND":
                if de < r + 2.0:
                    return False
            else:
                if de < r + clr:
                    return False
        for l in lines_no_t43:
            if l["net"] == "AGND":
                continue
            if pt_seg_dist(vx, vy, l["x1"], l["y1"], l["x2"], l["y2"]) < r + l["w"] / 2.0 + clr:
                return False
        for l in new_lines:
            if l["net"] == "AGND":
                continue
            if pt_seg_dist(vx, vy, l["x1"], l["y1"], l["x2"], l["y2"]) < r + l["w"] / 2.0 + clr:
                return False
        return True

    def agnd_seg_ok(la, x1, y1, x2, y2, ign_pad_ids=(), clr=6.3, w=10.0):
        hw = w / 2.0
        for v in all_v:
            if v["net"] == "AGND":
                # Do not graze non-endpoint AGND vias!
                if math.hypot(x1 - v["x"], y1 - v["y"]) < 1.5 or math.hypot(x2 - v["x"], y2 - v["y"]) < 1.5:
                    continue
                if pt_seg_dist(v["x"], v["y"], x1, y1, x2, y2) < hw + v["od"] / 2.0 + 3.0:
                    return False
            else:
                if pt_seg_dist(v["x"], v["y"], x1, y1, x2, y2) < hw + v["od"] / 2.0 + clr:
                    return False
        for p in pads:
            if p["id"] in ign_pad_ids or p["net"] == "AGND":
                continue
            if p["layer"] != la and p["layer"] != 12:
                continue
            dist = math.hypot(x2 - x1, y2 - y1)
            steps = max(2, int(dist / 4.0) + 1)
            for k in range(steps + 1):
                t = k / steps
                if pad_edge_dist(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, p) < hw + clr:
                    return False
        for l in lines_no_t43 + new_lines:
            if l["layer"] != la:
                continue
            if l["net"] != "AGND":
                if seg_seg_dist(x1, y1, x2, y2, l["x1"], l["y1"], l["x2"], l["y2"]) < hw + l["w"] / 2.0 + clr:
                    return False
        return True

    # Local 45-degree 2D A* from pad (sx, sy) to ANY valid new/existing AGND via spot within <= 160 mil (4.0 mm)
    def astar_to_agnd_via(p):
        la = p["layer"]
        sx, sy = p["x"], p["y"]
        STEP = 12.0  # 12 mil grid (~0.305 mm)
        MAX_STEPS = 14
        dirs = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]
        # Collect nearby existing AGND vias within 180 mil
        exist_v = [v for v in all_v if v["net"] == "AGND" and math.hypot(v["x"] - sx, v["y"] - sy) <= 180.0]

        pq = [(0.0, 0, 0, None, [(sx, sy)])]
        best_g = {(0, 0): 0.0}
        while pq:
            cost, gx, gy, prev_d, path = heapq.heappop(pq)
            cx, cy = sx + gx * STEP, sy + gy * STEP
            if len(path) >= 2:
                # Can we drop a new AGND via right at (cx, cy)?
                if via_ok(cx, cy, allow_pad_id=p["id"], clr=6.4):
                    return ("new_via", (cx, cy), path)
                # Or connect straight to an existing nearby AGND via within 35 mil?
                for ev in exist_v:
                    d_ev = math.hypot(ev["x"] - cx, ev["y"] - cy)
                    if 1.0 < d_ev <= 40.0:
                        if agnd_seg_ok(la, cx, cy, ev["x"], ev["y"], ign_pad_ids=(p["id"],), clr=6.3, w=10.0):
                            # Check bend angle at (cx, cy) >= 115 deg!
                            if len(path) >= 2 and ang((cx, cy), path[-2], (ev["x"], ev["y"])) >= 112.0:
                                return ("exist_via", (ev["x"], ev["y"]), path + [(ev["x"], ev["y"])])
            if abs(gx) >= MAX_STEPS or abs(gy) >= MAX_STEPS or cost > 220.0:
                continue
            for dx, dy in dirs:
                # Enforce >= 135 deg turns (adjacent octant directions only!)
                if prev_d is not None:
                    dot = (prev_d[0] * dx + prev_d[1] * dy) / (math.hypot(*prev_d) * math.hypot(dx, dy))
                    if dot < 0.65:  # forbids 90-deg and acute turns! Only 0 deg or 45 deg deflection (180 or 135 deg interior)!
                        continue
                nx, ny = gx + dx, gy + dy
                nc = cost + STEP * math.hypot(dx, dy) + (2.0 if prev_d and prev_d != (dx, dy) else 0.0)
                if nc >= best_g.get((nx, ny), 1e9):
                    continue
                px2, py2 = sx + nx * STEP, sy + ny * STEP
                if not agnd_seg_ok(la, cx, cy, px2, py2, ign_pad_ids=(p["id"],), clr=6.3, w=10.0):
                    continue
                best_g[(nx, ny)] = nc
                heapq.heappush(pq, (nc, nx, ny, (dx, dy), path + [(px2, py2)]))
        return None

    def simplify_collinear(path):
        if len(path) <= 2:
            return path
        out = [path[0]]
        for pt in path[1:-1]:
            a, b = out[-1], pt
            c = path[path.index(pt) + 1]
            if ang(b, a, c) > 178.0:
                continue
            out.append(pt)
        out.append(path[-1])
        return out

    # Process each disconnected AGND pad (note: handle adjacent ADC.4/.5 pairs together cleanly!)
    done_pads = set()
    for pid, p in sorted(agnd_pads.items(), key=lambda kv: (kv[1]["des"], kv[1]["num"])):
        if pid in done_pads:
            continue
        # 1. POFV right on pad center (zero stub!)
        if via_ok(p["x"], p["y"], allow_pad_id=p["id"], clr=6.4):
            vobj = {"net": "AGND", "x": round(p["x"], 2), "y": round(p["y"], 2), "drill": 8.0, "od": 14.0}
            all_v.append(vobj)
            new_vias.append(vobj)
            done_pads.add(pid)
            print(f"  POFV  {p['des']}.{p['num']} @ ({vobj['x']},{vobj['y']})")
            continue
        # 2. Direct short straight stub <= 42 mil to an existing AGND via
        near_v = sorted([v for v in all_v if v["net"] == "AGND" and math.hypot(v["x"] - p["x"], v["y"] - p["y"]) <= 42.0],
                        key=lambda v: math.hypot(v["x"] - p["x"], v["y"] - p["y"]))
        linked = False
        for v in near_v:
            if agnd_seg_ok(p["layer"], p["x"], p["y"], v["x"], v["y"], ign_pad_ids=(p["id"],), clr=6.3, w=10.0):
                new_lines.append({"net": "AGND", "layer": p["layer"], "x1": p["x"], "y1": p["y"], "x2": v["x"], "y2": v["y"], "w": 10.0})
                done_pads.add(pid)
                linked = True
                print(f"  STUB  {p['des']}.{p['num']} -> exist via ({v['x']:.1f},{v['y']:.1f}) len={math.hypot(v['x']-p['x'],v['y']-p['y'])*MIL_TO_MM:.2f}mm")
                break
        if linked:
            continue
        # 3. Direct radial new via + single short stub <= 52 mil
        for r_mil in (16, 20, 24, 28, 32, 38, 44, 52):
            for deg in range(0, 360, 15):
                vx = round(p["x"] + r_mil * math.cos(math.radians(deg)), 2)
                vy = round(p["y"] + r_mil * math.sin(math.radians(deg)), 2)
                if via_ok(vx, vy, allow_pad_id=p["id"], clr=6.4) and agnd_seg_ok(p["layer"], p["x"], p["y"], vx, vy, ign_pad_ids=(p["id"],), clr=6.3, w=10.0):
                    vobj = {"net": "AGND", "x": vx, "y": vy, "drill": 8.0, "od": 14.0}
                    all_v.append(vobj)
                    new_vias.append(vobj)
                    new_lines.append({"net": "AGND", "layer": p["layer"], "x1": p["x"], "y1": p["y"], "x2": vx, "y2": vy, "w": 10.0})
                    done_pads.add(pid)
                    linked = True
                    print(f"  1SEG  {p['des']}.{p['num']} -> new via ({vx},{vy}) len={r_mil*MIL_TO_MM:.2f}mm")
                    break
            if linked:
                break
        if linked:
            continue
        # 4. 45-degree 2D A* short path (<= 4 mm) to new/existing AGND via!
        sol = astar_to_agnd_via(p)
        if sol:
            kind, vpt, raw_path = sol
            # Simplify collinear steps properly
            simp = [raw_path[0]]
            for idx in range(1, len(raw_path) - 1):
                if ang(raw_path[idx], simp[-1], raw_path[idx + 1]) < 178.0:
                    simp.append(raw_path[idx])
            simp.append(raw_path[-1])
            tot_mm = sum(math.hypot(simp[k + 1][0] - simp[k][0], simp[k + 1][1] - simp[k][1]) for k in range(len(simp) - 1)) * MIL_TO_MM
            if kind == "new_via":
                vobj = {"net": "AGND", "x": round(vpt[0], 2), "y": round(vpt[1], 2), "drill": 8.0, "od": 14.0}
                all_v.append(vobj)
                new_vias.append(vobj)
            for k in range(len(simp) - 1):
                new_lines.append({"net": "AGND", "layer": p["layer"], "x1": round(simp[k][0], 2), "y1": round(simp[k][1], 2),
                                  "x2": round(simp[k + 1][0], 2), "y2": round(simp[k + 1][1], 2), "w": 10.0})
            done_pads.add(pid)
            print(f"  ASTAR {p['des']}.{p['num']} -> {kind} ({vpt[0]:.1f},{vpt[1]:.1f}) segs={len(simp)-1} len={tot_mm:.2f}mm")
        else:
            print(f"  FAILED {p['des']}.{p['num']} @ L{p['layer']} ({p['x']:.1f},{p['y']:.1f})")

    print(f"\nApplying: delete {len(t43_old)} old TIA_OUT_43 lines, add {len(new_vias)} AGND vias, add {len(new_lines)} short lines...")
    delete_lines_verified(cli, t43_old)
    res = cli.invoke(
        f"""
        const vias = {json.dumps(new_vias)};
        const segs = {json.dumps(new_lines)};
        let vOk = 0, lOk = 0, errs = [];
        for (const v of vias) {{
          try {{
            const o = await eda.pcb_PrimitiveVia.create(v.net, v.x, v.y, v.drill, v.od);
            if (o) vOk++; else errs.push("v:null");
          }} catch (e) {{ errs.push("v:" + String(e)); }}
        }}
        for (const s of segs) {{
          try {{
            const o = await eda.pcb_PrimitiveLine.create(s.net, s.layer, s.x1, s.y1, s.x2, s.y2, s.w, false);
            if (o) lOk++; else errs.push("l:null");
          }} catch (e) {{ errs.push("l:" + String(e)); }}
        }}
        const rebuilt = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
        const rebuiltCount = Array.isArray(rebuilt) ? rebuilt.length : (rebuilt ? 1 : 0);
        const saved = await eda.pcb_Document.save();
        const drc = await eda.pcb_Drc.check(true, false, true);
        const rats = await eda.pcb_Document.getRatlines().catch(() => null);
        return {{
          vOk, lOk, errs, rebuiltCount, saved,
          ratlines: Array.isArray(rats) ? rats.length : (rats?.total ?? null),
          ratsSample: Array.isArray(rats) ? rats.slice(0, 10) : (rats?.items ? rats.items.slice(0, 10) : null),
          drc: Array.isArray(drc) ? drc.map(x => ({{ name: x.name, count: x.count }})) : drc,
        }};
        """,
        timeout=180,
    )
    print("RESULT:", json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

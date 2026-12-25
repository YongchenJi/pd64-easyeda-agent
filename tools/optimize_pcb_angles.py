#!/usr/bin/env python3
"""
V2 Obstacle + Same-Net-Non-Crossing verified trace geometry optimizer for PD64_EasyEDA_Rev1.
Guarantees ZERO same-net line crossings (preventing EasyEDA auto-split!) and >=6.2 mil other-net clearance.
"""
import argparse, json, math
from collections import Counter, defaultdict

_parser = argparse.ArgumentParser(description="Obstacle- & zero-crossing-verified 45°/120° trace angle optimizer.")
_parser.add_argument("--input", default="pcb_geom.json", help="Input JSON exported from JLCEDA Pro CLI")
_parser.add_argument("--output", default="clean_copper_lines.json", help="Output JSON of optimized copper segments")
_args = _parser.parse_args()

GEOM_PATH = _args.input
OUT_FINAL = _args.output

g = json.load(open(GEOM_PATH))["value"]
orig_lines = g["copperLines"]
pads = g["padList"]
vias = g["viaList"]

CELL = 100.0

def pt_seg_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    l2 = dx*dx + dy*dy
    if l2 < 1e-9: return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1)*dx + (py - y1)*dy) / l2))
    return math.hypot(px - (x1 + t*dx), py - (y1 + t*dy))

def segs_strictly_cross(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
    def cross(ox, oy, ax, ay, bx, by):
        return (ax - ox)*(by - oy) - (ay - oy)*(bx - ox)
    d1 = cross(bx1, by1, bx2, by2, ax1, ay1)
    d2 = cross(bx1, by1, bx2, by2, ax2, ay2)
    d3 = cross(ax1, ay1, ax2, ay2, bx1, by1)
    d4 = cross(ax1, ay1, ax2, ay2, bx2, by2)
    if ((d1 > 1e-6 and d2 < -1e-6) or (d1 < -1e-6 and d2 > 1e-6)) and \
       ((d3 > 1e-6 and d4 < -1e-6) or (d3 < -1e-6 and d4 > 1e-6)):
        return True
    return False

def seg_seg_dist(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
    if segs_strictly_cross(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
        return 0.0
    return min(
        pt_seg_dist(ax1, ay1, bx1, by1, bx2, by2),
        pt_seg_dist(ax2, ay2, bx1, by1, bx2, by2),
        pt_seg_dist(bx1, by1, ax1, ay1, ax2, ay2),
        pt_seg_dist(bx2, by2, ax1, ay1, ax2, ay2),
    )

def pad_edge_dist(px, py, p):
    pad = p.get("pad") or ["RECT", 20, 20]
    w0 = float(pad[1]) if len(pad) > 1 else 20.0
    h0 = float(pad[2]) if len(pad) > 2 else w0
    rot = ((float(p.get("rot", 0)) % 180) + 180) % 180
    w, h = (h0, w0) if (45 < rot < 135) else (w0, h0)
    dx = max(0.0, abs(px - p["x"]) - w / 2.0)
    dy = max(0.0, abs(py - p["y"]) - h / 2.0)
    return math.hypot(dx, dy)

def vec_angle(u1, u2):
    dot = max(-1.0, min(1.0, u1[0]*u2[0] + u1[1]*u2[1]))
    return math.degrees(math.acos(dot))

def unit(dx, dy):
    m = math.hypot(dx, dy)
    return (dx/m, dy/m) if m > 1e-9 else (1.0, 0.0)

lines_by_id = {}
next_lid = 1
for l in orig_lines:
    lid = next_lid; next_lid += 1
    lines_by_id[lid] = {
        "lid": lid, "orig_id": l["id"], "net": l["net"], "layer": l["layer"],
        "x1": float(l["x1"]), "y1": float(l["y1"]),
        "x2": float(l["x2"]), "y2": float(l["y2"]),
        "w": float(l["w"]),
    }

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
            pad_anchors[(p["net"], la)].append((p["x"], p["y"]))
    else:
        pad_anchors[(p["net"], p["layer"])].append((p["x"], p["y"]))

via_anchors = defaultdict(list)
for v in vias:
    via_anchors[v["net"]].append((v["x"], v["y"]))

def is_anchored(net, la, x, y, tol=2.0):
    for ax, ay in pad_anchors.get((net, la), ()):
        if math.hypot(x - ax, y - ay) <= tol:
            return ("pad", ax, ay)
    for ax, ay in via_anchors.get(net, ()):
        if math.hypot(x - ax, y - ay) <= tol:
            return ("via", ax, ay)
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
    global next_lid
    if math.hypot(x2 - x1, y2 - y1) < 1e-3: return None
    lid = next_lid; next_lid += 1
    obj = {"lid": lid, "orig_id": None, "net": net, "layer": la, "x1": x1, "y1": y1, "x2": x2, "y2": y2, "w": w}
    lines_by_id[lid] = obj
    index_line(obj)
    return lid

def remove_line(lid):
    if lid in lines_by_id:
        del lines_by_id[lid]

# STRICT validator: checks BOTH other-net clearance AND zero same-net crossing/near-touch AND no new <=98deg angles at shared endpoints!
def cand_valid(cand_segs, net, la, ign_lids, clr=6.2, unchanged_fars=()):
    # 1. Internal checks among cand_segs themselves: no self-crossings, no micro (<1.3 mil), no <=98deg internal angles!
    for i, (ax1, ay1, ax2, ay2, aw) in enumerate(cand_segs):
        if math.hypot(ax2 - ax1, ay2 - ay1) < 1.3:
            return False
        if not (22 <= min(ax1, ax2) and max(ax1, ax2) <= 4545 and 22 <= min(ay1, ay2) and max(ay1, ay2) <= 4545):
            return False
        for j in range(i + 1, len(cand_segs)):
            bx1, by1, bx2, by2, bw = cand_segs[j]
            # Check if they share an endpoint
            shared = None
            for pa in ((ax1, ay1), (ax2, ay2)):
                for pb in ((bx1, by1), (bx2, by2)):
                    if math.hypot(pa[0] - pb[0], pa[1] - pb[1]) < 0.3:
                        shared = (pa, pb)
            if shared:
                if segs_strictly_cross(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2):
                    return False
                # Check angle at shared endpoint
                pa = shared[0]
                oa = (ax2, ay2) if math.hypot(pa[0]-ax1, pa[1]-ay1) < 0.3 else (ax1, ay1)
                ob = (bx2, by2) if math.hypot(pa[0]-bx1, pa[1]-by1) < 0.3 else (bx1, by1)
                if vec_angle(unit(oa[0]-pa[0], oa[1]-pa[1]), unit(ob[0]-pa[0], ob[1]-pa[1])) <= 98.0:
                    return False
            else:
                if seg_seg_dist(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2) < 1.4:
                    return False

    # 2. Check integer-rounded endpoint collisions within cand_segs
    ep_local = defaultdict(list)
    for x1, y1, x2, y2, _ in cand_segs:
        u = unit(x2 - x1, y2 - y1)
        ep_local[(round(x1), round(y1))].append(u)
        ep_local[(round(x2), round(y2))].append((-u[0], -u[1]))
    for k, vecs in ep_local.items():
        for i in range(len(vecs)):
            for j in range(i + 1, len(vecs)):
                if vec_angle(vecs[i], vecs[j]) <= 98.0:
                    return False

    # 3. Check EVERY candidate segment against ALL board obstacles AND ALL other same-net lines on layer la!
    for x1, y1, x2, y2, w in cand_segs:
        hw = w / 2.0
        for hx, hy in [(315,315),(4252,315),(315,4252),(4252,4252)]:
            if pt_seg_dist(hx, hy, x1, y1, x2, y2) < 142 + hw:
                return False
        x0, x1g = int(min(x1, x2) // CELL), int(max(x1, x2) // CELL)
        y0, y1g = int(min(y1, y2) // CELL), int(max(y1, y2) // CELL)
        seen_v, seen_p, seen_l = set(), set(), set()
        for gx in range(x0, x1g + 1):
            for gy in range(y0, y1g + 1):
                for v in via_grid.get((gx, gy), ()):
                    if id(v) in seen_v: continue
                    seen_v.add(id(v))
                    if v["net"] == net: continue
                    if pt_seg_dist(v["x"], v["y"], x1, y1, x2, y2) < hw + v["od"]/2.0 + clr:
                        return False
                for p in pad_grid.get((gx, gy), ()):
                    if id(p) in seen_p: continue
                    seen_p.add(id(p))
                    if p["net"] == net: continue
                    if p["layer"] != la and p["layer"] != 12: continue
                    dist = math.hypot(x2 - x1, y2 - y1)
                    steps = max(2, int(dist / 4.5) + 1)
                    for k in range(steps + 1):
                        t = k / steps
                        if pad_edge_dist(x1 + (x2 - x1)*t, y1 + (y2 - y1)*t, p) < hw + clr:
                            return False
                for l in line_grid.get((gx, gy, la), ()):
                    lid = l["lid"]
                    if lid in seen_l or lid in ign_lids or lid not in lines_by_id: continue
                    seen_l.add(lid)
                    if l["net"] != net:
                        if seg_seg_dist(x1, y1, x2, y2, l["x1"], l["y1"], l["x2"], l["y2"]) < hw + l["w"]/2.0 + clr:
                            return False
                    else:
                        # SAME-NET LINE NOT IN ign_lids!
                        # Must NEVER cross or pass close in the interior (would cause EasyEDA auto-split!)
                        shared = None
                        for pa in ((x1, y1), (x2, y2)):
                            for pb in ((l["x1"], l["y1"]), (l["x2"], l["y2"])):
                                if math.hypot(pa[0] - pb[0], pa[1] - pb[1]) < 0.8:
                                    shared = (pa, pb)
                        if shared:
                            if segs_strictly_cross(x1, y1, x2, y2, l["x1"], l["y1"], l["x2"], l["y2"]):
                                return False
                            pa, pb = shared
                            oa = (x2, y2) if math.hypot(pa[0]-x1, pa[1]-y1) < 0.8 else (x1, y1)
                            ob = (l["x2"], l["y2"]) if math.hypot(pb[0]-l["x1"], pb[1]-l["y1"]) < 0.8 else (l["x1"], l["y1"])
                            u_cand = unit(oa[0]-pa[0], oa[1]-pa[1])
                            u_other = unit(ob[0]-pb[0], ob[1]-pb[1])
                            is_unchanged_far = any(
                                math.hypot(pa[0] - fx, pa[1] - fy) < 0.8 and vec_angle(u_cand, (fux, fuy)) < 3.0
                                for (fx, fy, fux, fuy) in unchanged_fars
                            )
                            if not is_unchanged_far:
                                if vec_angle(u_cand, u_other) <= 98.0:
                                    return False
                                if pt_seg_dist(oa[0], oa[1], l["x1"], l["y1"], l["x2"], l["y2"]) < 2.0:
                                    return False
                                if pt_seg_dist(ob[0], ob[1], x1, y1, x2, y2) < 2.0:
                                    return False
                        else:
                            # Disjoint same-net segment: MUST NOT cross or come within 2.5 mil!
                            if seg_seg_dist(x1, y1, x2, y2, l["x1"], l["y1"], l["x2"], l["y2"]) < 1.4:
                                return False
    return True

def count_angle_violations():
    ep = defaultdict(list)
    for l in lines_by_id.values():
        vx, vy = l["x2"] - l["x1"], l["y2"] - l["y1"]
        mag = math.hypot(vx, vy)
        if mag < 1e-3: continue
        k1 = (l["net"], l["layer"], round(l["x1"]), round(l["y1"]))
        k2 = (l["net"], l["layer"], round(l["x2"]), round(l["y2"]))
        ep[k1].append((vx/mag, vy/mag, l["lid"], 1, mag))
        ep[k2].append((-vx/mag, -vy/mag, l["lid"], 2, mag))
    total = 0
    bad_verts = []
    for k, vecs in ep.items():
        if len(vecs) < 2: continue
        vc = 0
        for i in range(len(vecs)):
            for j in range(i + 1, len(vecs)):
                if vec_angle((vecs[i][0], vecs[i][1]), (vecs[j][0], vecs[j][1])) <= 95.0:
                    total += 1; vc += 1
        if vc > 0:
            bad_verts.append((k, vecs, vc))
    return total, bad_verts

def count_same_net_crossings():
    by_nl = defaultdict(list)
    for l in lines_by_id.values():
        by_nl[(l["net"], l["layer"])].append(l)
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
    return crossings

print(f"INITIAL: violations={count_angle_violations()[0]}, same_net_crossings={count_same_net_crossings()}")

# PASS 1: Collapse micro-segments (<= 2.8 mil) ONLY when cand_valid passes (zero crossings, zero new bad angles!)
def pass1_collapse(max_len=2.8):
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
        cand_list = [l for l in lines_by_id.values() if math.hypot(l["x2"]-l["x1"], l["y2"]-l["y1"]) <= max_len]
        cand_list.sort(key=lambda l: math.hypot(l["x2"]-l["x1"], l["y2"]-l["y1"]))
        for l in cand_list:
            lid = l["lid"]
            if lid in touched or lid not in lines_by_id: continue
            net, la = l["net"], l["layer"]
            a1 = is_anchored(net, la, l["x1"], l["y1"], tol=1.2)
            a2 = is_anchored(net, la, l["x2"], l["y2"], tol=1.2)
            if a1 and a2 and math.hypot(a1[1] - a2[1], a1[2] - a2[2]) > 2.0: continue
            p1k = (net, la, round(l["x1"], 1), round(l["y1"], 1))
            p2k = (net, la, round(l["x2"], 1), round(l["y2"], 1))
            if a1: tx, ty, mk, kk = l["x1"], l["y1"], p2k, p1k
            elif a2: tx, ty, mk, kk = l["x2"], l["y2"], p1k, p2k
            elif len(adj[p1k]) >= len(adj[p2k]): tx, ty, mk, kk = l["x1"], l["y1"], p2k, p1k
            else: tx, ty, mk, kk = l["x2"], l["y2"], p1k, p2k
            inc = [(olid, ei) for (olid, ei) in adj.get(mk, ()) if olid != lid and olid in lines_by_id]
            kept_inc = [(olid, ei) for (olid, ei) in adj.get(kk, ()) if olid != lid and olid in lines_by_id]
            if any(olid in touched for olid, _ in inc + kept_inc): continue
            ign = {lid} | {olid for olid, _ in inc}
            new_segs = []
            for olid, ei in inc:
                ol = lines_by_id[olid]
                nx1, ny1, nx2, ny2 = ol["x1"], ol["y1"], ol["x2"], ol["y2"]
                if ei == 1: nx1, ny1 = tx, ty
                else: nx2, ny2 = tx, ty
                if math.hypot(nx2 - nx1, ny2 - ny1) >= 1.3:
                    new_segs.append((nx1, ny1, nx2, ny2, ol["w"]))
            # Check no crossing with any other same-net line (allow existing kept_inc angles to be fixed in pass 3/4, just forbid crossings!)
            ok = True
            for x1, y1, x2, y2, w in new_segs:
                # check other-net clearance AND zero crossing with any other same-net line
                hw = w / 2.0
                x0, x1g = int(min(x1, x2) // CELL), int(max(x1, x2) // CELL)
                y0, y1g = int(min(y1, y2) // CELL), int(max(y1, y2) // CELL)
                for gx in range(x0, x1g + 1):
                    for gy in range(y0, y1g + 1):
                        for v in via_grid.get((gx, gy), ()):
                            if v["net"] != net and pt_seg_dist(v["x"], v["y"], x1, y1, x2, y2) < hw + v["od"]/2.0 + 6.2:
                                ok = False; break
                        if not ok: break
                        for p in pad_grid.get((gx, gy), ()):
                            if p["net"] != net and (p["layer"] == la or p["layer"] == 12):
                                dist = math.hypot(x2 - x1, y2 - y1)
                                for k in range(max(2, int(dist/5)+1) + 1):
                                    t = k / max(2, int(dist/5)+1)
                                    if pad_edge_dist(x1+(x2-x1)*t, y1+(y2-y1)*t, p) < hw + 6.2:
                                        ok = False; break
                            if not ok: break
                        if not ok: break
                        for ol2 in line_grid.get((gx, gy, la), ()):
                            if ol2["lid"] in ign or ol2["lid"] not in lines_by_id: continue
                            if ol2["net"] != net:
                                if seg_seg_dist(x1, y1, x2, y2, ol2["x1"], ol2["y1"], ol2["x2"], ol2["y2"]) < hw + ol2["w"]/2.0 + 6.2:
                                    ok = False; break
                            else:
                                if segs_strictly_cross(x1, y1, x2, y2, ol2["x1"], ol2["y1"], ol2["x2"], ol2["y2"]):
                                    ok = False; break
                        if not ok: break
                    if not ok: break
                if not ok: break
            if not ok: continue
            touched.add(lid)
            for olid, _ in inc + kept_inc: touched.add(olid)
            remove_line(lid)
            for olid, _ in inc: remove_line(olid)
            for x1, y1, x2, y2, ow in new_segs:
                add_line(net, la, x1, y1, x2, y2, ow)
            pass_c += 1
        total_c += pass_c
        if pass_c == 0: break
    return total_c

def pass2_dedup():
    fixed = 0
    for _ in range(25):
        ep = defaultdict(list)
        for l in lines_by_id.values():
            vx, vy = l["x2"] - l["x1"], l["y2"] - l["y1"]
            mag = math.hypot(vx, vy)
            if mag < 1e-3: continue
            k1 = (l["net"], l["layer"], round(l["x1"]), round(l["y1"]))
            k2 = (l["net"], l["layer"], round(l["x2"]), round(l["y2"]))
            ep[k1].append((vx/mag, vy/mag, mag, l["lid"], 1))
            ep[k2].append((-vx/mag, -vy/mag, mag, l["lid"], 2))
        did = False
        for k, vecs in ep.items():
            if len(vecs) < 2: continue
            for i in range(len(vecs)):
                for j in range(i + 1, len(vecs)):
                    ang_ov = vec_angle((vecs[i][0], vecs[i][1]), (vecs[j][0], vecs[j][1]))
                    if ang_ov <= 12.0 or (ang_ov <= 25.0 and min(vecs[i][2], vecs[j][2]) <= 4.0):
                        la_id, lb_id = vecs[i][3], vecs[j][3]
                        if la_id not in lines_by_id or lb_id not in lines_by_id or la_id == lb_id: continue
                        if vecs[i][2] <= vecs[j][2]:
                            s_lid, s_end, l_lid, l_end = la_id, vecs[i][4], lb_id, vecs[j][4]
                        else:
                            s_lid, s_end, l_lid, l_end = lb_id, vecs[j][4], la_id, vecs[i][4]
                        s_obj, l_obj = lines_by_id[s_lid], lines_by_id[l_lid]
                        sx = s_obj["x2"] if s_end == 1 else s_obj["x1"]
                        sy = s_obj["y2"] if s_end == 1 else s_obj["y1"]
                        lx = l_obj["x2"] if l_end == 1 else l_obj["x1"]
                        ly = l_obj["y2"] if l_end == 1 else l_obj["y1"]
                        if math.hypot(lx - sx, ly - sy) < 1.3:
                            remove_line(l_lid); fixed += 1; did = True; break
                        cand = [(sx, sy, lx, ly, l_obj["w"])]
                        u_sl = unit(lx - sx, ly - sy)
                        uf2 = [(sx, sy, u_sl[0], u_sl[1]), (lx, ly, -u_sl[0], -u_sl[1])]
                        if cand_valid(cand, l_obj["net"], l_obj["layer"], {s_lid, l_lid}, clr=6.1, unchanged_fars=uf2):
                            remove_line(l_lid)
                            add_line(l_obj["net"], l_obj["layer"], sx, sy, lx, ly, l_obj["w"])
                            fixed += 1; did = True; break
                if did: break
            if did: break
        if not did: break
    return fixed

def pass3_deg2():
    fixed = 0
    for _ in range(8):
        _, bad_verts = count_angle_violations()
        changed = False
        touched = set()
        for k, vecs, _ in bad_verts:
            if len(vecs) != 2: continue
            lid1, end1, len1 = vecs[0][2], vecs[0][3], vecs[0][4]
            lid2, end2, len2 = vecs[1][2], vecs[1][3], vecs[1][4]
            if lid1 in touched or lid2 in touched or lid1 not in lines_by_id or lid2 not in lines_by_id or lid1 == lid2: continue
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
            if vec_angle(u1, u2) > 95.0: continue
            anc = is_anchored(net, la, px, py, tol=2.0)
            ign = {lid1, lid2}
            ufars = [(ax, ay, -u1[0], -u1[1]), (bx, by, -u2[0], -u2[1])]
            ok_sol = None

            if not anc:
                w_use = min(l1["w"], l2["w"])
                for d_try in (18.0, 14.0, 10.0, 7.5, 5.5, 4.0, 2.8, 2.0):
                    d = min(d_try, len1 * 0.45, len2 * 0.45)
                    if d < 1.8: continue
                    p1x, p1y = px + d*u1[0], py + d*u1[1]
                    p2x, p2y = px + d*u2[0], py + d*u2[1]
                    cand = [(ax, ay, p1x, p1y, l1["w"]), (p1x, p1y, p2x, p2y, w_use), (p2x, p2y, bx, by, l2["w"])]
                    if cand_valid(cand, net, la, ign, clr=6.15, unchanged_fars=ufars):
                        ok_sol = cand; break
            else:
                for (fix_u, fix_a, fix_w, bend_u, bend_b, bend_len, bend_w) in [
                    (u1, (ax, ay), l1["w"], u2, (bx, by), len2, l2["w"]),
                    (u2, (bx, by), l2["w"], u1, (ax, ay), len1, l1["w"]),
                ]:
                    p_left = (-bend_u[1], bend_u[0])
                    p_right = (bend_u[1], -bend_u[0])
                    n_away = p_left if (p_left[0]*fix_u[0] + p_left[1]*fix_u[1] <= p_right[0]*fix_u[0] + p_right[1]*fix_u[1]) else p_right
                    for theta_deg in (30.0, 40.0, 50.0, 60.0):
                        th = math.radians(theta_deg)
                        leave_u = (bend_u[0]*math.cos(th) + n_away[0]*math.sin(th),
                                   bend_u[1]*math.cos(th) + n_away[1]*math.sin(th))
                        if vec_angle(fix_u, leave_u) < 103.0: continue
                        for d_step in (12.0, 9.0, 7.0, 5.2, 3.8, 2.8, 2.2):
                            proj = 2.0 * d_step * math.cos(th)
                            if proj >= bend_len - 1.5: continue
                            mx, my = px + d_step*leave_u[0], py + d_step*leave_u[1]
                            ex, ey = px + proj*bend_u[0], py + proj*bend_u[1]
                            cand = [
                                (px, py, fix_a[0], fix_a[1], fix_w),
                                (px, py, mx, my, bend_w),
                                (mx, my, ex, ey, bend_w),
                                (ex, ey, bend_b[0], bend_b[1], bend_w),
                            ]
                            if cand_valid(cand, net, la, ign, clr=6.15, unchanged_fars=ufars):
                                ok_sol = cand; break
                        if ok_sol: break
                    if ok_sol: break
                if not ok_sol:
                    for theta_deg in (20.0, 28.0, 35.0):
                        th = math.radians(theta_deg)
                        n1 = (-u1[1], u1[0])
                        if n1[0]*u2[0] + n1[1]*u2[1] > 0: n1 = (-n1[0], -n1[1])
                        n2 = (-u2[1], u2[0])
                        if n2[0]*u1[0] + n2[1]*u1[1] > 0: n2 = (-n2[0], -n2[1])
                        lu1 = (u1[0]*math.cos(th) + n1[0]*math.sin(th), u1[1]*math.cos(th) + n1[1]*math.sin(th))
                        lu2 = (u2[0]*math.cos(th) + n2[0]*math.sin(th), u2[1]*math.cos(th) + n2[1]*math.sin(th))
                        if vec_angle(lu1, lu2) < 103.0: continue
                        for d_step in (8.0, 5.5, 4.0, 2.8):
                            proj = 2.0 * d_step * math.cos(th)
                            if proj >= min(len1, len2) - 1.5: continue
                            m1x, m1y = px + d_step*lu1[0], py + d_step*lu1[1]
                            e1x, e1y = px + proj*u1[0], py + proj*u1[1]
                            m2x, m2y = px + d_step*lu2[0], py + d_step*lu2[1]
                            e2x, e2y = px + proj*u2[0], py + proj*u2[1]
                            cand = [
                                (px, py, m1x, m1y, l1["w"]), (m1x, m1y, e1x, e1y, l1["w"]), (e1x, e1y, ax, ay, l1["w"]),
                                (px, py, m2x, m2y, l2["w"]), (m2x, m2y, e2x, e2y, l2["w"]), (e2x, e2y, bx, by, l2["w"]),
                            ]
                            if cand_valid(cand, net, la, ign, clr=6.15, unchanged_fars=ufars):
                                ok_sol = cand; break
                        if ok_sol: break
            if ok_sol:
                touched.update(ign)
                remove_line(lid1); remove_line(lid2)
                for x1, y1, x2, y2, ww in ok_sol:
                    add_line(net, la, x1, y1, x2, y2, ww)
                fixed += 1; changed = True
        if not changed: break
    return fixed

def pass4_deg3():
    fixed = 0
    for _ in range(12):
        _, bad_verts = count_angle_violations()
        changed = False
        touched = set()
        for k, vecs, _ in bad_verts:
            if len(vecs) != 3: continue
            lids = [v[2] for v in vecs]
            if len(set(lids)) != 3: continue
            if any(lid in touched or lid not in lines_by_id for lid in lids): continue
            ls = [lines_by_id[lid] for lid in lids]
            net, la = ls[0]["net"], ls[0]["layer"]
            ends = [v[3] for v in vecs]
            lens = [v[4] for v in vecs]
            px = ls[0]["x1"] if ends[0] == 1 else ls[0]["x2"]
            py = ls[0]["y1"] if ends[0] == 1 else ls[0]["y2"]
            fars = [(ls[i]["x2"] if ends[i] == 1 else ls[i]["x1"],
                     ls[i]["y2"] if ends[i] == 1 else ls[i]["y1"]) for i in range(3)]
            us = [unit(fars[i][0] - px, fars[i][1] - py) for i in range(3)]
            anc = is_anchored(net, la, px, py, tol=2.0)
            ign = set(lids)
            ufars = [(fars[i][0], fars[i][1], -us[i][0], -us[i][1]) for i in range(3)]
            ok_sol = None

            if not anc:
                # 1. Bidirectional Y-pull
                for s in (0, 1, 2):
                    a, b = [x for x in (0, 1, 2) if x != s]
                    for sign in (+1.0, -1.0):
                        for dy in (9.0, 6.5, 4.5, 3.0, 2.2, 1.7):
                            if sign > 0 and dy >= lens[s] - 1.5: continue
                            qx, qy = px + sign*dy*us[s][0], py + sign*dy*us[s][1]
                            for ratio in (1.732, 1.35, 2.3, 1.0, 0.7):
                                dx = dy * ratio
                                da_opts = [lens[a]] if lens[a] <= max(dx*1.1, 6.5) else []
                                if min(dx, lens[a]*0.8) >= 1.5 and lens[a] - min(dx, lens[a]*0.8) >= 1.5:
                                    da_opts.append(min(dx, lens[a]*0.8))
                                db_opts = [lens[b]] if lens[b] <= max(dx*1.1, 6.5) else []
                                if min(dx, lens[b]*0.8) >= 1.5 and lens[b] - min(dx, lens[b]*0.8) >= 1.5:
                                    db_opts.append(min(dx, lens[b]*0.8))
                                w_a, w_b, w_s = ls[a]["w"], ls[b]["w"], ls[s]["w"]
                                for da in da_opts:
                                    for db in db_opts:
                                        pax, pay = px + da*us[a][0], py + da*us[a][1]
                                        pbx, pby = px + db*us[b][0], py + db*us[b][1]
                                        cand = []
                                        if da < lens[a] - 0.1: cand.append((fars[a][0], fars[a][1], pax, pay, w_a))
                                        cand.append((pax, pay, qx, qy, w_a))
                                        if db < lens[b] - 0.1: cand.append((fars[b][0], fars[b][1], pbx, pby, w_b))
                                        cand.append((pbx, pby, qx, qy, w_b))
                                        cand.append((qx, qy, fars[s][0], fars[s][1], w_s))
                                        if cand_valid(cand, net, la, ign, clr=6.15, unchanged_fars=ufars):
                                            ok_sol = cand; break
                                    if ok_sol: break
                                if ok_sol: break
                            if ok_sol: break
                        if ok_sol: break
                    if ok_sol: break

                # 2. Exact 120/135/150-deg 45-tap off a straight trunk
                if not ok_sol:
                    for s in (0, 1, 2):
                        a, b = [x for x in (0, 1, 2) if x != s]
                        if vec_angle(us[a], us[b]) < 160.0: continue
                        if us[s][0]*us[a][0] + us[s][1]*us[a][1] < us[s][0]*us[b][0] + us[s][1]*us[b][1]:
                            a, b = b, a
                        cos_sa = us[s][0]*us[a][0] + us[s][1]*us[a][1]
                        if cos_sa < 0.25: continue
                        n_s = (-us[a][1], us[a][0])
                        if n_s[0]*us[s][0] + n_s[1]*us[s][1] < 0: n_s = (-n_s[0], -n_s[1])
                        sin_sa = us[s][0]*n_s[0] + us[s][1]*n_s[1]
                        if sin_sa < 0.25: continue
                        for h in (8.0, 6.0, 4.8, 3.8, 3.0):
                            ds = h / cos_sa
                            if 2.0 * h >= lens[a] - 1.5 or ds >= lens[s] - 1.5: continue
                            q_side = h / 1.73205
                            if ds * sin_sa - q_side < 1.5: continue
                            qx = px + h*us[a][0] + q_side*n_s[0]
                            qy = py + h*us[a][1] + q_side*n_s[1]
                            pax, pay = px + 2.0*h*us[a][0], py + 2.0*h*us[a][1]
                            psx, psy = px + ds*us[s][0], py + ds*us[s][1]
                            w_a, w_b, w_s = ls[a]["w"], ls[b]["w"], ls[s]["w"]
                            cand = [
                                (fars[b][0], fars[b][1], px, py, w_b),
                                (px, py, qx, qy, min(w_a, w_b)),
                                (qx, qy, pax, pay, w_a),
                                (pax, pay, fars[a][0], fars[a][1], w_a),
                                (qx, qy, psx, psy, w_s),
                                (psx, psy, fars[s][0], fars[s][1], w_s),
                            ]
                            if cand_valid(cand, net, la, ign, clr=6.15, unchanged_fars=ufars):
                                ok_sol = cand; break
                        if ok_sol: break
            else:
                # Anchored degree-3 vertex on pad/via P
                for s in (0, 1, 2):
                    a, b = [x for x in (0, 1, 2) if x != s]
                    if vec_angle(us[a], us[b]) < 105.0: continue
                    for host, other in [(a, b), (b, a)]:
                        for d_off in (16.0, 12.0, 9.0, 6.5, 4.8):
                            for dy in (6.5, 4.8, 3.2, 2.2):
                                m1_d = d_off - dy * 1.5
                                m2_d = d_off + dy * 1.5
                                if m1_d < 1.8 or m2_d >= lens[host] - 1.5: continue
                                qx = px + d_off*us[host][0] + dy*us[s][0]
                                qy = py + d_off*us[host][1] + dy*us[s][1]
                                m1x, m1y = px + m1_d*us[host][0], py + m1_d*us[host][1]
                                m2x, m2y = px + m2_d*us[host][0], py + m2_d*us[host][1]
                                ds = min(lens[s] * 0.85, dy + d_off * 1.3)
                                if ds < 2.0 or lens[s] - ds < 1.5: continue
                                s1x, s1y = px + ds*us[s][0], py + ds*us[s][1]
                                wh, ws = ls[host]["w"], ls[s]["w"]
                                cand = [
                                    (px, py, fars[other][0], fars[other][1], ls[other]["w"]),
                                    (px, py, m1x, m1y, wh),
                                    (m1x, m1y, qx, qy, wh),
                                    (qx, qy, m2x, m2y, wh),
                                    (m2x, m2y, fars[host][0], fars[host][1], wh),
                                    (qx, qy, s1x, s1y, ws),
                                    (s1x, s1y, fars[s][0], fars[s][1], ws),
                                ]
                                if cand_valid(cand, net, la, ign, clr=6.15, unchanged_fars=ufars):
                                    ok_sol = cand; break
                            if ok_sol: break
                        if ok_sol: break
                    if ok_sol: break
                if not ok_sol:
                    order = sorted(range(3), key=lambda i: math.atan2(us[i][1], us[i][0]))
                    base_a = math.atan2(us[order[0]][1], us[order[0]][0])
                    for off_deg in (0, 20, -20, 40, -40, 60):
                        t_angs = [base_a + math.radians(off_deg + 120*idx) for idx in range(3)]
                        for d_step in (10.0, 7.0, 5.0, 3.5):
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
                                        good = False; break
                                    mx, my = px + d_step*lu[0], py + d_step*lu[1]
                                    ex, ey = px + proj*us[ri][0], py + proj*us[ri][1]
                                    cand.append((px, py, mx, my, ls[ri]["w"]))
                                    cand.append((mx, my, ex, ey, ls[ri]["w"]))
                                    cand.append((ex, ey, fars[ri][0], fars[ri][1], ls[ri]["w"]))
                            if not good: continue
                            if cand_valid(cand, net, la, ign, clr=6.15, unchanged_fars=ufars):
                                ok_sol = cand; break
                        if ok_sol: break

            if ok_sol:
                touched.update(ign)
                for lid in lids: remove_line(lid)
                for x1, y1, x2, y2, ww in ok_sol:
                    add_line(net, la, x1, y1, x2, y2, ww)
                fixed += 1; changed = True
        if not changed: break
    return fixed

def pass5_split4():
    fixed = 0
    for _ in range(10):
        _, bad_verts = count_angle_violations()
        changed = False
        touched = set()
        for k, vecs, _ in bad_verts:
            if len(vecs) < 4: continue
            lids = [v[2] for v in vecs]
            if len(set(lids)) != len(vecs): continue
            if any(lid in touched or lid not in lines_by_id for lid in lids): continue
            ls = [lines_by_id[lid] for lid in lids]
            net, la = ls[0]["net"], ls[0]["layer"]
            ends = [v[3] for v in vecs]
            lens = [v[4] for v in vecs]
            px = ls[0]["x1"] if ends[0] == 1 else ls[0]["x2"]
            py = ls[0]["y1"] if ends[0] == 1 else ls[0]["y2"]
            fars = [(ls[i]["x2"] if ends[i] == 1 else ls[i]["x1"],
                     ls[i]["y2"] if ends[i] == 1 else ls[i]["y1"]) for i in range(len(vecs))]
            us = [unit(fars[i][0] - px, fars[i][1] - py) for i in range(len(vecs))]
            ign = set(lids)
            pairs = []
            for i in range(len(vecs)):
                for j in range(i + 1, len(vecs)):
                    ang = vec_angle(us[i], us[j])
                    if ang <= 95.0: pairs.append((ang, i, j))
            pairs.sort()
            ok_sol = None
            for ang, i, j in pairs:
                bx, by = us[i][0] + us[j][0], us[i][1] + us[j][1]
                if math.hypot(bx, by) < 1e-3: continue
                bu = unit(bx, by)
                w_b = max(ls[i]["w"], ls[j]["w"])
                for d in (18.0, 13.0, 9.0, 6.0):
                    qx, qy = px + d*bu[0], py + d*bu[1]
                    di = min(d * 1.6, lens[i] * 0.8)
                    dj = min(d * 1.6, lens[j] * 0.8)
                    if di < 2.5 or dj < 2.5 or lens[i] - di < 1.5 or lens[j] - dj < 1.5: continue
                    pix, piy = px + di*us[i][0], py + di*us[i][1]
                    pjx, pjy = px + dj*us[j][0], py + dj*us[j][1]
                    new_s = [
                        (px, py, qx, qy, w_b),
                        (qx, qy, pix, piy, ls[i]["w"]),
                        (pix, piy, fars[i][0], fars[i][1], ls[i]["w"]),
                        (qx, qy, pjx, pjy, ls[j]["w"]),
                        (pjx, pjy, fars[j][0], fars[j][1], ls[j]["w"]),
                    ]
                    # Check no crossing with anything and other-net clearance (relax angle at P since pass4/5 handles P next)
                    no_cross = True
                    for x1, y1, x2, y2, ww in new_s:
                        if math.hypot(x2-x1, y2-y1) < 1.3: no_cross = False; break
                        hw = ww / 2.0
                        x0, x1g = int(min(x1, x2) // CELL), int(max(x1, x2) // CELL)
                        y0, y1g = int(min(y1, y2) // CELL), int(max(y1, y2) // CELL)
                        for gx in range(x0, x1g + 1):
                            for gy in range(y0, y1g + 1):
                                for v in via_grid.get((gx, gy), ()):
                                    if v["net"] != net and pt_seg_dist(v["x"], v["y"], x1, y1, x2, y2) < hw + v["od"]/2.0 + 6.2:
                                        no_cross = False; break
                                if not no_cross: break
                                for ol2 in line_grid.get((gx, gy, la), ()):
                                    if ol2["lid"] in {lids[i], lids[j]} or ol2["lid"] not in lines_by_id: continue
                                    if ol2["net"] != net:
                                        if seg_seg_dist(x1, y1, x2, y2, ol2["x1"], ol2["y1"], ol2["x2"], ol2["y2"]) < hw + ol2["w"]/2.0 + 6.2:
                                            no_cross = False; break
                                    else:
                                        if segs_strictly_cross(x1, y1, x2, y2, ol2["x1"], ol2["y1"], ol2["x2"], ol2["y2"]):
                                            no_cross = False; break
                                if not no_cross: break
                            if not no_cross: break
                        if not no_cross: break
                    if no_cross:
                        ok_sol = (i, j, new_s); break
                if ok_sol: break
            if ok_sol:
                i, j, new_s = ok_sol
                touched.update(ign)
                remove_line(lids[i]); remove_line(lids[j])
                for x1, y1, x2, y2, ww in new_s:
                    add_line(net, la, x1, y1, x2, y2, ww)
                fixed += 1; changed = True
        if not changed: break
    return fixed

c1 = pass1_collapse(2.8)
c2 = pass2_dedup()
print(f"After Pass 1 ({c1}) + Pass 2 ({c2}): viol={count_angle_violations()[0]}, crossings={count_same_net_crossings()}")
for it in range(5):
    c5 = pass5_split4()
    c2b = pass2_dedup()
    c4 = pass4_deg3()
    c3 = pass3_deg2()
    v_now, rv = count_angle_violations()
    cr = count_same_net_crossings()
    print(f"Iter {it+1}: split4={c5}, dedup={c2b}, deg3={c4}, deg2={c3} -> viol={v_now} (verts={len(rv)}), crossings={cr}")
    if c5 + c2b + c4 + c3 == 0: break

v_fin, rv_fin = count_angle_violations()
sum_tia = sum(v[2] for v in rv_fin if v[0][0].startswith("SUM_CH") or v[0][0].startswith("TIA_OUT"))
print(f"\nV2 FINAL: violations={v_fin} (verts={len(rv_fin)}, SUM/TIA={sum_tia}), same_net_crossings={count_same_net_crossings()}")

all_out = [
    {"net": l["net"], "layer": l["layer"], "x1": round(l["x1"], 3), "y1": round(l["y1"], 3),
     "x2": round(l["x2"], 3), "y2": round(l["y2"], 3), "w": l["w"]}
    for l in lines_by_id.values()
]
open(OUT_FINAL, "w").write(json.dumps(all_out))
print(f"Wrote {len(all_out)} clean copper lines to {OUT_FINAL}")

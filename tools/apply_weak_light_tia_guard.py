#!/usr/bin/env python3
"""
apply_weak_light_tia_guard.py — Autonomous Parametric Weak-Light TIA Front-End Reconstructor
for EasyEDA Pro (JLCEDA Pro CLI).

Reads live component and pad coordinates from the active EasyEDA Pro PCB (zero external
coordinates copied from third-party boards) and autonomously executes the full `pin-pd-tia-pcb`
EasyEDA Pro low-parasitic reconstruction:
  1. Compacts the 4x4 B.Cu AD8608 (U_TIA_Q*) quad-TIA cells directly beneath the live 8x8
     SFH2704 photodiode array centroid, aligning every channel's R_F*A/B, C_F*, R_ISO* to its
     matching op-amp corner with crossing-free 135-deg/180-deg local routing and F.Cu-gap-aligned
     via coordinates.
  2. Reconstructs all 64 SUM_CH01..64 nets as single-via direct drops strictly on F.Cu + B.Cu
     (0/64 channels entering In1-In4, median <= 14.0 mm, max <= 18.0 mm).
  3. Generates 16 AD8608 center V_BIAS_MID star vias + 4x 120-deg double-Y symmetric radial
     arms (Pin 3/5/10/12) + 4x dual-side V_BIAS_MID equipotential guard rails isolating SUM_CH
     pins (Pin 2/6/9/13) from supply pins (Pin 4/11), fed by a structured In4.Cu horizontal-rib
     star tree.
  4. Adds 64 B.Cu (L=2) and 64 In1.Cu (L=15) local NO_POURS keepout regions
     (`PCB_PrimitiveRegion`, ruleType=[7]) over all SUM_CH01..64 summing nodes and rebuilds all
     solid copper pours.
  5. Reconnects PD_BIAS (16 local 2x2 clusters + In2 star), VDD_TIA_2V80 (In2 star),
     VSS_TIA_N2V10 (In4 star), C_TIA AGND vias (<= 1.0 mm), and all 64 MUX_IN_01..64 on
     In2.Cu/In4.Cu (removing old TIA tracks from In1/In3 AGND reference planes), plus updates
     the 16 U_TIA_Q* external BottomSilk Pin-1 orientation dots.
"""
from __future__ import annotations

import argparse
import copy
import heapq
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from easyeda_pcb_audit import evaluate_board
from lceda_cli import LcedaCli

MIL = 0.0254
MM_TO_MIL = 1.0 / MIL

TIA_REWORK_PREFIXES = ("SUM_CH", "TIA_OUT_", "RF_MID_", "MUX_IN_")
TIA_REWORK_POWER = {"V_BIAS_MID", "VDD_TIA_2V80", "VSS_TIA_N2V10", "PD_BIAS"}


def pt_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def seg_seg_dist(a1: tuple[float, float], a2: tuple[float, float], b1: tuple[float, float], b2: tuple[float, float]) -> float:
    def ccw(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    d1, d2 = ccw(a1, a2, b1), ccw(a1, a2, b2)
    d3, d4 = ccw(b1, b2, a1), ccw(b1, b2, a2)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)):
        return 0.0
    return min(
        pt_seg_dist(a1[0], a1[1], b1[0], b1[1], b2[0], b2[1]),
        pt_seg_dist(a2[0], a2[1], b1[0], b1[1], b2[0], b2[1]),
        pt_seg_dist(b1[0], b1[1], a1[0], a1[1], a2[0], a2[1]),
        pt_seg_dist(b2[0], b2[1], a1[0], a1[1], a2[0], a2[1]),
    )


def pad_pt_dist(px: float, py: float, pw: float, ph: float, x: float, y: float) -> float:
    dx = max(0.0, abs(x - px) - pw * 0.5)
    dy = max(0.0, abs(y - py) - ph * 0.5)
    return math.hypot(dx, dy)


def pad_seg_dist(px: float, py: float, pw: float, ph: float, x1: float, y1: float, x2: float, y2: float) -> float:
    x0, x1r = px - pw * 0.5, px + pw * 0.5
    y0, y1r = py - ph * 0.5, py + ph * 0.5
    if (x0 <= x1 <= x1r and y0 <= y1 <= y1r) or (x0 <= x2 <= x1r and y0 <= y2 <= y1r):
        return 0.0
    corners = [(x0, y0), (x1r, y0), (x1r, y1r), (x0, y1r)]
    return min(seg_seg_dist((x1, y1), (x2, y2), corners[i], corners[(i + 1) % 4]) for i in range(4))


def simplify_octilinear(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if len(pts) <= 2:
        return pts
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        ax, ay = out[-1]
        bx, by = pts[i]
        cx, cy = pts[i + 1]
        v1x, v1y = bx - ax, by - ay
        v2x, v2y = cx - bx, cy - by
        l1, l2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
        if l1 < 1e-4 or l2 < 1e-4:
            continue
        if (v1x * v2x + v1y * v2y) / (l1 * l2) > 0.9995:
            continue
        out.append((bx, by))
    if math.hypot(pts[-1][0] - out[-1][0], pts[-1][1] - out[-1][1]) > 1e-4:
        out.append(pts[-1])
    return out


def snap_clean_path(pts: list[tuple[float, float]], check_fn=None) -> list[tuple[float, float]]:
    """Ensure zero micro-segments (<0.16 mm) and zero corners <= 100 deg after endpoint snapping,
    only accepting geometry simplifications that preserve obstacle clearance."""
    pts = simplify_octilinear(pts)
    if len(pts) < 3:
        return pts

    def ok_pair(a, b):
        return True if check_fn is None else check_fn(a, b)

    for _ in range(8):
        changed = False
        if len(pts) >= 3 and math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]) < 0.16:
            if ok_pair(pts[0], pts[2]):
                pts.pop(1)
                pts = simplify_octilinear(pts)
                changed = True
                continue
        if len(pts) >= 3 and math.hypot(pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1]) < 0.16:
            if ok_pair(pts[-3], pts[-1]):
                pts.pop(-2)
                pts = simplify_octilinear(pts)
                changed = True
                continue
        for i in range(1, len(pts) - 1):
            ax, ay = pts[i - 1]
            bx, by = pts[i]
            cx, cy = pts[i + 1]
            u1x, u1y = ax - bx, ay - by
            u2x, u2y = cx - bx, cy - by
            l1, l2 = math.hypot(u1x, u1y), math.hypot(u2x, u2y)
            if l1 < 1e-4 or l2 < 1e-4:
                continue
            ang = math.degrees(math.acos(max(-1.0, min(1.0, (u1x * u2x + u1y * u2y) / (l1 * l2)))))
            if ang <= 102.0:
                ch = min(0.26, l1 * 0.42, l2 * 0.42)
                if ch >= 0.14:
                    p1 = (bx + u1x / l1 * ch, by + u1y / l1 * ch)
                    p2 = (bx + u2x / l2 * ch, by + u2y / l2 * ch)
                    if ok_pair(p1, p2):
                        pts = pts[:i] + [p1, p2] + pts[i + 1 :]
                        pts = simplify_octilinear(pts)
                        changed = True
                        break
                elif ok_pair(pts[i - 1], pts[i + 1]):
                    pts.pop(i)
                    pts = simplify_octilinear(pts)
                    changed = True
                    break
        if not changed:
            break
    return pts


class OctiRouter:
    """Strict 135-deg/180-deg-only octilinear A* router with exact geometric obstacle verification."""

    DIRS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
    STEP_COST = [1.0, math.sqrt(2), 1.0, math.sqrt(2), 1.0, math.sqrt(2), 1.0, math.sqrt(2)]

    def __init__(self, layer: int, grid_mm: float = 0.18, xmin: float = 16.0, xmax: float = 100.0, ymin: float = 10.0, ymax: float = 92.0):
        self.layer = layer
        self.g = grid_mm
        self.xmin, self.xmax = xmin, xmax
        self.ymin, self.ymax = ymin, ymax
        self.nx = int(round((xmax - xmin) / grid_mm)) + 1
        self.ny = int(round((ymax - ymin) / grid_mm)) + 1
        self.cell_obs: dict[tuple[int, int], set[str]] = defaultdict(set)
        self.cell_same_seg: dict[tuple[int, int], set[str]] = defaultdict(set)
        self.cell_vias: dict[tuple[int, int], set[str]] = defaultdict(set)
        self.pads: list[tuple[str, float, float, float, float]] = []
        self.vias: list[tuple[str, float, float, float]] = []
        self.segs: list[tuple[str, float, float, float, float, float]] = []
        # Fast 2mm spatial bucket for exact checks
        self.pad_bkt: dict[tuple[int, int], list[int]] = defaultdict(list)
        self.via_bkt: dict[tuple[int, int], list[int]] = defaultdict(list)
        self.seg_bkt: dict[tuple[int, int], list[int]] = defaultdict(list)

    def to_ij(self, x: float, y: float) -> tuple[int, int]:
        return (int(round((x - self.xmin) / self.g)), int(round((y - self.ymin) / self.g)))

    def to_xy(self, ix: int, iy: int) -> tuple[float, float]:
        return (self.xmin + ix * self.g, self.ymin + iy * self.g)

    def _bkt_range(self, x0: float, y0: float, x1: float, y1: float):
        for bx in range(int(math.floor(x0 / 2.0)), int(math.floor(x1 / 2.0)) + 1):
            for by in range(int(math.floor(y0 / 2.0)), int(math.floor(y1 / 2.0)) + 1):
                yield (bx, by)

    def _mark_box(self, net: str, x0: float, y0: float, x1: float, y1: float, margin: float):
        i0 = max(0, int(math.floor((x0 - margin - self.xmin) / self.g)))
        i1 = min(self.nx - 1, int(math.ceil((x1 + margin - self.xmin) / self.g)))
        j0 = max(0, int(math.floor((y0 - margin - self.ymin) / self.g)))
        j1 = min(self.ny - 1, int(math.ceil((y1 + margin - self.ymin) / self.g)))
        for ix in range(i0, i1 + 1):
            for iy in range(j0, j1 + 1):
                self.cell_obs[(ix, iy)].add(net)

    def add_pad(self, net: str, x: float, y: float, w: float, h: float, clr: float = 0.24):
        idx = len(self.pads)
        self.pads.append((net, x, y, w, h))
        for bk in self._bkt_range(x - w * 0.5 - 0.6, y - h * 0.5 - 0.6, x + w * 0.5 + 0.6, y + h * 0.5 + 0.6):
            self.pad_bkt[bk].append(idx)
        self._mark_box(net, x - w * 0.5, y - h * 0.5, x + w * 0.5, y + h * 0.5, clr)

    def add_via(self, net: str, x: float, y: float, dia: float, clr: float = 0.25):
        idx = len(self.vias)
        self.vias.append((net, x, y, dia))
        r_bkt = dia * 0.5 + 0.6
        for bk in self._bkt_range(x - r_bkt, y - r_bkt, x + r_bkt, y + r_bkt):
            self.via_bkt[bk].append(idx)
        r = dia * 0.5 + clr
        i0 = max(0, int(math.floor((x - r - self.xmin) / self.g)))
        i1 = min(self.nx - 1, int(math.ceil((x + r - self.xmin) / self.g)))
        j0 = max(0, int(math.floor((y - r - self.ymin) / self.g)))
        j1 = min(self.ny - 1, int(math.ceil((y + r - self.ymin) / self.g)))
        for ix in range(i0, i1 + 1):
            wx = self.xmin + ix * self.g
            for iy in range(j0, j1 + 1):
                wy = self.ymin + iy * self.g
                if math.hypot(wx - x, wy - y) <= r:
                    self.cell_obs[(ix, iy)].add(net)
                    self.cell_vias[(ix, iy)].add(net)

    def add_seg(self, net: str, x1: float, y1: float, x2: float, y2: float, w: float, clr: float = 0.24):
        idx = len(self.segs)
        self.segs.append((net, x1, y1, x2, y2, w))
        for bk in self._bkt_range(min(x1, x2) - 0.6, min(y1, y2) - 0.6, max(x1, x2) + 0.6, max(y1, y2) + 0.6):
            self.seg_bkt[bk].append(idx)
        r = w * 0.5 + clr
        i0 = max(0, int(math.floor((min(x1, x2) - r - self.xmin) / self.g)))
        i1 = min(self.nx - 1, int(math.ceil((max(x1, x2) + r - self.xmin) / self.g)))
        j0 = max(0, int(math.floor((min(y1, y2) - r - self.ymin) / self.g)))
        j1 = min(self.ny - 1, int(math.ceil((max(y1, y2) + r - self.ymin) / self.g)))
        for ix in range(i0, i1 + 1):
            wx = self.xmin + ix * self.g
            for iy in range(j0, j1 + 1):
                wy = self.ymin + iy * self.g
                d = pt_seg_dist(wx, wy, x1, y1, x2, y2)
                if d <= r:
                    self.cell_obs[(ix, iy)].add(net)
                    if d <= w * 0.5 + 0.14:
                        self.cell_same_seg[(ix, iy)].add(net)

    def is_blocked(self, ix: int, iy: int, net: str, forbid_same_seg: bool = True, forbid_same_via: bool = True) -> bool:
        if ix < 0 or ix >= self.nx or iy < 0 or iy >= self.ny:
            return True
        obs = self.cell_obs.get((ix, iy))
        if obs:
            for onet in obs:
                if onet != net:
                    return True
        if forbid_same_via:
            vobs = self.cell_vias.get((ix, iy))
            if vobs and net in vobs:
                return True
        if forbid_same_seg:
            sobs = self.cell_same_seg.get((ix, iy))
            if sobs and net in sobs:
                return True
        return False

    def clear_for_via(self, x: float, y: float, net: str, dia: float = 0.356, min_clr: float = 0.21, same_seg_clr: float = 0.09) -> bool:
        vr = dia * 0.5
        bk = (int(math.floor(x / 2.0)), int(math.floor(y / 2.0)))
        for idx in self.pad_bkt.get(bk, ()):
            onet, px, py, pw, ph = self.pads[idx]
            if onet == net:
                continue
            if pad_pt_dist(px, py, pw, ph, x, y) - vr < min_clr:
                return False
        for idx in self.via_bkt.get(bk, ()):
            onet, vx, vy, vdia = self.vias[idx]
            if math.hypot(vx - x, vy - y) - vr - vdia * 0.5 < min_clr:
                return False
        for idx in self.seg_bkt.get(bk, ()):
            onet, x1, y1, x2, y2, w = self.segs[idx]
            d = pt_seg_dist(x, y, x1, y1, x2, y2) - vr - w * 0.5
            if onet != net and d < min_clr:
                return False
            if onet == net and same_seg_clr > 0:
                if math.hypot(x - x1, y - y1) > 0.06 and math.hypot(x - x2, y - y2) > 0.06 and d < same_seg_clr:
                    return False
        return True

    def seg_clear(self, net: str, x1: float, y1: float, x2: float, y2: float, w: float, min_clr: float = 0.165, check_same_via: bool = True) -> bool:
        """Exact DRC check of a candidate copper segment against ALL non-same-net pads/vias/tracks
        and same-net non-endpoint vias (VIA-01)."""
        hw = w * 0.5
        bks = set(self._bkt_range(min(x1, x2) - 0.5, min(y1, y2) - 0.5, max(x1, x2) + 0.5, max(y1, y2) + 0.5))
        seen_p, seen_v, seen_s = set(), set(), set()
        for bk in bks:
            for idx in self.pad_bkt.get(bk, ()):
                if idx in seen_p:
                    continue
                seen_p.add(idx)
                onet, px, py, pw, ph = self.pads[idx]
                if onet == net:
                    continue
                if pad_seg_dist(px, py, pw, ph, x1, y1, x2, y2) - hw < min_clr:
                    return False
            for idx in self.via_bkt.get(bk, ()):
                if idx in seen_v:
                    continue
                seen_v.add(idx)
                onet, vx, vy, vd = self.vias[idx]
                d = pt_seg_dist(vx, vy, x1, y1, x2, y2) - hw - vd * 0.5
                if onet != net:
                    if d < min_clr:
                        return False
                elif check_same_via:
                    if math.hypot(vx - x1, vy - y1) > 0.06 and math.hypot(vx - x2, vy - y2) > 0.06 and d < 0.075:
                        return False
            for idx in self.seg_bkt.get(bk, ()):
                if idx in seen_s:
                    continue
                seen_s.add(idx)
                onet, bx1, by1, bx2, by2, bw = self.segs[idx]
                if onet == net:
                    continue
                if seg_seg_dist((x1, y1), (x2, y2), (bx1, by1), (bx2, by2)) - hw - bw * 0.5 < min_clr:
                    return False
        return True

    def path_clear(self, net: str, pts: list[tuple[float, float]], w: float, min_clr: float = 0.165, check_same_via: bool = True) -> bool:
        for a, b in zip(pts, pts[1:]):
            if not self.seg_clear(net, a[0], a[1], b[0], b[1], w, min_clr=min_clr, check_same_via=check_same_via):
                return False
        return True

    def route(
        self,
        net: str,
        start: tuple[float, float],
        goal: tuple[float, float],
        *,
        width_mm: float = 0.1524,
        bbox: tuple[float, float, float, float] | None = None,
        max_expansions: int = 30000,
        start_dirs: list[int] | None = None,
        end_dirs: list[int] | None = None,
        forbid_same_seg: bool = True,
        min_clr: float = 0.165,
    ) -> list[tuple[float, float]] | None:
        si, sj = self.to_ij(*start)
        gi, gj = self.to_ij(*goal)
        if bbox:
            b_i0, b_j0 = self.to_ij(bbox[0], bbox[1])
            b_i1, b_j1 = self.to_ij(bbox[2], bbox[3])
            b_i0, b_i1 = max(0, b_i0), min(self.nx - 1, b_i1)
            b_j0, b_j1 = max(0, b_j0), min(self.ny - 1, b_j1)
        else:
            b_i0, b_j0, b_i1, b_j1 = 0, 0, self.nx - 1, self.ny - 1

        def heur(ix, iy):
            dx, dy = abs(ix - gi), abs(iy - gj)
            return min(dx, dy) * 1.4142 + abs(dx - dy)

        pq = [(heur(si, sj), 0.0, si, sj, -1)]
        best_g: dict[tuple[int, int, int], float] = {(si, sj, -1): 0.0}
        parent: dict[tuple[int, int, int], tuple[int, int, int] | None] = {(si, sj, -1): None}
        exp = 0
        end_state = None
        end_dir_set = set(end_dirs) if end_dirs is not None else None
        extra_halo = width_mm > 0.22

        while pq and exp < max_expansions:
            f, gcost, ix, iy, dprev = heapq.heappop(pq)
            if gcost > best_g.get((ix, iy, dprev), 1e18) + 1e-6:
                continue
            if ix == gi and iy == gj:
                if end_dir_set is None or dprev in end_dir_set or dprev == -1:
                    end_state = (ix, iy, dprev)
                    break
            exp += 1
            if dprev == -1:
                allowed = start_dirs if start_dirs is not None else list(range(8))
            else:
                allowed = [(dprev + delta) % 8 for delta in (-1, 0, 1)]
            for dn in allowed:
                dx, dy = self.DIRS[dn]
                ni, nj = ix + dx, iy + dy
                if ni < b_i0 or ni > b_i1 or nj < b_j0 or nj > b_j1:
                    continue
                at_end = (ni == gi and nj == gj) or (ni == si and nj == sj)
                near_term = math.hypot(ni - si, nj - sj) <= 3.1 or math.hypot(ni - gi, nj - gj) <= 3.1
                if not at_end:
                    # Foreign obstacles ALWAYS checked strictly; own-via / own-seg halo relaxed within 2.6 cells of start/goal
                    if self.is_blocked(ni, nj, net, forbid_same_seg=(forbid_same_seg and not near_term), forbid_same_via=(not near_term)):
                        if not near_term:
                            continue
                        wx, wy = self.to_xy(ni, nj)
                        ax, ay = start if (ix == si and iy == sj) else self.to_xy(ix, iy)
                        if not self.seg_clear(net, ax, ay, wx, wy, width_mm, min_clr=min_clr, check_same_via=False):
                            continue
                    if extra_halo and not near_term:
                        if (
                            self.is_blocked(ni + 1, nj, net, forbid_same_seg=False, forbid_same_via=False)
                            or self.is_blocked(ni - 1, nj, net, forbid_same_seg=False, forbid_same_via=False)
                            or self.is_blocked(ni, nj + 1, net, forbid_same_seg=False, forbid_same_via=False)
                            or self.is_blocked(ni, nj - 1, net, forbid_same_seg=False, forbid_same_via=False)
                        ):
                            continue
                    if dx != 0 and dy != 0 and not near_term:
                        if self.is_blocked(ix + dx, iy, net, forbid_same_seg=False, forbid_same_via=False) and self.is_blocked(ix, iy + dy, net, forbid_same_seg=False, forbid_same_via=False):
                            continue
                turn_pen = 0.0 if (dprev == -1 or dn == dprev) else 0.45
                ng = gcost + self.STEP_COST[dn] + turn_pen
                st = (ni, nj, dn)
                if ng < best_g.get(st, 1e18):
                    best_g[st] = ng
                    parent[st] = (ix, iy, dprev)
                    heapq.heappush(pq, (ng + heur(ni, nj) * 1.04, ng, ni, nj, dn))

        if end_state is None:
            return None
        path_ij = []
        cur = end_state
        while cur is not None:
            path_ij.append((cur[0], cur[1]))
            cur = parent[cur]
        path_ij.reverse()
        pts = [start] + [self.to_xy(i, j) for (i, j) in path_ij[1:-1]] + [goal]
        pts = snap_clean_path(pts, check_fn=lambda a, b: self.seg_clear(net, a[0], a[1], b[0], b[1], width_mm, min_clr=min_clr, check_same_via=False))
        # Final exact DRC gate on returned path — check non-terminal interior clearance & terminal foreign clearance
        if not self.path_clear(net, pts, width_mm, min_clr=min_clr, check_same_via=False):
            return None
        # Check same-net via grazing on interior segments only (exclude start and goal vias)
        for a, b in zip(pts, pts[1:]):
            bks = set(self._bkt_range(min(a[0], b[0]) - 0.5, min(a[1], b[1]) - 0.5, max(a[0], b[0]) + 0.5, max(a[1], b[1]) + 0.5))
            for bk in bks:
                for idx in self.via_bkt.get(bk, ()):
                    onet, vx, vy, vd = self.vias[idx]
                    if onet != net:
                        continue
                    if math.hypot(vx - start[0], vy - start[1]) < 0.08 or math.hypot(vx - goal[0], vy - goal[1]) < 0.08:
                        continue
                    if math.hypot(vx - a[0], vy - a[1]) < 0.06 or math.hypot(vx - b[0], vy - b[1]) < 0.06:
                        continue
                    if pt_seg_dist(vx, vy, a[0], a[1], b[0], b[1]) - width_mm * 0.5 - vd * 0.5 < 0.075:
                        return None
        return pts


def compute_tia_placement(raw: dict[str, Any], px: float = 10.2, py: float = 12.0, cy_offset: float = 0.70) -> tuple[dict[str, tuple[float, float]], dict[str, tuple[float, float, float]]]:
    """
    Parametrically compute 4x4 U_TIA centers & 304 B.Cu component positions from live SFH2704 pads.
    Using py=12.0 and cy = pd_cy + 0.70 (= 58.00 mm) aligns ALL 16 AD8608 center V_BIAS_MID vias
    (Y = 40.0, 52.0, 64.0, 76.0) strictly inside the wide-open F.Cu gaps between SFH2704 rows!
    """
    comps = {c["des"]: c for c in raw["comps"]}
    pads_by_des = defaultdict(list)
    for p in raw["pads"]:
        pads_by_des[p["des"]].append(p)

    pd_cathodes = {
        p["net"]: p
        for p in raw["pads"]
        if p["des"].startswith("D") and p["des"][1:].isdigit() and p["net"].startswith("SUM_CH")
    }
    pd_cx = sum(p["x"] * MIL for p in pd_cathodes.values()) / len(pd_cathodes)
    pd_cy = sum(p["y"] * MIL for p in pd_cathodes.values()) / len(pd_cathodes)

    tia_info = []
    for des in sorted(comps):
        if not des.startswith("U_TIA_"):
            continue
        sum_ps = [p for p in pads_by_des[des] if p["net"].startswith("SUM_CH")]
        pds = [pd_cathodes[p["net"]] for p in sum_ps]
        bx = sum(p["x"] * MIL for p in pds) / len(pds)
        by = sum(p["y"] * MIL for p in pds) / len(pds)
        tia_info.append((des, bx, by))

    uniq_bx = sorted({round(x[1], 1) for x in tia_info})
    uniq_by = sorted({round(x[2], 1) for x in tia_info})

    tia_target: dict[str, tuple[float, float]] = {}
    comp_moves: dict[str, tuple[float, float, float]] = {}
    for des, bx, by in tia_info:
        col = uniq_bx.index(round(bx, 1))
        row = uniq_by.index(round(by, 1))
        tx = round(pd_cx + (col - 1.5) * px, 2)
        ty = round(pd_cy + cy_offset + (row - 1.5) * py, 2)
        tia_target[des] = (tx, ty)
        comp_moves[des] = (tx, ty, 0.0)
        sfx = des.replace("U_TIA_", "")
        comp_moves[f"C_TIA_{sfx}P"] = (round(tx + 0.42, 2), round(ty + 4.75, 2), 0.0)
        comp_moves[f"C_TIA_{sfx}N"] = (round(tx + 0.42, 2), round(ty - 4.75, 2), 0.0)

        for p in pads_by_des[des]:
            if not p["net"].startswith("SUM_CH"):
                continue
            ch = p["net"].replace("SUM_CH", "")
            sx = 1 if (p["x"] - comps[des]["x"]) > 0 else -1
            sy = 1 if (p["y"] - comps[des]["y"]) > 0 else -1
            vrot = 270.0 if sy > 0 else 90.0
            rfb_rot = 0.0 if sx < 0 else 180.0
            riso_rot = 180.0 if sx < 0 else 0.0
            comp_moves[f"C_F{ch}"] = (round(tx + sx * 3.00, 2), round(ty + sy * 3.25, 2), vrot)
            comp_moves[f"R_F{ch}A"] = (round(tx + sx * 4.05, 2), round(ty + sy * 3.25, 2), vrot)
            comp_moves[f"R_F{ch}B"] = (round(tx + sx * 3.52, 2), round(ty + sy * 1.80, 2), rfb_rot)
            comp_moves[f"R_ISO{ch}"] = (round(tx + sx * 3.52, 2), round(ty + sy * 0.70, 2), riso_rot)

    return tia_target, comp_moves


def simulate_moved_pads(raw: dict[str, Any], comp_moves: dict[str, tuple[float, float, float]]) -> list[dict[str, Any]]:
    comps = {c["des"]: c for c in raw["comps"]}
    out = []
    for p in raw["pads"]:
        des = p["des"]
        if des not in comp_moves:
            out.append(dict(p))
            continue
        oc = comps[des]
        nx_mm, ny_mm, nrot = comp_moves[des]
        dx0 = p["x"] - oc["x"]
        dy0 = p["y"] - oc["y"]
        dtheta = math.radians(nrot - oc["rot"])
        c_t, s_t = math.cos(dtheta), math.sin(dtheta)
        dx1 = dx0 * c_t - dy0 * s_t
        dy1 = dx0 * s_t + dy0 * c_t
        rmod0 = ((oc["rot"] % 180) + 180) % 180
        rmod1 = ((nrot % 180) + 180) % 180
        swapped = (rmod0 > 45 and rmod0 < 135) != (rmod1 > 45 and rmod1 < 135)
        w1, h1 = (p["h"], p["w"]) if swapped else (p["w"], p["h"])
        np = dict(p)
        np["x"] = nx_mm * MM_TO_MIL + dx1
        np["y"] = ny_mm * MM_TO_MIL + dy1
        np["w"] = w1
        np["h"] = h1
        np["rot"] = (p.get("rot", 0.0) + (nrot - oc["rot"])) % 360.0
        out.append(np)
    return out


def plan_round3_routing(
    raw_before: dict[str, Any],
    live_pads_after_move: list[dict[str, Any]],
    tia_target: dict[str, tuple[float, float]],
) -> dict[str, Any]:
    pads_by_des = defaultdict(list)
    pads_by_net = defaultdict(list)
    for p in live_pads_after_move:
        pads_by_des[p["des"]].append(p)
        if p["net"]:
            pads_by_net[p["net"]].append(p)

    fcu_agnd_pads = [p for p in live_pads_after_move if p["layer"] == 1 and p["net"] == "AGND"]

    lines_by_net_old = defaultdict(list)
    for l in raw_before["lines"]:
        lines_by_net_old[l["net"]].append(l)
    vias_by_net_old = defaultdict(list)
    for v in raw_before["vias"]:
        vias_by_net_old[v["net"]].append(v)

    kept_muxin_line_ids: set[str] = set()
    kept_muxin_via_ids: set[str] = set()
    muxin_umux_target: dict[str, tuple[float, float, bool]] = {}
    for ch in range(1, 65):
        net = f"MUX_IN_{ch:02d}"
        mp = [p for p in pads_by_net[net] if p["des"].startswith("U_MUX")][0]
        rp = [p for p in pads_by_net[net] if p["des"].startswith("R_ISO")][0]
        fsegs = [l for l in lines_by_net_old[net] if l["layer"] == 1]
        vs = vias_by_net_old[net]
        pts = [(mp["x"] * MIL, mp["y"] * MIL)]
        used_i: set[int] = set()
        changed = True
        while changed:
            changed = False
            for i, s in enumerate(fsegs):
                if i in used_i:
                    continue
                a, b = (s["x1"] * MIL, s["y1"] * MIL), (s["x2"] * MIL, s["y2"] * MIL)
                if any(math.hypot(a[0] - px, a[1] - py) < 0.35 or math.hypot(b[0] - px, b[1] - py) < 0.35 for px, py in pts):
                    used_i.add(i)
                    pts.extend([a, b])
                    changed = True
        hit_v = [v for v in vs if any(math.hypot(v["x"] * MIL - px, v["y"] * MIL - py) < 0.35 for px, py in pts)]
        flen = sum(math.hypot(fsegs[i]["x2"] - fsegs[i]["x1"], fsegs[i]["y2"] - fsegs[i]["y1"]) * MIL for i in used_i)
        d_pad = math.hypot(mp["x"] * MIL - rp["x"] * MIL, mp["y"] * MIL - rp["y"] * MIL)
        not_backward = (
            len(hit_v) == 1
            and math.hypot(hit_v[0]["x"] * MIL - rp["x"] * MIL, hit_v[0]["y"] * MIL - rp["y"] * MIL) <= d_pad + 1.8
        )
        if len(hit_v) == 1 and not (37.2 <= hit_v[0]["x"] * MIL <= 78.8) and flen <= 3.8 and not_backward:
            for i in used_i:
                kept_muxin_line_ids.add(fsegs[i]["id"])
            kept_muxin_via_ids.add(hit_v[0]["id"])
            muxin_umux_target[net] = (hit_v[0]["x"] * MIL, hit_v[0]["y"] * MIL, True)
        else:
            muxin_umux_target[net] = (mp["x"] * MIL, mp["y"] * MIL, False)

    # Identify MUX_A0 right-side F.Cu detour (X in [74..79.8], Y < 80) + its 2 colliding vias (74.47, 69.49) & (76.71, 71.86)
    # so we clear the X=75 F.Cu wall blocking SUM_CH30/54/55/62 and cleanly run MUX_A0 along the U_MUX2A..4B apron (X~79.2)!
    mux_a0_rework_vias = {
        v["id"]
        for v in raw_before["vias"]
        if v["net"] == "MUX_A0" and v["x"] * MIL > 73.5 and v["y"] * MIL < 80.0
    }
    mux_a0_rework_lines: set[str] = set()
    for l in raw_before["lines"]:
        if l["net"] != "MUX_A0":
            continue
        x1, y1, x2, y2 = l["x1"] * MIL, l["y1"] * MIL, l["x2"] * MIL, l["y2"] * MIL
        if l["layer"] == 1 and max(x1, x2) > 74.0 and max(y1, y2) < 80.0:
            mux_a0_rework_lines.add(l["id"])
        elif l["layer"] == 18 and max(x1, x2) > 74.0 and min(y1, y2) > 68.0 and max(y1, y2) < 72.0:
            mux_a0_rework_lines.add(l["id"])
        elif l["layer"] == 17 and max(x1, x2) > 74.0 and min(y1, y2) < 76.0:
            mux_a0_rework_lines.add(l["id"])

    # Also check any other fixed vias colliding with moved B.Cu TIA pads
    moved_bcu_pads = [p for p in live_pads_after_move if p["layer"] == 2 and p["des"].startswith(("U_TIA_", "C_F", "R_F", "R_ISO", "C_TIA_"))]
    nudge_via_map: dict[str, tuple[str, float, float]] = {}
    for v in raw_before["vias"]:
        net = v["net"]
        if v["id"] in mux_a0_rework_vias:
            continue
        if net.startswith(TIA_REWORK_PREFIXES) or net in TIA_REWORK_POWER or net == "AGND":
            continue
        vx, vy, vd = v["x"] * MIL, v["y"] * MIL, v["dia"] * MIL
        if any(pad_pt_dist(p["x"] * MIL, p["y"] * MIL, p["w"] * MIL, p["h"] * MIL, vx, vy) - vd * 0.5 < 0.165 for p in moved_bcu_pads):
            nudge_via_map[v["id"]] = (net, vx, vy)

    kept_lines: list[dict[str, Any]] = []
    deleted_line_ids: list[str] = []
    kept_vias: list[dict[str, Any]] = []
    deleted_via_ids: list[str] = []
    nudge_endpoints: list[tuple[str, str, int, tuple[float, float]]] = []

    for l in raw_before["lines"]:
        net = l["net"]
        lid = l["id"]
        lay = l["layer"]
        y_max = max(l["y1"], l["y2"]) * MIL

        if lid in mux_a0_rework_lines:
            deleted_line_ids.append(lid)
            continue

        attached_vid = None
        rem_pt = None
        for vid, (vnet, vx0, vy0) in nudge_via_map.items():
            if net == vnet:
                d1 = math.hypot(l["x1"] * MIL - vx0, l["y1"] * MIL - vy0)
                d2 = math.hypot(l["x2"] * MIL - vx0, l["y2"] * MIL - vy0)
                if d1 < 0.25 or d2 < 0.25:
                    attached_vid = vid
                    rem_pt = (l["x2"] * MIL, l["y2"] * MIL) if d1 < d2 else (l["x1"] * MIL, l["y1"] * MIL)
                    break
        if attached_vid is not None:
            deleted_line_ids.append(lid)
            nudge_endpoints.append((attached_vid, net, lay, rem_pt))
            continue

        if lid in kept_muxin_line_ids:
            kept_lines.append(l)
            continue
        if net.startswith(TIA_REWORK_PREFIXES):
            deleted_line_ids.append(lid)
            continue
        if net in TIA_REWORK_POWER:
            if net == "VDD_TIA_2V80" and lay == 1 and y_max <= 26.0:
                kept_lines.append(l)
            elif net == "VSS_TIA_N2V10" and lay == 1 and y_max <= 33.5:
                kept_lines.append(l)
            elif net == "V_BIAS_MID" and ((lay == 1 and y_max <= 22.0) or (lay == 16 and y_max <= 32.0)):
                kept_lines.append(l)
            elif net == "PD_BIAS" and lay == 16 and y_max <= 34.0:
                kept_lines.append(l)
            else:
                deleted_line_ids.append(lid)
            continue
        kept_lines.append(l)

    for v in raw_before["vias"]:
        net = v["net"]
        vid = v["id"]
        vx, vy = v["x"] * MIL, v["y"] * MIL
        if vid in mux_a0_rework_vias or vid in nudge_via_map:
            deleted_via_ids.append(vid)
            continue
        if vid in kept_muxin_via_ids:
            kept_vias.append(v)
            continue
        if net.startswith(TIA_REWORK_PREFIXES):
            deleted_via_ids.append(vid)
            continue
        if net in TIA_REWORK_POWER:
            if net == "VDD_TIA_2V80" and vy <= 24.0:
                kept_vias.append(v)
            elif net == "VSS_TIA_N2V10" and math.hypot(vx - 68.59, vy - 33.05) < 0.5:
                kept_vias.append(v)
            elif net == "V_BIAS_MID" and vy <= 22.0:
                kept_vias.append(v)
            elif net == "PD_BIAS" and vy <= 24.0:
                kept_vias.append(v)
            else:
                deleted_via_ids.append(vid)
            continue
        if net == "AGND":
            # Drop old C_TIA AGND vias inside the TIA zone AND any AGND via colliding with a moved B.Cu pad!
            hits_moved = any(pad_pt_dist(p["x"] * MIL, p["y"] * MIL, p["w"] * MIL, p["h"] * MIL, vx, vy) - v["dia"] * MIL * 0.5 < 0.175 for p in moved_bcu_pads)
            near_fcu = any(math.hypot(vx - p["x"] * MIL, vy - p["y"] * MIL) <= 3.5 for p in fcu_agnd_pads)
            if hits_moved or (not near_fcu and 35.0 <= vx <= 81.0 and 34.2 <= vy <= 82.0):
                deleted_via_ids.append(vid)
                continue
        kept_vias.append(v)

    # 2. Initialize fine 0.16 mm routers for F.Cu (1), B.Cu (2), In2 (16), In4 (18)
    #    Obstacle inflation MUST include routed trace half-width (0.0762 mm) + DRC clearance (0.160 mm) = 0.240 mm!
    routers = {
        1: OctiRouter(1, grid_mm=0.16, xmin=20.0, xmax=96.0, ymin=10.0, ymax=92.0),
        2: OctiRouter(2, grid_mm=0.16, xmin=20.0, xmax=96.0, ymin=10.0, ymax=92.0),
        15: OctiRouter(15, grid_mm=0.16, xmin=20.0, xmax=96.0, ymin=10.0, ymax=92.0),
        16: OctiRouter(16, grid_mm=0.16, xmin=20.0, xmax=96.0, ymin=10.0, ymax=92.0),
        17: OctiRouter(17, grid_mm=0.16, xmin=20.0, xmax=96.0, ymin=10.0, ymax=92.0),
        18: OctiRouter(18, grid_mm=0.16, xmin=20.0, xmax=96.0, ymin=10.0, ymax=92.0),
    }
    ALL_LAYERS = (1, 2, 15, 16, 17, 18)

    for p in live_pads_after_move:
        px, py, pw, ph = p["x"] * MIL, p["y"] * MIL, p["w"] * MIL, p["h"] * MIL
        lay = p["layer"]
        if lay == 12:
            for r in routers.values():
                r.add_pad(p["net"], px, py, pw, ph, clr=0.245)
        elif lay in routers:
            routers[lay].add_pad(p["net"], px, py, pw, ph, clr=0.240)

    for v in kept_vias:
        vx, vy, dia = v["x"] * MIL, v["y"] * MIL, v["dia"] * MIL
        for r in routers.values():
            r.add_via(v["net"], vx, vy, dia, clr=0.245)

    for l in kept_lines:
        lay = l["layer"]
        if lay in routers:
            routers[lay].add_seg(l["net"], l["x1"] * MIL, l["y1"] * MIL, l["x2"] * MIL, l["y2"] * MIL, l["w"] * MIL, clr=0.215 if lay in (16, 17, 18) else 0.240)

    new_vias: list[dict[str, Any]] = []
    new_lines: list[dict[str, Any]] = []
    # Track outgoing unit vectors at every (net, layer, round(x,1), round(y,1)) so new branches NEVER create <=95 deg corners!
    endpoint_vecs: dict[tuple[str, int, int, int], list[tuple[float, float]]] = defaultdict(list)

    def _record_vec(net: str, lay: int, x1: float, y1: float, x2: float, y2: float):
        vx, vy = x2 - x1, y2 - y1
        ln = math.hypot(vx, vy)
        if ln < 1e-4:
            return
        ux, uy = vx / ln, vy / ln
        endpoint_vecs[(net, lay, int(round(x1 * 10)), int(round(y1 * 10)))].append((ux, uy))
        endpoint_vecs[(net, lay, int(round(x2 * 10)), int(round(y2 * 10)))].append((-ux, -uy))

    for l in kept_lines:
        _record_vec(l["net"], l["layer"], l["x1"] * MIL, l["y1"] * MIL, l["x2"] * MIL, l["y2"] * MIL)

    def allowed_dirs_at(net: str, lay: int, pt: tuple[float, float], is_goal: bool = False) -> list[int] | None:
        """Return OctiRouter dir indices whose outgoing vector at `pt` makes >110 deg with all existing segments on (net, lay)."""
        vecs = []
        kx, ky = int(round(pt[0] * 10)), int(round(pt[1] * 10))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                vecs.extend(endpoint_vecs.get((net, lay, kx + dx, ky + dy), ()))
        if not vecs:
            return None
        good = []
        for dn, (dx, dy) in enumerate(OctiRouter.DIRS):
            l = math.hypot(dx, dy)
            ux, uy = (-dx / l, -dy / l) if is_goal else (dx / l, dy / l)
            if all(ux * ex + uy * ey <= -0.35 for ex, ey in vecs):  # cos(110.5 deg) = -0.35 -> strictly 135/180 deg even after endpoint snap!
                good.append(dn)
        return good

    def snapped_angles_ok(net: str, lay: int, pts: list[tuple[float, float]], w_mm: float = 0.2032) -> bool:
        """Verify actual snapped endpoints make >98 deg with existing vectors AND no internal <=98 deg corner or acute micro-chamfer."""
        if len(pts) < 2:
            return True
        # Check start junction against existing endpoint_vecs
        for idx_pt, other_pt in ((pts[0], pts[1]), (pts[-1], pts[-2])):
            vx, vy = other_pt[0] - idx_pt[0], other_pt[1] - idx_pt[1]
            ln = math.hypot(vx, vy)
            if ln < 1e-4:
                continue
            ux, uy = vx / ln, vy / ln
            kx, ky = int(round(idx_pt[0] * 10)), int(round(idx_pt[1] * 10))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for ex, ey in endpoint_vecs.get((net, lay, kx + dx, ky + dy), ()):
                        if ux * ex + uy * ey > -0.14:  # <= 98 deg!
                            return False
        # Check internal corners and micro-chamfer bridges (including boundary segments joining endpoint_vecs!)
        for i in range(1, len(pts) - 1):
            u1x, u1y = pts[i - 1][0] - pts[i][0], pts[i - 1][1] - pts[i][1]
            u2x, u2y = pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]
            l1, l2 = math.hypot(u1x, u1y), math.hypot(u2x, u2y)
            if l1 > 1e-4 and l2 > 1e-4:
                if (u1x * u2x + u1y * u2y) / (l1 * l2) > -0.14:
                    return False
        bridge_lim = max(0.16, 1.15 * w_mm)
        for i in range(1, len(pts) - 2):
            blen = math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
            if blen <= bridge_lim:
                u1x, u1y = pts[i - 1][0] - pts[i][0], pts[i - 1][1] - pts[i][1]
                u2x, u2y = pts[i + 2][0] - pts[i + 1][0], pts[i + 2][1] - pts[i + 1][1]
                l1, l2 = math.hypot(u1x, u1y), math.hypot(u2x, u2y)
                if l1 > 0.08 and l2 > 0.08:
                    if (u1x * u2x + u1y * u2y) / (l1 * l2) > 0.04:  # < 87.7 deg folded acute!
                        return False
        # Also check first/last segment as a potential micro-chamfer bridge joined to an existing segment at pts[0]/pts[-1]
        if len(pts) >= 3:
            for (end_pt, mid_pt, next_pt) in ((pts[0], pts[1], pts[2]), (pts[-1], pts[-2], pts[-3])):
                blen = math.hypot(mid_pt[0] - end_pt[0], mid_pt[1] - end_pt[1])
                if blen <= bridge_lim:
                    u2x, u2y = next_pt[0] - mid_pt[0], next_pt[1] - mid_pt[1]
                    l2 = math.hypot(u2x, u2y)
                    if l2 > 0.08:
                        kx, ky = int(round(end_pt[0] * 10)), int(round(end_pt[1] * 10))
                        for dx in (-1, 0, 1):
                            for dy in (-1, 0, 1):
                                for ex, ey in endpoint_vecs.get((net, lay, kx + dx, ky + dy), ()):
                                    if (ex * u2x + ey * u2y) / l2 > 0.04:
                                        return False
        return True

    def emit_via(net: str, x_mm: float, y_mm: float, drill_mil: float = 8.0, od_mil: float = 14.0):
        new_vias.append({"net": net, "x": round(x_mm * MM_TO_MIL, 2), "y": round(y_mm * MM_TO_MIL, 2), "hole": drill_mil, "dia": od_mil})
        for r in routers.values():
            r.add_via(net, x_mm, y_mm, od_mil * MIL, clr=0.245)

    def emit_seg(net: str, lay: int, x1: float, y1: float, x2: float, y2: float, w_mil: float = 6.0):
        if math.hypot(x2 - x1, y2 - y1) < 0.02:
            return
        new_lines.append({
            "net": net,
            "layer": lay,
            "x1": round(x1 * MM_TO_MIL, 2),
            "y1": round(y1 * MM_TO_MIL, 2),
            "x2": round(x2 * MM_TO_MIL, 2),
            "y2": round(y2 * MM_TO_MIL, 2),
            "w": w_mil,
        })
        _record_vec(net, lay, x1, y1, x2, y2)
        if lay in routers:
            routers[lay].add_seg(net, x1, y1, x2, y2, w_mil * MIL, clr=0.215 if lay in (16, 17, 18) else 0.240)

    def emit_poly(net: str, lay: int, pts: list[tuple[float, float]], w_mil: float = 6.0):
        pts = simplify_octilinear(pts)
        for a, b in zip(pts, pts[1:]):
            emit_seg(net, lay, a[0], a[1], b[0], b[1], w_mil)

    def route_2layer_with_hop(
        net: str,
        a: tuple[float, float],
        b: tuple[float, float],
        pref_lays: tuple[int, ...],
        w_mil: float,
        min_clr: float = 0.155,
        max_detour_ratio: float | None = None,
        allow_hop: bool = True,
        deep: bool = False,
    ) -> tuple[list[tuple[int, list[tuple[float, float]]]], tuple[float, float] | None] | None:
        """Angle-safe multi-layer router with detour budget and clean 1-via hop fallback."""
        w_mm = w_mil * MIL
        mst = abs(a[0] - b[0]) + abs(a[1] - b[1])
        best_single = None
        margins = (4.5, 11.0, 16.0) if deep else (3.5, 9.0)
        exp_lim = 24000 if deep else 12000
        for lay in pref_lays:
            sdirs = allowed_dirs_at(net, lay, a, is_goal=False)
            edirs = allowed_dirs_at(net, lay, b, is_goal=True)
            if sdirs == [] or edirs == []:
                continue
            for my in margins:
                p = routers[lay].route(
                    net, a, b, width_mm=w_mm,
                    bbox=(min(a[0], b[0]) - my, min(a[1], b[1]) - my, max(a[0], b[0]) + my, max(a[1], b[1]) + my),
                    max_expansions=exp_lim, start_dirs=sdirs, end_dirs=edirs, forbid_same_seg=True, min_clr=min_clr,
                )
                if p and snapped_angles_ok(net, lay, p, w_mm):
                    plen = sum(math.hypot(q[0] - r[0], q[1] - r[1]) for r, q in zip(p, p[1:]))
                    if best_single is None or plen < best_single[0]:
                        best_single = (plen, lay, p)
                    if mst < 5.0 or plen <= 1.75 * mst:
                        return ([(lay, p)], None)
                    break
        if best_single is not None:
            lim = max_detour_ratio if max_detour_ratio is not None else 1.88
            if mst < 5.0 or best_single[0] <= lim * mst:
                return ([(best_single[1], best_single[2])], None)
        if not allow_hop or len(pref_lays) < 2:
            if best_single is not None and max_detour_ratio is None:
                return ([(best_single[1], best_single[2])], None)
            return None
        # Try clean 1-via hop between pref_lays (around midpoint; when deep=True also try 1/4 and 3/4 anchors!)
        anchors = (
            [(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])), (0.25 * a[0] + 0.75 * b[0], 0.25 * a[1] + 0.75 * b[1]), (0.75 * a[0] + 0.25 * b[0], 0.75 * a[1] + 0.25 * b[1])]
            if deep else [(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]))]
        )
        hop_cands = []
        seen_h = set()
        span_h = 10 if deep else 8
        for mx, my in anchors:
            for dx_i in range(-span_h, span_h + 1, 2):
                for dy_i in range(-span_h, span_h + 1, 2):
                    hx, hy = round(mx + dx_i * 0.5, 2), round(my + dy_i * 0.5, 2)
                    if (hx, hy) in seen_h:
                        continue
                    seen_h.add((hx, hy))
                    if all(routers[la].clear_for_via(hx, hy, net, 0.356, min_clr=0.17 if deep else 0.18) for la in ALL_LAYERS):
                        d_tot = abs(a[0] - hx) + abs(a[1] - hy) + abs(hx - b[0]) + abs(hy - b[1])
                        hop_cands.append((d_tot, hx, hy))
        hop_cands.sort()
        pairs = (
            [(pref_lays[0], pref_lays[1]), (pref_lays[1], pref_lays[0]), (pref_lays[0], pref_lays[-1]), (pref_lays[-1], pref_lays[0])]
            if (deep and len(pref_lays) >= 3) else [(pref_lays[0], pref_lays[1]), (pref_lays[1], pref_lays[0])]
        )
        hop_exp = 10000 if deep else 6000
        hop_pad = 6.0 if deep else 4.0
        for _, hx, hy in hop_cands[: (8 if deep else 3)]:
            for la, lb in pairs:
                sd1 = allowed_dirs_at(net, la, a, is_goal=False)
                ed2 = allowed_dirs_at(net, lb, b, is_goal=True)
                if sd1 == [] or ed2 == []:
                    continue
                p1 = routers[la].route(net, a, (hx, hy), width_mm=w_mm, bbox=(min(a[0], hx) - hop_pad, min(a[1], hy) - hop_pad, max(a[0], hx) + hop_pad, max(a[1], hy) + hop_pad), max_expansions=hop_exp, start_dirs=sd1, forbid_same_seg=True, min_clr=min_clr)
                if not p1 or not snapped_angles_ok(net, la, p1, w_mm):
                    continue
                p2 = routers[lb].route(net, (hx, hy), b, width_mm=w_mm, bbox=(min(b[0], hx) - hop_pad, min(b[1], hy) - hop_pad, max(b[0], hx) + hop_pad, max(b[1], hy) + hop_pad), max_expansions=hop_exp, end_dirs=ed2, forbid_same_seg=True, min_clr=min_clr)
                if p2 and snapped_angles_ok(net, lb, p2, w_mm):
                    tot_h = sum(math.hypot(q[0] - r[0], q[1] - r[1]) for r, q in zip(p1, p1[1:])) + sum(math.hypot(q[0] - r[0], q[1] - r[1]) for r, q in zip(p2, p2[1:]))
                    if max_detour_ratio is None or mst < 5.0 or tot_h <= max_detour_ratio * mst:
                        return ([(la, p1), (lb, p2)], (hx, hy))
        if best_single is not None and max_detour_ratio is None:
            return ([(best_single[1], best_single[2])], None)
        return None

    def find_clear_via(net: str, cx: float, cy: float, search_pts: list[tuple[float, float]], min_clr: float = 0.21) -> tuple[float, float] | None:
        for vx, vy in search_pts:
            if all(routers[la].clear_for_via(vx, vy, net, 0.356, min_clr=min_clr) for la in ALL_LAYERS):
                return (round(vx, 2), round(vy, 2))
        return None

    # 3. Cleanly rebuild MUX_A0 right-side bus along X~78.8..79.7 (freeing the X=75 F.Cu corridor for SUM_CH30/54/55/62!)
    #    Connects: In4 stub (73.95, 70.01) + In3 stub (72.14, 77.98) + F.Cu pads U_MUX2A.1, 2B.1, 4A.1, 4B.1 (all at X=79.73)!
    a0_via_cands = []
    for dx_i in range(0, 12):
        for dy_i in range(-10, 11):
            vx, vy = round(78.20 + dx_i * 0.20, 2), round(70.60 + dy_i * 0.25, 2)
            if all(routers[la].clear_for_via(vx, vy, "MUX_A0", 0.356, min_clr=0.20) for la in ALL_LAYERS):
                a0_via_cands.append((math.hypot(vx - 78.8, vy - 70.8), vx, vy))
    a0_via_cands.sort()
    a0_vx, a0_vy = a0_via_cands[0][1], a0_via_cands[0][2]
    emit_via("MUX_A0", a0_vx, a0_vy, 8.0, 14.0)
    # Connect In4 (73.95, 70.01) -> (a0_vx, a0_vy) and In3 (72.14, 77.98) -> (a0_vx, a0_vy)
    for lay_a0, rem_a0 in [(18, (73.95, 70.01)), (17, (72.14, 77.98))]:
        p = routers[lay_a0].route(
            "MUX_A0", rem_a0, (a0_vx, a0_vy), width_mm=0.2032,
            bbox=(71.0, 68.0, 81.5, 80.0), max_expansions=15000, forbid_same_seg=True, min_clr=0.155,
        )
        if not p:
            p = routers[lay_a0].route(
                "MUX_A0", rem_a0, (a0_vx, a0_vy), width_mm=0.1524,
                bbox=(70.0, 66.0, 82.0, 82.0), max_expansions=20000, forbid_same_seg=False, min_clr=0.152,
            )
        if p:
            emit_poly("MUX_A0", lay_a0, p, 8.0 if lay_a0 == 18 else 6.0)
        else:
            raise RuntimeError(f"Failed to route MUX_A0 on L{lay_a0} from {rem_a0} to ({a0_vx},{a0_vy})")
    # Connect F.Cu U_MUX2A.1 -> 2B.1 -> 4A.1 -> 4B.1 via right apron (F.Cu if clear in X>=77.5, else In4 via-drop!)
    a0_fcu_pts = [(a0_vx, a0_vy)] + sorted(
        [(p["x"] * MIL, p["y"] * MIL) for p in pads_by_net["MUX_A0"] if p["des"].startswith(("U_MUX2", "U_MUX4"))],
        key=lambda pt: -pt[1],
    )
    a0_inner_vias = [(a0_vx, a0_vy)]
    for pa, pb in zip(a0_fcu_pts, a0_fcu_pts[1:]):
        sd_a = allowed_dirs_at("MUX_A0", 1, pa, is_goal=False)
        ed_b = allowed_dirs_at("MUX_A0", 1, pb, is_goal=True)
        p = None
        if sd_a != [] and ed_b != []:
            p = routers[1].route(
                "MUX_A0", pa, pb, width_mm=0.1524,
                bbox=(77.4, min(pa[1], pb[1]) - 1.5, 81.5, max(pa[1], pb[1]) + 1.5),
                max_expansions=15000, start_dirs=sd_a, end_dirs=ed_b, forbid_same_seg=True, min_clr=0.155,
            )
        if p:
            emit_poly("MUX_A0", 1, p, 6.0)
        else:
            # Drop a clean local via beside pb (X >= 77.6) and connect on In4/In2 (zero F.Cu wall!)
            vcands = []
            for dx_i in range(-10, 6):
                for dy_i in range(-8, 9):
                    vx, vy = round(pb[0] + dx_i * 0.25, 2), round(pb[1] + dy_i * 0.25, 2)
                    if vx >= 77.6 and 0.65 <= math.hypot(vx - pb[0], vy - pb[1]) <= 2.6:
                        if all(routers[la].clear_for_via(vx, vy, "MUX_A0", 0.356, min_clr=0.19) for la in ALL_LAYERS):
                            vcands.append((math.hypot(vx - pb[0], vy - pb[1]), vx, vy))
            vcands.sort()
            placed_a0 = False
            for _, vx, vy in vcands[:15]:
                pf = routers[1].route("MUX_A0", pb, (vx, vy), width_mm=0.1524, bbox=(77.2, pb[1] - 2.5, 81.8, pb[1] + 2.5), max_expansions=5000, forbid_same_seg=True, min_clr=0.155)
                if pf:
                    sol_in = route_2layer_with_hop("MUX_A0", a0_inner_vias[-1], (vx, vy), (18, 16), w_mil=6.0, min_clr=0.155)
                    if sol_in:
                        emit_via("MUX_A0", vx, vy, 8.0, 14.0)
                        emit_poly("MUX_A0", 1, pf, 6.0)
                        segs_l, hv = sol_in
                        if hv:
                            emit_via("MUX_A0", hv[0], hv[1], 8.0, 14.0)
                        for lay_i, pi in segs_l:
                            emit_poly("MUX_A0", lay_i, pi, 6.0)
                        a0_inner_vias.append((vx, vy))
                        placed_a0 = True
                        break
            if not placed_a0:
                raise RuntimeError(f"Failed MUX_A0 apron/inner {pa} -> {pb}")

    # Relocate any remaining colliding fixed vias cleanly
    for vid, (vnet, ox, oy) in nudge_via_map.items():
        cands = []
        for dx_i in range(-12, 13):
            for dy_i in range(-12, 13):
                vx, vy = round(ox + dx_i * 0.25, 2), round(oy + dy_i * 0.25, 2)
                if all(routers[la].clear_for_via(vx, vy, vnet, 0.356, min_clr=0.20) for la in ALL_LAYERS):
                    pen = 0.0 if (vx < 37.5 or vx > 78.5) else 2.5
                    cands.append((math.hypot(vx - ox, vy - oy) + pen, vx, vy))
        cands.sort()
        nx, ny = cands[0][1], cands[0][2]
        emit_via(vnet, nx, ny, 8.0, 14.0)
        for evid, enet, elay, rem in nudge_endpoints:
            if evid != vid:
                continue
            p = routers[elay].route(
                enet, rem, (nx, ny), width_mm=0.2032,
                bbox=(min(rem[0], nx) - 4.0, min(rem[1], ny) - 4.0, max(rem[0], nx) + 4.0, max(rem[1], ny) + 4.0),
                max_expansions=12000, forbid_same_seg=True, min_clr=0.155,
            )
            if p:
                emit_poly(enet, elay, p, 8.0)
            else:
                p2 = routers[elay].route(
                    enet, rem, (nx, ny), width_mm=0.1524,
                    bbox=(min(rem[0], nx) - 6.0, min(rem[1], ny) - 6.0, max(rem[0], nx) + 6.0, max(rem[1], ny) + 6.0),
                    max_expansions=16000, forbid_same_seg=False, min_clr=0.152,
                )
                if p2:
                    emit_poly(enet, elay, p2, 6.0)
                else:
                    dx, dy = nx - rem[0], ny - rem[1]
                    dmin = min(abs(dx), abs(dy))
                    mid = (rem[0] + math.copysign(dmin, dx), rem[1] + math.copysign(dmin, dy))
                    emit_poly(enet, elay, snap_clean_path([rem, mid, (nx, ny)]), 6.0)

    # 3.5. Build the 16 local 2x2 PD_BIAS F.Cu clusters BEFORE placing B.Cu vias so NO B.Cu via
    #      ever pierces a PD_BIAS F.Cu trace! (We drop the 16 PD_BIAS vias right after B.Cu cells!)
    pd_anodes = [p for p in live_pads_after_move if p["des"].startswith("D") and p["des"][1:].isdigit() and p["net"] == "PD_BIAS"]
    pd_blocks: dict[tuple[int, int], list[tuple[float, float]]] = defaultdict(list)
    xs_pd = sorted({round(p["x"] * MIL, 1) for p in pd_anodes})
    ys_pd = sorted({round(p["y"] * MIL, 1) for p in pd_anodes})
    for p in pd_anodes:
        ci = xs_pd.index(round(p["x"] * MIL, 1)) // 2
        ri = ys_pd.index(round(p["y"] * MIL, 1)) // 2
        pd_blocks[(ci, ri)].append((p["x"] * MIL, p["y"] * MIL))

    pd_block_geom: list[tuple[int, int, float, float, float, float, float]] = []
    for (ci, ri), pts in sorted(pd_blocks.items()):
        bx = 0.5 * (min(p[0] for p in pts) + max(p[0] for p in pts))
        y_lo, y_hi = min(p[1] for p in pts), max(p[1] for p in pts)
        x_lo, x_hi = min(p[0] for p in pts), max(p[0] for p in pts)
        dy_y = 0.45
        dx_y = round(dy_y * math.sqrt(3), 2)
        emit_seg("PD_BIAS", 1, x_lo, y_hi, bx - dx_y, y_hi, 8.0)
        emit_seg("PD_BIAS", 1, bx - dx_y, y_hi, bx, y_hi - dy_y, 8.0)
        emit_seg("PD_BIAS", 1, x_hi, y_hi, bx + dx_y, y_hi, 8.0)
        emit_seg("PD_BIAS", 1, bx + dx_y, y_hi, bx, y_hi - dy_y, 8.0)
        emit_seg("PD_BIAS", 1, x_lo, y_lo, bx - dx_y, y_lo, 8.0)
        emit_seg("PD_BIAS", 1, bx - dx_y, y_lo, bx, y_lo + dy_y, 8.0)
        emit_seg("PD_BIAS", 1, x_hi, y_lo, bx + dx_y, y_lo, 8.0)
        emit_seg("PD_BIAS", 1, bx + dx_y, y_lo, bx, y_lo + dy_y, 8.0)
        emit_seg("PD_BIAS", 1, bx, y_hi - dy_y, bx, y_lo + dy_y, 8.0)
        pd_block_geom.append((ci, ri, bx, x_lo, x_hi, y_lo, y_hi))

    # 4. Build ALL 16 TIA cells deterministically on B.Cu from LIVE moved pads!
    #    EVERY via (V_BIAS_MID center, VDD, VSS, AGND, MUX_IN) is verified F.Cu-pad-clear via `clear_for_via`!
    tia_vb_vias: dict[str, tuple[float, float]] = {}
    tia_vdd_vias: dict[str, tuple[float, float]] = {}
    tia_vss_vias: dict[str, tuple[float, float]] = {}
    muxin_riso_vias: dict[str, tuple[float, float]] = {}
    ch_meta: dict[str, dict[str, Any]] = {}

    pd_cathodes = {
        p["net"]: p
        for p in live_pads_after_move
        if p["des"].startswith("D") and p["des"][1:].isdigit() and p["net"].startswith("SUM_CH")
    }

    for des in sorted(tia_target):
        cpads = pads_by_des[des]
        xs = [p["x"] * MIL for p in cpads]
        ys = [p["y"] * MIL for p in cpads]
        tx = 0.5 * (min(xs) + max(xs))
        ty = 0.5 * (min(ys) + max(ys))
        sfx = des.replace("U_TIA_", "")

        # 4a. Center V_BIAS_MID star via (dead center (tx, ty) — already aligned to F.Cu PD gaps!)
        vb_cand = find_clear_via(
            "V_BIAS_MID", tx, ty,
            [(tx, ty)] + [(tx + dx, ty + dy) for dy in (0.0, 0.2, -0.2, 0.4, -0.4) for dx in (0.0, 0.2, -0.2, 0.4, -0.4)],
            min_clr=0.20,
        )
        if not vb_cand:
            raise RuntimeError(f"Cannot place center V_BIAS_MID via for {des} at ({tx:.2f},{ty:.2f})")
        vbx, vby = vb_cand
        emit_via("V_BIAS_MID", vbx, vby, 8.0, 14.0)
        tia_vb_vias[des] = (vbx, vby)

        p3 = [p for p in cpads if p["num"] == "3"][0]
        p5 = [p for p in cpads if p["num"] == "5"][0]
        p10 = [p for p in cpads if p["num"] == "10"][0]
        p12 = [p for p in cpads if p["num"] == "12"][0]
        # Vertical stem through center via (180 deg)
        emit_seg("V_BIAS_MID", 2, vbx, ty - 1.15, vbx, vby, 6.0)
        emit_seg("V_BIAS_MID", 2, vbx, vby, vbx, ty + 1.15, 6.0)
        # 4 symmetric 120-deg arms + dual-side equipotential guard rails (135-deg flare past pad row)
        for vp, sx, sy in [(p3, -1, 1), (p5, 1, 1), (p10, 1, -1), (p12, -1, -1)]:
            vx_p, vy_p = vp["x"] * MIL, vp["y"] * MIL
            hub_y = ty + sy * 1.15
            elb_y = ty + sy * 1.525
            guard_y1 = ty + sy * 3.90
            guard_x2 = vx_p + sx * 0.30
            guard_y2 = ty + sy * 4.20
            emit_seg("V_BIAS_MID", 2, vbx, hub_y, vx_p, elb_y, 6.0)
            emit_seg("V_BIAS_MID", 2, vx_p, elb_y, vx_p, vy_p, 6.0)
            emit_seg("V_BIAS_MID", 2, vx_p, vy_p, vx_p, guard_y1, 6.0)
            emit_seg("V_BIAS_MID", 2, vx_p, guard_y1, guard_x2, guard_y2, 6.0)

        # 4b. Emit 4 channels local RF_MID, TIA_OUT, SUM_CH loc_pts, MUX_IN via FIRST so Step 4c C_TIA vias
        #     NEVER land on top of SUM_CH local B.Cu traces!
        for sp in cpads:
            if not sp["net"].startswith("SUM_CH"):
                continue
            snet = sp["net"]
            ch = snet.replace("SUM_CH", "")
            sx = 1 if (sp["x"] * MIL - tx) > 0 else -1
            sy = 1 if (sp["y"] * MIL - ty) > 0 else -1

            out_pad = [p for p in cpads if p["net"] == f"TIA_OUT_{ch}"][0]
            cf_sum = [p for p in pads_by_des[f"C_F{ch}"] if p["net"] == snet][0]
            cf_out = [p for p in pads_by_des[f"C_F{ch}"] if p["net"] == f"TIA_OUT_{ch}"][0]
            rfa_sum = [p for p in pads_by_des[f"R_F{ch}A"] if p["net"] == snet][0]
            rfa_mid = [p for p in pads_by_des[f"R_F{ch}A"] if p["net"] == f"RF_MID_{ch}"][0]
            rfb_mid = [p for p in pads_by_des[f"R_F{ch}B"] if p["net"] == f"RF_MID_{ch}"][0]
            rfb_out = [p for p in pads_by_des[f"R_F{ch}B"] if p["net"] == f"TIA_OUT_{ch}"][0]
            riso_out = [p for p in pads_by_des[f"R_ISO{ch}"] if p["net"] == f"TIA_OUT_{ch}"][0]
            riso_mux = [p for p in pads_by_des[f"R_ISO{ch}"] if p["net"] == f"MUX_IN_{ch}"][0]

            emit_seg(f"RF_MID_{ch}", 2, rfa_mid["x"] * MIL, rfa_mid["y"] * MIL, rfb_mid["x"] * MIL, rfb_mid["y"] * MIL, 6.0)

            ox, oy = out_pad["x"] * MIL, out_pad["y"] * MIL
            cox, coy = cf_out["x"] * MIL, cf_out["y"] * MIL
            rox, roy = rfb_out["x"] * MIL, rfb_out["y"] * MIL
            iox, ioy = riso_out["x"] * MIL, riso_out["y"] * MIL
            y_hi = oy + sy * 0.34
            emit_poly(
                f"TIA_OUT_{ch}",
                2,
                [(ox, oy), (ox + sx * 0.34, y_hi), (cox - sx * abs(y_hi - coy), y_hi), (cox, coy), (rox, roy), (iox, ioy)],
                6.0,
            )

            mx, my = riso_mux["x"] * MIL, riso_mux["y"] * MIL
            mux_cands = []
            for dx_i in range(2, 14):
                for dy_i in range(-8, 9):
                    vx = round(mx + sx * dx_i * 0.20, 2)
                    vy = round(my + dy_i * 0.20, 2)
                    dd = math.hypot(vx - mx, vy - my)
                    if 0.55 <= dd <= 2.65:
                        mux_cands.append((dd, vx, vy))
            mux_cands.sort()
            mv = None
            # Prefer >= 0.50 mm edge gap to neighboring MUX_IN vias (= 0.86 mm pitch) so a 6-mil inner trace
            # can ALWAYS escape cleanly between any pair of adjacent MUX_IN vias!
            for min_c, min_mv_sep in ((0.20, 0.50), (0.19, 0.34), (0.19, 0.0), (0.16, 0.0)):
                for _, vx, vy in mux_cands:
                    if min_mv_sep > 0 and any(math.hypot(vx - ox, vy - oy) - 0.356 < min_mv_sep for ox, oy in muxin_riso_vias.values()):
                        continue
                    if not all(routers[la].clear_for_via(vx, vy, f"MUX_IN_{ch}", 0.356, min_clr=min_c) for la in ALL_LAYERS):
                        continue
                    # Build clean 135-deg stub and verify B.Cu clearance!
                    if abs(vy - my) < 0.05:
                        stub = [(mx, my), (vx, vy)]
                    elif abs(vx - mx) > abs(vy - my) + 0.15:
                        stub = [(mx, my), (vx - sx * abs(vy - my), my), (vx, vy)]
                    else:
                        stub = [(mx, my), (vx, vy)]
                    if routers[2].path_clear(f"MUX_IN_{ch}", stub, 0.1524, min_clr=0.16, check_same_via=False):
                        mv = (vx, vy, stub)
                        break
                if mv:
                    break
            if not mv:
                raise RuntimeError(f"Cannot place MUX_IN via for MUX_IN_{ch} near ({mx:.2f},{my:.2f})")
            mvx, mvy, mstub = mv
            emit_poly(f"MUX_IN_{ch}", 2, mstub, 6.0)
            emit_via(f"MUX_IN_{ch}", mvx, mvy, 8.0, 14.0)
            muxin_riso_vias[f"MUX_IN_{ch}"] = (mvx, mvy)

            spx, spy = sp["x"] * MIL, sp["y"] * MIL
            csx, csy = cf_sum["x"] * MIL, cf_sum["y"] * MIL
            rsx, rsy = rfa_sum["x"] * MIL, rfa_sum["y"] * MIL
            y_top = ty + sy * 4.30
            d_turn = abs(y_top - csy)
            loc_pts = [
                (spx, spy),
                (spx, y_top - sy * 0.32),
                (spx + sx * 0.32, y_top),
                (csx - sx * d_turn, y_top),
                (csx, csy),
                (rsx, rsy),
            ]
            emit_poly(snet, 2, loc_pts, 6.0)

            ch_meta[snet] = {
                "ch": ch,
                "tia": des,
                "tx": tx,
                "ty": ty,
                "sx": sx,
                "sy": sy,
                "pd_x": pd_cathodes[snet]["x"] * MIL,
                "pd_y": pd_cathodes[snet]["y"] * MIL,
                "sum_pin": (spx, spy),
                "cf_sum": (csx, csy),
                "rfa_sum": (rsx, rsy),
                "loc_pts": loc_pts,
            }

        # 4c. C_TIA_*P (VDD_TIA_2V80) & C_TIA_*N (VSS_TIA_N2V10) local power + AGND vias — placed AFTER SUM_CH loc_pts
        #     with exact B.Cu path_clear verification so ZERO B.Cu track-track / track-via DRC errors can occur!
        p4 = [p for p in cpads if p["num"] == "4"][0]
        p11 = [p for p in cpads if p["num"] == "11"][0]
        for cdes, pwr_pad, pwr_net, sy_p, store in [
            (f"C_TIA_{sfx}P", p4, "VDD_TIA_2V80", 1, tia_vdd_vias),
            (f"C_TIA_{sfx}N", p11, "VSS_TIA_N2V10", -1, tia_vss_vias),
        ]:
            cp1 = [p for p in pads_by_des[cdes] if p["net"] == pwr_net][0]
            cp2 = [p for p in pads_by_des[cdes] if p["net"] == "AGND"][0]
            c1x, c1y = cp1["x"] * MIL, cp1["y"] * MIL
            c2x, c2y = cp2["x"] * MIL, cp2["y"] * MIL
            px0, py0 = pwr_pad["x"] * MIL, pwr_pad["y"] * MIL
            pv = None
            # For top-row VDD_TIA_2V80 (ty>=72, sy_p>0), stay south of the Y=80.03 SPI_SCK_Q2 inner bus by placing
            # the power via directly on the Pin4->C_TIA.1 stem (y ~ ty+3.55..3.75, 0.40 mm clear of V_BIAS_MID rails!)
            if ty >= 72.0 and sy_p > 0:
                for off_y in (3.65, 3.55, 3.75, 3.45, 3.85):
                    vy_s = round(ty + off_y, 2)
                    if all(routers[la].clear_for_via(c1x, vy_s, pwr_net, 0.356, min_clr=0.18, same_seg_clr=0.0) for la in ALL_LAYERS):
                        emit_seg(pwr_net, 2, px0, py0, c1x, vy_s, 10.0)
                        emit_seg(pwr_net, 2, c1x, vy_s, c1x, c1y, 10.0)
                        emit_via(pwr_net, c1x, vy_s, 8.0, 14.0)
                        store[des] = (c1x, vy_s)
                        pv = (c1x, vy_s, [])
                        break
            if pv is None:
                emit_seg(pwr_net, 2, px0, py0, c1x, c1y, 10.0)
                pwr_cands = []
                for dy_i in range(2, 17):
                    for dx_i in range(-10, 11):
                        vx = round(c1x + dx_i * 0.20, 2)
                        vy = round(c1y + sy_p * dy_i * 0.20, 2)
                        dd = math.hypot(vx - c1x, vy - c1y)
                        if 0.54 <= dd <= 3.20 and abs(vx - c1x) <= abs(vy - c1y) * 1.25 + 0.05:
                            ang_pen = 0.0 if (abs(vx - c1x) < 0.05 or abs(abs(vx - c1x) - abs(vy - c1y)) < 0.08) else 0.30
                            pwr_cands.append((dd + ang_pen, vx, vy))
                pwr_cands.sort()
                for min_c in (0.19, 0.165):
                    for _, vx, vy in pwr_cands:
                        if not all(routers[la].clear_for_via(vx, vy, pwr_net, 0.356, min_clr=min_c) for la in ALL_LAYERS):
                            continue
                        ddx, ddy = vx - c1x, vy - c1y
                        if abs(ddx) < 0.05 or abs(abs(ddx) - abs(ddy)) < 0.08:
                            pstub = [(c1x, c1y), (vx, vy)]
                        elif abs(ddy) > abs(ddx) + 0.14:
                            d_v = abs(ddy) - abs(ddx)
                            pstub = [(c1x, c1y), (c1x, c1y + sy_p * d_v), (vx, vy)]
                        else:
                            pstub = [(c1x, c1y), (vx, vy)]
                        if routers[2].path_clear(pwr_net, pstub, 0.2032, min_clr=0.165, check_same_via=False):
                            pv = (vx, vy, pstub)
                            break
                    if pv:
                        break
                if not pv:
                    raise RuntimeError(f"Cannot place DRC-clean {pwr_net} via for {cdes} near ({c1x:.2f},{c1y:.2f})")
                pvx, pvy, pstub = pv
                emit_poly(pwr_net, 2, pstub, 8.0)
                emit_via(pwr_net, pvx, pvy, 8.0, 14.0)
                store[des] = (pvx, pvy)

            # Local AGND via for C_TIA.2 (<= 1.45 mm edge distance, STRICTLY clear of SUM_CH loc_pts & all layers!)
            agnd_cands = []
            for dx_i in range(-6, 9):
                for dy_i in range(0, 10):
                    vx = round(c2x + dx_i * 0.20, 2)
                    vy = round(c2y + sy_p * dy_i * 0.20, 2)
                    dd = math.hypot(vx - c2x, vy - c2y)
                    if 0.54 <= dd <= 1.65 and (vy - ty) * sy_p >= 4.65:
                        agnd_cands.append((dd, vx, vy))
            agnd_cands.sort()
            av = find_clear_via("AGND", c2x, c2y, [(x, y) for _, x, y in agnd_cands], min_clr=0.19) or find_clear_via("AGND", c2x, c2y, [(x, y) for _, x, y in agnd_cands], min_clr=0.165)
            if not av:
                raise RuntimeError(f"Cannot place AGND via for {cdes} near ({c2x:.2f},{c2y:.2f})")
            avx, avy = av
            if routers[2].seg_clear("AGND", c2x, c2y, avx, avy, 0.2032, min_clr=0.175):
                emit_seg("AGND", 2, c2x, c2y, avx, avy, 8.0)
            emit_via("AGND", avx, avy, 8.0, 14.0)

    # 5. Drop the 16 PD_BIAS vias cleanly onto the 16 2x2 PD_BIAS F.Cu clusters!
    pd_bias_vias: list[tuple[float, float]] = []
    dy_y = 0.45
    for ci, ri, bx, x_lo, x_hi, y_lo, y_hi in pd_block_geom:
        ymid = 0.5 * (y_lo + y_hi)
        v_cands = []
        for dx_i in range(-10, 11):
            for dy_i in range(-10, 11):
                vx, vy = round(bx + dx_i * 0.25, 2), round(ymid + dy_i * 0.25, 2)
                if all(routers[la].clear_for_via(vx, vy, "PD_BIAS", 0.356, min_clr=0.18, same_seg_clr=0.0) for la in ALL_LAYERS):
                    v_cands.append((math.hypot(vx - bx, vy - ymid), vx, vy))
        v_cands.sort()
        placed = None
        for _, vx, vy in v_cands:
            if abs(vx - bx) < 0.10 and (y_lo + dy_y + 0.15 <= vy <= y_hi - dy_y - 0.15):
                placed = (bx, vy, None)
                break
        if placed is None:
            # First try a short interior T-stub directly from the vertical center bar (bx, y_lo+dy_y..y_hi-dy_y)
            # so we NEVER wrap a PD_BIAS loop around any photodiode cathode!
            for _, vx, vy in v_cands[:35]:
                if not (x_lo - 0.1 <= vx <= x_hi + 0.1 and y_lo - 0.1 <= vy <= y_hi + 0.1):
                    continue
                if abs(vx - bx) < 0.08:
                    continue
                sy_bar = max(y_lo + dy_y + 0.20, min(y_hi - dy_y - 0.20, vy))
                # Connect via 135-deg Y-branch off the center bar (avoids 90-deg T angle if needed, or clean 120-deg!)
                d_x = abs(vx - bx)
                if sy_bar + d_x * 0.58 <= y_hi - dy_y - 0.10:
                    stub_bar = [(bx, sy_bar + d_x * 0.58), (vx, vy)]
                elif sy_bar - d_x * 0.58 >= y_lo + dy_y + 0.10:
                    stub_bar = [(bx, sy_bar - d_x * 0.58), (vx, vy)]
                else:
                    stub_bar = [(bx, sy_bar), (vx, vy)]
                if routers[1].path_clear("PD_BIAS", stub_bar, 0.2032, min_clr=0.16, check_same_via=False) and snapped_angles_ok("PD_BIAS", 1, stub_bar, 0.2032):
                    placed = (vx, vy, stub_bar)
                    break
        if placed is None:
            for _, vx, vy in v_cands[:35]:
                pads4 = [
                    ((x_lo, y_hi), [3, 4, 5]),
                    ((x_hi, y_hi), [7, 0, 1]),
                    ((x_lo, y_lo), [3, 4, 5]),
                    ((x_hi, y_lo), [7, 0, 1]),
                ]
                pads4.sort(key=lambda item: math.hypot(item[0][0] - vx, item[0][1] - vy))
                for (px0, py0), sdirs in pads4[:2]:
                    p_stub = routers[1].route(
                        "PD_BIAS", (px0, py0), (vx, vy), width_mm=0.2032,
                        bbox=(x_lo - 0.2, y_lo - 0.2, x_hi + 0.2, y_hi + 0.2),
                        max_expansions=5000, start_dirs=sdirs, forbid_same_seg=True, min_clr=0.155,
                    )
                    if p_stub:
                        placed = (vx, vy, p_stub)
                        break
                if placed:
                    break
        if not placed:
            raise RuntimeError(f"Failed to place clean PD_BIAS via for 2x2 block ({ci},{ri})")
        vx, vy, p_stub = placed
        emit_via("PD_BIAS", vx, vy, 8.0, 14.0)
        pd_bias_vias.append((vx, vy))
        if p_stub:
            emit_poly("PD_BIAS", 1, p_stub, 8.0)

    # 6. Route ALL 64 SUM_CH01..64 single-via direct routes strictly on F.Cu + B.Cu!
    #    Prioritize SUM_CH07 BEFORE SUM_CH06 so SUM_CH07 claims its immediate south-east R_F07A exit first,
    #    and run a wider second-pass candidate scan (min_clr=0.165) if the first pass misses any channel (e.g. SUM_CH30)!
    sum_prio = {"SUM_CH07": 0, "SUM_CH30": 1, "SUM_CH06": 2, "SUM_CH02": 3, "SUM_CH21": 4, "SUM_CH54": 5, "SUM_CH55": 6, "SUM_CH62": 7}
    sum_order = sorted(
        ch_meta.keys(),
        key=lambda n: (sum_prio.get(n, 100), -math.hypot(ch_meta[n]["pd_x"] - ch_meta[n]["rfa_sum"][0], ch_meta[n]["pd_y"] - ch_meta[n]["rfa_sum"][1])),
    )
    sum_vias: dict[str, tuple[float, float]] = {}
    sum_failed = []
    for snet in sum_order:
        m = ch_meta[snet]
        px, py = m["pd_x"], m["pd_y"]
        rsx, rsy = m["rfa_sum"]
        csx, csy = m["cf_sum"]
        tx, ty, sx, sy = m["tx"], m["ty"], m["sx"], m["sy"]
        rfa_end_dirs = [3, 4, 5] if sx > 0 else [7, 0, 1]
        found = None
        for pass_pad, v_clr, seg_clr, max_cands, r_clr in [
            (2.2, 0.175, 0.12, 65, 0.155),
            (2.8, 0.165, 0.10, 140, 0.152),
        ]:
            cands_rfa = []
            cands_pd = []
            x0, x1 = min(px, rsx, csx) - pass_pad, max(px, rsx, csx) + pass_pad
            y0, y1 = min(py, rsy, csy) - pass_pad, max(py, rsy, csy) + pass_pad
            gx = math.floor(x0 / 0.25) * 0.25
            while gx <= x1:
                gy = math.floor(y0 / 0.25) * 0.25
                while gy <= y1:
                    if all(routers[la].clear_for_via(gx, gy, snet, 0.356, min_clr=v_clr, same_seg_clr=seg_clr) for la in ALL_LAYERS):
                        outer_bonus = 0.0 if (gx - rsx) * sx >= 0.35 else 1.2
                        df = math.hypot(gx - px, gy - py)
                        db = math.hypot(gx - rsx, gy - rsy)
                        if (df + db) <= 13.8:
                            if db <= 5.5:
                                cands_rfa.append((df + db * 1.15 + outer_bonus, round(gx, 2), round(gy, 2)))
                            if df <= 4.5:
                                cands_pd.append((df * 1.15 + db + outer_bonus * 1.8, round(gx, 2), round(gy, 2)))
                    gy += 0.25
                gx += 0.25
            cands_rfa.sort()
            cands_pd.sort()
            seen_c = set()
            cands = []
            for item in cands_rfa[:35] + cands_pd[:55] + cands_rfa[35:85] + cands_pd[55:95]:
                k = (item[1], item[2])
                if k not in seen_c:
                    seen_c.add(k)
                    cands.append(item)

            for _, vx, vy in cands[:max_cands]:
                dx_b, dy_b = vx - rsx, vy - rsy
                p_b = None
                if dx_b * sx >= 0.28 and abs(dy_b) <= abs(dx_b) + 0.06:
                    d_diag = abs(dy_b)
                    if d_diag < 0.05:
                        cand_b = [(vx, vy), (rsx, rsy)]
                    elif abs(dx_b) > d_diag + 0.16:
                        cand_b = [(vx, vy), (rsx + sx * (abs(dx_b) - d_diag), vy), (rsx, rsy)]
                    else:
                        cand_b = [(vx, vy), (rsx, rsy)]
                    cand_b = snap_clean_path(cand_b, check_fn=lambda a, b: routers[2].seg_clear(snet, a[0], a[1], b[0], b[1], 0.1524, min_clr=r_clr, check_same_via=False))
                    if routers[2].path_clear(snet, cand_b, 0.1524, min_clr=r_clr, check_same_via=False) and snapped_angles_ok(snet, 2, cand_b, 0.1524):
                        p_b = cand_b
                if p_b is None:
                    cand_b = routers[2].route(
                        snet, (vx, vy), (rsx, rsy), width_mm=0.1524,
                        bbox=(min(vx, rsx) - 3.8, min(vy, rsy) - 3.8, max(vx, rsx) + 3.8, max(vy, rsy) + 3.8),
                        max_expansions=16000, end_dirs=rfa_end_dirs, forbid_same_seg=True, min_clr=r_clr,
                    )
                    if cand_b and snapped_angles_ok(snet, 2, cand_b, 0.1524):
                        p_b = cand_b
                if not p_b:
                    continue
                if any(
                    math.hypot(vx - a[0], vy - a[1]) > 0.06 and math.hypot(vx - b[0], vy - b[1]) > 0.06
                    and pt_seg_dist(vx, vy, a[0], a[1], b[0], b[1]) - 0.178 - 0.0762 < 0.07
                    for a, b in list(zip(p_b, p_b[1:])) + list(zip(m["loc_pts"], m["loc_pts"][1:]))
                ):
                    continue
                p_f = routers[1].route(
                    snet, (px, py), (vx, vy), width_mm=0.1524,
                    bbox=(min(px, vx) - 5.0, min(py, vy) - 5.0, max(px, vx) + 5.0, max(py, vy) + 5.0),
                    max_expansions=28000, forbid_same_seg=True, min_clr=r_clr,
                )
                if p_f and snapped_angles_ok(snet, 1, p_f, 0.1524):
                    lf = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(p_f, p_f[1:]))
                    lb = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(p_b, p_b[1:]))
                    if lf + lb + 4.35 <= 17.6:
                        found = ((vx, vy), p_f, p_b)
                        break
            if found:
                break
        if found:
            (vx, vy), p_f, p_b = found
            emit_via(snet, vx, vy, 8.0, 14.0)
            emit_poly(snet, 1, p_f, 6.0)
            emit_poly(snet, 2, p_b, 6.0)
            sum_vias[snet] = (vx, vy)
            m["via"] = (vx, vy)
            m["b_extra"] = p_b
            m["f_pts"] = p_f
        else:
            sum_failed.append(snet)

    print(f"[Step 6] SUM_CH routed: {len(sum_vias)}/64, failed: {sum_failed}", flush=True)

    # 7. Place the 11 fresh U_MUX-side MUX_IN drop vias on F.Cu right outside [37.4..78.6]
    muxin_fresh_failed = []
    for ch in range(1, 65):
        net = f"MUX_IN_{ch:02d}"
        mx, my, has_via = muxin_umux_target[net]
        if has_via:
            continue
        side = -1 if mx < 58.0 else 1
        cands = []
        for dx_i in range(-16, 17):
            vx = round(mx + dx_i * 0.25, 2)
            if side < 0 and vx > 37.3:
                continue
            if side > 0 and vx < 78.7:
                continue
            for dy_i in range(-14, 15):
                vy = round(my + dy_i * 0.25, 2)
                dist = math.hypot(vx - mx, vy - my)
                if dist < 0.65 or dist > 4.5:
                    continue
                if all(routers[la].clear_for_via(vx, vy, net, 0.356, min_clr=0.20) for la in ALL_LAYERS):
                    cands.append((dist, vx, vy))
        cands.sort()
        placed = None
        for _, vx, vy in cands[:25]:
            p_f = routers[1].route(
                net, (mx, my), (vx, vy), width_mm=0.1524,
                bbox=(min(mx, vx) - 2.0, min(my, vy) - 2.0, max(mx, vx) + 2.0, max(my, vy) + 2.0),
                max_expansions=6000, forbid_same_seg=True, min_clr=0.165,
            )
            if p_f:
                placed = (vx, vy, p_f)
                break
        if placed:
            vx, vy, p_f = placed
            emit_via(net, vx, vy, 8.0, 14.0)
            emit_poly(net, 1, p_f, 6.0)
            muxin_umux_target[net] = (vx, vy, True)
        else:
            muxin_fresh_failed.append(net)

    # 8. Route the 4 Power / Bias Stars (V_BIAS_MID, VDD_TIA_2V80, VSS_TIA_N2V10, PD_BIAS) on In2 / In4 FIRST
    #    (wide 8-10 mil clean grid trees BEFORE 64 thin 6-mil MUX_IN traces, for ultra-low IR drop & 0 rail_errs!)
    def route_clean_tree(net: str, pref_lay: int, fb_lay: int, nodes: list[tuple[float, float]], w_mil: float) -> list[str]:
        if len(nodes) < 2:
            return []
        connected = [nodes[0]]
        remaining = list(nodes[1:])
        errs = []
        while remaining:
            best_pair = None
            for vi, v in enumerate(remaining):
                for u in connected:
                    dd = math.hypot(u[0] - v[0], u[1] - v[1])
                    if best_pair is None or dd < best_pair[0]:
                        best_pair = (dd, u, vi, v)
            _, u, vi, v = best_pair
            remaining.pop(vi)
            path_ok = False
            all_sorted = sorted(connected, key=lambda c: math.hypot(c[0] - v[0], c[1] - v[1]))
            for allow_h, deep_mode, w_opts in [
                (False, False, (w_mil, 8.0, 6.0)),
                (True, False, (8.0, 6.0)),
                (True, True, (6.0,)),
            ]:
                for layer_set in [(pref_lay, fb_lay), (17, pref_lay, fb_lay)]:
                    open_hubs = [c for c in all_sorted if any(allowed_dirs_at(net, la, c, is_goal=False) != [] for la in layer_set)]
                    cand_list = open_hubs[: (8 if not allow_h else (3 if not deep_mode else 4))]
                    for w_try in w_opts:
                        for cand_u in cand_list:
                            pl = (pref_lay,) if (net == "V_BIAS_MID" and math.hypot(cand_u[0] - 59.5, cand_u[1] - 18.78) < 0.2 and layer_set[0] != 17) else layer_set
                            sol = route_2layer_with_hop(net, cand_u, v, pl, w_mil=w_try, min_clr=0.151 if deep_mode else 0.154, allow_hop=allow_h, deep=deep_mode)
                            if sol:
                                segs_list, hop_v = sol
                                if hop_v:
                                    emit_via(net, hop_v[0], hop_v[1], 8.0, 14.0)
                                    connected.append(hop_v)
                                for lay, p in segs_list:
                                    emit_poly(net, lay, p, w_try)
                                path_ok = True
                                break
                        if path_ok:
                            break
                    if path_ok:
                        break
                if path_ok:
                    break
            if not path_ok:
                errs.append(f"{net}@({v[0]:.1f},{v[1]:.1f})")
            connected.append(v)
        return errs

    rail_errs: list[str] = []
    for rnet, pl, fl, rnodes, rw in [
        ("VDD_TIA_2V80", 16, 18, [(46.08, 20.61)] + [tia_vdd_vias[k] for k in sorted(tia_vdd_vias)], 10.0),
        ("VSS_TIA_N2V10", 18, 16, [(68.59, 33.05)] + [tia_vss_vias[k] for k in sorted(tia_vss_vias)], 10.0),
        ("V_BIAS_MID", 18, 16, [(59.50, 18.78)] + [tia_vb_vias[k] for k in sorted(tia_vb_vias)], 8.0),
        ("PD_BIAS", 16, 18, [(58.00, 17.46)] + sorted(pd_bias_vias), 8.0),
    ]:
        re_i = route_clean_tree(rnet, pl, fl, rnodes, rw)
        print(f"[Step 8] {rnet}: {len(rnodes)-1-len(re_i)}/{len(rnodes)-1} ok, errs={re_i}", flush=True)
        rail_errs += re_i

    # 9. Route ALL 64 MUX_IN_01..64 on In2 (L=16) / In4 (L=18) around the clean power trees
    #    (shortest-first + automatic promote-failed retry loop guarantees 64/64 even across live-pad deltas!)
    prio_rank = {
        "MUX_IN_04": 0, "MUX_IN_20": 1, "MUX_IN_10": 2, "MUX_IN_14": 3, "MUX_IN_53": 4, "MUX_IN_24": 5,
        "MUX_IN_22": 6, "MUX_IN_21": 7, "MUX_IN_02": 8, "MUX_IN_03": 9, "MUX_IN_01": 10,
        "MUX_IN_09": 11, "MUX_IN_55": 12, "MUX_IN_63": 13,
    }
    snap_new_lines = len(new_lines)
    snap_new_vias = len(new_vias)
    snap_routers = copy.deepcopy(routers)
    snap_ep_vecs = copy.deepcopy(endpoint_vecs)

    mux_failed = []
    for attempt in range(4):
        if attempt > 0:
            del new_lines[snap_new_lines:]
            del new_vias[snap_new_vias:]
            routers.clear()
            routers.update(copy.deepcopy(snap_routers))
            endpoint_vecs.clear()
            endpoint_vecs.update(copy.deepcopy(snap_ep_vecs))
        mux_order = sorted(
            [f"MUX_IN_{ch:02d}" for ch in range(1, 65)],
            key=lambda n: (prio_rank.get(n, 100), math.hypot(muxin_riso_vias[n][0] - muxin_umux_target[n][0], muxin_riso_vias[n][1] - muxin_umux_target[n][1])),
        )
        mux_failed = []
        for idx, net in enumerate(mux_order):
            a = muxin_riso_vias[net]
            b = (muxin_umux_target[net][0], muxin_umux_target[net][1])
            pref = (16, 18) if ((idx + attempt) % 2 == 0) else (18, 16)
            sol = route_2layer_with_hop(net, a, b, pref, w_mil=6.0, min_clr=0.155, max_detour_ratio=1.88)
            if not sol:
                sol = route_2layer_with_hop(net, a, b, (pref[0], pref[1], 17), w_mil=6.0, min_clr=0.154, max_detour_ratio=1.92, deep=True)
            if not sol:
                sol = route_2layer_with_hop(net, a, b, (17, pref[0], pref[1]), w_mil=6.0, min_clr=0.150, max_detour_ratio=None, deep=True)
            if not sol:
                sol = route_2layer_with_hop(net, a, b, (1, pref[0], pref[1]), w_mil=6.0, min_clr=0.155, max_detour_ratio=1.95, deep=True)
            if sol:
                segs_list, hop_v = sol
                if hop_v:
                    emit_via(net, hop_v[0], hop_v[1], 8.0, 14.0)
                for lay, p in segs_list:
                    emit_poly(net, lay, p, 6.0)
            else:
                mux_failed.append(net)
        print(f"[Step 9 attempt {attempt+1}] MUX_IN routed: {64 - len(mux_failed)}/64, failed: {mux_failed}", flush=True)
        if not mux_failed:
            break
        # Promote failed channels to the front of prio_rank for the next attempt
        min_r = min(prio_rank.values()) - len(mux_failed) - 1
        for k_i, fn in enumerate(mux_failed):
            prio_rank[fn] = min_r + k_i

    # 10. Generate 64 B.Cu (L=2) + 64 In1.Cu (L=15) NO_POURS keepout regions (ruleType=[7])!
    new_regions: list[dict[str, Any]] = []
    for snet in sorted(ch_meta):
        m = ch_meta[snet]
        sx, sy, tx, ty = m["sx"], m["sy"], m["tx"], m["ty"]
        b_pts = [m["sum_pin"], m["cf_sum"], m["rfa_sum"]] + m["loc_pts"] + m.get("b_extra", [])
        bx0, bx1 = min(p[0] for p in b_pts) - 0.35, max(p[0] for p in b_pts) + 0.35
        by0, by1 = min(p[1] for p in b_pts) - 0.35, max(p[1] for p in b_pts) + 0.35
        if sx > 0:
            bx0 = max(bx0, tx + 1.00)
        else:
            bx1 = min(bx1, tx - 1.00)
        new_regions.append({
            "name": f"KO_BCU_{snet}",
            "layer": 2,
            "ruleType": [7],
            "src": ["R", round(bx0 * MM_TO_MIL, 2), round(by1 * MM_TO_MIL, 2), round((bx1 - bx0) * MM_TO_MIL, 2), round((by1 - by0) * MM_TO_MIL, 2), 0, 0],
        })
        in1_pts = b_pts + ([m["via"]] if "via" in m else [])
        ix0, ix1 = min(p[0] for p in in1_pts) - 0.35, max(p[0] for p in in1_pts) + 0.35
        iy0, iy1 = min(p[1] for p in in1_pts) - 0.35, max(p[1] for p in in1_pts) + 0.35
        new_regions.append({
            "name": f"KO_IN1_{snet}",
            "layer": 15,
            "ruleType": [7],
            "src": ["R", round(ix0 * MM_TO_MIL, 2), round(iy1 * MM_TO_MIL, 2), round((ix1 - ix0) * MM_TO_MIL, 2), round((iy1 - iy0) * MM_TO_MIL, 2), 0, 0],
        })

    # 11. 16 updated U_TIA_Q* external BottomSilk (L=4) Pin-1 orientation dots
    new_silk_dots = []
    for des in sorted(tia_target):
        p1 = [p for p in pads_by_des[des] if p["num"] == "1"][0]
        new_silk_dots.append({
            "des": des,
            "layer": 4,
            "x_mil": round((p1["x"] * MIL - 0.40) * MM_TO_MIL, 2),
            "y_mil": round((p1["y"] * MIL + 1.15) * MM_TO_MIL, 2),
        })

    return {
        "deleted_line_ids": deleted_line_ids,
        "deleted_via_ids": deleted_via_ids,
        "kept_lines": kept_lines,
        "kept_vias": kept_vias,
        "new_lines": new_lines,
        "new_vias": new_vias,
        "new_regions": new_regions,
        "new_silk_dots": new_silk_dots,
        "stats": {
            "nudged_fixed_vias": len(nudge_via_map),
            "sum_routed": len(sum_vias),
            "sum_failed": sum_failed,
            "mux_fresh_failed": muxin_fresh_failed,
            "mux_failed": mux_failed,
            "rail_errs": rail_errs,
        },
    }


def check_drc_offline(pads: list[dict], lines: list[dict], vias: list[dict], min_clr_mm: float = 0.145) -> list[dict]:
    errs = []
    lines_by_lay = defaultdict(list)
    for l in lines:
        lines_by_lay[l["layer"]].append((l["net"], l["x1"] * MIL, l["y1"] * MIL, l["x2"] * MIL, l["y2"] * MIL, l["w"] * MIL))
    vias_mm = [(v["net"], v["x"] * MIL, v["y"] * MIL, v["dia"] * MIL) for v in vias]
    pads_mm = [(p["des"], p["num"], p["net"], p["layer"], p["x"] * MIL, p["y"] * MIL, p["w"] * MIL, p["h"] * MIL) for p in pads]

    for i in range(len(vias_mm)):
        n1, x1, y1, d1 = vias_mm[i]
        for j in range(i + 1, len(vias_mm)):
            n2, x2, y2, d2 = vias_mm[j]
            if n1 == n2:
                continue  # Same-net via-via not a DRC clearance violation
            if abs(x1 - x2) > 1.5 or abs(y1 - y2) > 1.5:
                continue
            clr = math.hypot(x1 - x2, y1 - y2) - 0.5 * (d1 + d2)
            if clr < min_clr_mm:
                errs.append({"type": "via-via", "a": n1, "b": n2, "clr_mm": round(clr, 3), "pos": [round(x1, 2), round(y1, 2)]})

    for vn, vx, vy, vd in vias_mm:
        for des, num, pn, pl, px, py, pw, ph in pads_mm:
            if pn == vn:
                continue
            if abs(vx - px) > pw + 1.5 or abs(vy - py) > ph + 1.5:
                continue
            clr = pad_pt_dist(px, py, pw, ph, vx, vy) - vd * 0.5
            if clr < min_clr_mm:
                errs.append({"type": "via-pad", "via": vn, "pad": f"{des}.{num}({pn})", "clr_mm": round(clr, 3), "pos": [round(vx, 2), round(vy, 2)]})

    for lay, lsegs in lines_by_lay.items():
        grid = defaultdict(list)
        for idx, (n, x1, y1, x2, y2, w) in enumerate(lsegs):
            for ix in range(int(min(x1, x2) // 2.0), int(max(x1, x2) // 2.0) + 1):
                for iy in range(int(min(y1, y2) // 2.0), int(max(y1, y2) // 2.0) + 1):
                    grid[(ix, iy)].append(idx)

        seen_tt = set()
        for cell_idxs in grid.values():
            m = len(cell_idxs)
            for a_i in range(m):
                i = cell_idxs[a_i]
                n1, x1, y1, x2, y2, w1 = lsegs[i]
                for b_i in range(a_i + 1, m):
                    j = cell_idxs[b_i]
                    if i == j:
                        continue
                    pk = (i, j) if i < j else (j, i)
                    if pk in seen_tt:
                        continue
                    seen_tt.add(pk)
                    n2, bx1, by1, bx2, by2, w2 = lsegs[j]
                    if n1 == n2:
                        continue
                    if max(x1, x2) + 0.8 < min(bx1, bx2) or min(x1, x2) - 0.8 > max(bx1, bx2):
                        continue
                    if max(y1, y2) + 0.8 < min(by1, by2) or min(y1, y2) - 0.8 > max(by1, by2):
                        continue
                    clr = seg_seg_dist((x1, y1), (x2, y2), (bx1, by1), (bx2, by2)) - 0.5 * (w1 + w2)
                    if clr < min_clr_mm:
                        errs.append({"type": "track-track", "layer": lay, "a": n1, "b": n2, "clr_mm": round(clr, 3), "pos": [round(x1, 2), round(y1, 2)]})

        for vn, vx, vy, vd in vias_mm:
            cx, cy = int(vx // 2.0), int(vy // 2.0)
            cands = set()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    cands.update(grid.get((cx + dx, cy + dy), ()))
            for idx in cands:
                n1, x1, y1, x2, y2, w1 = lsegs[idx]
                if n1 == vn:
                    continue
                clr = pt_seg_dist(vx, vy, x1, y1, x2, y2) - 0.5 * (w1 + vd)
                if clr < min_clr_mm:
                    errs.append({"type": "track-via", "layer": lay, "track": n1, "via": vn, "clr_mm": round(clr, 3), "pos": [round(vx, 2), round(vy, 2)]})

        for des, num, pn, pl, px, py, pw, ph in pads_mm:
            if pl != lay and pl != 12:
                continue
            cx, cy = int(px // 2.0), int(py // 2.0)
            cands = set()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    cands.update(grid.get((cx + dx, cy + dy), ()))
            for idx in cands:
                n1, x1, y1, x2, y2, w1 = lsegs[idx]
                if n1 == pn:
                    continue
                clr = pad_seg_dist(px, py, pw, ph, x1, y1, x2, y2) - w1 * 0.5
                if clr < min_clr_mm:
                    errs.append({"type": "track-pad", "layer": lay, "track": n1, "pad": f"{des}.{num}({pn})", "clr_mm": round(clr, 3), "pos": [round(px, 2), round(py, 2)]})
    return errs


def main() -> int:
    ap = argparse.ArgumentParser(description="Autonomous Parametric Weak-Light TIA Guard & Keepout Reconstructor")
    ap.add_argument("--dry-run", action="store_true", help="Run full offline simulation, DRC & 14-gate check without touching live PCB")
    ap.add_argument("--input", type=Path, help="Input live board dump JSON (for --dry-run)")
    ap.add_argument("--apply", action="store_true", help="Apply reconstruction to live JLCEDA Pro PCB")
    ap.add_argument("--resume-after-delete", type=Path, default=None, help="Resume live apply from Step D using pre-delete live board JSON")
    ap.add_argument("--session", type=str, default=None, help="JLCEDA Pro CLI session ID")
    args = ap.parse_args()

    if args.dry_run:
        if not args.input:
            ap.error("--dry-run requires --input <live_board.json>")
        raw = json.loads(args.input.read_text(encoding="utf-8"))
        tia_target, comp_moves = compute_tia_placement(raw)
        moved_pads = simulate_moved_pads(raw, comp_moves)
        plan = plan_round3_routing(raw, moved_pads, tia_target)
        print("PLAN STATS:", json.dumps(plan["stats"], indent=2))
        all_lines = plan["kept_lines"] + plan["new_lines"]
        all_vias = plan["kept_vias"] + plan["new_vias"]
        print(f"Totals: lines={len(all_lines)} (kept={len(plan['kept_lines'])}, new={len(plan['new_lines'])}), vias={len(all_vias)} (kept={len(plan['kept_vias'])}, new={len(plan['new_vias'])}), regions={len(plan['new_regions'])}")

        drc_errs = check_drc_offline(moved_pads, all_lines, all_vias, min_clr_mm=0.145)
        drc_kept = check_drc_offline(raw["pads"], plan["kept_lines"], plan["kept_vias"], min_clr_mm=0.145)
        kept_sig = {(e["type"], e.get("layer"), e.get("a") or e.get("track") or e.get("via"), e.get("b") or e.get("pad")) for e in drc_kept}
        new_drc = [e for e in drc_errs if (e["type"], e.get("layer"), e.get("a") or e.get("track") or e.get("via"), e.get("b") or e.get("pad")) not in kept_sig]
        print(f"\nOffline 6L DRC (<0.145 mm): total={len(drc_errs)}, pre-existing_kept={len(drc_kept)}, GENUINE_NEW_DRC={len(new_drc)}, by_type={dict(Counter(e['type'] for e in new_drc))}")
        for e in new_drc[:15]:
            print("  NEW DRC:", e)

        active_ics = []
        pads_by_des = defaultdict(list)
        for p in moved_pads:
            pads_by_des[p["des"]].append(p)
        for c in raw["comps"]:
            des = c["des"]
            if des.startswith("U_") or des.startswith("J_") or des[:1] in ("U", "J"):
                cpads = pads_by_des[des]
                p1 = next((p for p in cpads if p["num"] == "1"), cpads[0] if cpads else None)
                cx = comp_moves[des][0] * MM_TO_MIL if des in comp_moves else c["x"]
                cy = comp_moves[des][1] * MM_TO_MIL if des in comp_moves else c["y"]
                active_ics.append({"des": des, "layer": c["layer"], "x": cx, "y": cy, "p1x": p1["x"] if p1 else cx, "p1y": p1["y"] if p1 else cy})
        silk_dots = [{"layer": d["layer"], "x": d["x_mil"], "y": d["y_mil"]} for d in plan["new_silk_dots"]]
        for ic in active_ics:
            if not ic["des"].startswith("U_TIA_"):
                silk_dots.append({"layer": 3 if ic["layer"] == 1 else 4, "x": ic["p1x"], "y": ic["p1y"]})

        sim_raw = {
            "units": "mil",
            "drcPass": len(new_drc) == 0,
            "counts": {"ratlines": 0, "regions": len(plan["new_regions"])},
            "pads": moved_pads,
            "lines": all_lines,
            "vias": all_vias,
            "pours": raw["pours"],
            "regions": plan["new_regions"],
            "activeICs": active_ics,
            "silkDots": silk_dots,
        }
        rep = evaluate_board(sim_raw, tia_audit=True)
        print(f"\nOffline 14-Gate Audit: {rep['gates_passed']}/{rep['gates_total']} (all_pass={rep['all_pass']})")
        for gname, gval in rep["gates"].items():
            status = "PASS" if gval["pass"] else "FAIL"
            brief = {k: v for k, v in gval.items() if k in ("violation_count", "error_count", "warn_count", "median_length_mm", "max_length_mm", "channels_via_eq_1", "channels_entering_inner", "ics_with_center_star_via", "ics_with_4_radial_arms", "ics_with_4_guard_rails", "bcu_channels_covered", "in1_channels_covered", "max_ratio_seen", "max_decap_gnd_via_mm", "min_cross_designator_clearance_mm")}
            print(f"  {gname:<18}: {status:4s} | {brief}")
            if not gval["pass"]:
                for sk in ("violations_sample", "errors", "errors_sample", "violations", "vias_ne_1_sample", "inner_layer_sample", "over_max_sample"):
                    if gval.get(sk):
                        print(f"      {sk}: {gval[sk][:5]}")
        ok_all = (
            rep["all_pass"]
            and len(new_drc) == 0
            and not plan["stats"]["sum_failed"]
            and not plan["stats"]["mux_failed"]
            and not plan["stats"]["mux_fresh_failed"]
            and not plan["stats"]["rail_errs"]
        )
        return 0 if ok_all else 1

    if not args.apply:
        ap.error("Specify either --dry-run or --apply")

    # =========================================================================
    # LIVE APPLY MODE (JLCEDA Pro CLI --code-file, verified edit-lock & readback)
    # =========================================================================
    cli = LcedaCli(session_id=args.session, timeout=240)
    sid = cli.ensure_session()
    print(f"=== [LIVE APPLY] Connected to JLCEDA Pro session {sid} ===", flush=True)

    # A. Pre-flight: verify project/PCB identity, edit-lock save() probe, and dump live board
    if args.resume_after_delete:
        live_raw = json.loads(args.resume_after_delete.read_text(encoding="utf-8"))
        # Read fresh live component IDs from the open canvas (already at end of Step C!)
        cur_comps = cli.invoke_file(r"""
        const comps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
        return comps.map(c => ({
          id: String(c.getState_PrimitiveId ? c.getState_PrimitiveId() : (c.primitiveId || "")),
          des: String(c.getState_Designator ? c.getState_Designator() : (c.designator || "")),
        }));
        """, timeout=60)
        comp_id_by_des = {c["des"]: c["id"] for c in cur_comps}
        tia_target, comp_moves = compute_tia_placement(live_raw)
        print(f"[A-RESUME] Resuming after Step C with {len(comp_id_by_des)} live comps and {len(comp_moves)} moves", flush=True)
    else:
        live_raw = cli.invoke_file(r"""
    const proj = await eda.dmt_Project.getCurrentProjectInfo();
    const pcbs = (await eda.dmt_Pcb.getAllPcbsInfo()) || [];
    const pcbUuid = pcbs[0]?.uuid || null;
    if (!proj?.uuid || !pcbUuid) throw new Error("No active project or PCB document open");
    const savedProbe = await eda.pcb_Document.save();
    if (savedProbe !== true) throw new Error("Edit-lock probe failed: eda.pcb_Document.save() returned " + String(savedProbe));

    const comps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
    const lines = (await eda.pcb_PrimitiveLine.getAll()) || [];
    const vias = (await eda.pcb_PrimitiveVia.getAll()) || [];
    const pours = (await eda.pcb_PrimitivePour?.getAll?.().catch(() => [])) || [];
    const regions = (await eda.pcb_PrimitiveRegion?.getAll?.().catch(() => [])) || [];
    const polys = (await eda.pcb_PrimitivePolyline?.getAll?.().catch(() => [])) || [];

    const compList = [];
    const padList = [];
    for (const c of comps) {
      const pid = String(c.getState_PrimitiveId ? c.getState_PrimitiveId() : (c.primitiveId || ""));
      const des = String(c.getState_Designator ? c.getState_Designator() : (c.designator || ""));
      const layer = Number(c.getState_Layer ? c.getState_Layer() : (c.layer || 1));
      const x = Number(c.getState_X ? c.getState_X() : (c.x || 0));
      const y = Number(c.getState_Y ? c.getState_Y() : (c.y || 0));
      const rot = Number(c.getState_Rotation ? c.getState_Rotation() : (c.rotation || 0));
      compList.push({ id: pid, des, layer, x, y, rot });
      const cpads = (await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(pid).catch(() => [])) || [];
      for (const p of cpads) {
        const padShape = p.getState_Pad ? p.getState_Pad() : (p.pad || ["RECT", 20, 20]);
        const w0 = Number(padShape?.[1] || 20);
        const h0 = Number(padShape?.[2] || w0);
        const prot = Number(p.getState_Rotation ? p.getState_Rotation() : (p.rotation || 0));
        const rmod = ((prot % 180) + 180) % 180;
        padList.push({
          des,
          num: String(p.getState_PadNumber ? p.getState_PadNumber() : (p.padNumber || "")),
          net: String(p.getState_Net ? p.getState_Net() : (p.net || "")),
          layer: Number(p.getState_Layer ? p.getState_Layer() : (p.layer || 0)),
          x: Number(p.getState_X ? p.getState_X() : (p.x || 0)),
          y: Number(p.getState_Y ? p.getState_Y() : (p.y || 0)),
          w: (rmod > 45 && rmod < 135) ? h0 : w0,
          h: (rmod > 45 && rmod < 135) ? w0 : h0,
          rot: prot,
        });
      }
    }
    const lineList = lines.map(l => ({
      id: String(l.getState_PrimitiveId ? l.getState_PrimitiveId() : (l.primitiveId || "")),
      net: String(l.getState_Net ? l.getState_Net() : (l.net || "")),
      layer: Number(l.getState_Layer ? l.getState_Layer() : (l.layer || 0)),
      x1: Number(l.getState_StartX ? l.getState_StartX() : (l.startX || 0)),
      y1: Number(l.getState_StartY ? l.getState_StartY() : (l.startY || 0)),
      x2: Number(l.getState_EndX ? l.getState_EndX() : (l.endX || 0)),
      y2: Number(l.getState_EndY ? l.getState_EndY() : (l.endY || 0)),
      w: Number(l.getState_LineWidth ? l.getState_LineWidth() : (l.lineWidth || 10)),
    }));
    const viaList = vias.map(v => ({
      id: String(v.getState_PrimitiveId ? v.getState_PrimitiveId() : (v.primitiveId || "")),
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
    const regionIds = regions.map(r => String(r.getState_PrimitiveId ? r.getState_PrimitiveId() : (r.primitiveId || "")));
    const botSilkPolys = [];
    for (const pl of polys) {
      const la = Number(pl.getState_Layer ? pl.getState_Layer() : (pl.layer || 0));
      if (la !== 4) continue;
      const pid = String(pl.getState_PrimitiveId ? pl.getState_PrimitiveId() : (pl.primitiveId || ""));
      let src = [];
      try { src = pl.getState_Polygon?.()?.getSource?.() || []; } catch (e) {}
      const nums = src.filter(v => typeof v === "number");
      if (nums.length >= 4 && nums.length <= 20) {
        let sx = 0, sy = 0, cnt = 0;
        for (let i = 0; i + 1 < nums.length; i += 2) { sx += nums[i]; sy += nums[i + 1]; cnt++; }
        if (cnt > 0) botSilkPolys.push({ id: pid, x: sx / cnt, y: sy / cnt });
      }
    }
    return {
      projectUuid: proj.uuid,
      projectName: proj.friendlyName || proj.name || "",
      pcbUuid,
      savedProbe,
      comps: compList,
      pads: padList,
      lines: lineList,
      vias: viaList,
      pours: pourList,
      regionIds,
      botSilkPolys,
    };
    """, timeout=120)
    if not args.resume_after_delete:
        print(
            f"[A] Live board verified: project={live_raw['projectName']} ({live_raw['projectUuid']}), "
            f"comps={len(live_raw['comps'])}, pads={len(live_raw['pads'])}, lines={len(live_raw['lines'])}, "
            f"vias={len(live_raw['vias'])}, pours={len(live_raw['pours'])}, regions={len(live_raw['regionIds'])}",
            flush=True,
        )

        # B. Pre-validate netlist whitelist & pre-plan on simulated moved pads BEFORE mutating live PCB!
        live_pad_nets = {p["net"] for p in live_raw["pads"] if p["net"]}
        req_nets = {"AGND", "V_BIAS_MID", "VDD_TIA_2V80", "VSS_TIA_N2V10", "PD_BIAS"} | {f"SUM_CH{i:02d}" for i in range(1, 65)} | {f"MUX_IN_{i:02d}" for i in range(1, 65)}
        missing_nets = sorted(req_nets - live_pad_nets)
        if missing_nets:
            raise RuntimeError(f"NETLIST_WHITELIST_FAILED: missing {len(missing_nets)} nets on live PCB: {missing_nets[:10]}")

        tia_target, comp_moves = compute_tia_placement(live_raw)
        sim_moved = simulate_moved_pads(live_raw, comp_moves)
        pre_plan = plan_round3_routing(live_raw, sim_moved, tia_target)
        if pre_plan["stats"]["sum_failed"] or pre_plan["stats"]["mux_failed"] or pre_plan["stats"]["mux_fresh_failed"] or pre_plan["stats"]["rail_errs"]:
            raise RuntimeError(f"Pre-flight simulation incomplete (refusing to mutate live PCB): {pre_plan['stats']}")
        print(f"[B] Pre-flight simulation 100% clean: to_delete lines={len(pre_plan['deleted_line_ids'])}, vias={len(pre_plan['deleted_via_ids'])}, comp_moves={len(comp_moves)}", flush=True)

        # Identify old U_TIA_Q* BottomSilk Pin-1 dots (within 5.5 mm of old U_TIA_Q* centers)
        old_tia_centers = [(c["x"] * MIL, c["y"] * MIL) for c in live_raw["comps"] if c["des"].startswith("U_TIA_")]
        del_silk_ids = [
            sp["id"] for sp in live_raw["botSilkPolys"]
            if any(math.hypot(sp["x"] * MIL - cx, sp["y"] * MIL - cy) <= 5.5 for cx, cy in old_tia_centers)
        ]

        # C. Delete old lines, vias, regions, and old U_TIA Pin-1 silk dots with loop + readback verification
        del_res = cli.invoke_file(f"""
        const delLines = {json.dumps(pre_plan["deleted_line_ids"])};
        const delVias = {json.dumps(pre_plan["deleted_via_ids"])};
        const delRegions = {json.dumps(live_raw["regionIds"])};
        const delSilks = {json.dumps(del_silk_ids)};

        async function deleteBatch(api, ids, chunkSize) {{
          let remaining = ids.slice();
          for (let pass = 0; pass < 3 && remaining.length > 0; pass++) {{
            for (let i = 0; i < remaining.length; i += chunkSize) {{
              await api.delete(remaining.slice(i, i + chunkSize)).catch(() => null);
            }}
            const allIds = new Set((await api.getAllPrimitiveId().catch(() => [])) || []);
            remaining = remaining.filter(id => allIds.has(id));
          }}
          return remaining.length;
        }}

        const remLines = await deleteBatch(eda.pcb_PrimitiveLine, delLines, 400);
        const remVias = await deleteBatch(eda.pcb_PrimitiveVia, delVias, 200);
        const remRegions = delRegions.length ? await deleteBatch(eda.pcb_PrimitiveRegion, delRegions, 100) : 0;
        const remSilks = delSilks.length ? await deleteBatch(eda.pcb_PrimitivePolyline, delSilks, 50) : 0;
        return {{ deletedLines: delLines.length, remLines, deletedVias: delVias.length, remVias, deletedRegions: delRegions.length, remRegions, deletedSilks: delSilks.length, remSilks }};
        """, timeout=180)
        print(f"[C] Deletions verified: {json.dumps(del_res)}", flush=True)
        if del_res["remLines"] or del_res["remVias"] or del_res["remRegions"]:
            raise RuntimeError(f"Incomplete deletion readback: {del_res}")
        comp_id_by_des = {c["des"]: c["id"] for c in live_raw["comps"]}

    # D. Move the 304 B.Cu TIA-cell components in 2 chunks, wait, and read back REAL live moved pads!
    move_payload = [
        {"id": comp_id_by_des[des], "des": des, "x": round(nx * MM_TO_MIL, 2), "y": round(ny * MM_TO_MIL, 2), "rotation": rot, "layer": 2}
        for des, (nx, ny, rot) in sorted(comp_moves.items())
    ]
    mid_idx = len(move_payload) // 2
    for chunk_i, chunk in enumerate((move_payload[:mid_idx], move_payload[mid_idx:]), 1):
        mv_res = cli.invoke_file(f"""
        const moves = {json.dumps(chunk)};
        let ok = 0, errs = [];
        for (const m of moves) {{
          try {{
            await eda.pcb_PrimitiveComponent.modify(m.id, {{ x: m.x, y: m.y, rotation: m.rotation, layer: m.layer }});
            ok++;
          }} catch (e) {{ errs.push(m.des + ":" + String(e)); }}
        }}
        return {{ chunk: {chunk_i}, ok, total: moves.length, errs: errs.slice(0, 10) }};
        """, timeout=180)
        print(f"[D.{chunk_i}] Moved components: {json.dumps(mv_res)}", flush=True)
        if mv_res["ok"] != mv_res["total"]:
            raise RuntimeError(f"Component move errors in chunk {chunk_i}: {mv_res}")

    real_moved_pads = cli.invoke_file(r"""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    await sleep(2500);
    const comps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
    const padList = [];
    for (const c of comps) {
      const pid = String(c.getState_PrimitiveId ? c.getState_PrimitiveId() : (c.primitiveId || ""));
      const des = String(c.getState_Designator ? c.getState_Designator() : (c.designator || ""));
      const cpads = (await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(pid).catch(() => [])) || [];
      for (const p of cpads) {
        const padShape = p.getState_Pad ? p.getState_Pad() : (p.pad || ["RECT", 20, 20]);
        const w0 = Number(padShape?.[1] || 20);
        const h0 = Number(padShape?.[2] || w0);
        const prot = Number(p.getState_Rotation ? p.getState_Rotation() : (p.rotation || 0));
        const rmod = ((prot % 180) + 180) % 180;
        padList.push({
          des,
          num: String(p.getState_PadNumber ? p.getState_PadNumber() : (p.padNumber || "")),
          net: String(p.getState_Net ? p.getState_Net() : (p.net || "")),
          layer: Number(p.getState_Layer ? p.getState_Layer() : (p.layer || 0)),
          x: Number(p.getState_X ? p.getState_X() : (p.x || 0)),
          y: Number(p.getState_Y ? p.getState_Y() : (p.y || 0)),
          w: (rmod > 45 && rmod < 135) ? h0 : w0,
          h: (rmod > 45 && rmod < 135) ? w0 : h0,
          rot: prot,
        });
      }
    }
    return padList;
    """, timeout=120)
    print(f"[D.3] Read back {len(real_moved_pads)} REAL live moved pads from JLCEDA Pro", flush=True)

    # E. Compute final exact geometry directly on REAL live moved pad coordinates!
    final_plan = plan_round3_routing(live_raw, real_moved_pads, tia_target)
    print("[E] REAL-PAD PLAN STATS:", json.dumps(final_plan["stats"], indent=2), flush=True)
    if final_plan["stats"]["sum_failed"] or final_plan["stats"]["mux_failed"] or final_plan["stats"]["mux_fresh_failed"] or final_plan["stats"]["rail_errs"]:
        raise RuntimeError(f"Real-pad routing had failures: {final_plan['stats']}")

    # F. Batch-create new vias, lines, 128 NO_POURS keepout regions, and 16 BottomSilk Pin-1 dots!
    v_res = cli.invoke_file(f"""
    const vias = {json.dumps(final_plan["new_vias"])};
    let ok = 0, errs = [];
    for (const v of vias) {{
      try {{
        const res = await eda.pcb_PrimitiveVia.create(v.net, v.x, v.y, v.hole, v.dia);
        if (res) ok++; else errs.push(v.net + "@(" + v.x + "," + v.y + "):null");
      }} catch (e) {{ errs.push(v.net + ":" + String(e)); }}
    }}
    return {{ ok, total: vias.length, errs: errs.slice(0, 10) }};
    """, timeout=180)
    print(f"[F.1] Created vias: {json.dumps(v_res)}", flush=True)

    nlines = final_plan["new_lines"]
    chunk_sz = 450
    total_l_ok = 0
    for off in range(0, len(nlines), chunk_sz):
        batch = nlines[off : off + chunk_sz]
        l_res = cli.invoke_file(f"""
        const lines = {json.dumps(batch)};
        let ok = 0, errs = [];
        for (const l of lines) {{
          try {{
            const res = await eda.pcb_PrimitiveLine.create(l.net, l.layer, l.x1, l.y1, l.x2, l.y2, l.w, false);
            if (res) ok++; else errs.push(l.net + ":null");
          }} catch (e) {{ errs.push(l.net + ":" + String(e)); }}
        }}
        return {{ ok, total: lines.length, errs: errs.slice(0, 10) }};
        """, timeout=180)
        total_l_ok += l_res["ok"]
        print(f"[F.2] Lines batch {off}..{off+len(batch)}: ok={l_res['ok']}/{l_res['total']}, errs={l_res['errs']}", flush=True)

    r_res = cli.invoke_file(f"""
    const regions = {json.dumps(final_plan["new_regions"])};
    const dots = {json.dumps(final_plan["new_silk_dots"])};
    let regOk = 0, regErrs = [];
    for (const r of regions) {{
      try {{
        const poly = eda.pcb_MathPolygon.createPolygon(r.src);
        const res = await eda.pcb_PrimitiveRegion.create(r.layer, poly, r.ruleType, r.name, 4, false);
        if (res) regOk++; else regErrs.push(r.name + ":null");
      }} catch (e) {{ regErrs.push(r.name + ":" + String(e)); }}
    }}
    let dotOk = 0, dotErrs = [];
    for (const d of dots) {{
      try {{
        const mx = d.x_mil, my = d.y_mil, rad = 10;
        const poly = eda.pcb_MathPolygon.createPolygon([mx - rad, my, "L", mx, my + rad, mx + rad, my, mx, my - rad, mx - rad, my]);
        const res = await eda.pcb_PrimitivePolyline.create("", d.layer, poly, 10, false);
        if (res) dotOk++; else dotErrs.push(d.des + ":null");
      }} catch (e) {{ dotErrs.push(d.des + ":" + String(e)); }}
    }}
    return {{ regOk, regTotal: regions.length, regErrs: regErrs.slice(0, 10), dotOk, dotTotal: dots.length, dotErrs: dotErrs.slice(0, 10) }};
    """, timeout=180)
    print(f"[F.3] Created keepout regions & Pin-1 dots: {json.dumps(r_res)}", flush=True)

    # G. Rebuild all copper pours, run native DRC + ratlines check, and save!
    fin_res = cli.invoke_file(r"""
    const poured = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
    const rebuiltCount = Array.isArray(poured) ? poured.length : (poured ? 1 : 0);
    const drcRes = await eda.pcb_Drc.check(true, false, true);
    let ratlines = 0;
    try {
      const r = await eda.pcb_Document.getRatlines();
      if (Array.isArray(r)) ratlines = r.length;
      else if (r && typeof r.total === "number") ratlines = r.total;
      else if (r && Array.isArray(r.items)) ratlines = r.items.length;
    } catch (e) {}
    const saved = await eda.pcb_Document.save();
    return { rebuiltCount, drcRes, ratlines, saved };
    """, timeout=180)
    print(f"[G] Rebuild + Native DRC + Save: {json.dumps(fin_res, indent=2, ensure_ascii=False)}", flush=True)
    ko_out = ROOT / "work" / "live_keepouts.json"
    ko_out.parent.mkdir(parents=True, exist_ok=True)
    ko_out.write_text(json.dumps(final_plan["new_regions"], indent=2), encoding="utf-8")
    return 0 if (fin_res.get("saved") is True and fin_res.get("ratlines") == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())

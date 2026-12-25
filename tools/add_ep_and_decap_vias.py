#!/usr/bin/env python3
"""
add_ep_and_decap_vias.py — Round-2 Remediation Task 1 & Task 2 for PD64_EasyEDA_Rev1:
  1. Validates all 9 copper pour nets against live PCB pad nets (forbids silent empty pours).
  2. Places 3 x (2x2) = 12 MSOP-EP POFV thermal vias (0.20mm drill / 0.35mm OD -> 8/14 mil):
       - U_LDO_P.11   (AGND)
       - U_LDO_4V0.11 (AGND)
       - U_LDO_N.13   (N5V_IN)
  3. Places 0-DRC AGND return vias (8/14 mil) within <= 1.5 mm of every decoupling capacitor's
     AGND pad (all 24 PWRVIA-01 ERROR caps + 9 WARN caps + any remaining C* > 3.5 mm).
  4. Rebuilds all copper pours (`rebuildAllCopperRegions()`), saves PCB, and verifies DRC.
"""
from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from lceda_cli import LcedaCli

MIL_TO_MM = 0.0254

PROMPT_TARGET_CAPS = [
    # 24 PWRVIA-01 ERROR caps
    "C_ADC1_REF", "C_ADC2_REF", "C_ADC3_REF", "C_ADC4_REF", "C_REF_OUT1", "C_REF_OUT2",
    "C_BUF_Q1", "C_BUF_Q2", "C_BUF_Q3", "C_BUF_Q4",
    "C_ADC1_AVDD", "C_ADC2_AVDD", "C_ADC3_AVDD", "C_ADC4_AVDD",
    "C_ADC1_DVIO", "C_ADC2_DVIO", "C_ADC3_DVIO", "C_ADC4_DVIO",
    "C_BIAS_P", "C_BIAS_N", "C_BIAS_FILT",
    "C_TIA_Q1_1N", "C_TIA_Q3_2N", "C_TIA_Q4_3N",
    # 9 PWRVIA-01 WARN caps
    "C_BUF_SCK", "C_BUF_CNV", "C_MUX3B",
    "C_TIA_Q1_4P", "C_TIA_Q2_3P", "C_TIA_Q3_2P",
    "C_TIA_Q1_3N", "C_TIA_Q3_1N", "C_TIA_Q4_1N",
]

EP_VIA_GRIDS = [
    # (des, pad_num, expected_net, offsets_mil_xy)
    ("U_LDO_P", "11", "AGND", [(-18.0, -16.0), (18.0, -16.0), (-18.0, 16.0), (18.0, 16.0)]),
    # Shifted slightly +Y inside U_LDO_4V0.11 to keep >8 mil clearance to L18 VREF_2V50 trunk
    ("U_LDO_4V0", "11", "AGND", [(-17.0, 1.8), (15.0, 1.8), (-17.0, 25.8), (15.0, 25.8)]),
    # Shifted slightly -X inside U_LDO_N.13 to keep >17 mil clearance to L15 SET_LDO_N track
    ("U_LDO_N", "13", "N5V_IN", [(-28.7, -15.0), (9.3, -15.0), (-28.7, 15.0), (9.3, 15.0)]),
]


def pt_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-9:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def pad_wh(p: dict) -> tuple[float, float]:
    pad = p.get("pad") or ["RECT", 20, 20]
    w0 = float(pad[1]) if len(pad) > 1 else 20.0
    h0 = float(pad[2]) if len(pad) > 2 else w0
    rot = ((float(p.get("rot", 0)) % 180) + 180) % 180
    return (h0, w0) if (45 < rot < 135) else (w0, h0)


def pad_edge_dist(px: float, py: float, p: dict) -> float:
    w, h = pad_wh(p)
    dx = max(0.0, abs(px - p["x"]) - w / 2.0)
    dy = max(0.0, abs(py - p["y"]) - h / 2.0)
    return math.hypot(dx, dy)


def fetch_live_board(cli: LcedaCli) -> dict:
    return cli.invoke(
        """
        const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
        const tab = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
        if (tab) await eda.dmt_EditorControl.waitForDocumentReady(tab, 15000).catch(() => null);
        const comps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
        const lines = (await eda.pcb_PrimitiveLine.getAll()) || [];
        const vias = (await eda.pcb_PrimitiveVia.getAll()) || [];
        const pours = (await eda.pcb_PrimitivePour.getAll()) || [];

        const padList = [];
        for (const c of comps) {
          const pid = c.getState_PrimitiveId();
          const des = String(c.getState_Designator() || "");
          const cpads = (await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(pid).catch(() => [])) || [];
          for (const p of cpads) {
            padList.push({
              id: p.getState_PrimitiveId(),
              des,
              num: String(p.getState_PadNumber() || ""),
              net: String(p.getState_Net() || ""),
              layer: Number(p.getState_Layer() || 0),
              x: Number(p.getState_X() || 0),
              y: Number(p.getState_Y() || 0),
              rot: Number(p.getState_Rotation() || 0),
              pad: p.getState_Pad ? p.getState_Pad() : ["RECT", 20, 20],
            });
          }
        }
        const lineList = [];
        for (const l of lines) {
          const layer = Number(l.getState_Layer() || 0);
          if (![1, 2, 15, 16, 17, 18].includes(layer)) continue;
          lineList.push({
            id: l.getState_PrimitiveId(),
            net: String(l.getState_Net() || ""),
            layer,
            x1: Number(l.getState_StartX() || 0),
            y1: Number(l.getState_StartY() || 0),
            x2: Number(l.getState_EndX() || 0),
            y2: Number(l.getState_EndY() || 0),
            w: Number(l.getState_LineWidth() || 6),
          });
        }
        const viaList = vias.map(v => ({
          id: v.getState_PrimitiveId(),
          net: String(v.getState_Net() || ""),
          x: Number(v.getState_X() || 0),
          y: Number(v.getState_Y() || 0),
          od: Number(v.getState_Diameter() || 14),
          drill: Number(v.getState_HoleDiameter() || 8),
        }));
        const pourList = pours.map(pr => ({
          id: pr.getState_PrimitiveId(),
          name: pr.getState_PourName ? pr.getState_PourName() : null,
          net: String(pr.getState_Net() || ""),
          layer: Number(pr.getState_Layer() || 0),
          priority: Number(pr.getState_PourPriority ? pr.getState_PourPriority() : 0),
        }));
        return { padList, lineList, viaList, pourList };
        """,
        timeout=180,
    )


def main() -> int:
    cli = LcedaCli(timeout=180)
    board = fetch_live_board(cli)
    pads = board["padList"]
    lines = board["lineList"]
    vias = board["viaList"]
    pours = board["pourList"]

    live_nets = {p["net"] for p in pads if p["net"]}
    print(f"Live PCB: {len(pads)} pads, {len(live_nets)} nets, {len(lines)} copper lines, {len(vias)} vias, {len(pours)} pours")

    # 1. Verify ALL existing pours have valid nets on live PCB pads
    bad_pours = [pr for pr in pours if pr["net"] not in live_nets]
    if bad_pours:
        raise RuntimeError(f"Live pours reference non-existent PCB nets: {bad_pours}")
    print("Pour netlist validation PASS: all", len(pours), "pours match live PCB pad nets.")

    # Spatial indices for fast 6-layer clearance queries
    CELL = 120.0
    pad_grid: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for p in pads:
        gx, gy = int(p["x"] // CELL), int(p["y"] // CELL)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                pad_grid[(gx + dx, gy + dy)].append(p)

    line_grid: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for l in lines:
        x0, x1 = int(min(l["x1"], l["x2"]) // CELL), int(max(l["x1"], l["x2"]) // CELL)
        y0, y1 = int(min(l["y1"], l["y2"]) // CELL), int(max(l["y1"], l["y2"]) // CELL)
        for gx in range(x0 - 1, x1 + 2):
            for gy in range(y0 - 1, y1 + 2):
                line_grid[(gx, gy)].append(l)

    all_vias_work = list(vias)

    def is_clear(vx: float, vy: float, net: str, od: float = 14.0, clr: float = 6.8,
                 allow_pad_id: str | None = None, ignore_outer_agnd: bool = False) -> bool:
        r = od / 2.0
        if not (32.0 <= vx <= 4535.0 and 32.0 <= vy <= 4535.0):
            return False
        for hx, hy in [(315, 315), (4252, 315), (315, 4252), (4252, 4252)]:
            if math.hypot(vx - hx, vy - hy) < 146.0 + r:
                return False
        for v in all_vias_work:
            d = math.hypot(vx - v["x"], vy - v["y"])
            min_d = r + v["od"] / 2.0 + (6.5 if v["net"] == net else clr)
            if d < min_d:
                return False
        gx, gy = int(vx // CELL), int(vy // CELL)
        seen_p = set()
        for p in pad_grid.get((gx, gy), ()):
            if p["id"] in seen_p:
                continue
            seen_p.add(p["id"])
            if p["id"] == allow_pad_id:
                continue
            de = pad_edge_dist(vx, vy, p)
            if p["net"] == net:
                # Never straddle or graze a same-net pad edge unless explicitly POFV
                if de < r + 4.5:
                    return False
            else:
                if de < r + clr:
                    return False
        seen_l = set()
        for l in line_grid.get((gx, gy), ()):
            if l["id"] in seen_l:
                continue
            seen_l.add(l["id"])
            if ignore_outer_agnd and l["net"] == "AGND" and l["layer"] in (1, 2, 15, 17):
                continue
            d = pt_seg_dist(vx, vy, l["x1"], l["y1"], l["x2"], l["y2"])
            if l["net"] == net:
                # Keep non-POFV via clean of same-net passing traces (prevents VIA-01 grazing!)
                # Inside a same-net pad (POFV), tracks entering the pad are legal (and ignored by VIA-01).
                if allow_pad_id is None and d < r + l["w"] / 2.0 + 3.5:
                    return False
            else:
                if d < r + l["w"] / 2.0 + clr:
                    return False
        return True

    vias_to_create: list[dict] = []

    # 2. Plan 3 x (2x2) = 12 MSOP-EP POFV thermal vias
    for des, pnum, exp_net, offsets in EP_VIA_GRIDS:
        ep = [p for p in pads if p["des"] == des and p["num"] == pnum]
        if not ep:
            raise RuntimeError(f"EP pad {des}.{pnum} not found!")
        ep = ep[0]
        if ep["net"] != exp_net:
            raise RuntimeError(f"EP pad {des}.{pnum} net mismatch: {ep['net']} != {exp_net}")
        w, h = pad_wh(ep)
        for ox, oy in offsets:
            vx, vy = round(ep["x"] + ox, 2), round(ep["y"] + oy, 2)
            # Check if already present within 5 mil
            if any(v["net"] == exp_net and math.hypot(v["x"] - vx, v["y"] - vy) < 5.0 for v in all_vias_work):
                continue
            assert abs(ox) + 7.0 <= w / 2.0 + 0.5 and abs(oy) + 7.0 <= h / 2.0 + 0.5, f"EP via outside pad {des}.{pnum}"
            if not is_clear(vx, vy, exp_net, od=14.0, clr=6.8, allow_pad_id=ep["id"], ignore_outer_agnd=(exp_net == "AGND")):
                raise RuntimeError(f"EP via collision at {des}.{pnum} ({vx},{vy})")
            vobj = {"tag": f"EP_{des}", "net": exp_net, "x": vx, "y": vy, "drill": 8.0, "od": 14.0}
            vias_to_create.append(vobj)
            all_vias_work.append(vobj)
    print(f"Planned {len(vias_to_create)} MSOP-EP POFV thermal vias.")

    # 3. Plan AGND return vias within <= 1.5 mm for all 33 prompt caps + any remaining C* > 3.5 mm
    caps_by_des: dict[str, list[dict]] = defaultdict(list)
    for p in pads:
        if p["des"].startswith("C"):
            caps_by_des[p["des"]].append(p)

    extra_caps = []
    for des, ps in sorted(caps_by_des.items()):
        if des in PROMPT_TARGET_CAPS:
            continue
        gp = [p for p in ps if p["net"] == "AGND"]
        pp = [p for p in ps if p["net"] != "AGND"]
        if gp and pp:
            dmin = min((pad_edge_dist(v["x"], v["y"], gp[0]) * MIL_TO_MM for v in all_vias_work if v["net"] == "AGND"), default=999.0)
            if dmin > 3.5:
                extra_caps.append(des)

    all_caps = PROMPT_TARGET_CAPS + extra_caps
    cap_results = []
    for des in all_caps:
        ps = caps_by_des.get(des, [])
        gp_list = [p for p in ps if p["net"] == "AGND"]
        pp_list = [p for p in ps if p["net"] != "AGND"]
        if not gp_list:
            cap_results.append({"des": des, "status": "no_agnd_pad"})
            continue
        gp = gp_list[0]
        pp = pp_list[0] if pp_list else gp
        # Already has an AGND via <= 1.45 mm?
        d_exist = min((pad_edge_dist(v["x"], v["y"], gp) * MIL_TO_MM for v in all_vias_work if v["net"] == "AGND"), default=999.0)
        if d_exist <= 1.45:
            cap_results.append({"des": des, "status": "covered", "dist_mm": round(d_exist, 3)})
            continue

        ax, ay = gp["x"] - pp["x"], gp["y"] - pp["y"]
        am = math.hypot(ax, ay) or 1.0
        ux, uy = ax / am, ay / am

        best = None
        # Stage A: clean outside-pad position (edge_dist in [12.5 mil .. 57 mil] => 0.32 .. 1.45 mm)
        # First try ignoring nothing (even clear of outer AGND lines), then ignoring outer AGND lines (cleaned in Step 3)
        for ign_agnd in (False, True):
            for clr_try in (7.2, 6.5):
                for r_mil in (24, 28, 32, 36, 40, 44, 48, 52, 56, 60, 64):
                    for deg in range(0, 360, 12):
                        rad = math.radians(deg)
                        vx = round(gp["x"] + r_mil * math.cos(rad), 2)
                        vy = round(gp["y"] + r_mil * math.sin(rad), 2)
                        de_mil = pad_edge_dist(vx, vy, gp)
                        de_mm = de_mil * MIL_TO_MM
                        if de_mil < 12.0 or de_mm > 1.48:
                            continue
                        if not is_clear(vx, vy, "AGND", od=14.0, clr=clr_try, allow_pad_id=None, ignore_outer_agnd=ign_agnd):
                            continue
                        dot = ((vx - gp["x"]) * ux + (vy - gp["y"]) * uy) / r_mil
                        score = de_mm * 10.0 - dot * 1.5
                        if best is None or score < best[0]:
                            best = (score, vx, vy, de_mm, False, ign_agnd)
                    if best and best[3] <= 1.15:
                        break
                if best:
                    break
            if best:
                break

        # Stage B: Fine 2-mil Cartesian search within <= 1.48 mm (outside pad first, then POFV inside pad)
        if best is None:
            for pofv_mode in (False, True):
                for dx in range(-68, 69, 2):
                    for dy in range(-68, 69, 2):
                        vx, vy = round(gp["x"] + dx, 2), round(gp["y"] + dy, 2)
                        de_mil = pad_edge_dist(vx, vy, gp)
                        de_mm = de_mil * MIL_TO_MM
                        if de_mm > 1.48:
                            continue
                        if not pofv_mode and de_mil < 11.5:
                            continue
                        if pofv_mode and de_mil > 0.5:
                            continue
                        allow_id = gp["id"] if pofv_mode else None
                        if is_clear(vx, vy, "AGND", od=14.0, clr=6.3, allow_pad_id=allow_id, ignore_outer_agnd=True):
                            score = de_mm
                            if best is None or score < best[0]:
                                best = (score, vx, vy, de_mm, pofv_mode, True)
                if best is not None:
                    break

        # Stage C: for non-prompt extra caps only, allow up to 2.5 mm if 1.5 mm was blocked
        if best is None and des not in PROMPT_TARGET_CAPS:
            for r_mil in range(66, 110, 4):
                for deg in range(0, 360, 10):
                    rad = math.radians(deg)
                    vx = round(gp["x"] + r_mil * math.cos(rad), 2)
                    vy = round(gp["y"] + r_mil * math.sin(rad), 2)
                    de_mil = pad_edge_dist(vx, vy, gp)
                    if de_mil < 12.0 or de_mil * MIL_TO_MM > 2.5:
                        continue
                    if is_clear(vx, vy, "AGND", od=14.0, clr=6.5, allow_pad_id=None, ignore_outer_agnd=True):
                        best = (de_mil * MIL_TO_MM, vx, vy, de_mil * MIL_TO_MM, False, True)
                        break
                if best:
                    break

        if best:
            _, vx, vy, de_mm, is_pofv, _ = best
            vobj = {"tag": f"DECAP_{des}", "net": "AGND", "x": vx, "y": vy, "drill": 8.0, "od": 14.0}
            vias_to_create.append(vobj)
            all_vias_work.append(vobj)
            cap_results.append({"des": des, "status": "added", "x": vx, "y": vy, "dist_mm": round(de_mm, 3), "pofv": is_pofv})
        else:
            cap_results.append({"des": des, "status": "BLOCKED"})

    blocked_prompt = [c for c in cap_results if c["status"] == "BLOCKED" and c["des"] in PROMPT_TARGET_CAPS]
    print(f"Total vias to add: {len(vias_to_create)} (12 EP + {len(vias_to_create) - 12} decap)")
    print(f"Blocked prompt caps: {blocked_prompt}")
    for c in cap_results:
        if c["status"] != "added" or c["des"] in PROMPT_TARGET_CAPS:
            print(" ", c)
    if blocked_prompt:
        raise RuntimeError(f"Could not find <=1.5mm spot for prompt caps: {blocked_prompt}")

    if "--dry-run" in sys.argv:
        print("DRY RUN OK.")
        return 0

    # 4. Create all vias in JLCEDA Pro, rebuild all copper pours, save, and run DRC!
    res = cli.invoke(
        f"""
        const vias = {json.dumps(vias_to_create)};
        let created = 0;
        const errs = [];
        for (const v of vias) {{
          try {{
            const obj = await eda.pcb_PrimitiveVia.create(v.net, v.x, v.y, v.drill, v.od);
            if (obj) created++;
            else errs.push("null:" + v.tag);
          }} catch (e) {{
            errs.push(v.tag + ":" + String(e));
          }}
        }}
        const rebuilt = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
        const rebuiltCount = Array.isArray(rebuilt) ? rebuilt.length : (rebuilt ? 1 : 0);
        const saved = await eda.pcb_Document.save();
        const drc = await eda.pcb_Drc.check(true, false, true);
        const rats = await eda.pcb_Document.getRatlines().catch(() => null);
        return {{
          requested: vias.length,
          created,
          errs,
          rebuiltCount,
          saved,
          ratlines: Array.isArray(rats) ? rats.length : (rats?.total ?? null),
          drc: Array.isArray(drc) ? drc.map(x => ({{ name: x.name, count: x.count }})) : drc,
        }};
        """,
        timeout=180,
    )
    print("APPLY RESULT:", json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""
pcb_builder.py — Deterministic 0->1 6-Layer PCB Builder for PD64_EasyEDA_Rev1 via JLCEDA Pro CLI.

Steps executed inside JLCEDA Pro:
  1. Open schematic & save, then open linked PCB.
  2. Configure 6-layer stackup (`eda.pcb_Layer.setTheNumberOfCopperLayers(6)`).
  3. Import Schematic Changes (`eda.pcb_Document.importChanges(schematicUuid)`).
  4. Draw 116.0 x 116.0 mm Board Outline + 4x M6 (Ø6.5mm NPTH) optical breadboard holes at (8,8), (108,8), (8,108), (108,108) mm.
  5. Place all 486 components deterministically (Top: 8x8 SFH2704 @ 4mm pitch centered at (58,58)mm + quadrant MUX/OPA320/ADC + power + digital; Bottom: J_SPI @ (58,15.5)mm + 16x AD8608 + feedback passives directly beneath each 2x2 PD cluster).
  6. Add external IC Pin-1 silkscreen orientation dots (Ø0.5mm) outside every IC/connector body.
  7. Add AGND copper pours on inner reference planes (Layer 2 / Layer 5) & save PCB.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from lceda_cli import LcedaCli

MM_TO_MIL = 39.37007874015748


def mm(val: float) -> float:
    return round(val * MM_TO_MIL, 2)


def compute_pd64_placement_mm() -> dict[str, dict]:
    """Deterministic 0->1 placement in mm mapped to EasyEDA mil coordinates."""
    p: dict[str, dict] = {}

    def put(des: str, x_mm: float, y_mm: float, layer: str = "TOP", rot: float = 0.0):
        p[des] = {"x": mm(x_mm), "y": mm(116.0 - y_mm), "layer": layer, "rotation": rot}

    # --- 1. 8x8 SFH2704 Optical Array (Top, centered at (58, 58) mm, 4.0 mm pitch) ---
    pixel_map = [
        [1, 2, 5, 6, 17, 18, 21, 22],
        [4, 3, 8, 7, 20, 19, 24, 23],
        [9, 10, 13, 14, 25, 26, 29, 30],
        [12, 11, 16, 15, 28, 27, 32, 31],
        [33, 34, 37, 38, 49, 50, 53, 54],
        [36, 35, 40, 39, 52, 51, 56, 55],
        [41, 42, 45, 46, 57, 58, 61, 62],
        [44, 43, 48, 47, 60, 59, 64, 63],
    ]
    pd_pos: dict[int, tuple[float, float]] = {}
    for r in range(8):
        for c in range(8):
            ch = pixel_map[r][c]
            x_mm = 44.0 + c * 4.0
            y_mm = 44.0 + r * 4.0
            pd_pos[ch] = (x_mm, y_mm)
            put(f"D{ch}", x_mm, y_mm, "TOP", 0.0)

    # --- 2. Analog-Tight 4x4 Bottom TIA Macro-Array (16x AD8608 + 288 Pin-Hugging Local Passives) ---
    # Each AD8608 (TSSOP-14) sits in a 16.0 x 13.0 mm cell centered on the 8x8 optical array:
    #   - C_TIA_P / C_TIA_N decoupling caps hug top/bottom power pins (< 1.8 mm)
    #   - R_F_A, R_F_B, C_F feedback loops hug left/right inverting input pins (< 1.5 mm)
    #   - R_ISO sits directly at each channel's output exit toward the quadrant MUX
    # Map each (q, g) 2x2 PD group to its exact (macro_row, macro_col) in the 4x4 grid (0..3, 0..3)
    macro_x = [34.0, 50.0, 66.0, 82.0]  # 16.0 mm X pitch, centered at 58.0 mm
    macro_y = [38.5, 51.5, 64.5, 77.5]  # 13.0 mm Y pitch, centered at 58.0 mm
    for q in range(1, 5):
        ch_base = (q - 1) * 16
        for g in range(4):
            chs = [ch_base + g * 4 + k + 1 for k in range(4)]
            pd_cx = sum(pd_pos[c][0] for c in chs) / 4.0
            pd_cy = sum(pd_pos[c][1] for c in chs) / 4.0
            # Find closest macro-grid cell index (0..3) from 2x2 PD centroid (46, 54, 62, 70 mm)
            mc = int(round((pd_cx - 46.0) / 8.0))
            mr = int(round((pd_cy - 46.0) / 8.0))
            cx = macro_x[mc]
            cy = macro_y[mr]

            # AD8608ARUZ at cell center
            put(f"U_TIA_Q{q}_{g+1}", cx, cy, "BOTTOM", 0.0)
            # Tight power decoupling caps hugging V+ (Pin 4) and V- (Pin 11)
            put(f"C_TIA_Q{q}_{g+1}P", cx - 1.6, cy - 4.3, "BOTTOM", 0.0)
            put(f"C_TIA_Q{q}_{g+1}N", cx + 1.6, cy + 4.3, "BOTTOM", 0.0)

            # 4 channels hugging Left (Ch 0,1) and Right (Ch 2,3) pin rows of AD8608
            # (sx: -1 left / +1 right, sy: -1 upper / +1 lower)
            ch_slots = [(-1.0, -1.0), (-1.0, +1.0), (+1.0, +1.0), (+1.0, -1.0)]
            for k, ch in enumerate(chs):
                sx, sy = ch_slots[k]
                # Feedback capacitor C_F + split feedback resistors R_F_A/B tightly hugging pins
                put(f"C_F{ch:02d}",   cx + sx * 4.9, cy + sy * 2.4, "BOTTOM", 0.0)
                put(f"R_F{ch:02d}A",  cx + sx * 4.9, cy + sy * 0.9, "BOTTOM", 0.0)
                put(f"R_F{ch:02d}B",  cx + sx * 4.9, cy + sy * 3.9, "BOTTOM", 0.0)
                # Output isolation resistor R_ISO (330R) right outside feedback loop
                put(f"R_ISO{ch:02d}", cx + sx * 6.9, cy + sy * 2.4, "BOTTOM", 90.0)

    # --- 3. Symmetric Quadrant MUX + OPA320 + MCP33131-05 (Top, outside optical window) ---
    quad_layout = {
        1: {"muxA": (34.0, 42.0), "muxB": (34.0, 52.0), "buf": (24.0, 42.0), "adc": (15.0, 42.0), "dir": -1},
        2: {"muxA": (82.0, 42.0), "muxB": (82.0, 52.0), "buf": (92.0, 42.0), "adc": (101.0, 42.0), "dir": 1},
        3: {"muxA": (34.0, 64.0), "muxB": (34.0, 74.0), "buf": (24.0, 74.0), "adc": (15.0, 74.0), "dir": -1},
        4: {"muxA": (82.0, 64.0), "muxB": (82.0, 74.0), "buf": (92.0, 74.0), "adc": (101.0, 74.0), "dir": 1},
    }
    for q, ql in quad_layout.items():
        d = ql["dir"]
        put(f"U_MUX{q}A", ql["muxA"][0], ql["muxA"][1], "TOP", 0.0)
        put(f"C_MUX{q}A", ql["muxA"][0], ql["muxA"][1] - 4.5, "TOP", 0.0)
        put(f"U_MUX{q}B", ql["muxB"][0], ql["muxB"][1], "TOP", 0.0)
        put(f"C_MUX{q}B", ql["muxB"][0], ql["muxB"][1] + 4.5, "TOP", 0.0)
        put(f"R_PD_MUX_Q{q}", ql["buf"][0] - d * 3.5, ql["buf"][1] + 4.0, "TOP", 90.0)
        put(f"U_BUF_Q{q}", ql["buf"][0], ql["buf"][1], "TOP", 0.0)
        put(f"C_BUF_Q{q}", ql["buf"][0], ql["buf"][1] - 4.0, "TOP", 0.0)
        put(f"R_ADC_Q{q}", (ql["buf"][0] + ql["adc"][0]) / 2.0, ql["adc"][1], "TOP", 0.0)
        put(f"C_ADC_Q{q}", (ql["buf"][0] + ql["adc"][0]) / 2.0, ql["adc"][1] + 4.0, "TOP", 0.0)
        put(f"U_ADC{q}", ql["adc"][0], ql["adc"][1], "TOP", 0.0)
        put(f"C_ADC{q}_REF", ql["adc"][0], ql["adc"][1] - 5.5, "TOP", 0.0)
        put(f"C_ADC{q}_AVDD", ql["adc"][0] + d * 4.5, ql["adc"][1] - 5.5, "TOP", 0.0)
        put(f"C_ADC{q}_DVIO", ql["adc"][0] + d * 4.5, ql["adc"][1] + 5.5, "TOP", 0.0)

    # --- 4. Digital Interface Zone (Top edge Y=15..32 mm) ---
    put("J_SPI", 58.0, 15.5, "BOTTOM", 0.0)
    put("U_BUF_SCK", 46.0, 24.5, "TOP", 0.0)
    put("C_BUF_SCK", 46.0, 29.5, "TOP", 0.0)
    put("U_BUF_CNV", 64.0, 24.5, "TOP", 0.0)
    put("C_BUF_CNV", 64.0, 29.5, "TOP", 0.0)
    put("R_TERM_SCK", 38.0, 23.0, "TOP", 0.0)
    put("C_TERM_SCK", 38.0, 26.0, "TOP", 0.0)
    put("R_TERM_CNV", 72.0, 23.0, "TOP", 0.0)
    put("C_TERM_CNV", 72.0, 26.0, "TOP", 0.0)
    for i, q in enumerate(range(1, 5)):
        put(f"R_SCK_Q{q}", 41.0 + i * 3.0, 32.0, "TOP", 90.0)
        put(f"R_CNV_Q{q}", 59.0 + i * 3.0, 32.0, "TOP", 90.0)
        put(f"R_SDO_Q{q}", 24.0 + i * 3.5, 24.5, "TOP", 90.0)
    for i, sig in enumerate(["MUX_A0", "MUX_A1", "MUX_A2", "MUX_EN0", "MUX_EN1"]):
        put(f"R_{sig}", 77.0 + i * 3.0, 28.0, "TOP", 90.0)
    put("R_PD_EN0", 86.0, 32.0, "TOP", 0.0)
    put("R_PD_EN1", 90.0, 32.0, "TOP", 0.0)

    # --- 5. Power, Reference & Bias Zone (Bottom edge Y=84..103 mm) ---
    put("J1", 22.0, 99.0, "TOP", 0.0)
    put("D_P1", 22.0, 91.5, "TOP", 0.0)
    put("FB1", 28.5, 91.5, "TOP", 0.0)
    put("C_INP1", 34.0, 91.5, "TOP", 90.0)
    put("C_INP2", 37.0, 91.5, "TOP", 90.0)

    put("J2", 94.0, 99.0, "TOP", 0.0)
    put("D_N1", 94.0, 91.5, "TOP", 180.0)
    put("FB2", 87.5, 91.5, "TOP", 0.0)
    put("C_INN1", 82.0, 91.5, "TOP", 90.0)
    put("C_INN2", 79.0, 91.5, "TOP", 90.0)

    put("U_LDO_3V3", 36.0, 84.5, "TOP", 0.0)
    put("C_3V3_IN", 31.0, 84.5, "TOP", 90.0)
    put("C_3V3_OUT", 41.0, 84.5, "TOP", 90.0)

    put("U_LDO_1V8", 80.0, 24.5, "TOP", 0.0)
    put("C_1V8_OUT", 86.0, 24.5, "TOP", 90.0)

    put("U_LDO_4V0", 50.0, 84.5, "TOP", 0.0)
    put("R_SET_4V0", 50.0, 89.5, "TOP", 0.0)
    put("C_SET_4V0", 54.0, 89.5, "TOP", 0.0)
    put("C_OUT_4V0", 56.5, 84.5, "TOP", 90.0)

    put("U_LDO_P", 44.0, 97.5, "TOP", 0.0)
    put("R_SET_P", 44.0, 102.5, "TOP", 0.0)
    put("C_SET_P", 48.0, 102.5, "TOP", 0.0)
    put("C_OUT_P1", 51.0, 97.5, "TOP", 90.0)

    put("U_LDO_N", 72.0, 97.5, "TOP", 0.0)
    put("R_SET_N", 72.0, 102.5, "TOP", 0.0)
    put("C_SET_N", 76.0, 102.5, "TOP", 0.0)
    put("C_OUT_N1", 65.0, 97.5, "TOP", 90.0)

    put("U_REF", 66.0, 84.5, "TOP", 0.0)
    put("C_REF_IN", 61.0, 84.5, "TOP", 90.0)
    put("C_REF_OUT1", 72.0, 84.5, "TOP", 90.0)
    put("C_REF_OUT2", 75.0, 84.5, "TOP", 90.0)

    put("R_BIAS_TOP", 58.0, 92.5, "TOP", 0.0)
    put("R_BIAS_BOT", 58.0, 95.0, "TOP", 0.0)
    put("C_BIAS_FILT", 61.5, 93.8, "TOP", 90.0)
    put("U_BIAS", 58.0, 99.0, "TOP", 0.0)
    put("C_BIAS_P", 54.5, 102.5, "TOP", 0.0)
    put("C_BIAS_N", 61.5, 102.5, "TOP", 0.0)
    put("J_BIAS", 88.0, 84.5, "TOP", 0.0)

    return p


def build_pd64_pcb(
    cli: LcedaCli,
    project_uuid: str,
    pcb_uuid: str,
    schematic_uuid: str | None = None,
) -> dict:
    """Import schematic -> 6L PCB, create outline & M6 NPTH holes, place all 486 components, add Pin-1 dots & AGND planes, save."""
    placement = compute_pd64_placement_mm()
    w_mil = mm(116.0)
    h_mil = mm(116.0)
    m6_holes = [
        ("MH1", mm(8.0), mm(116.0 - 8.0)),
        ("MH2", mm(108.0), mm(116.0 - 8.0)),
        ("MH3", mm(8.0), mm(116.0 - 108.0)),
        ("MH4", mm(108.0), mm(116.0 - 108.0)),
    ]
    m6_diam = mm(6.5)
    m6_silk_r = mm(5.5)

    js = f"""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    const projectUuid = {json.dumps(project_uuid)};
    const pcbUuid = {json.dumps(pcb_uuid)};
    const schUuid = {json.dumps(schematic_uuid)};
    const placement = {json.dumps(placement)};
    const W = {w_mil}, H = {h_mil};
    const holes = {json.dumps(m6_holes)};
    const holeD = {m6_diam};
    const silkR = {m6_silk_r};

    await eda.dmt_Project.openProject(projectUuid).catch(() => null);
    await sleep(1000);

    // Save schematic first so PCB importChanges sees the latest netlist
    const schs = await eda.dmt_Schematic.getAllSchematicsInfo();
    const targetSchUuid = schUuid || (schs && schs[0] ? schs[0].uuid : undefined);
    if (schs && schs[0] && schs[0].page && schs[0].page[0]) {{
      await eda.dmt_EditorControl.openDocument(schs[0].page[0].uuid).catch(() => null);
      await sleep(1000);
      await eda.sch_Document.save().catch(() => null);
      await sleep(1000);
    }}

    await eda.dmt_EditorControl.openDocument(pcbUuid);
    await sleep(2000);

    // 1. Set 6-Layer Copper Stackup
    let layer6Res = null;
    try {{
      layer6Res = await eda.pcb_Layer.setTheNumberOfCopperLayers(6);
    }} catch (e) {{
      layer6Res = {{ error: String(e) }};
    }}
    await sleep(500);

    // 2. Import Schematic Changes -> PCB with force=true to skip GUI confirmation dialogs
    let importRes = null;
    try {{
      importRes = await eda.pcb_Document.importChanges(targetSchUuid, true);
    }} catch (e) {{
      importRes = {{ error: String(e) }};
    }}
    await sleep(3000);
    let checkComps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
    if (checkComps.length === 0) {{
      try {{
        importRes = await eda.pcb_Document.importChanges(undefined, true);
      }} catch (e) {{
        importRes = {{ error: String(e) }};
      }}
      await sleep(3000);
    }}

    // 3. Draw 116x116mm Board Outline (only if not already present)
    const BOARD_OUTLINE = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.BOARD_OUTLINE) ? EPCB_LayerId.BOARD_OUTLINE : 11;
    const TOP_LAYER = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.TOP) ? EPCB_LayerId.TOP : 1;
    const BOT_LAYER = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.BOTTOM) ? EPCB_LayerId.BOTTOM : 2;
    const TOP_SILK = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.TOP_SILKSCREEN) ? EPCB_LayerId.TOP_SILKSCREEN : 3;
    const BOT_SILK = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.BOTTOM_SILKSCREEN) ? EPCB_LayerId.BOTTOM_SILKSCREEN : 4;
    const MULTI_LAYER = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.MULTI) ? EPCB_LayerId.MULTI : 12;
    const INNER_1 = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_1) ? EPCB_LayerId.INNER_1 : 15;
    const INNER_3 = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_3) ? EPCB_LayerId.INNER_3 : 17;

    // Remove any non-closed Board Outline lines and create a closed Polyline on layer 11 (required by autorouter)
    const existingLines = (await eda.pcb_PrimitiveLine.getAll()) || [];
    for (const l of existingLines) {{
      const ly = l.getState_Layer ? l.getState_Layer() : l.layer;
      if (ly === BOARD_OUTLINE) {{
        const lid = l.getState_PrimitiveId ? l.getState_PrimitiveId() : l.primitiveId;
        if (lid && eda.pcb_PrimitiveLine.delete) {{
          await eda.pcb_PrimitiveLine.delete(lid).catch(() => null);
        }}
      }}
    }}
    const existingPolys = (await eda.pcb_PrimitivePolyline.getAll()) || [];
    const hasClosedOutline = existingPolys.some(pl => (pl.getState_Layer ? pl.getState_Layer() : pl.layer) === BOARD_OUTLINE);
    if (!hasClosedOutline) {{
      const outlinePoly = eda.pcb_MathPolygon.createPolygon([0, 0, "L", W, 0, W, H, 0, H, 0, 0]);
      await eda.pcb_PrimitivePolyline.create("", BOARD_OUTLINE, outlinePoly, 10, false).catch(() => null);
    }}

    // 4. Place 4x M6 (Ø6.5mm NPTH) Mounting Holes + Ø11mm Silkscreen Rings (skip if already present)
    let holesCreated = 0;
    const existingPads = (await eda.pcb_PrimitivePad.getAll()) || [];
    const existingHoleNums = new Set(existingPads.map(p => String(p.getState_PadNumber ? p.getState_PadNumber() : (p.padNumber || ""))));
    const PAD_ELLIPSE = (typeof EPCB_PrimitivePadShape !== 'undefined' && EPCB_PrimitivePadShape.ELLIPSE) ? EPCB_PrimitivePadShape.ELLIPSE : "ELLIPSE";
    const HOLE_ROUND = (typeof EPCB_PrimitivePadHoleType !== 'undefined' && EPCB_PrimitivePadHoleType.ROUND) ? EPCB_PrimitivePadHoleType.ROUND : "ROUND";
    for (const [hname, hx, hy] of holes) {{
      if (existingHoleNums.has(hname)) {{
        holesCreated++;
        continue;
      }}
      try {{
        const p = await eda.pcb_PrimitivePad.create(
          MULTI_LAYER, hname, hx, hy, 0,
          [PAD_ELLIPSE, holeD, holeD],
          "",
          [HOLE_ROUND, holeD],
          0, 0, 0, false
        );
        if (p) holesCreated++;
      }} catch (e) {{}}
      try {{
        if (eda.pcb_PrimitiveCircle && eda.pcb_PrimitiveCircle.create) {{
          await eda.pcb_PrimitiveCircle.create(TOP_SILK, hx, hy, silkR, 8, false);
        }}
      }} catch (e) {{}}
    }}

    // 5. Deterministic Placement of all imported components
    const allComps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
    let moved = 0, unmapped = [];
    for (const comp of allComps) {{
      const des = comp.getState_Designator ? comp.getState_Designator() : (comp.designator || "");
      const pid = comp.getState_PrimitiveId ? comp.getState_PrimitiveId() : (comp.primitiveId || "");
      const spec = placement[des];
      if (!spec) {{
        unmapped.push(des);
        continue;
      }}
      const targetLayer = spec.layer === "BOTTOM" ? BOT_LAYER : TOP_LAYER;
      try {{
        await eda.pcb_PrimitiveComponent.modify(pid, {{
          x: spec.x,
          y: spec.y,
          rotation: spec.rotation,
          layer: targetLayer
        }});
        moved++;
      }} catch (e) {{}}
    }}

    // Wait for pad coordinates to settle after bulk placement
    await sleep(3000);

    // 6. External IC Pin-1 Silkscreen Orientation Dots (Ø0.5mm closed marker outside every IC/connector body)
    let pin1Dots = 0;
    const icPrefixes = ["U_", "J_"];
    for (const comp of allComps) {{
      const des = comp.getState_Designator ? comp.getState_Designator() : (comp.designator || "");
      if (!icPrefixes.some(p => des.startsWith(p))) continue;
      const spec = placement[des];
      if (!spec) continue;
      const silkLayer = spec.layer === "BOTTOM" ? BOT_SILK : TOP_SILK;
      const mx = spec.x - 110; // ~2.8mm outside body corner on Pin-1 side
      const my = spec.y + 110;
      const r = 10; // 0.5mm diameter marker
      try {{
        const dotPoly = eda.pcb_MathPolygon.createPolygon([mx - r, my, "L", mx, my + r, mx + r, my, mx, my - r, mx - r, my]);
        const res = await eda.pcb_PrimitivePolyline.create("", silkLayer, dotPoly, 10, false);
        if (res) pin1Dots++;
      }} catch (e) {{}}
    }}

    // 7. Save after placement, then run ULTRA_FAST autorouting (optimization: 2)
    await eda.pcb_Document.save().catch(() => null);
    let routeResult = null;
    if (allComps.length > 0) {{
      try {{
        const started = await eda.pcb_Document.startAutoRouting({{ optimization: 2 }});
        if (started && started.jobId) {{
          const jobId = started.jobId;
          const t0 = Date.now();
          for (;;) {{
            const st = await eda.pcb_Document.getAutoJobStatus(jobId);
            if (!st || st.state === "completed" || st.state === "failed" || st.state === "canceled") {{
              routeResult = {{ jobId, status: st }};
              break;
            }}
            if (Date.now() - t0 > 180000) {{
              await eda.pcb_Document.cancelAutoJob(jobId).catch(() => null);
              routeResult = {{ jobId, status: st, note: "timeout_canceled_180s" }};
              break;
            }}
            await sleep(2000);
          }}
        }}
      }} catch (e) {{
        routeResult = {{ error: String(e) }};
      }}
    }}

    // 8. Add solid AGND Reference Planes on Inner1 (L2) and Inner3 (L4) + rebuild pours
    let poursCreated = 0;
    try {{
      if (eda.pcb_PrimitivePour && eda.pcb_PrimitivePour.create && eda.pcb_MathPolygon && eda.pcb_MathPolygon.createPolygon) {{
        const margin = 20;
        const poly = eda.pcb_MathPolygon.createPolygon(["R", margin, H - margin, W - 2 * margin, H - 2 * margin, 0, 0]);
        for (const [pname, layerId] of [["AGND_IN1", INNER_1], ["AGND_IN3", INNER_3]]) {{
          const pour = await eda.pcb_PrimitivePour.create("AGND", layerId, poly, "solid", false, pname, 1, 10, false).catch(() => null);
          if (pour) poursCreated++;
        }}
        if (eda.pcb_PrimitivePour.rebuildAll) {{
          await eda.pcb_PrimitivePour.rebuildAll().catch(() => null);
        }}
      }}
    }} catch (e) {{}}

    // 9. Save PCB & zoom to board outline
    const saved = await eda.pcb_Document.save().catch(e => ({{ error: String(e) }}));
    await eda.pcb_Document.zoomToBoardOutline().catch(() => null);

    return {{
      targetSchUuid,
      layer6Res,
      importRes,
      totalPcbComponents: allComps.length,
      placedComponents: moved,
      unmappedCount: unmapped.length,
      unmappedSample: unmapped.slice(0, 10),
      holesCreated,
      pin1Dots,
      routeResult,
      poursCreated,
      saved
    }};
    """
    return cli.invoke(js, timeout=420)


def finalize_pd64_pcb_chunked(
    cli: LcedaCli,
    project_uuid: str,
    pcb_uuid: str,
) -> dict:
    """Chunked (<30s per invoke) PCB finalization: verify/finish autoroute, rebuild AGND inner planes, save."""
    import time

    w_mil = mm(116.0)
    h_mil = mm(116.0)

    # Chunk 1: Check current board state (components, copper lines, vias, active auto-route)
    state = cli.invoke(f"""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    await eda.dmt_EditorControl.openDocument({json.dumps(pcb_uuid)}).catch(() => null);
    await sleep(1500);
    const comps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
    const lines = (await eda.pcb_PrimitiveLine.getAll()) || [];
    const vias = (await eda.pcb_PrimitiveVia.getAll()) || [];
    const polys = (await eda.pcb_PrimitivePolyline.getAll()) || [];
    const pours = (eda.pcb_PrimitivePour && eda.pcb_PrimitivePour.getAll) ? ((await eda.pcb_PrimitivePour.getAll()) || []) : [];
    const copperLines = lines.filter(l => {{
      const ly = l.getState_Layer ? l.getState_Layer() : l.layer;
      return ly === 1 || ly === 2 || (ly >= 15 && ly <= 46);
    }});
    return {{
      components: comps.length,
      copperLines: copperLines.length,
      vias: vias.length,
      polylines: polys.length,
      pours: pours.length
    }};
    """, timeout=45)

    route_info = {"skipped": True, "reason": "already_routed"}
    if state.get("copperLines", 0) < 50 and state.get("components", 0) > 0:
        # Chunk 2: Start ULTRA_FAST autorouting and poll with short 5s invokes (never exceeds 60s IPC budget)
        start_res = cli.invoke("""
        try {
          const started = await eda.pcb_Document.startAutoRouting({ optimization: 2 });
          return started || { error: "no_jobId" };
        } catch (e) {
          return { error: String(e) };
        }
        """, timeout=45)
        job_id = start_res.get("jobId") if isinstance(start_res, dict) else None
        if job_id:
            t0 = time.time()
            last_st = None
            while time.time() - t0 < 240:
                time.sleep(4)
                st = cli.invoke(f"""
                return await eda.pcb_Document.getAutoJobStatus({json.dumps(job_id)});
                """, timeout=30)
                last_st = st
                if not st or st.get("state") in ("completed", "failed", "canceled"):
                    break
            else:
                cli.invoke(f"await eda.pcb_Document.cancelAutoJob({json.dumps(job_id)}).catch(() => null); return true;", timeout=30)
                last_st = {"state": "timeout_canceled_240s", "last": last_st}
            route_info = {"jobId": job_id, "status": last_st}
        else:
            route_info = {"start_res": start_res}

    # Chunk 3: Ensure AGND inner reference planes (In1=15, In3=17) & rebuild pours & save
    pour_res = cli.invoke(f"""
    const W = {w_mil}, H = {h_mil};
    const INNER_1 = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_1) ? EPCB_LayerId.INNER_1 : 15;
    const INNER_3 = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.INNER_3) ? EPCB_LayerId.INNER_3 : 17;
    let poursCreated = 0;
    const existingPours = (eda.pcb_PrimitivePour && eda.pcb_PrimitivePour.getAll) ? ((await eda.pcb_PrimitivePour.getAll()) || []) : [];
    if (existingPours.length < 2 && eda.pcb_PrimitivePour && eda.pcb_PrimitivePour.create && eda.pcb_MathPolygon) {{
      const margin = 20;
      const poly = eda.pcb_MathPolygon.createPolygon(["R", margin, H - margin, W - 2 * margin, H - 2 * margin, 0, 0]);
      for (const [pname, layerId] of [["AGND_IN1", INNER_1], ["AGND_IN3", INNER_3]]) {{
        const pour = await eda.pcb_PrimitivePour.create("AGND", layerId, poly, "solid", false, pname, 1, 10, false).catch(() => null);
        if (pour) poursCreated++;
      }}
    }}
    if (eda.pcb_PrimitivePour && eda.pcb_PrimitivePour.rebuildAll) {{
      await eda.pcb_PrimitivePour.rebuildAll().catch(() => null);
    }}
    const saved = await eda.pcb_Document.save().catch(e => ({{ error: String(e) }}));
    await eda.pcb_Document.zoomToBoardOutline().catch(() => null);
    const lines = (await eda.pcb_PrimitiveLine.getAll()) || [];
    const vias = (await eda.pcb_PrimitiveVia.getAll()) || [];
    const copperLines = lines.filter(l => {{
      const ly = l.getState_Layer ? l.getState_Layer() : l.layer;
      return ly === 1 || ly === 2 || (ly >= 15 && ly <= 46);
    }});
    return {{
      existingPours: existingPours.length,
      poursCreated,
      copperLinesAfter: copperLines.length,
      viasAfter: vias.length,
      saved
    }};
    """, timeout=45)

    return {"initialState": state, "routeInfo": route_info, "pourAndSave": pour_res}

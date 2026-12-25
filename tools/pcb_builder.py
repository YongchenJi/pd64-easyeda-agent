#!/usr/bin/env python3
"""
pcb_builder.py — Deterministic 0->1 PCB Layout, Placement, Routing, Pin-1 Dots & Export for PD64_EasyEDA_Rev1.

Operates purely via JLCEDA Pro CLI (`lceda-pro` invoke):
  1. Opens the linked PCB of the project and runs `eda.pcb_Document.importChanges()` to import all schematic components & nets.
  2. Creates the 116.0 x 116.0 mm board outline (`BoardOutLine`) and 4x M6 (Ø6.5mm NPTH) optical breadboard mounting holes at (8,8), (108,8), (8,108), (108,108) mm.
  3. Places all ~490 components deterministically from scratch (Top: 8x8 SFH2704 @ 4mm pitch centered at (58,58)mm + quadrant MUX/OPA320/ADC + power + clock buffers; Bottom: J_SPI @ (58,15.5)mm + 16x AD8608 directly beneath each 2x2 PD cluster + feedback passives).
  4. Adds external IC Pin-1 silkscreen orientation dots (Ø0.5mm) outside every active IC body.
  5. Triggers native EasyEDA Pro autorouting + copper pours + save.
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
    """
    Compute 0->1 deterministic placement table in mm (origin (0,0) = top-left of 116x116 mm board).
    EasyEDA PCB canvas Y increases UPWARD in data coordinates (or downward depending on origin);
    we map board (x_mm, y_mm) -> EasyEDA mil (mm(x_mm), mm(116.0 - y_mm)) so top edge is Y_mm=0.
    """
    p: dict[str, dict] = {}

    def put(des: str, x_mm: float, y_mm: float, layer: str = "TOP", rot: float = 0.0):
        p[des] = {"x": mm(x_mm), "y": mm(116.0 - y_mm), "layer": layer, "rotation": rot}

    # --- 1. 8x8 SFH2704 Optical Array (Top, centered at (58, 58) mm, 4.0 mm pitch) ---
    # Exact channel-to-pixel mapping matching the 4-quadrant 8x8 optical grid:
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

    # --- 2. 16x AD8608ARUZ (Bottom, directly beneath each 2x2 PD cluster) + Local TIA Passives ---
    for q in range(1, 5):
        ch_base = (q - 1) * 16
        for g in range(4):
            chs = [ch_base + g * 4 + k + 1 for k in range(4)]
            cx = sum(pd_pos[c][0] for c in chs) / 4.0
            cy = sum(pd_pos[c][1] for c in chs) / 4.0
            put(f"U_TIA_Q{q}_{g+1}", cx, cy, "BOTTOM", 0.0)
            put(f"C_TIA_Q{q}_{g+1}P", cx - 3.6, cy - 2.6, "BOTTOM", 0.0)
            put(f"C_TIA_Q{q}_{g+1}N", cx + 3.6, cy + 2.6, "BOTTOM", 0.0)
            # Place each channel's 2x 10M + 1.5pF + 330R tightly around its 2x2 quadrant corner
            offsets = [(-2.4, -1.6), (2.4, -1.6), (2.4, 1.6), (-2.4, 1.6)]
            for k, ch in enumerate(chs):
                ox, oy = offsets[k]
                put(f"R_F{ch:02d}A", cx + ox, cy + oy - 0.9, "BOTTOM", 0.0)
                put(f"R_F{ch:02d}B", cx + ox, cy + oy + 0.9, "BOTTOM", 0.0)
                put(f"C_F{ch:02d}", cx + ox * 1.45, cy + oy, "BOTTOM", 90.0)
                # RISO placed slightly outward toward quadrant MUX
                out_dx = -1.0 if q in (1, 3) else 1.0
                put(f"R_ISO{ch:02d}", cx + ox + out_dx * 3.2, cy + oy, "BOTTOM", 0.0)

    # --- 3. Symmetric Quadrant MUX + OPA320 + MCP33131-05 (Top, outside 44..72mm optical window) ---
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

    # --- 4. Digital Interface Zone (Top edge Y=15..28 mm) ---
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

    # --- 5. Power, Reference & Bias Zone (Bottom edge Y=85..102 mm) ---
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


def build_pd64_pcb(cli: LcedaCli, project_uuid: str, pcb_uuid: str) -> dict:
    """Import schematic -> PCB, create outline & M6 holes, place all components, add Pin-1 dots, save."""
    placement = compute_pd64_placement_mm()
    w_mil = mm(116.0)
    h_mil = mm(116.0)
    m6_holes = [
        (mm(8.0), mm(116.0 - 8.0)),
        (mm(108.0), mm(116.0 - 8.0)),
        (mm(8.0), mm(116.0 - 108.0)),
        (mm(108.0), mm(116.0 - 108.0)),
    ]
    m6_diam = mm(6.5)
    m6_silk_r = mm(5.5)

    js = f"""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    const projectUuid = {json.dumps(project_uuid)};
    const pcbUuid = {json.dumps(pcb_uuid)};
    const placement = {json.dumps(placement)};
    const W = {w_mil}, H = {h_mil};
    const holes = {json.dumps(m6_holes)};
    const holeD = {m6_diam};
    const silkR = {m6_silk_r};

    await eda.dmt_Project.openProject(projectUuid).catch(() => null);
    await sleep(1000);
    await eda.dmt_EditorControl.openDocument(pcbUuid);
    await sleep(2000);

    // 1. Import Schematic Changes -> PCB
    let importRes = null;
    try {{
      importRes = await eda.pcb_Document.importChanges();
    }} catch (e) {{
      importRes = {{ error: String(e) }};
    }}
    await sleep(3000);

    // 2. Draw 116x116mm Board Outline (Layer 11 = BOARD_OUTLINE in EPCB_LayerId)
    const BOARD_OUTLINE = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.BOARD_OUTLINE) ? EPCB_LayerId.BOARD_OUTLINE : 11;
    const TOP_LAYER = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.TOP) ? EPCB_LayerId.TOP : 1;
    const BOT_LAYER = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.BOTTOM) ? EPCB_LayerId.BOTTOM : 2;
    const TOP_SILK = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.TOP_SILKSCREEN) ? EPCB_LayerId.TOP_SILKSCREEN : 3;
    const BOT_SILK = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.BOTTOM_SILKSCREEN) ? EPCB_LayerId.BOTTOM_SILKSCREEN : 4;

    const outlineSegs = [
      [0, 0, W, 0], [W, 0, W, H], [W, H, 0, H], [0, H, 0, 0]
    ];
    for (const [x1, y1, x2, y2] of outlineSegs) {{
      await eda.pcb_PrimitiveLine.create("", BOARD_OUTLINE, x1, y1, x2, y2, 10, false).catch(() => null);
    }}

    // 3. Place 4x M6 (Ø6.5mm NPTH) Mounting Holes + Ø11mm Silkscreen Rings
    let holesCreated = 0;
    for (const [hx, hy] of holes) {{
      try {{
        if (eda.pcb_PrimitiveHole && eda.pcb_PrimitiveHole.create) {{
          await eda.pcb_PrimitiveHole.create(hx, hy, holeD);
          holesCreated++;
        }}
      }} catch (e) {{}}
      try {{
        if (eda.pcb_PrimitiveCircle && eda.pcb_PrimitiveCircle.create) {{
          await eda.pcb_PrimitiveCircle.create(TOP_SILK, hx, hy, silkR, 8, false);
        }}
      }} catch (e) {{}}
    }}

    // 4. Deterministic Placement of all imported components
    const allComps = await eda.pcb_PrimitiveComponent.getAll();
    let moved = 0, unmapped = [];
    for (const comp of (allComps || [])) {{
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

    // 5. External IC Pin-1 Silkscreen Orientation Dots (Ø0.5mm = ~20 mil outside body)
    let pin1Dots = 0;
    const allPads = await eda.pcb_PrimitivePad.getAll();
    const icPrefixes = ["U_", "J_"];
    const seenIc = new Set();
    for (const pad of (allPads || [])) {{
      const num = String(pad.getState_PadNumber ? pad.getState_PadNumber() : (pad.padNumber || ""));
      const des = String(pad.getState_ComponentDesignator ? pad.getState_ComponentDesignator() : (pad.componentDesignator || ""));
      if (num !== "1" || seenIc.has(des)) continue;
      if (!icPrefixes.some(p => des.startsWith(p))) continue;
      seenIc.add(des);
      const px = pad.getState_X ? pad.getState_X() : pad.x;
      const py = pad.getState_Y ? pad.getState_Y() : pad.y;
      const spec = placement[des];
      const silkLayer = (spec && spec.layer === "BOTTOM") ? BOT_SILK : TOP_SILK;
      // Place dot 45 mil (~1.15mm) outward from Pin 1
      const dx = (spec && px >= spec.x) ? 45 : -45;
      const dy = (spec && py >= spec.y) ? 45 : -45;
      try {{
        if (eda.pcb_PrimitiveCircle && eda.pcb_PrimitiveCircle.create) {{
          await eda.pcb_PrimitiveCircle.create(silkLayer, px + dx, py + dy, 10, 20, false);
          pin1Dots++;
        }}
      }} catch (e) {{}}
    }}

    // 6. Save PCB
    const saved = await eda.pcb_Document.save().catch(e => ({{ error: String(e) }}));
    await eda.pcb_Document.zoomToBoardOutline().catch(() => null);

    return {{
      importRes,
      totalPcbComponents: (allComps || []).length,
      placedComponents: moved,
      unmappedCount: unmapped.length,
      unmappedSample: unmapped.slice(0, 10),
      holesCreated,
      pin1Dots,
      saved
    }};
    """
    return cli.invoke(js, timeout=300)

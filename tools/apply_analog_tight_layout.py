#!/usr/bin/env python3
"""Apply Analog-Tight 4x4 Pin-Hugging Placement to PD64_EasyEDA_Rev1 PCB in safe <30s CLI chunks."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from lceda_cli import LcedaCli
from pcb_builder import compute_pd64_placement_mm
from easyeda_pcb_audit import run_pcb_audit


def main() -> int:
    cli = LcedaCli()
    sch_rep = json.loads((ROOT / "audits" / "tc3_pd64_schematic_report.json").read_text(encoding="utf-8"))
    pcb_uuid = sch_rep["project"]["pcbUuid"]
    placement = compute_pd64_placement_mm()

    # Chunk 1: Open PCB and clear old autorouted copper lines & vias (keep outline, holes, pours)
    print("=== [1/4] Clearing old autorouted tracks & vias ===", flush=True)
    clean_res = cli.invoke(f"""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    await eda.dmt_EditorControl.openDocument({json.dumps(pcb_uuid)}).catch(() => null);
    await sleep(1500);
    const lines = (await eda.pcb_PrimitiveLine.getAll()) || [];
    const copperLineIds = [];
    for (const l of lines) {{
      const ly = l.getState_Layer ? l.getState_Layer() : l.layer;
      if (ly === 1 || ly === 2 || (ly >= 15 && ly <= 46)) {{
        const id = l.getState_PrimitiveId ? l.getState_PrimitiveId() : l.primitiveId;
        if (id) copperLineIds.push(id);
      }}
    }}
    const vias = (await eda.pcb_PrimitiveVia.getAll()) || [];
    const viaIds = vias.map(v => v.getState_PrimitiveId ? v.getState_PrimitiveId() : v.primitiveId).filter(Boolean);
    if (copperLineIds.length > 0 && eda.pcb_PrimitiveLine.delete) {{
      await eda.pcb_PrimitiveLine.delete(copperLineIds).catch(async () => {{
        for (const id of copperLineIds) await eda.pcb_PrimitiveLine.delete(id).catch(() => null);
      }});
    }}
    if (viaIds.length > 0 && eda.pcb_PrimitiveVia.delete) {{
      await eda.pcb_PrimitiveVia.delete(viaIds).catch(async () => {{
        for (const id of viaIds) await eda.pcb_PrimitiveVia.delete(id).catch(() => null);
      }});
    }}
    return {{ deletedLines: copperLineIds.length, deletedVias: viaIds.length }};
    """, timeout=50)
    print("CLEAN:", json.dumps(clean_res), flush=True)

    # Chunk 2: Move TOP + BOTTOM components in 2 fast batches (<20s each)
    items = list(placement.items())
    mid = len(items) // 2
    batches = [dict(items[:mid]), dict(items[mid:])]
    moved_total = 0
    for idx, batch in enumerate(batches, 1):
        print(f"=== [2/4] Applying analog-tight placement batch {idx}/2 ({len(batch)} parts) ===", flush=True)
        res = cli.invoke(f"""
        const placement = {json.dumps(batch)};
        const TOP_LAYER = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.TOP) ? EPCB_LayerId.TOP : 1;
        const BOT_LAYER = (typeof EPCB_LayerId !== 'undefined' && EPCB_LayerId.BOTTOM) ? EPCB_LayerId.BOTTOM : 2;
        const allComps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
        let moved = 0;
        for (const comp of allComps) {{
          const des = comp.getState_Designator ? comp.getState_Designator() : (comp.designator || "");
          const spec = placement[des];
          if (!spec) continue;
          const pid = comp.getState_PrimitiveId ? comp.getState_PrimitiveId() : (comp.primitiveId || "");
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
        return {{ moved }};
        """, timeout=50)
        moved_total += res.get("moved", 0)
        print(f"BATCH {idx}:", json.dumps(res), flush=True)

    # Chunk 3: Save & zoom to board outline
    print("=== [3/4] Saving analog-tight PCB ===", flush=True)
    save_res = cli.invoke("""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    await sleep(2500);
    const saved = await eda.pcb_Document.save().catch(e => ({ error: String(e) }));
    await eda.pcb_Document.zoomToBoardOutline().catch(() => null);
    return { saved };
    """, timeout=45)
    print("SAVE:", json.dumps(save_res), flush=True)

    # Chunk 4: Run 5-Gate Programmatic PCB Audit (verifies real EasyEDA Pro pad clearances!)
    print("=== [4/4] Running 5-Gate Programmatic PCB Audit ===", flush=True)
    rep_audit = run_pcb_audit(cli, ROOT / "audits" / "tc3_pd64_pcb_audit.json")
    summary = {
        "layoutMode": "analog_tight_4x4_pin_hugging",
        "movedComponents": moved_total,
        "clean": clean_res,
        "save": save_res,
        "counts": rep_audit.get("counts"),
        "drcSummary": [
            {"name": c.get("name"), "count": c.get("count")}
            for c in rep_audit.get("gates", {}).get("GATE-DRC", {}).get("result", [])
        ],
        "gatePadClr": rep_audit.get("gates", {}).get("GATE-PAD-CLR"),
        "gateAngle01": rep_audit.get("gates", {}).get("GATE-ANGLE-01"),
    }
    (ROOT / "audits" / "tc3_pd64_pcb_build.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print("SUMMARY:", json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

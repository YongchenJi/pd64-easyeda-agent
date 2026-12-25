#!/usr/bin/env python3
"""
export_fab_and_renders.py — Export production fab package (Gerber, BOM, CPL, Allegro Netlist)
and visual self-inspection renders (Top, Bottom, Full 6L, Inner Star Trunks) for PD64_EasyEDA_Rev1
via JLCEDA Pro CLI (`lceda-pro`).
"""
from __future__ import annotations

import base64
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from lceda_cli import LcedaCli


def decode_b64_to_file(b64_str: str, out_path: Path) -> int:
    data = base64.b64decode(b64_str)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(data)
    return len(data)


def main() -> int:
    cli = LcedaCli()
    fab_dir = ROOT / "fab"
    ren_dir = ROOT / "docs" / "renders"
    fab_dir.mkdir(parents=True, exist_ok=True)
    ren_dir.mkdir(parents=True, exist_ok=True)

    # 1. Export Gerber ZIP, BOM XLSX, CPL XLSX, Allegro Netlist
    print("=== [1/2] Exporting Gerber, BOM, Pick-and-Place CPL, and Allegro Netlist ===", flush=True)
    fab_res = cli.invoke("""
    async function toB64(blob) {
      if (!blob) return null;
      return await new Promise((resolve, reject) => {
        const r = new FileReader();
        r.onload = () => resolve(String(r.result).split(",")[1] || "");
        r.onerror = () => reject(r.error);
        r.readAsDataURL(blob);
      });
    }
    const gerber = await eda.pcb_ManufactureData.getGerberFile("PD64_EasyEDA_Rev1_Gerber").catch(e => ({err: String(e)}));
    const bom = await eda.pcb_ManufactureData.getBomFile("PD64_EasyEDA_Rev1_BOM", "xlsx").catch(e => ({err: String(e)}));
    const cpl = await eda.pcb_ManufactureData.getPickAndPlaceFile("PD64_EasyEDA_Rev1_CPL", "xlsx", "mm").catch(e => ({err: String(e)}));
    const tel = await eda.pcb_ManufactureData.getNetlistFile("PD64_EasyEDA_Rev1_PCB.tel", "Allegro").catch(e => ({err: String(e)}));
    return {
      gerberName: gerber?.name || null,
      gerberB64: gerber && gerber.size ? await toB64(gerber) : null,
      bomName: bom?.name || null,
      bomB64: bom && bom.size ? await toB64(bom) : null,
      cplName: cpl?.name || null,
      cplB64: cpl && cpl.size ? await toB64(cpl) : null,
      telText: tel && tel.text ? await tel.text() : null,
    };
    """, timeout=55)

    exported = {}
    if fab_res.get("gerberB64"):
        p = fab_dir / "PD64_EasyEDA_Rev1_Gerber.zip"
        sz = decode_b64_to_file(fab_res["gerberB64"], p)
        with zipfile.ZipFile(p) as zf:
            znames = zf.namelist()
        exported["gerber"] = {"path": str(p), "bytes": sz, "files": len(znames), "sample": znames[:12]}
    if fab_res.get("bomB64"):
        p = fab_dir / "PD64_EasyEDA_Rev1_BOM.xlsx"
        sz = decode_b64_to_file(fab_res["bomB64"], p)
        exported["bom"] = {"path": str(p), "bytes": sz}
    if fab_res.get("cplB64"):
        p = fab_dir / "PD64_EasyEDA_Rev1_CPL.xlsx"
        sz = decode_b64_to_file(fab_res["cplB64"], p)
        exported["cpl"] = {"path": str(p), "bytes": sz}
    if fab_res.get("telText"):
        p = fab_dir / "PD64_EasyEDA_Rev1_PCB.tel"
        p.write_text(fab_res["telText"], encoding="utf-8")
        exported["netlist"] = {"path": str(p), "bytes": p.stat().st_size}
    print("FAB EXPORTS:", json.dumps(exported, indent=2, ensure_ascii=False), flush=True)

    # 2. Export Visual Self-Inspection Renders (Top, Bottom, Inner2/4 Star Trunks, Full 6L)
    print("=== [2/2] Rendering Top, Bottom, Inner Star Trunks, and Full 6L PCB Views ===", flush=True)
    views = [
        ("pd64_top_render.png", [1, 3, 11, 12], 1),
        ("pd64_bottom_render.png", [2, 4, 11, 12], 2),
        ("pd64_inner_stars_render.png", [16, 18, 11, 12], 16),
        ("pd64_full_6l_render.png", [1, 2, 3, 4, 11, 12, 15, 16, 17, 18], 1),
    ]
    renders = {}
    for fname, layer_ids, active_la in views:
        r = cli.invoke(f"""
        const sleep = (ms) => new Promise(r => setTimeout(r, ms));
        async function toB64(blob) {{
          return await new Promise((resolve, reject) => {{
            const fr = new FileReader();
            fr.onload = () => resolve(String(fr.result).split(",")[1] || "");
            fr.onerror = () => reject(fr.error);
            fr.readAsDataURL(blob);
          }});
        }}
        await eda.pcb_Layer.setLayerVisible({json.dumps(layer_ids)}, true);
        await eda.pcb_Layer.selectLayer({active_la}).catch(() => null);
        await eda.pcb_Document.zoomToBoardOutline().catch(() => null);
        await sleep(700);
        const curr = await eda.dmt_SelectControl.getCurrentDocumentInfo();
        const img = await eda.dmt_EditorControl.getCurrentRenderedAreaImage(curr?.tabId);
        return {{ mime: img?.type || null, size: img?.size || 0, b64: img ? await toB64(img) : null }};
        """, timeout=45)
        if r.get("b64"):
            p = ren_dir / fname
            sz = decode_b64_to_file(r["b64"], p)
            renders[fname] = {"path": str(p), "bytes": sz, "mime": r.get("mime")}
    print("RENDERS:", json.dumps(renders, indent=2, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

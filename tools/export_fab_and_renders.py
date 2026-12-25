#!/usr/bin/env python3
"""
export_fab_and_renders.py — Export dual-format production fab package
(Gerber ZIP + unpacked fab/gerber/, BOM XLSX+CSV, CPL XLSX+CSV, Allegro .tel Netlist)
and visual self-inspection renders (Top, Bottom, Full 6L, Inner Star Trunks) for
PD64_EasyEDA_Rev1 via JLCEDA Pro CLI (`lceda-pro`).
"""
from __future__ import annotations

import base64
import csv
import json
import shutil
import sys
import xml.etree.ElementTree as ET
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


def read_xlsx_rows(xlsx_path: Path) -> list[list[str]]:
    """Zero-dependency XLSX sheet1 reader using zipfile + ElementTree."""
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(xlsx_path) as zf:
        sst: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall("s:si", ns):
                sst.append("".join(t.text or "" for t in si.findall(".//s:t", ns)))
        sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        rows: list[list[str]] = []
        for row in sheet.findall(".//s:sheetData/s:row", ns):
            vals: dict[int, str] = {}
            for c in row.findall("s:c", ns):
                ref = c.attrib.get("r", "")
                col = "".join(ch for ch in ref if ch.isalpha())
                idx = 0
                for ch in col:
                    idx = idx * 26 + (ord(ch.upper()) - 64)
                ctype = c.attrib.get("t", "")
                v = c.find("s:v", ns)
                is_el = c.find("s:is", ns)
                val = ""
                if ctype == "s" and v is not None and v.text is not None:
                    val = sst[int(v.text)]
                elif ctype == "inlineStr" and is_el is not None:
                    val = "".join(x.text or "" for x in is_el.findall(".//s:t", ns))
                elif v is not None and v.text is not None:
                    val = v.text
                vals[idx] = val.strip()
            if vals:
                mx = max(vals)
                rows.append([vals.get(i, "") for i in range(1, mx + 1)])
        return rows


def convert_bom_xlsx_to_csv(xlsx_path: Path, csv_path: Path) -> int:
    rows = read_xlsx_rows(xlsx_path)
    if not rows:
        raise RuntimeError(f"Empty BOM workbook: {xlsx_path}")
    header_map = {
        "Manufacturer Part": "Manufacturer Part Number",
        "Supplier Part": "LCSC Part Number",
    }
    hdr = [header_map.get(h.strip(), h.strip()) for h in rows[0]]
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(hdr)
        for r in rows[1:]:
            if any(cell.strip() for cell in r):
                w.writerow(r + [""] * (len(hdr) - len(r)))
    return len(rows) - 1


def convert_cpl_xlsx_to_csv(xlsx_path: Path, csv_path: Path) -> int:
    rows = read_xlsx_rows(xlsx_path)
    if not rows:
        raise RuntimeError(f"Empty CPL workbook: {xlsx_path}")
    hdr = [h.strip() for h in rows[0]]
    idx = {name: i for i, name in enumerate(hdr)}
    out_cols = ["Designator", "Device", "Footprint", "Mid X", "Mid Y", "Layer", "Rotation", "Value", "Comment"]
    count = 0
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(out_cols)
        for r in rows[1:]:
            if not r or not any(cell.strip() for cell in r):
                continue
            def get(col: str) -> str:
                ci = idx.get(col)
                return r[ci].strip() if ci is not None and ci < len(r) else ""
            layer_raw = get("Layer").upper()
            layer_std = "Top" if layer_raw.startswith("T") else ("Bottom" if layer_raw.startswith("B") else get("Layer"))
            w.writerow([
                get("Designator"),
                get("Device"),
                get("Footprint"),
                get("Mid X"),
                get("Mid Y"),
                layer_std,
                get("Rotation"),
                get("Value"),
                get("Comment"),
            ])
            count += 1
    return count


def main() -> int:
    cli = LcedaCli(timeout=180)
    fab_dir = ROOT / "fab"
    gerber_dir = fab_dir / "gerber"
    ren_dir = ROOT / "docs" / "renders"
    fab_dir.mkdir(parents=True, exist_ok=True)
    ren_dir.mkdir(parents=True, exist_ok=True)

    # 1. Export Gerber ZIP (+ unpack to fab/gerber/), BOM XLSX+CSV, CPL XLSX+CSV, Allegro Netlist
    print("=== [1/2] Exporting Gerber, BOM (XLSX+CSV), CPL (XLSX+CSV), and Allegro Netlist ===", flush=True)
    fab_res = cli.invoke(r"""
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
    """, timeout=90)

    exported = {}
    if fab_res.get("gerberB64"):
        p = fab_dir / "PD64_EasyEDA_Rev1_Gerber.zip"
        sz = decode_b64_to_file(fab_res["gerberB64"], p)
        if gerber_dir.exists():
            shutil.rmtree(gerber_dir)
        gerber_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(p) as zf:
            znames = zf.namelist()
            zf.extractall(gerber_dir)
        exported["gerber"] = {"path": str(p), "unpacked": str(gerber_dir), "bytes": sz, "files": len(znames), "sample": znames[:12]}
    if fab_res.get("bomB64"):
        p_xlsx = fab_dir / "PD64_EasyEDA_Rev1_BOM.xlsx"
        p_csv = fab_dir / "PD64_EasyEDA_Rev1_BOM.csv"
        sz = decode_b64_to_file(fab_res["bomB64"], p_xlsx)
        nrows = convert_bom_xlsx_to_csv(p_xlsx, p_csv)
        exported["bom"] = {"xlsx": str(p_xlsx), "xlsx_bytes": sz, "csv": str(p_csv), "csv_rows": nrows}
    if fab_res.get("cplB64"):
        p_xlsx = fab_dir / "PD64_EasyEDA_Rev1_CPL.xlsx"
        p_csv = fab_dir / "PD64_EasyEDA_Rev1_CPL.csv"
        sz = decode_b64_to_file(fab_res["cplB64"], p_xlsx)
        nrows = convert_cpl_xlsx_to_csv(p_xlsx, p_csv)
        exported["cpl"] = {"xlsx": str(p_xlsx), "xlsx_bytes": sz, "csv": str(p_csv), "csv_rows": nrows}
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

#!/usr/bin/env python3
"""
resolve_parts.py — Resolve all PD64_EasyEDA BOM parts against JLCEDA Pro official library.
Generates specs/bom_catalog.json with verified uuid, libraryUuid, supplierId (LCSC), footprintName.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from lceda_cli import LcedaCli

# (catalog_key, query_or_lcsc, expected_note)
PART_SPECS = [
    # --- Optical Sensor & Active AFE ---
    ("SFH2704", "C27316962", "OSRAM SFH 2704 SMD PIN Photodiode"),
    ("AD8608ARUZ", "C578776", "ADI Quad Precision CMOS Op-Amp TSSOP-14"),
    ("AD8605ARTZ", "C59804", "ADI Single Precision CMOS Op-Amp SOT-23-5"),
    ("TMUX1208PWR", "C494728", "TI 8:1 Analog MUX TSSOP-16"),
    ("OPA320AIDBVR", "C92494", "TI 20MHz Precision SAR ADC Buffer SOT-23-5"),
    ("MCP33131-05", "C635975", "Microchip 16-bit 500kSPS SAR ADC MSOP-10"),
    # --- Power Tree & Reference ---
    ("LT3042EMSE", "C666561", "ADI Ultralow Noise +LDO MSOP-10-EP"),
    ("LT3093EMSE", "C670482", "ADI Ultralow Noise -LDO MSOP-12-EP"),
    ("AP2112K-3.3", "C51118", "Diodes 3.3V 600mA LDO SOT-23-5"),
    ("AP2112K-1.8", "C176944", "Diodes 1.8V 600mA LDO SOT-23-5"),
    ("ADR4525BRZ", "C395112", "ADI 2.500V 0.02% Voltage Reference SOIC-8"),
    # --- Digital Fanout ---
    ("SN74LVC125APWR", "C7813", "TI Quad 3-State Bus Buffer TSSOP-14"),
    # --- Protection & Ferrite ---
    ("1N5819W", "C8598", "Schottky Reverse Protection Diode SOD-123"),
    ("FB_600R", "C1002", "0603 Ferrite Bead 600R@100MHz"),
    # --- Connectors ---
    ("J_SPI_2X20", "C22465944", "XFCN PZ254V-12-40P 2x20 2.54mm Male Header"),
    ("J_PWR_2P", "C474920", "KF128-2.54-2P 2-Pin 2.54mm Terminal Block"),
    ("J_BIAS_3P", "C2937625", "PZ254V-11-03P 1x3 2.54mm Pin Header"),
    # --- Precision & General Resistors (0402 1%) ---
    ("R_10M_0402", "C26082", "10M Ohm 0402 1% TIA Feedback (2x in series = 20M)"),
    ("R_1M_0402", "C26083", "1M Ohm 0402 1% MUX Anti-Float Pulldown"),
    ("R_330R_0402", "C25104", "330 Ohm 0402 1% TIA-MUX Isolation RISO"),
    ("R_68R_0402", "C25130", "68 Ohm 0402 1% ADC RC & SDO Damping"),
    ("R_33R_0402", "C25105", "33 Ohm 0402 1% SPI/MUX Series Damping"),
    ("R_100R_0402", "C25076", "100 Ohm 0402 1% AC-RC Termination"),
    ("R_24K9_0402", "C25874", "24.9k Ohm 0402 1% MUX_EN Pulldown"),
    ("R_28K0_0402", "C25772", "28.0k Ohm 0402 1% LT3042 +2.80V SET"),
    ("R_27K4_0402", "C26971", "27.4k Ohm 0402 1% LT3042 +2.74V SET"),
    ("R_21K0_0402", "C25766", "21.0k Ohm 0402 1% LT3093 -2.10V SET"),
    ("R_100K_0402", "C25741", "100k Ohm 0402 1% V_BIAS Divider Top"),
    ("R_2K0_0402", "C4109", "2.0k Ohm 0402 1% V_BIAS Divider Bottom"),
    ("R_10K_0402", "C25744", "10k Ohm 0402 1% General Pullup/Pulldown"),
    # --- Precision C0G & Decoupling Capacitors ---
    ("C_1P5_C0G_0402", "C282238", "1.5pF +/-0.1pF C0G 0402 TIA Feedback CF"),
    ("C_68P_C0G_0402", "C190580", "68pF C0G 0402 AC-RC Termination"),
    ("C_4N7_C0G_0603", "C2169587", "TDK 4.7nF C0G 50V 0603 ADC Antialias C_ADC"),
    ("C_100N_0402", "C1525", "100nF 0402 X7R Decoupling"),
    ("C_1U_0402", "C52923", "1uF 0402 X5R LDO/Ref Decoupling"),
    ("C_4U7_0603", "C19666", "4.7uF 0603 X5R LT3042/LT3093 Soft-Start C_SET"),
    ("C_10U_0603", "C19702", "10uF 0603 X5R Bulk Decoupling"),
]


def main() -> int:
    cli = LcedaCli()
    lcsc_ids = [spec[1] for spec in PART_SPECS]
    js = f"""
    const ids = {json.dumps(lcsc_ids)};
    const out = {{}};
    // Query in batches of 15 to keep latency low
    for (let i = 0; i < ids.length; i += 15) {{
      const batch = ids.slice(i, i + 15);
      const arr = await eda.lib_Device.getByLcscIds(batch);
      for (const d of (arr || [])) {{
        if (!d) continue;
        const sid = d.supplierId || "";
        // Also fetch full details if footprintName missing
        out[sid] = {{
          uuid: d.uuid,
          libraryUuid: d.libraryUuid,
          name: d.name || "",
          supplierId: sid,
          manufacturerId: d.manufacturerId || "",
          footprintName: d.footprintName || "",
          symbolName: d.symbolName || "",
          description: d.description || ""
        }};
      }}
    }}
    return out;
    """
    raw = cli.invoke(js, timeout=120)

    # Also query by individual LCSC if any key had empty supplierId in getByLcscIds
    catalog = {}
    missing = []
    for key, lcsc, note in PART_SPECS:
        item = raw.get(lcsc)
        if not item:
            missing.append((key, lcsc, note))
        else:
            item["catalogKey"] = key
            item["designNote"] = note
            catalog[key] = item

    # Fallback individual lookup for any missing items
    if missing:
        js_fb = f"""
        const items = {json.dumps(missing, ensure_ascii=False)};
        const out = {{}};
        for (const [key, lcsc, note] of items) {{
          const arr = await eda.lib_Device.getByLcscIds([lcsc]);
          if (arr && arr.length > 0) {{
            const d = arr[0];
            out[key] = {{
              uuid: d.uuid,
              libraryUuid: d.libraryUuid,
              name: d.name || "",
              supplierId: d.supplierId || lcsc,
              manufacturerId: d.manufacturerId || "",
              footprintName: d.footprintName || "",
              symbolName: d.symbolName || "",
              description: d.description || "",
              catalogKey: key,
              designNote: note
            }};
          }} else {{
            const s = await eda.lib_Device.search(lcsc, undefined, undefined, undefined, 3, 1);
            if (s && s.length > 0) {{
              const d = s[0];
              out[key] = {{
                uuid: d.uuid,
                libraryUuid: d.libraryUuid,
                name: d.name || "",
                supplierId: d.supplierId || lcsc,
                manufacturerId: d.manufacturerId || "",
                footprintName: d.footprintName || "",
                symbolName: d.symbolName || "",
                description: d.description || "",
                catalogKey: key,
                designNote: note
              }};
            }}
          }}
        }}
        return out;
        """
        fb_res = cli.invoke(js_fb, timeout=120)
        catalog.update(fb_res)

    out_path = ROOT / "specs" / "bom_catalog.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")

    still_missing = [k for k, _, _ in PART_SPECS if k not in catalog]
    print(f"Resolved {len(catalog)}/{len(PART_SPECS)} parts -> {out_path}")
    for k, lcsc, _ in PART_SPECS:
        if k in catalog:
            c = catalog[k]
            print(f"  OK  {k:16s} ({lcsc:10s}) -> {c['name'][:28]:28s} | {c['uuid']}")
        else:
            print(f"  MISS {k:16s} ({lcsc})")
    return 1 if still_missing else 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""
Test Case 3 (TC3 — Core Deliverable): Full 64-Channel Optical PD Array Acquisition Board (PD64_EasyEDA_Rev1).

100% independently designed from 0 to 1 using JLCEDA Pro CLI (`lceda-pro`) + official LCSC library UUIDs.
Electrical & mechanical spec strictly compatible with PD64_Rev4.1 & verified by 64ch/ltspice_rev4_1_signoff:
  - 6-Sheet Modular Schematic (~490 components):
      01_Power_Ref_Bias     : ±5V input protection, 5-rail asymmetric LDOs (+2.80V/-2.10V/+2.74V/+3.3V/+1.8V), ADR4525, AD8605 V_BIAS_MID
      02_Digital_SPI_MuxCtrl: J_SPI 2x20 (昇腾 Pro CN4 / 128DAC J_EXP1 1:1 compatible), AC-RC termination, 2x SN74LVC125A, MUX damping/pulldowns
      03_Quad1_CH01_16      : Q1 (CH01..16): 16x SFH2704, 4x AD8608, 32x 10M, 16x 1.5pF C0G, 16x 330R, 2x TMUX1208, 1M R_PD_MUX, OPA320, 68R/4.7nF C0G, MCP33131-05
      04_Quad2_CH17_32      : Q2 (CH17..32)
      05_Quad3_CH33_48      : Q3 (CH33..48)
      06_Quad4_CH49_64      : Q4 (CH49..64)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "cases"))

from lceda_cli import LcedaCli
from sch_builder import (
    create_project_with_pages,
    finalize_and_check_schematic,
    load_catalog,
    populate_schematic_page,
)
from tc2_asymmetric_power_tree import build_power_tree_components


def build_digital_sheet_components() -> list[dict]:
    """Sheet 2: J_SPI 40-Pin (strictly compatible with 升腾 Pro CN4 / 128DAC J_EXP1), AC-RC, 2x SN74LVC125A."""
    jspi_pins = {str(p): "NC" for p in range(1, 41)}
    for gp in (3, 4, 15, 16, 27, 28, 39, 40):
        jspi_pins[str(gp)] = "AGND"
    jspi_pins.update({
        "11": "MUX_A0_HOST",
        "13": "SPI_SCK_HOST",
        "17": "SPI_CNV_HOST",
        "19": "MUX_A1_HOST",
        "21": "MUX_A2_HOST",
        "22": "SPI_SDO1_HOST",
        "23": "MUX_EN0_HOST",
        "24": "SPI_SDO2_HOST",
        "25": "MUX_EN1_HOST",
        "26": "SPI_SDO3_HOST",
        "30": "SPI_SDO4_HOST",
    })

    comps = [
        {"designator": "J_SPI", "part_key": "J_SPI_2X20", "x": 160, "y": 460, "pin_nets": jspi_pins},
        # AC-RC Termination on SCK & CNV host inputs (100R + 68pF C0G)
        {"designator": "R_TERM_SCK", "part_key": "R_100R_0402", "x": 380, "y": 680, "pin_nets": {"1": "SPI_SCK_HOST", "2": "TERM_SCK_MID"}},
        {"designator": "C_TERM_SCK", "part_key": "C_68P_C0G_0402", "x": 450, "y": 680, "pin_nets": {"1": "TERM_SCK_MID", "2": "AGND"}},
        {"designator": "R_TERM_CNV", "part_key": "R_100R_0402", "x": 380, "y": 460, "pin_nets": {"1": "SPI_CNV_HOST", "2": "TERM_CNV_MID"}},
        {"designator": "C_TERM_CNV", "part_key": "C_68P_C0G_0402", "x": 450, "y": 460, "pin_nets": {"1": "TERM_CNV_MID", "2": "AGND"}},

        # U_BUF_SCK: SN74LVC125APWR 1-to-4 Star Fanout
        {
            "designator": "U_BUF_SCK", "part_key": "SN74LVC125APWR", "x": 620, "y": 680,
            "pin_nets": {
                "1": "AGND", "2": "SPI_SCK_HOST", "3": "SCK_DRV_Q1",
                "4": "AGND", "5": "SPI_SCK_HOST", "6": "SCK_DRV_Q2",
                "7": "AGND",
                "8": "SCK_DRV_Q3", "9": "SPI_SCK_HOST", "10": "AGND",
                "11": "SCK_DRV_Q4", "12": "SPI_SCK_HOST", "13": "AGND",
                "14": "VDD_3V3_ADC",
            },
        },
        {"designator": "C_BUF_SCK", "part_key": "C_100N_0402", "x": 620, "y": 560, "pin_nets": {"1": "VDD_3V3_ADC", "2": "AGND"}},

        # U_BUF_CNV: SN74LVC125APWR 1-to-4 Star Fanout
        {
            "designator": "U_BUF_CNV", "part_key": "SN74LVC125APWR", "x": 620, "y": 440,
            "pin_nets": {
                "1": "AGND", "2": "SPI_CNV_HOST", "3": "CNV_DRV_Q1",
                "4": "AGND", "5": "SPI_CNV_HOST", "6": "CNV_DRV_Q2",
                "7": "AGND",
                "8": "CNV_DRV_Q3", "9": "SPI_CNV_HOST", "10": "AGND",
                "11": "CNV_DRV_Q4", "12": "SPI_CNV_HOST", "13": "AGND",
                "14": "VDD_3V3_ADC",
            },
        },
        {"designator": "C_BUF_CNV", "part_key": "C_100N_0402", "x": 620, "y": 320, "pin_nets": {"1": "VDD_3V3_ADC", "2": "AGND"}},
    ]

    # 4x SCK + 4x CNV 33R series damping resistors
    for q in range(1, 5):
        comps.append({
            "designator": f"R_SCK_Q{q}", "part_key": "R_33R_0402",
            "x": 820, "y": 740 - (q - 1) * 45,
            "pin_nets": {"1": f"SCK_DRV_Q{q}", "2": f"SPI_SCK_Q{q}"},
        })
        comps.append({
            "designator": f"R_CNV_Q{q}", "part_key": "R_33R_0402",
            "x": 820, "y": 500 - (q - 1) * 45,
            "pin_nets": {"1": f"CNV_DRV_Q{q}", "2": f"SPI_CNV_Q{q}"},
        })
        comps.append({
            "designator": f"R_SDO_Q{q}", "part_key": "R_68R_0402",
            "x": 820, "y": 260 - (q - 1) * 45,
            "pin_nets": {"1": f"SPI_SDO_Q{q}", "2": f"SPI_SDO{q}_HOST"},
        })

    # MUX A0..A2, EN0..EN1 series 33R + EN0/EN1 24.9k pulldown (power-up safe MUX_EN=00)
    mux_sigs = ["MUX_A0", "MUX_A1", "MUX_A2", "MUX_EN0", "MUX_EN1"]
    for i, sig in enumerate(mux_sigs):
        comps.append({
            "designator": f"R_{sig}", "part_key": "R_33R_0402",
            "x": 400, "y": 280 - i * 45,
            "pin_nets": {"1": f"{sig}_HOST", "2": sig},
        })
    comps.append({"designator": "R_PD_EN0", "part_key": "R_24K9_0402", "x": 520, "y": 145, "pin_nets": {"1": "MUX_EN0", "2": "AGND"}})
    comps.append({"designator": "R_PD_EN1", "part_key": "R_24K9_0402", "x": 520, "y": 100, "pin_nets": {"1": "MUX_EN1", "2": "AGND"}})
    return comps


def build_quadrant_components(quad_idx: int) -> list[dict]:
    """
    Build one symmetric 16-channel quadrant (quad_idx in 1..4).
    Channels: ch_base+1 .. ch_base+16.
    """
    ch_base = (quad_idx - 1) * 16
    comps: list[dict] = []

    # 4 groups of 4 channels (4x AD8608ARUZ per quadrant)
    for g in range(4):
        gx = 120 + (g % 2) * 520
        gy = 720 - (g // 2) * 340
        chs = [ch_base + g * 4 + k + 1 for k in range(4)]

        # Quad Op-Amp AD8608ARUZ
        comps.append({
            "designator": f"U_TIA_Q{quad_idx}_{g+1}",
            "part_key": "AD8608ARUZ",
            "x": gx + 220,
            "y": gy - 80,
            "pin_nets": {
                "1": f"TIA_OUT_{chs[0]:02d}", "2": f"SUM_CH{chs[0]:02d}", "3": "V_BIAS_MID",
                "4": "VDD_TIA_2V80",
                "5": "V_BIAS_MID", "6": f"SUM_CH{chs[1]:02d}", "7": f"TIA_OUT_{chs[1]:02d}",
                "8": f"TIA_OUT_{chs[2]:02d}", "9": f"SUM_CH{chs[2]:02d}", "10": "V_BIAS_MID",
                "11": "VSS_TIA_N2V10",
                "12": "V_BIAS_MID", "13": f"SUM_CH{chs[3]:02d}", "14": f"TIA_OUT_{chs[3]:02d}",
            },
        })
        comps.append({
            "designator": f"C_TIA_Q{quad_idx}_{g+1}P", "part_key": "C_100N_0402",
            "x": gx + 180, "y": gy - 210, "pin_nets": {"1": "VDD_TIA_2V80", "2": "AGND"},
        })
        comps.append({
            "designator": f"C_TIA_Q{quad_idx}_{g+1}N", "part_key": "C_100N_0402",
            "x": gx + 260, "y": gy - 210, "pin_nets": {"1": "VSS_TIA_N2V10", "2": "AGND"},
        })

        for k, ch in enumerate(chs):
            cy = gy - k * 55
            # Photodiode SFH2704
            comps.append({
                "designator": f"D{ch}", "part_key": "SFH2704",
                "x": gx, "y": cy,
                "pin_nets": {"1": "PD_BIAS", "2": f"SUM_CH{ch:02d}"},
            })
            # 2x 10M feedback in series (Rf = 20M)
            comps.append({
                "designator": f"R_F{ch:02d}A", "part_key": "R_10M_0402",
                "x": gx + 75, "y": cy,
                "pin_nets": {"1": f"SUM_CH{ch:02d}", "2": f"RF_MID_{ch:02d}"},
            })
            comps.append({
                "designator": f"R_F{ch:02d}B", "part_key": "R_10M_0402",
                "x": gx + 140, "y": cy,
                "pin_nets": {"1": f"RF_MID_{ch:02d}", "2": f"TIA_OUT_{ch:02d}"},
            })
            # Cf = 1.5pF +/-0.1pF C0G
            comps.append({
                "designator": f"C_F{ch:02d}", "part_key": "C_1P5_C0G_0402",
                "x": gx + 340, "y": cy,
                "pin_nets": {"1": f"SUM_CH{ch:02d}", "2": f"TIA_OUT_{ch:02d}"},
            })
            # RISO = 330R (LTspice-verified: <0.37 LSB settling @ 200kSPS)
            comps.append({
                "designator": f"R_ISO{ch:02d}", "part_key": "R_330R_0402",
                "x": gx + 420, "y": cy,
                "pin_nets": {"1": f"TIA_OUT_{ch:02d}", "2": f"MUX_IN_{ch:02d}"},
            })

    # 2x TMUX1208PWR (A: local ch 0..7, B: local ch 8..15)
    for grp_idx, grp_lbl in enumerate(["A", "B"]):
        en_net = "MUX_EN0" if grp_idx == 0 else "MUX_EN1"
        base_c = ch_base + grp_idx * 8
        mx = 1220
        my = 650 - grp_idx * 260
        comps.append({
            "designator": f"U_MUX{quad_idx}{grp_lbl}",
            "part_key": "TMUX1208PWR",
            "x": mx, "y": my,
            "pin_nets": {
                "1": "MUX_A0", "2": en_net, "3": "NC",
                "4": f"MUX_IN_{base_c+1:02d}", "5": f"MUX_IN_{base_c+2:02d}",
                "6": f"MUX_IN_{base_c+3:02d}", "7": f"MUX_IN_{base_c+4:02d}",
                "8": f"MUX_OUT_Q{quad_idx}",
                "9": f"MUX_IN_{base_c+8:02d}", "10": f"MUX_IN_{base_c+7:02d}",
                "11": f"MUX_IN_{base_c+6:02d}", "12": f"MUX_IN_{base_c+5:02d}",
                "13": "VDD_3V3_ADC", "14": "AGND",
                "15": "MUX_A2", "16": "MUX_A1",
            },
        })
        comps.append({
            "designator": f"C_MUX{quad_idx}{grp_lbl}", "part_key": "C_100N_0402",
            "x": mx, "y": my - 120,
            "pin_nets": {"1": "VDD_3V3_ADC", "2": "AGND"},
        })

    # Gate 3 Anti-Float Pulldown (1M) + OPA320 Hardware-Clamped SAR Buffer (+2.74V) + 68R/4.7nF C0G + MCP33131-05
    comps.extend([
        {"designator": f"R_PD_MUX_Q{quad_idx}", "part_key": "R_1M_0402", "x": 1400, "y": 460, "pin_nets": {"1": f"MUX_OUT_Q{quad_idx}", "2": "AGND"}},
        {
            "designator": f"U_BUF_Q{quad_idx}", "part_key": "OPA320AIDBVR", "x": 1480, "y": 540,
            "pin_nets": {
                "1": f"BUF_OUT_Q{quad_idx}", "2": "AGND",
                "3": f"MUX_OUT_Q{quad_idx}", "4": f"BUF_OUT_Q{quad_idx}",
                "5": "VDD_BUF_2V74",
            },
        },
        {"designator": f"C_BUF_Q{quad_idx}", "part_key": "C_100N_0402", "x": 1480, "y": 420, "pin_nets": {"1": "VDD_BUF_2V74", "2": "AGND"}},
        {"designator": f"R_ADC_Q{quad_idx}", "part_key": "R_68R_0402", "x": 1600, "y": 540, "pin_nets": {"1": f"BUF_OUT_Q{quad_idx}", "2": f"ADC_AINP_Q{quad_idx}"}},
        {"designator": f"C_ADC_Q{quad_idx}", "part_key": "C_4N7_C0G_0603", "x": 1660, "y": 460, "pin_nets": {"1": f"ADC_AINP_Q{quad_idx}", "2": "AGND"}},
        {
            "designator": f"U_ADC{quad_idx}", "part_key": "MCP33131-05", "x": 1780, "y": 540,
            "pin_nets": {
                "1": "VREF_2V50", "2": "VDD_1V8_ADC",
                "3": f"ADC_AINP_Q{quad_idx}", "4": "AGND", "5": "AGND",
                "6": f"SPI_CNV_Q{quad_idx}", "7": f"SPI_SDO_Q{quad_idx}", "8": f"SPI_SCK_Q{quad_idx}",
                "9": "VDD_3V3_ADC", "10": "VDD_3V3_ADC",
            },
        },
        {"designator": f"C_ADC{quad_idx}_REF", "part_key": "C_10U_0603", "x": 1740, "y": 400, "pin_nets": {"1": "VREF_2V50", "2": "AGND"}},
        {"designator": f"C_ADC{quad_idx}_AVDD", "part_key": "C_1U_0402", "x": 1800, "y": 400, "pin_nets": {"1": "VDD_1V8_ADC", "2": "AGND"}},
        {"designator": f"C_ADC{quad_idx}_DVIO", "part_key": "C_100N_0402", "x": 1860, "y": 400, "pin_nets": {"1": "VDD_3V3_ADC", "2": "AGND"}},
    ])
    return comps


def build_pd64_schematic(cli: LcedaCli, existing_project_uuid: str | None = None) -> dict:
    cat = load_catalog()
    page_specs = [
        ("01_Power_Ref_Bias", build_power_tree_components()),
        ("02_Digital_SPI_MuxCtrl", build_digital_sheet_components()),
        ("03_Quad1_CH01_16", build_quadrant_components(1)),
        ("04_Quad2_CH17_32", build_quadrant_components(2)),
        ("05_Quad3_CH33_48", build_quadrant_components(3)),
        ("06_Quad4_CH49_64", build_quadrant_components(4)),
    ]
    proj = create_project_with_pages(
        cli,
        friendly_name="PD64_EasyEDA_Rev1",
        description="64-Channel Optical Photodiode Array AFE Board (116x116mm, 6L, LTspice-verified Rev4.1 spec) built 0->1 via JLCEDA Pro CLI",
        page_names=[p[0] for p in page_specs],
        existing_project_uuid=existing_project_uuid,
    )
    page_reports = []
    actual_pages = proj.get("pages", [])
    for idx, (pname, comps) in enumerate(page_specs):
        real_pname = actual_pages[idx]["name"] if idx < len(actual_pages) else pname
        rep = populate_schematic_page(
            cli, proj["projectUuid"], proj["schematicName"], real_pname, comps, cat, batch_size=35
        )
        page_reports.append(rep)
        print(f"  Sheet {pname:24s} ({real_pname}): placed={rep['placed']:3d}, wires={rep['wires']:4d}, nc={rep['no_connects']:2d}, errs={len(rep['errors'])}")

    check = finalize_and_check_schematic(cli, proj["projectUuid"])
    total_placed = sum(r["placed"] for r in page_reports)
    total_wires = sum(r["wires"] for r in page_reports)
    total_errs = sum(len(r["errors"]) for r in page_reports)
    report = {
        "project": proj,
        "summary": {
            "total_sheets": len(page_specs),
            "total_components": total_placed,
            "total_wires": total_wires,
            "total_errors": total_errs,
        },
        "pages": page_reports,
        "verification": check,
    }
    out_file = ROOT / "audits" / "tc3_pd64_schematic_report.json"
    out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    cli = LcedaCli()
    rep = build_pd64_schematic(cli)
    print(json.dumps(rep["summary"], ensure_ascii=False, indent=2))
    return 0 if rep["summary"]["total_errors"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

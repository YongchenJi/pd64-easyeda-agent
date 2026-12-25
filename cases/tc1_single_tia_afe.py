#!/usr/bin/env python3
"""
Test Case 1 (TC1): Single-Channel Precision Optical TIA AFE (SFH2704 + AD8608 + RISO 330R + OPA320 + MCP33131-05)
Validates the full JLCEDA Pro CLI Source API schematic generation pipeline on a single channel
matching our LTspice signoff parameters (Rf=20M, Cf=1.5pF C0G, RISO=330R, R_PD_MUX=1M, R_ADC=68R, C_ADC=4.7nF C0G).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from lceda_cli import LcedaCli
from sch_builder import (
    create_project_with_pages,
    finalize_and_check_schematic,
    load_catalog,
    populate_schematic_page,
)


def build_tc1_components() -> list[dict]:
    return [
        # Photodiode SFH2704: Pin 1=Anode(+), Pin 2=Cathode(-)
        {
            "designator": "D1",
            "part_key": "SFH2704",
            "x": 150,
            "y": 300,
            "pin_nets": {"1": "PD_BIAS", "2": "SUM_CH01"},
        },
        # TIA Feedback: 2x 10M in series (20M) + 1.5pF C0G in parallel
        {
            "designator": "R1A",
            "part_key": "R_10M_0402",
            "x": 270,
            "y": 420,
            "pin_nets": {"1": "SUM_CH01", "2": "RF_MID_01"},
        },
        {
            "designator": "R1B",
            "part_key": "R_10M_0402",
            "x": 380,
            "y": 420,
            "pin_nets": {"1": "RF_MID_01", "2": "TIA_OUT_01"},
        },
        {
            "designator": "C1F",
            "part_key": "C_1P5_C0G_0402",
            "x": 325,
            "y": 490,
            "pin_nets": {"1": "SUM_CH01", "2": "TIA_OUT_01"},
        },
        # Quad Op-Amp AD8608ARUZ (Ch A active, Ch B/C/D tied as safe unity-gain buffers to V_BIAS_MID)
        {
            "designator": "U1",
            "part_key": "AD8608ARUZ",
            "x": 350,
            "y": 260,
            "pin_nets": {
                "1": "TIA_OUT_01",
                "2": "SUM_CH01",
                "3": "V_BIAS_MID",
                "4": "VDD_TIA_2V80",
                "5": "V_BIAS_MID",
                "6": "U1_OUTB",
                "7": "U1_OUTB",
                "8": "U1_OUTC",
                "9": "U1_OUTC",
                "10": "V_BIAS_MID",
                "11": "VSS_TIA_N2V10",
                "12": "V_BIAS_MID",
                "13": "U1_OUTD",
                "14": "U1_OUTD",
            },
        },
        # Decoupling for AD8608
        {
            "designator": "C1P",
            "part_key": "C_100N_0402",
            "x": 300,
            "y": 110,
            "pin_nets": {"1": "VDD_TIA_2V80", "2": "AGND"},
        },
        {
            "designator": "C1N",
            "part_key": "C_100N_0402",
            "x": 400,
            "y": 110,
            "pin_nets": {"1": "VSS_TIA_N2V10", "2": "AGND"},
        },
        # LTspice-verified RISO = 330 Ohm (eliminates 168pF MUX capacitive kickback tail -> +0.37 LSB @ 200kSPS)
        {
            "designator": "R_ISO1",
            "part_key": "R_330R_0402",
            "x": 520,
            "y": 300,
            "pin_nets": {"1": "TIA_OUT_01", "2": "MUX_OUT_DEMO"},
        },
        # Gate 3: Anti-float pulldown 1M Ohm
        {
            "designator": "R_PD_MUX",
            "part_key": "R_1M_0402",
            "x": 620,
            "y": 200,
            "pin_nets": {"1": "MUX_OUT_DEMO", "2": "AGND"},
        },
        # Hardware-clamped SAR Buffer OPA320 (+2.74V single-supply -> AIN+ <= 2.731V < 2.80V abs max)
        {
            "designator": "U2",
            "part_key": "OPA320AIDBVR",
            "x": 720,
            "y": 300,
            "pin_nets": {
                "1": "BUF_OUT_DEMO",
                "2": "AGND",
                "3": "MUX_OUT_DEMO",
                "4": "BUF_OUT_DEMO",
                "5": "VDD_BUF_2V74",
            },
        },
        {
            "designator": "C2P",
            "part_key": "C_100N_0402",
            "x": 720,
            "y": 150,
            "pin_nets": {"1": "VDD_BUF_2V74", "2": "AGND"},
        },
        # ADC RC Antialias & Kickback Filter: 68R + 4.7nF C0G
        {
            "designator": "R_ADC1",
            "part_key": "R_68R_0402",
            "x": 860,
            "y": 300,
            "pin_nets": {"1": "BUF_OUT_DEMO", "2": "ADC_AINP_DEMO"},
        },
        {
            "designator": "C_ADC1",
            "part_key": "C_4N7_C0G_0603",
            "x": 940,
            "y": 200,
            "pin_nets": {"1": "ADC_AINP_DEMO", "2": "AGND"},
        },
        # 16-bit 500kSPS SAR ADC MCP33131-05
        {
            "designator": "U3",
            "part_key": "MCP33131-05",
            "x": 1080,
            "y": 300,
            "pin_nets": {
                "1": "VREF_2V50",
                "2": "VDD_1V8_ADC",
                "3": "ADC_AINP_DEMO",
                "4": "AGND",
                "5": "AGND",
                "6": "SPI_CNV",
                "7": "SPI_SDO1",
                "8": "SPI_SCK",
                "9": "VDD_3V3_ADC",
                "10": "VDD_3V3_ADC",
            },
        },
    ]


def main() -> int:
    cli = LcedaCli()
    cat = load_catalog()
    proj = create_project_with_pages(
        cli,
        friendly_name="TC1_SingleCh_TIA_AFE_Demo",
        description="Competition Test Case 1: Single-Channel Optical TIA + SAR ADC AFE generated via JLCEDA Pro CLI",
        page_names=["01_SingleCh_TIA_AFE"],
    )
    res = populate_schematic_page(
        cli,
        proj["projectUuid"],
        proj["schematicName"],
        "01_SingleCh_TIA_AFE",
        build_tc1_components(),
        cat,
    )
    check = finalize_and_check_schematic(cli, proj["projectUuid"])
    report = {"project": proj, "population": res, "verification": check}
    out_file = ROOT / "audits" / "tc1_report.json"
    out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not res["errors"] else 1


if __name__ == "__main__":
    sys.exit(main())

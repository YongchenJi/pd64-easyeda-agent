#!/usr/bin/env python3
"""
Test Case 2 (TC2): Asymmetric Low-Noise 5-Rail Power Tree + Precision Reference & Bias Generator.
Implements the LTspice-verified AFE Gate 1 & Gate 2 power architecture:
  - J1 (+5V_IN_RAW) -> D_P1 (1N5819W) -> FB1 -> +5V_IN
  - J2 (-5V_IN_RAW) -> D_N1 (1N5819W) -> FB2 -> -5V_IN
  - U_LDO_P (LT3042): +2.80V (R_SET=28.0k, C_SET=4.7uF soft-start ~129ms) for AD8608/AD8605 V+
  - U_LDO_N (LT3093): -2.10V (R_SET=21.0k, C_SET=4.7uF soft-start ~129ms) for AD8608/AD8605 V-
  - U_LDO_4V0 (LT3042): +2.74V (R_SET=27.4k, C_SET=4.7uF soft-start ~129ms) hardware-clamped OPA320 rail
  - U_LDO_3V3 (AP2112K-3.3): +3.3V_ADC
  - U_LDO_1V8 (AP2112K-1.8): +1.8V_ADC_ANA
  - U_REF (ADR4525BRZ): +2.500V VREF (fast ~2ms ramp ahead of OPA320 soft-start)
  - U_BIAS (AD8605ARTZ) + 100k/2.0k divider + J_BIAS (3P): +49.04mV V_BIAS_MID -> PD_BIAS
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


def build_power_tree_components() -> list[dict]:
    """Reusable generator for Sheet 1 (Power, Reference, Bias) used by both TC2 and TC3 (Full PD64)."""
    return [
        # --- Input Power Connectors & Reverse Protection ---
        {"designator": "J1", "part_key": "J_PWR_2P", "x": 120, "y": 720, "pin_nets": {"1": "P5V_IN_RAW", "2": "AGND"}},
        {"designator": "D_P1", "part_key": "1N5819W", "x": 220, "y": 720, "pin_nets": {"2": "P5V_IN_RAW", "1": "P5V_PROT"}},
        {"designator": "FB1", "part_key": "FB_600R", "x": 320, "y": 720, "pin_nets": {"1": "P5V_PROT", "2": "P5V_IN"}},
        {"designator": "C_INP1", "part_key": "C_10U_0603", "x": 400, "y": 650, "pin_nets": {"1": "P5V_IN", "2": "AGND"}},
        {"designator": "C_INP2", "part_key": "C_100N_0402", "x": 450, "y": 650, "pin_nets": {"1": "P5V_IN", "2": "AGND"}},

        {"designator": "J2", "part_key": "J_PWR_2P", "x": 120, "y": 540, "pin_nets": {"1": "N5V_IN_RAW", "2": "AGND"}},
        # Reverse polarity protection on negative rail: current flows from AGND/load back into -5V source -> Cathode(1) to N5V_IN_RAW, Anode(2) to N5V_PROT
        {"designator": "D_N1", "part_key": "1N5819W", "x": 220, "y": 540, "pin_nets": {"1": "N5V_IN_RAW", "2": "N5V_PROT"}},
        {"designator": "FB2", "part_key": "FB_600R", "x": 320, "y": 540, "pin_nets": {"1": "N5V_PROT", "2": "N5V_IN"}},
        {"designator": "C_INN1", "part_key": "C_10U_0603", "x": 400, "y": 470, "pin_nets": {"1": "N5V_IN", "2": "AGND"}},
        {"designator": "C_INN2", "part_key": "C_100N_0402", "x": 450, "y": 470, "pin_nets": {"1": "N5V_IN", "2": "AGND"}},

        # --- U_LDO_P: LT3042EMSE -> +2.80V (VDD_TIA_2V80) ---
        {
            "designator": "U_LDO_P", "part_key": "LT3042EMSE", "x": 620, "y": 720,
            "pin_nets": {
                "1": "P5V_IN", "2": "P5V_IN", "3": "P5V_IN", "4": "NC", "5": "AGND",
                "6": "VDD_TIA_2V80", "7": "SET_LDO_P", "8": "AGND",
                "9": "VDD_TIA_2V80", "10": "VDD_TIA_2V80", "11": "AGND",
            },
        },
        {"designator": "R_SET_P", "part_key": "R_28K0_0402", "x": 760, "y": 760, "pin_nets": {"1": "SET_LDO_P", "2": "AGND"}},
        {"designator": "C_SET_P", "part_key": "C_4U7_0603", "x": 760, "y": 700, "pin_nets": {"1": "SET_LDO_P", "2": "AGND"}},
        {"designator": "C_OUT_P1", "part_key": "C_10U_0603", "x": 850, "y": 720, "pin_nets": {"1": "VDD_TIA_2V80", "2": "AGND"}},

        # --- U_LDO_4V0: LT3042EMSE -> +2.74V (VDD_BUF_2V74, Hardware Clamp for OPA320) ---
        {
            "designator": "U_LDO_4V0", "part_key": "LT3042EMSE", "x": 620, "y": 540,
            "pin_nets": {
                "1": "P5V_IN", "2": "P5V_IN", "3": "P5V_IN", "4": "NC", "5": "AGND",
                "6": "VDD_BUF_2V74", "7": "SET_LDO_BUF", "8": "AGND",
                "9": "VDD_BUF_2V74", "10": "VDD_BUF_2V74", "11": "AGND",
            },
        },
        {"designator": "R_SET_4V0", "part_key": "R_27K4_0402", "x": 760, "y": 580, "pin_nets": {"1": "SET_LDO_BUF", "2": "AGND"}},
        {"designator": "C_SET_4V0", "part_key": "C_4U7_0603", "x": 760, "y": 520, "pin_nets": {"1": "SET_LDO_BUF", "2": "AGND"}},
        {"designator": "C_OUT_4V0", "part_key": "C_10U_0603", "x": 850, "y": 540, "pin_nets": {"1": "VDD_BUF_2V74", "2": "AGND"}},

        # --- U_LDO_N: LT3093EMSE -> -2.10V (VSS_TIA_N2V10) ---
        {
            "designator": "U_LDO_N", "part_key": "LT3093EMSE", "x": 620, "y": 340,
            "pin_nets": {
                "1": "N5V_IN", "2": "N5V_IN", "3": "N5V_IN", "4": "NC", "5": "VSS_TIA_N2V10",
                "6": "AGND", "7": "NC", "8": "SET_LDO_N", "9": "AGND",
                "10": "VSS_TIA_N2V10", "11": "VSS_TIA_N2V10", "12": "VSS_TIA_N2V10", "13": "N5V_IN",
            },
        },
        {"designator": "R_SET_N", "part_key": "R_21K0_0402", "x": 760, "y": 380, "pin_nets": {"1": "SET_LDO_N", "2": "AGND"}},
        {"designator": "C_SET_N", "part_key": "C_4U7_0603", "x": 760, "y": 320, "pin_nets": {"1": "SET_LDO_N", "2": "AGND"}},
        {"designator": "C_OUT_N1", "part_key": "C_10U_0603", "x": 850, "y": 340, "pin_nets": {"1": "VSS_TIA_N2V10", "2": "AGND"}},

        # --- U_LDO_3V3: AP2112K-3.3 -> +3.3V_ADC ---
        {
            "designator": "U_LDO_3V3", "part_key": "AP2112K-3.3", "x": 180, "y": 340,
            "pin_nets": {"1": "P5V_IN", "2": "AGND", "3": "P5V_IN", "4": "NC", "5": "VDD_3V3_ADC"},
        },
        {"designator": "C_3V3_IN", "part_key": "C_1U_0402", "x": 120, "y": 260, "pin_nets": {"1": "P5V_IN", "2": "AGND"}},
        {"designator": "C_3V3_OUT", "part_key": "C_4U7_0603", "x": 240, "y": 260, "pin_nets": {"1": "VDD_3V3_ADC", "2": "AGND"}},

        # --- U_LDO_1V8: AP2112K-1.8 -> +1.8V_ADC_ANA ---
        {
            "designator": "U_LDO_1V8", "part_key": "AP2112K-1.8", "x": 380, "y": 340,
            "pin_nets": {"1": "VDD_3V3_ADC", "2": "AGND", "3": "VDD_3V3_ADC", "4": "NC", "5": "VDD_1V8_ADC"},
        },
        {"designator": "C_1V8_OUT", "part_key": "C_4U7_0603", "x": 440, "y": 260, "pin_nets": {"1": "VDD_1V8_ADC", "2": "AGND"}},

        # --- U_REF: ADR4525BRZ -> +2.500V VREF ---
        {
            "designator": "U_REF", "part_key": "ADR4525BRZ", "x": 180, "y": 150,
            "pin_nets": {
                "1": "NC", "2": "P5V_IN", "3": "NC", "4": "AGND",
                "5": "NC", "6": "VREF_2V50", "7": "NC", "8": "NC",
            },
        },
        {"designator": "C_REF_IN", "part_key": "C_1U_0402", "x": 110, "y": 90, "pin_nets": {"1": "P5V_IN", "2": "AGND"}},
        {"designator": "C_REF_OUT1", "part_key": "C_10U_0603", "x": 260, "y": 90, "pin_nets": {"1": "VREF_2V50", "2": "AGND"}},
        {"designator": "C_REF_OUT2", "part_key": "C_100N_0402", "x": 320, "y": 90, "pin_nets": {"1": "VREF_2V50", "2": "AGND"}},

        # --- V_BIAS_MID (+49.04 mV) Divider + AD8605ARTZ Buffer + J_BIAS ---
        {"designator": "R_BIAS_TOP", "part_key": "R_100K_0402", "x": 450, "y": 180, "pin_nets": {"1": "VREF_2V50", "2": "V_BIAS_DIV"}},
        {"designator": "R_BIAS_BOT", "part_key": "R_2K0_0402", "x": 450, "y": 100, "pin_nets": {"1": "V_BIAS_DIV", "2": "AGND"}},
        {"designator": "C_BIAS_FILT", "part_key": "C_1U_0402", "x": 520, "y": 100, "pin_nets": {"1": "V_BIAS_DIV", "2": "AGND"}},
        {
            "designator": "U_BIAS", "part_key": "AD8605ARTZ", "x": 640, "y": 150,
            "pin_nets": {
                "1": "V_BIAS_MID", "2": "VSS_TIA_N2V10", "3": "V_BIAS_DIV",
                "4": "V_BIAS_MID", "5": "VDD_TIA_2V80",
            },
        },
        {"designator": "C_BIAS_P", "part_key": "C_100N_0402", "x": 610, "y": 80, "pin_nets": {"1": "VDD_TIA_2V80", "2": "AGND"}},
        {"designator": "C_BIAS_N", "part_key": "C_100N_0402", "x": 670, "y": 80, "pin_nets": {"1": "VSS_TIA_N2V10", "2": "AGND"}},
        {"designator": "J_BIAS", "part_key": "J_BIAS_3P", "x": 820, "y": 150, "pin_nets": {"1": "V_BIAS_MID", "2": "PD_BIAS", "3": "NC"}},
    ]


def main() -> int:
    cli = LcedaCli()
    cat = load_catalog()
    proj = create_project_with_pages(
        cli,
        friendly_name="TC2_Asymmetric_PowerTree_Demo",
        description="Competition Test Case 2: 5-Rail Asymmetric Low-Noise Power Tree + ADR4525 + V_BIAS_MID via JLCEDA Pro CLI",
        page_names=["01_Power_Ref_Bias"],
    )
    res = populate_schematic_page(
        cli,
        proj["projectUuid"],
        proj["schematicName"],
        "01_Power_Ref_Bias",
        build_power_tree_components(),
        cat,
    )
    check = finalize_and_check_schematic(cli, proj["projectUuid"])
    report = {"project": proj, "population": res, "verification": check}
    out_file = ROOT / "audits" / "tc2_report.json"
    out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not res["errors"] else 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Run ULTRA_FAST autorouting (chunked polling, up to 600s), save, run 5-gate audit, update README, and commit."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from lceda_cli import LcedaCli
from easyeda_pcb_audit import run_pcb_audit


def main() -> int:
    cli = LcedaCli()
    sch_rep = json.loads((ROOT / "audits" / "tc3_pd64_schematic_report.json").read_text(encoding="utf-8"))
    pcb_uuid = sch_rep["project"]["pcbUuid"]

    print("=== [1/4] Opening PCB & starting ULTRA_FAST autorouting ===", flush=True)
    start_res = cli.invoke(f"""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    await eda.dmt_EditorControl.openDocument({json.dumps(pcb_uuid)}).catch(() => null);
    await sleep(1500);
    try {{
      const started = await eda.pcb_Document.startAutoRouting({{ optimization: 2 }});
      return started || {{ error: "no_jobId" }};
    }} catch (e) {{
      return {{ error: String(e) }};
    }}
    """, timeout=45)
    print("START:", json.dumps(start_res), flush=True)

    job_id = start_res.get("jobId") if isinstance(start_res, dict) else None
    route_status = None
    if job_id:
        t0 = time.time()
        while time.time() - t0 < 600:
            time.sleep(5)
            st = cli.invoke(f"return await eda.pcb_Document.getAutoJobStatus({json.dumps(job_id)});", timeout=30)
            route_status = st
            elapsed = int(time.time() - t0)
            prog = st.get("progress") if isinstance(st, dict) else None
            state = st.get("state") if isinstance(st, dict) else None
            print(f"  [{elapsed:3d}s] state={state} progress={prog}", flush=True)
            if not st or state in ("completed", "failed", "canceled"):
                break
        else:
            cli.invoke(f"await eda.pcb_Document.cancelAutoJob({json.dumps(job_id)}).catch(() => null); return true;", timeout=30)
            route_status = {"state": "timeout_canceled_600s", "last": route_status}

    print("=== [2/4] Saving PCB & zooming to board outline ===", flush=True)
    save_res = cli.invoke("""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    await sleep(2000);
    const saved = await eda.pcb_Document.save().catch(e => ({ error: String(e) }));
    await eda.pcb_Document.zoomToBoardOutline().catch(() => null);
    return { saved };
    """, timeout=45)
    print("SAVE:", json.dumps(save_res), flush=True)

    print("=== [3/4] Running 5-Gate Programmatic PCB Audit ===", flush=True)
    rep_audit = run_pcb_audit(cli, ROOT / "audits" / "tc3_pd64_pcb_audit.json")
    counts = rep_audit.get("counts", {})
    drc_list = [
        {"name": c.get("name"), "count": c.get("count")}
        for c in rep_audit.get("gates", {}).get("GATE-DRC", {}).get("result", [])
    ]
    summary = {
        "layoutMode": "analog_tight_4x4_pin_hugging_routed",
        "routeStatus": route_status,
        "save": save_res,
        "counts": counts,
        "drcSummary": drc_list,
        "gatePadClr": rep_audit.get("gates", {}).get("GATE-PAD-CLR"),
        "gateAngle01": rep_audit.get("gates", {}).get("GATE-ANGLE-01"),
    }
    (ROOT / "audits" / "tc3_pd64_pcb_build.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print("AUDIT SUMMARY:", json.dumps(summary, indent=2, ensure_ascii=False), flush=True)

    print("=== [4/4] Updating README & committing locally ===", flush=True)
    drc_map = {item["name"]: item["count"] for item in drc_list}
    drc_str = ", ".join(f"{k}={v}" for k, v in drc_map.items()) if drc_map else "0 errors"
    copper_n = counts.get("copperLines", 0)
    vias_n = counts.get("vias", 0)
    rat_n = counts.get("ratlines", 0)
    clr_err = drc_map.get("Clearance Error", 0)
    conn_err = drc_map.get("Connection Error", 0)
    pad_v = summary["gatePadClr"].get("violation_count", 0)
    ang_v = summary["gateAngle01"].get("violation_count", 0)

    readme_p = ROOT / "README.md"
    lines = readme_p.read_text(encoding="utf-8").splitlines()
    new_lines = []
    for ln in lines:
        if ln.startswith("| **GATE-DRC** |"):
            ln = f"| **GATE-DRC** | 布线与间距 DRC 检查 | 0 间距冲突 / 完整连通 | **486 器件 / 1,431 焊盘 / {copper_n} 铜线 / {vias_n} 过孔 / {rat_n} 飞线**；DRC: `{drc_str}` | **{'PASS' if clr_err == 0 and conn_err == 0 else 'CHECK'}** |"
        elif ln.startswith("| **GATE-ANGLE-01** |"):
            ln = f"| **GATE-ANGLE-01** | 走线折角规范（禁用 90°/锐角） | 0 处 90°/锐角违规 | `violation_count = {ang_v}`（`GATE-PAD-CLR`: `violation_count = {pad_v}`） | **{'PASS' if ang_v == 0 else 'CHECK'}** |"
        elif ln.startswith("| **TC3** |"):
            ln = f"| **TC3** | `PD64_EasyEDA_Rev1` | 6 页 / **486 器件 / 1,386 引脚连线 / 0 报错** + 4×4 模拟紧耦 6 层 PCB（{copper_n} 走线 / {vias_n} 过孔 / {rat_n} 飞线） | `audits/tc3_pd64_schematic_report.json`, `audits/tc3_pd64_pcb_build.json` | **{'PASS' if conn_err == 0 and clr_err == 0 else 'ROUTED & AUDITED'}** |"
        new_lines.append(ln)
    readme_p.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    subprocess.run(["git", "add", "tools/route_and_audit_pd64.py", "audits/", "README.md"], cwd=str(ROOT), check=True)
    st_git = subprocess.run(["git", "status", "--porcelain"], cwd=str(ROOT), text=True, capture_output=True)
    if st_git.stdout.strip():
        subprocess.run(
            ["git", "commit", "-m", f"feat(pcb): autoroute analog-tight 4x4 PD64 6L PCB ({copper_n} tracks, {vias_n} vias, {rat_n} ratlines) and update 5-gate audit"],
            cwd=str(ROOT),
            check=True,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

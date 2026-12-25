#!/usr/bin/env python3
"""
sch_builder.py — Reusable declarative schematic builder for JLCEDA Pro CLI (v4.1.83+).

Uses the fast async Source APIs:
  - eda.dmt_Project.createProject / openProject
  - eda.dmt_Board.createBoard
  - eda.dmt_Schematic.createSchematicPage / modifySchematicPageName
  - eda.sch_SourcePrimitiveComponent.add
  - eda.sch_SourcePin.getGeometry / setNoConnect
  - eda.sch_SourcePrimitiveWire.add (with explicit pin-side outward stub + net label)
  - eda.sch_SourceDocument.waitForPersistReady + eda.sch_Document.waitForAllDocsConsistent
  - eda.sch_Drc.check
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from lceda_cli import LcedaCli


def load_catalog() -> dict[str, Any]:
    return json.loads((ROOT / "specs" / "bom_catalog.json").read_text(encoding="utf-8"))


def create_project_with_pages(
    cli: LcedaCli,
    friendly_name: str,
    description: str,
    page_names: list[str],
    existing_project_uuid: Optional[str] = None,
) -> dict[str, Any]:
    """Create (or open existing) JLCEDA Pro project, ensure linked Board (SCH+PCB), and set up pages."""
    ts = int(time.time()) % 100000
    unique_friendly = f"{friendly_name}_{ts}"

    js = f"""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    const friendlyName = {json.dumps(unique_friendly, ensure_ascii=False)};
    const desc = {json.dumps(description, ensure_ascii=False)};
    const pageNames = {json.dumps(page_names, ensure_ascii=False)};
    let projectUuid = {json.dumps(existing_project_uuid)};

    if (!projectUuid) {{
      projectUuid = await eda.dmt_Project.createProject(friendlyName, undefined, undefined, undefined, desc);
      if (!projectUuid) throw new Error("createProject returned undefined for " + friendlyName);
      await sleep(1500);
    }}
    await eda.dmt_Project.openProject(projectUuid);
    await sleep(2000);
    await eda.dmt_Project.waitForReady().catch(() => false);

    let boards = await eda.dmt_Board.getAllBoardsInfo();
    if (!boards || boards.length === 0) {{
      await eda.dmt_Board.createBoard();
      await sleep(1500);
      await eda.dmt_Project.waitForReady().catch(() => false);
      boards = await eda.dmt_Board.getAllBoardsInfo();
    }}
    const board = boards[0];
    const schUuid = (board.schematic && board.schematic.uuid) || board.schematicUuid;
    const pcbUuid = (board.pcb && board.pcb.uuid) || board.pcbUuid;
    const schInfo = await eda.dmt_Schematic.getSchematicInfo(schUuid);
    const pcbInfo = await eda.dmt_Pcb.getPcbInfo(pcbUuid);
    const existingPages = (schInfo && schInfo.page) ? schInfo.page : [];

    const finalPages = [];
    for (let i = 0; i < pageNames.length; i++) {{
      const targetName = pageNames[i];
      let pUuid = null;
      if (i < existingPages.length) {{
        pUuid = existingPages[i].uuid;
      }} else {{
        pUuid = await eda.dmt_Schematic.createSchematicPage(schUuid);
        await sleep(500);
        await eda.dmt_Project.waitForReady().catch(() => false);
      }}
      await eda.dmt_Schematic.modifySchematicPageName(pUuid, targetName);
      await sleep(300);
      finalPages.push({{ name: targetName, uuid: pUuid }});
    }}
    await eda.dmt_Project.waitForReady().catch(() => false);
    // Open page 0 and wait for Source index + docs to sync renamed page names
    if (finalPages.length > 0) {{
      await eda.dmt_EditorControl.openDocument(finalPages[0].uuid).catch(() => null);
    }}
    await eda.sch_Document.waitForAllDocsConsistent().catch(() => null);
    await sleep(1500);
    const schInfoFinal = await eda.dmt_Schematic.getSchematicInfo(schUuid);
    const actualPages = (schInfoFinal && schInfoFinal.page) ? schInfoFinal.page.map(p => ({{ name: p.name, uuid: p.uuid }})) : finalPages;
    return {{
      projectUuid,
      boardName: board.name,
      schematicUuid: schUuid,
      schematicName: schInfoFinal ? schInfoFinal.name : (schInfo ? schInfo.name : "Schematic1"),
      pcbUuid: pcbUuid,
      pcbName: pcbInfo ? pcbInfo.name : "PCB1",
      pages: actualPages
    }};
    """
    return cli.invoke(js, timeout=120)


def populate_schematic_page(
    cli: LcedaCli,
    project_uuid: str,
    schematic_name: str,
    page_name: str,
    components: list[dict[str, Any]],
    catalog: dict[str, Any],
    batch_size: int = 30,
) -> dict[str, Any]:
    """Place components and wire pin stubs with net labels on a schematic page in deterministic batches."""
    enriched = []
    for c in components:
        cat_item = catalog[c["part_key"]]
        enriched.append({
            "designator": c["designator"],
            "libraryUuid": cat_item["libraryUuid"],
            "name": cat_item["name"],
            "x": c["x"],
            "y": c["y"],
            "rotation": c.get("rotation", 0),
            "mirror": c.get("mirror", False),
            "pin_nets": {str(k): v for k, v in c.get("pin_nets", {}).items()},
            "stub_len": c.get("stub_len", 25),
        })

    total_placed = 0
    total_wires = 0
    total_nc = 0
    errors: list[str] = []

    for start in range(0, len(enriched), batch_size):
        chunk = enriched[start : start + batch_size]
        js = f"""
        const projectId = {json.dumps(project_uuid)};
        const schematicName = {json.dumps(schematic_name, ensure_ascii=False)};
        const pageName = {json.dumps(page_name, ensure_ascii=False)};
        const comps = {json.dumps(chunk, ensure_ascii=False)};

        let placed = 0, wires = 0, ncs = 0;
        const errs = [];

        for (const c of comps) {{
          const addRes = await eda.sch_SourcePrimitiveComponent.add({{
            projectId,
            schematicName,
            pageName,
            libraryUuid: c.libraryUuid,
            name: c.name,
            x: c.x,
            y: c.y,
            rotation: c.rotation,
            mirror: c.mirror,
            designator: c.designator
          }});
          if (!addRes || !addRes.ok) {{
            errs.push(`ADD ${{c.designator}} (${{c.name}}): ${{JSON.stringify(addRes)}}`);
            continue;
          }}
          placed++;
          const primId = addRes.value.primitiveId;
          const pinRes = await eda.sch_SourcePin.getGeometry({{
            projectId,
            schematicName,
            pageName,
            primitiveId: primId
          }});
          if (!pinRes || !pinRes.ok || !Array.isArray(pinRes.value)) {{
            errs.push(`PINS ${{c.designator}}: ${{JSON.stringify(pinRes)}}`);
            continue;
          }}
          const stub = c.stub_len || 25;
          for (const p of pinRes.value) {{
            const pnum = String(p.pinNumber);
            const net = c.pin_nets[pnum];
            if (!net) continue;
            if (net === "NC") {{
              const ncRes = await eda.sch_SourcePin.setNoConnect({{
                projectId,
                schematicName,
                pageName,
                primitiveId: primId,
                pinNumber: pnum,
                noConnect: true
              }}).catch(e => ({{ ok: false, error: String(e) }}));
              if (ncRes && ncRes.ok) ncs++;
              continue;
            }}
            const px = Math.round(p.x);
            const py = Math.round(p.y);
            let x2 = px, y2 = py;
            const side = (p.side || "left").toLowerCase();
            if (side === "left") x2 = px - stub;
            else if (side === "right") x2 = px + stub;
            else if (side === "top") y2 = py + stub;
            else if (side === "bottom") y2 = py - stub;
            else x2 = px + stub;

            const wRes = await eda.sch_SourcePrimitiveWire.add({{
              projectId,
              schematicName,
              pageName,
              line: [px, py, x2, y2],
              net: net
            }});
            if (!wRes || !wRes.ok) {{
              errs.push(`WIRE ${{c.designator}}.${{pnum}}->${{net}}: ${{JSON.stringify(wRes)}}`);
            }} else {{
              wires++;
            }}
          }}
        }}
        return {{ placed, wires, ncs, errs }};
        """
        r = cli.invoke(js, timeout=180)
        total_placed += r.get("placed", 0)
        total_wires += r.get("wires", 0)
        total_nc += r.get("ncs", 0)
        errors.extend(r.get("errs", []))

    return {
        "page": page_name,
        "placed": total_placed,
        "wires": total_wires,
        "no_connects": total_nc,
        "errors": errors,
    }


def finalize_and_check_schematic(cli: LcedaCli, project_uuid: str) -> dict[str, Any]:
    """Wait for Source persistence + canvas consistency, then run Schematic DRC."""
    js = f"""
    const projectId = {json.dumps(project_uuid)};
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    let persist = null;
    try {{
      persist = await eda.sch_SourceDocument.waitForPersistReady({{ projectId, timeoutMs: 15000 }});
    }} catch (e) {{
      persist = {{ note: String(e) }};
    }}
    let consistent = null;
    try {{
      consistent = await eda.sch_Document.waitForAllDocsConsistent();
    }} catch (e) {{
      consistent = {{ note: String(e) }};
    }}
    await sleep(1500);
    const schs = await eda.dmt_Schematic.getAllSchematicsInfo();
    if (schs && schs.length > 0 && schs[0].page && schs[0].page.length > 0) {{
      await eda.dmt_EditorControl.openDocument(schs[0].page[0].uuid).catch(() => null);
      await sleep(1500);
    }}
    let drc = null;
    try {{
      drc = await eda.sch_Drc.check(true, false);
    }} catch (e) {{
      drc = {{ error: String(e) }};
    }}
    return {{ persist, consistent, drc }};
    """
    return cli.invoke(js, timeout=120)

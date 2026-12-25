---
name: easyeda-pcb-audit
description: >-
  End-to-end EasyEDA Pro (嘉立创EDA专业版) CLI design, pre-layout AFE gate,
  and post-route PCB audit skill. Closes the gap between KiCad 10 audit gates
  (pcb-route-audit, kicad-board-review) and EasyEDA Pro CLI workflows:
  LCSC library UUID resolution, SCH_Source persistence barriers, native DRC +
  cross-designator same-net pad clearance (> 0, easyeda-api-skill#29),
  ANGLE-01 45-degree chamfer / zero-90/acute check, external IC Pin-1
  silkscreen dot verification, and save->reload->fresh readback signoff.
---

# EasyEDA Pro End-to-End CLI Design & Audit Skill (`easyeda-pcb-audit`)

本技能补齐 `EasyEDA_Workspace` 相对 KiCad 10 工作流（`pcb-route-audit` + `kicad-board-review` + `afe-prelayout-review`）的自动化设计与终审门禁缺口，专用于 **嘉立创EDA专业版 CLI（`lceda-pro v4.1.70+`）** 从 0 到 1 建库、画原理图、布板、复核与导出制造包。

## 1. CLI 驱动与会话安全门禁

1. **版本与连接探针**：每次会话先运行 `doctor`、`mode query`、`session list`，确认 `connected: true` 与 `versionMatch: true`。
2. **macOS 沙盒回退**：若直接执行 `LCEDA-Pro` 触发 Electron `sandbox_extension_issue_file_to_process` 段错误，直接通过本地 `node` 运行 `Contents/Resources/app/cli-node.js` 并注入 `LCEDA_CLI_CTX`（含 `endpointName`、`version`、`identity`、`userDataDir`、`onlineService`）与已打开的桌面客户端通信。
3. **写前目标校验**：任何写入前必须校验当前 `project.uuid` 与 `document.uuid`，严禁跨工程误写。
4. **写后持久化屏障**：
   - 原理图 `SCH_Source*` 写入后必须检查内层 `res.ok` 并等待 `waitForPersistReady` / `waitForAllDocsConsistent`。
   - 关键批次完成后执行 **`save → reload → fresh readback`**，以真实回读对象数/网表/渲染图作为落盘依据。

## 2. 器件选型与立创官方库解析门禁

- 严禁手拼无封装/无料号假器件。统一通过 `eda.lib_Device.getByLcscIds([...])` 或 `eda.lib_Device.batchSearchDevices(...)` 获取系统库 `uuid` 与 `libraryUuid`，落地至 `specs/bom_catalog.json`。
- 引入关键芯片（TIA、MUX、SAR ADC、LDO、基准源、连接器）前，对照数据手册核对引脚编号、封装尺寸、Pin-1 方向与散热焊盘（EPAD）。

## 3. 原理图签核门禁（Sim-before-Layout + ERC）

1. **AFE 五项硬门禁**：在锁定原理图进入 PCB 之前，完成动态轨裕量（≥ 250 mV）、跨级绝对最大额定值与上电时序、高阻节点防悬空下拉、SPICE 输入寄生电容补齐及 4 项 LTspice 边界仿真（AC 相位裕度 ≥ 45°、整机 RSS 噪声、双向建立时间 < 0.5 LSB、过载钳位/上电/BBM）。
2. **原理图 DRC/ERC 与网表核验**：调用 `eda.sch_Drc.check` 确认零错误，导出网表核对所有关键网络与电源轨连通性。

## 4. PCB 投板前五项程序化审计门禁

导出 Gerber / BOM / CPL 前必须通过全部 5 项程序化审计，任一失败即阻断交付：

1. **GATE-DRC（原生 DRC）**：运行 `eda.pcb_Drc.check(true, false, true)`，要求 `0` Error、`0` 未连接飞线。
2. **GATE-PAD-CLR（跨位号同网络焊盘粘连盲区 — `easyeda-api-skill#29`）**：遍历 `eda.pcb_PrimitivePad.getAll()`，对所有不同位号（`componentDesignator` 不同）且同层/通孔的焊盘计算实际外接边缘净距（edge-to-edge clearance），硬性要求严格 `> 0`（零粘连、零相切、零重叠）。
3. **GATE-ANGLE-01（45° 倒角纪律）**：遍历 `eda.pcb_PrimitiveLine.getAll()`，按 `(net, layer)` 构建邻接图，检测任意共享端点的两段走线夹角，要求 **零 90° 直角拐弯、零 `< 90°` 锐角（酸蚀陷阱）**，全部为 45° 倒角（135° 内角）或平滑过渡。
4. **GATE-PIN1-DOT（芯片外置 1 脚丝印方向点）**：遍历所有 IC/运放/ADC/MUX/LDO/基准源/二极管/连接器封装，核查顶层/底层丝印层（`TopSilkLayer` / `BottomSilkLayer`）在封装本体外侧、紧邻 Pin 1 处存在清晰实心圆点（Ø `0.4–0.6 mm`），且不压焊盘或阻焊开窗。
5. **GATE-VISUAL（渲染自检与制造包闭环）**：导出顶层/底层渲染截图、Gerber、钻孔、BOM、坐标文件（CPL）与网表，目视/视觉复核丝印清晰度、铺铜孤岛、M6/光学定位孔净空与接插件方向。

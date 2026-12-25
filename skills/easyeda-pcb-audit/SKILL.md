---
name: easyeda-pcb-audit
description: >-
  End-to-end EasyEDA Pro (嘉立创EDA专业版) CLI design, pre-layout AFE gate,
  and executable 11-gate (auto-extending to 14-gate for weak-light TIA boards
  via pin-pd-tia-pcb mapping) post-route PCB audit skill (`tools/easyeda_pcb_audit.py`).
  Closes the full gap between KiCad 10 audit gates (pcb-route-audit 9-gate +
  kicad-board-review) and EasyEDA Pro CLI workflows: LCSC UUID resolution,
  SCH_Source persistence barriers, stackup/fanout-before-autoroute ordering,
  pre-autoroute weak-light TIA locking (SUM_CH single-via, V_BIAS_MID star-guard,
  B.Cu/In1.Cu NO_POURS keepouts), real-time pour netlist existence whitelist
  (GATE-NET-EXIST), native DRC + cross-designator same-net pad clearance (> 0,
  easyeda-api-skill#29), ANGLE-01 (incl. micro-chamfer folding), LOOP-01,
  PLANE-01, PWRVIA-01 (EPAD POFV & decoupling-cap GND via proximity), VIA-01,
  DETOUR-01, BROADSIDE-01, external IC Pin-1 silkscreen dot verification,
  REGR-01 regression diff, GATE-TIA-SUM, GATE-TIA-GUARD, GATE-TIA-KEEPOUT,
  dual XLSX+CSV BOM/CPL delivery, and save->reload->fresh readback signoff.
---

# EasyEDA Pro End-to-End CLI Design & 11/14-Gate Audit Skill (`easyeda-pcb-audit`)

本技能补齐 `EasyEDA_Workspace` 相对 KiCad 10 工作流（`pcb-route-audit` 9 门禁 + `kicad-board-review` + `afe-prelayout-review`）的自动化设计与终审门禁缺口，专用于 **嘉立创EDA专业版 CLI（`lceda-pro v4.1.70+`）** 从 0 到 1 建库、画原理图、布板、物理几何精修、11 门禁（弱光 TIA 板按需自动扩展至 14 门禁）自动化签核与双格式制造包交付。

> **弱光 TIA 物理规范真源（防 Skill 膨胀声明）**：本技能**不另建重叠的独立 TIA Skill**，统一以工作区既有 [`pin-pd-tia-pcb`](../../../.agents/skills/pin-pd-tia-pcb/SKILL.md) 作为 PIN 光电二极管 / 弱光 TIA 模拟前端物理规则的唯一真源，仅在下方提供 EasyEDA Pro 专属 API 执行映射与 3 项按需触发的弱光硬门禁。

## 1. CLI 驱动、编辑锁探针与持久化屏障

1. **版本与连接探针**：每次会话先运行 `doctor`、`mode query`、`session list`，确认 `connected: true` 与 `versionMatch: true`。
2. **macOS 沙盒回退**：若直接执行 `LCEDA-Pro` 触发 Electron `sandbox_extension_issue_file_to_process` 段错误，直接通过本地 `node` 运行 `Contents/Resources/app/cli-node.js` 并注入 `LCEDA_CLI_CTX` 与已打开的桌面客户端通信。
3. **写前目标校验与编辑锁探针**：任何写入前必须校验当前 `project.uuid` 与 `document.uuid`，并先调用一次 `eda.pcb_Document.save()` 确认返回 `true`（排除 `SYS_ApiError: 当前文档未激活或没有编辑权限`）。批量删除图元时必须循环读取 `getAll()` 直至剩余数为 `0`（嘉立创EDA 批量 `delete(ids)` 存在约 25–30% 静默丢弃）。
4. **写后持久化屏障**：
   - 原理图 `SCH_Source*` 写入后必须检查内层 `res.ok`、等待 `waitForPersistReady` / `waitForAllDocsConsistent`，并对每个已改页显式调用 `eda.sch_Document.save()`。
   - PCB 关键批次完成后必须执行 **`save → closeDocument → openDocument → waitForDocumentReady → fresh readback`**，以重载后的真实对象数、网表与原生 DRC 结果作为落盘依据。

## 2. 器件选型与布线前拓扑锁定红线

- **官方库解析**：统一通过 `eda.lib_Device.getByLcscIds([...])` 或 `eda.lib_Device.batchSearchDevices(...)` 获取系统库 `uuid` 与 `libraryUuid`，落地至 `specs/bom_catalog.json`；引入 QFN/MSOP-EP/连接器前逐项核对数据手册机械尺寸与引脚映射。
- **布线前 4 项硬顺序红线（严禁“裸跑自动布线后再事后补铺铜”）**：
  1. **动态网名白名单校验**：任何铺铜、星形干道、过孔脚本严禁硬编码未核验网络名，必须先从实时 `eda.pcb_PrimitivePad.getAll()` 或 `.tel` 网表校验目标网名存在性（不存在立即报错中止，彻底堵死 EasyEDA API 静默创建空铜皮的陷阱）。
  2. **EPAD 裸露焊盘正下方盘中孔**：从实时焊盘坐标读取所有 QFN/MSOP-EP 裸露焊盘中心与实际所属网络（注意负压 LDO 散热焊盘可能是 `N5V_IN` 等非地网络，严禁想当然连到 `AGND`！），在焊盘正下方打 2×2 免费盘中散热孔（`0.20 / 0.35 mm` POFV）。
  3. **去耦电容就近回地过孔**：为全部 2-pin SMD 退耦电容的 `AGND`/`GND` 焊盘在 **`≤ 1.5 mm`** 内就近打好直连内层参考平面的过孔，避免自动布线器拉出长距离外层地线环。
  4. **弱光 TIA 前端前置锁定（`pin-pd-tia-pcb` → EasyEDA Pro 执行映射）**：**调用自动布线器前，必须先参数化锁定 `SUM_CH` 单孔直达、`V_BIAS_MID` 保护栏与局部挖空**——由脚本读取当前 EasyEDA PCB 自身器件实时焊盘坐标（严禁复制第三方板卡绝对坐标），先锁定：（a）每路 `SUM_CH*` 仅 `1` 颗过孔直穿 `F.Cu`→`B.Cu`、严禁进入 `In1–In4` 内层；（b）每颗四运放（如 `AD8608`）中心 `V_BIAS_MID` 星形过孔 + 4 路对称辐射线（直连 Pin 3/5/10/12）+ 隔离 `SUM_CH` 与电源脚（Pin 4/11）的双侧等电位保护栏；（c）在 `B.Cu`（`L=2`）与 `In1.Cu`（`L=15`）通过 `eda.pcb_PrimitiveRegion.create(layer, poly, [7], name)`（`EPCB_PrimitiveRegionRuleType.NO_POURS = 7`）为全部 `SUM_CH*` 节点添加局部禁止覆铜挖空并执行 `rebuildAllCopperRegions()`。

## 3. 原理图签核门禁（Sim-before-Layout + ERC）

1. **AFE 五项硬门禁**：锁定原理图进入 PCB 前完成动态轨裕量（≥ 250 mV）、跨级绝对最大额定值与上电时序、高阻节点防悬空下拉、SPICE 输入寄生电容补齐及 4 项 LTspice 边界仿真（AC 相位裕度 ≥ 45°、整机 RSS 噪声、双向建立时间 < 0.5 LSB、过载钳位/上电/BBM）。
2. **原理图 DRC/ERC 与网表核验**：调用 `eda.sch_Drc.check` 确认零错误，导出 `.tel` 网表核对所有关键网络与电源轨连通性。

## 4. PCB 投板前 11 项基础 + 按需 3 项弱光 TIA 门禁（`tools/easyeda_pcb_audit.py`）

导出 Gerber / BOM / CPL 前必须执行 `python3 tools/easyeda_pcb_audit.py`（支持 `--tia-audit` 显式开启；当板级网表检测到 `SUM_CH*` 网络时**自动激活 3 项弱光 TIA 硬门禁**，升级为 14 门禁；非 TIA 板保持标准 11 门禁）并全部 `PASS`（零 `ERROR`），任一阻断项失败禁止发布与投板：

| 门禁 | 检测内容 | 阻断标准与说明 |
| :--- | :--- | :--- |
| **`GATE-DRC`** | 原生 `eda.pcb_Drc.check(true, false, true)` + `getRatlines()` | 必须 `total_errors === 0` 且 `ratlines === 0`。 |
| **`GATE-PAD-CLR`** | 跨位号（含同网络）焊盘实际外接边缘净距（`easyeda-api-skill#29` 盲区） | 严格 `> 0`（零粘连、零相切、零重叠）。 |
| **`GATE-NET-EXIST`** | 全部铺铜网名对实时 PCB 焊盘网表的存在性白名单校验 + 非零面积 | 任何铺铜指向不存在网名或面积为 `0` 立即 `ERROR`（防静默空铜皮）。 |
| **`GATE-ANGLE-01`** | 同层 `≤ 95°` 拐角、`< 85°` 锐角酸蚀陷阱及**微倒角折叠锐角**（桥接段 `≤ max(0.12 mm, 1×W)`） | 零违规；强制 45° 倒角（`≥ 106°`）或平滑 120° Y 节点过渡。 |
| **`GATE-LOOP-01`** | 同网同层 `180°` 折返发夹线与共线自重叠（`> 0.06 mm`） | 零违规。 |
| **`GATE-PLANE-01`** | 多层板有内层参考平面时，外层（`F.Cu`/`B.Cu`）`> 10 mm` 冗余地线桥接或闭合地环 | 零违规（就近过孔直连内层平面）。 |
| **`GATE-PWRVIA-01`** | 大面积电源/EPAD 焊盘（`≥ 3.0 mm²`）`0.8 mm` 内同网本地过孔数 + 2-pin 退耦电容 GND 焊盘距最近地过孔距离 | EPAD `0` 孔 `ERROR`；退耦电容 `> 4.0 mm` `WARN`、`≥ 6.0 mm` `ERROR`（工程目标 `≤ 1.5 mm`）。 |
| **`GATE-VIA-01`** | 非电源信号网同网非端点过孔擦边净距（含 1-hop `0.45 mm` 倒角豁免与焊盘内盘中孔豁免） | `< 0.05 mm` 报 `ERROR`（信号过孔推荐 `0.20/0.35 mm` POFV 释放净空）。 |
| **`GATE-DETOUR-01`** | 2-pin/3-pin 非电源信号总长 vs 曼哈顿 MST（`MST ≥ 5 mm`） | 超过 `2.0×` 报 `ERROR`。 |
| **`GATE-BROADSIDE-01`** | 未被参考平面隔离的相邻信号层平行宽边重叠（横向偏移 `≤ 0.25 mm`） | 重叠 `> 5.0 mm` 报 `WARN`。 |
| **`GATE-PIN1-DOT`** | 全部 IC 与连接器封装本体外侧、紧邻 Pin 1 的顶/底层丝印实心方向点（Ø `0.4–0.6 mm`） | 缺失即 `ERROR`，且不得压焊盘或阻焊开窗。 |
| **`GATE-TIA-SUM`** *(按需)* | 全部 `SUM_CH*` 高阻光电二极管求和节点走线长度、过孔数与层分布 | 每通道过孔数 **`== 1`**、**`0` 通道进入内层（`In1–In4`）**、中位长度 **`≤ 14.0 mm`**、最大长度 **`≤ 18.0 mm`**。 |
| **`GATE-TIA-GUARD`** *(按需)* | 全部四运放 TIA（`U_TIA_Q*` / `AD8608`）中心等电位星形过孔与双侧护栏 | 芯片中心封装区内必有 `1` 颗 `V_BIAS_MID` 星形过孔、`4` 条对称辐射线直连 Pin 3/5/10/12，及位于 Pin 2/3、5/6、9/10、12/13 之间隔离 `SUM_CH` 与电源脚（Pin 4/11）的双侧 `V_BIAS_MID` 等电位保护栏。 |
| **`GATE-TIA-KEEPOUT`** *(按需)* | 全部 `SUM_CH*` 节点局部铺铜挖空（`PCB_PrimitiveRegion` `NO_POURS`） | 必须在 `B.Cu`（`L=2`）与 `In1.Cu`（`L=15`）存在覆盖全部 `SUM_CH*` 焊盘与短线投影的 `NO_POURS` 禁止覆铜区域，杜绝 `AGND` 实心铜皮紧贴高阻求和节点。 |
| **`GATE-REGR-01`** | 可选 `--snapshot` / `--regression` 返工回归对比 | 拦截新增飞线、丢网与线宽缩水（`> 10%`）。 |

## 5. 双格式制造包与独立物理场签核（`GATE-VISUAL`）

- 导出 `fab/` 时必须同时输出 **`.xlsx` 与 `.csv`** 两套 BOM / CPL（CPL 单行单个位号，与 BOM 位号严格 1:1 对齐），以及 Gerber、钻孔与 Allegro `.tel` 网表，并通过独立 `audit_release.py` 核验。
- 导出顶层、底层、内层星形电源层及全 6 层渲染 PNG，逐张视觉复核丝印清晰度、铺铜完整性、M6/光学定位孔净空、Pin-1 外置方向点与接插件方向。
- 对 4 层及以上高密度模拟/电源板，在 `.gitignore` 隔离的 `work/` 中通过只读 Gerber/Drill/TEL 桥梁复用独立 `route_audit.py`（9 门禁）、`KiPI`（DC/AC 电源完整性）与 `FYTA`（板级热 FEM）完成独立终审签核。

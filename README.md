# PD64 EasyEDA Pro AI Agent 自动化硬件工程套件

`#嘉立创EDA AI生态热身赛`

本仓库面向 **嘉立创EDA AI 驱动硬件开发工具生态热身赛（AI Agent 赛道）**，提供一套基于 **嘉立创EDA专业版（JLCEDA Pro v4.1.126+）CLI** 与可扩展 Agent Skills 的全流程自动化原理图构建、6 层 PCB 确定性布局、星形低阻配电与 45°/120° 走线优化、五项 AFE 物理仿真门禁对齐与五项程序化 PCB 审计工具链，并以 **64 通道光学光电二极管阵列采集板（`PD64_EasyEDA_Rev1`）** 作为生产级验收案例完成从 0 到 1 的独立设计、零 DRC 签核与制板文件闭环。

---

## 1. 核心能力与仓库架构

本工具链全程通过 JLCEDA Pro CLI（`lceda-pro` / `cli-node.js` + `eda.*` API）驱动，不照搬第三方 EDA 工程文件，包含：

- **`tools/lceda_cli.py`**：macOS 沙箱兼容的 JLCEDA Pro CLI Python 封装，支持自动探测活跃会话与分段 `invoke`。
- **`tools/resolve_parts.py` → `specs/bom_catalog.json` & `specs/pin_maps.json`**：通过 `eda.lib_Device.search` / `eda.lib_Device.get` / `eda.lib_Symbol.getGeometry` 自动解析并锁定 **37/37** 颗立创商城（LCSC）真实器件与 **19** 类核心符号的精确引脚号与几何位置。
- **`tools/sch_builder.py`**：基于 `SCH_SourcePrimitiveComponent` 与 `SCH_SourcePrimitiveWire` 的声明式原理图构建引擎，支持多页（`P1..P6`）批量落位、精确引脚连线与 `waitForAllDocsConsistent()` 一致性同步。
- **`tools/pcb_builder.py` & `tools/apply_analog_tight_layout.py`**：6 层板叠层配置、闭合 `BOARD_OUTLINE` Polyline 板框、4× M6 NPTH 定位孔、**4×4 模拟紧耦双面确定性布局**（16 颗 `AD8608` 按 `16.0 × 13.0 mm` 单元格紧耦排布，`C_TIA` 去耦电容紧贴电源脚 `< 1.8 mm`，`R_F`/`C_F` 反馈环紧贴反相输入脚 `< 1.5 mm`，实测跨位号最小焊盘净距 `0.3785 mm` / `14.9 mil`）。
- **`tools/route_local_stars_and_pours.py` & `tools/optimize_pcb_angles.py`**：按嘉立创 6 层免费盘中孔工艺（`0.20 / 0.35 mm`）配置 DRC 过孔规则、清除/去重违规过孔、在内电信号层（`Inner2`/`Inner4`）构建 4 组关键网络 16 mil 45° 星形拓扑主干（`VREF_2V50`、`PD_BIAS`、`VDD_TIA_2V80`、`VSS_TIA_N2V10`）、构建并经 `rebuildAllCopperRegions()` 完整重建 9 块实心铺铜（Top/Bot/Inner1/Inner3 `AGND` + 5 颗 LDO 顶层高优先级散热铜皮），并对全板铜膜走线执行防同网交叉与安全间距校验的 45° 倒角 / 120° Y 型拐点精修。
- **`skills/easyeda-pcb-audit/SKILL.md` & `tools/easyeda_pcb_audit.py`**：补齐嘉立创EDA本地技能生态的程序化 PCB 审计 Skill（已同步索引至工作区 `AGENTS.md`），实现 5 项硬门禁自动化检查与 `save → reload → fresh readback` 签核。
- **`tools/export_fab_and_renders.py`**：一键通过 CLI 导出 6 层 Gerber（含钻孔与飞针测试）、BOM、SMT 坐标（CPL）、Allegro `.tel` 网表与分层视觉渲染图。

```text
pd64-easyeda-agent/
├── README.md                          # 本文档（含实测验收矩阵、渲染图与 3 个可运行测试用例）
├── skills/
│   └── easyeda-pcb-audit/SKILL.md     # 新增补齐的 EasyEDA Pro 程序化 PCB 审计技能
├── specs/
│   ├── bom_catalog.json               # 37/37 经立创官方库实测锁定的器件清单
│   └── pin_maps.json                  # 19 类核心符号的实测引脚几何映射
├── tools/
│   ├── lceda_cli.py                   # JLCEDA Pro CLI 通信封装
│   ├── resolve_parts.py               # 立创商城器件库自动解析器
│   ├── sch_builder.py                 # 声明式原理图自动构建引擎
│   ├── pcb_builder.py                 # 6 层 PCB 确定性布局引擎
│   ├── apply_analog_tight_layout.py   # 4×4 模拟紧耦背面 TIA 单元格布局器
│   ├── route_local_stars_and_pours.py # 6L 过孔规则、9 块实心铺铜重建与星形主干核验
│   ├── optimize_pcb_angles.py         # 防同网交叉与安全间距校验的 45°/120° 走线精修器
│   ├── easyeda_pcb_audit.py           # 5 项程序化 PCB 审计引擎（含真实跨位号净距与 Pin-1 检查）
│   ├── audit_and_save_pcb.py          # 铺铜重建、保存与 5 项审计汇总
│   ├── export_fab_and_renders.py      # Gerber/BOM/CPL/网表与分层视觉渲染图自动导出器
│   └── run_all_cases.py               # 一键运行 TC1/TC2/TC3 测试套件
├── cases/
│   ├── tc1_single_tia_afe.py          # TC1：单通道 SFH2704 + AD8608 + OPA320 + MCP33131 链路
│   ├── tc2_asymmetric_power_tree.py   # TC2：非对称低噪声 LDO 电源树与 ADR4525 基准
│   └── tc3_pd64_full_board.py         # TC3：PD64_EasyEDA_Rev1 64 通道完整采集板（6 页原理图 + 6 层 PCB）
├── projects/
│   └── PD64_EasyEDA_Rev1_77131.eprj2  # 最终 0-DRC 嘉立创EDA专业版完整工程包（6.5 MB）
├── fab/
│   ├── PD64_EasyEDA_Rev1_Gerber.zip   # 6 层制板 Gerber + PTH/NPTH 钻孔 + 飞针测试（20 文件）
│   ├── PD64_EasyEDA_Rev1_BOM.xlsx     # 立创 SMT BOM 清单
│   ├── PD64_EasyEDA_Rev1_CPL.xlsx     # 立创 SMT 坐标文件（mm）
│   └── PD64_EasyEDA_Rev1_PCB.tel      # Allegro 导出网表（325 网络，与原理图 100% 对齐）
├── docs/renders/
│   ├── pd64_top_render.png            # 顶层铜皮、5 颗 LDO 散热铜岛、8×8 光阵与 Pin-1 丝印自检图
│   ├── pd64_bottom_render.png         # 底层 AGND 铜皮、4×4 TIA 紧耦阵列与 J_SPI 自检图
│   ├── pd64_inner_stars_render.png    # Inner2/Inner4 四组 16 mil 45° 星形拓扑主干自检图
│   └── pd64_full_6l_render.png        # 6 层全视图自检图
├── sim/
│   └── ltspice_rev4_1_signoff/        # Rev4.1 LTspice 10 项签核网表与报告（112 KB）
└── audits/
    ├── tc1_report.json                # TC1 实测验收报告
    ├── tc2_report.json                # TC2 实测验收报告
    ├── tc3_pd64_schematic_report.json # TC3 6 页原理图实测验收报告
    ├── tc3_pd64_pcb_build.json        # TC3 6 层 PCB 最终 0-DRC 审计摘要
    └── tc3_pd64_pcb_audit.json        # TC3 完整 DRC 与几何审计原始输出
```

---

## 2. 实测验收矩阵（Verified Acceptance Matrix）

### 2.1 AFE 五项硬门禁与 LTspice 签核基准（`sim/ltspice_rev4_1_signoff`）

| 门禁编号 | 工程验收项 | 目标阈值 | LTspice 签核实测结果 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **AFE-G1** | 动态轨压裕量（TIA 输出到正轨） | $\ge 250\text{ mV}$ | `+2.80 V` 正轨（相对 `2.50 V` 满量程留出 `300 mV`），消除轨贴附慢恢复 | **PASS** |
| **AFE-G2** | 跨级过载钳位与上电时序安全 | `AIN+ < VREF + 0.3 V = 2.80 V` | `OPA320` 采用 `+2.74 V` 供电，1 µA 强光过载峰值钳位在 **`2.7305 V`**（裕量 `69.5 mV`）；上电瞬态 `MAX[V(AIN+)-(VREF+0.3V)] = -305.4 mV` | **PASS** |
| **AFE-G3** | 高阻节点防浮空下拉 | MUX 关断态漏电偏移 $< 1\text{ mV}$ | `MUX_EN0/1` 配置 `24.9 kΩ` 下拉，`R_PD_MUX_Q1..4 = 1 MΩ`（`100 pA` 漏电下 `V(MUX) = 359 µV`） | **PASS** |
| **AFE-G4** | 输入电容与带宽-噪声协同 | 相位裕度 $> 60^\circ$，无尖峰 | `RF = 20 MΩ (2×10 MΩ)` + `CF = 1.5 pF C0G`：`f_-3dB = 5.34 kHz`，`PM = 76.3°`，`0.000 dB` 尖峰；全链噪声 `5.99 pArms` (`3.14 LSB`) | **PASS** |
| **AFE-G5** | 全量程双向建立时间（`RISO = 330 Ω`） | $< 0.5\text{ LSB}$ @ 5 µs & 16 µs | 升级 `RISO` 至 `330 Ω`（`C25104`）：**`+0.37 LSB @ 5 µs (200 kSPS)`**，**`+0.27 LSB @ 16 µs (62.5 kSPS)`** | **PASS** |

### 2.2 嘉立创EDA CLI 与 5 项 PCB 审计验收矩阵（`save → reload → fresh readback` 实测）

| 门禁编号 | 检查项 | 验收标准 | TC3 (`PD64_EasyEDA_Rev1`) 最终实测结果 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **SCH-SYNC** | 多页原理图器件与连线完整性 | 486 器件、0 报错、网表 100% 同步至 PCB | **6 页原理图（`P1..P6`）、486/486 器件、1,386 引脚连线、325 网络、0 报错**；PCB `Netlist Error = 0` | **PASS** |
| **MECH-COMP** | 机械与主控接口 1:1 兼容 | `116×116 mm` 6 层板、4×M6 NPTH 孔、8×8 `4 mm` 光阵、`J_SPI` 2×20 底置 | 板框、4×M6 孔 `(8,8)/(108,8)/(8,108)/(108,108)`、8×8 `SFH2704` 居中 `(58,58)`、`J_SPI` 位于 `(58,15.5)` 全部精确落位 | **PASS** |
| **STAR-POUR** | 4 组关键星形主干、6L 过孔与 9 块实心铺铜 | `VREF_2V50`/`PD_BIAS`/`VDD_TIA_2V80`/`VSS_TIA_N2V10` 连通星形主干；9/9 实心铺铜重建可见 | DRC 过孔规则按嘉立创 6L 免费盘中孔设为 `0.20 / 0.35 mm`（622 过孔：`560×12/24 mil` + `62×8/14 mil`）；四组网络均具备 16 mil 内层星形主干（`VREF_2V50`: 70 段 L18、`PD_BIAS`: 21 段 L16、`VDD_TIA_2V80`: 42 段 L16/L18、`VSS_TIA_N2V10`: 68 段 L16/L18）；**9/9 块实心铺铜**（Top/Bot/In1/In3 `AGND` + 5 颗 LDO 顶层散热铜皮：`VDD_TIA_2V80`/`VSS_TIA_N2V10`/`VDD_BUF_2V74`/`VDD_3V3_ADC`/`VDD_1V8_ADC`）经 `rebuildAllCopperRegions()` 完整灌铜 | **PASS** |
| **GATE-DRC** | 嘉立创EDA 原生 DRC 终审 | `Clearance = 0`、`Physical = 0`、`Connection = 0`、`Netlist = 0`、`Ratlines = 0` | **486 器件 / 1,431 焊盘 / 5,823 铜线 / 622 过孔 / 9 块铺铜（9/9 重建） / 0 飞线**；重载后 DRC **`total_errors = 0`**（`Clearance=0, Physical=0, Connection=0, Netlist=0`） | **PASS** |
| **GATE-PAD-CLR** | 跨位号同/异网络焊盘防桥连（`easyeda-api-skill#29`） | 所有跨位号焊盘边缘净距严格 $> 0$ | 扫描全部 **1,427** 个器件焊盘：最小跨位号边缘净距 **`14.9 mil (0.3785 mm)`**，**`violation_count = 0`** | **PASS** |
| **GATE-PIN1-DOT** | 芯片外置 Pin-1 丝印方向点覆盖 | 所有 IC/连接器外置丝印方向点且不压焊盘 | 核查全部 **43/43** 颗 IC 与连接器（含底部 `J_SPI` 40P）：**`missing_count = 0`**（全部位于 Pin 1 外侧 `<= 180 mil` 且避开焊盘） | **PASS** |
| **GATE-ANGLE-01** | 走线折角精修（45° 倒角 / 120° Y 节） | 压低/清零 90° 与锐角拐点，优先保护高阻模拟线 | 由自动布线基线 **`654` → `71`（降幅 `-89.1%`）**；高阻 `SUM_CH01..64`/`TIA_OUT_01..64` 由 **`274` → `24`（降幅 `-91.2%`）**；自由空间 2 度直角拐点清零（剩余 71 处均为 0.65 mm 间距焊盘/过孔密集扇出交点，严格保留以确保 0 间距 DRC） | **OPTIMIZED (-89.1%)** |
| **GATE-VISUAL** | 分层渲染视觉自检与制板包导出 | 导出 Top/Bottom/内层/全层渲染图及 Gerber/BOM/CPL | 4 张高清渲染图（`docs/renders/`）视觉复核通过；Gerber 20 文件（含 6 层铜皮+钻孔+飞针测试）、BOM、CPL 与 Allegro 网表完整归档至 `fab/` | **PASS** |

---

## 3. 视觉渲染自检图（`docs/renders/`）

| 顶层铜皮、5 颗 LDO 散热铜岛与 8×8 光阵 (`Top`) | 底层 AGND 铜皮与 4×4 TIA 紧耦阵列 (`Bottom`) |
| :---: | :---: |
| ![Top Layer Render](docs/renders/pd64_top_render.png) | ![Bottom Layer Render](docs/renders/pd64_bottom_render.png) |
| **Inner2 / Inner4 四组 16 mil 45° 星形拓扑主干** | **6 层完整叠层与布线全视图 (`Full 6L`)** |
| ![Inner Star Trunks Render](docs/renders/pd64_inner_stars_render.png) | ![Full 6L Render](docs/renders/pd64_full_6l_render.png) |

---

## 4. 环境安装与快速运行

### 4.1 前置条件
1. 安装 **嘉立创EDA专业版（JLCEDA Pro v4.1.70+，本仓库实测版本 v4.1.126）** 并打开桌面客户端。
2. Python `3.10+` 与 Node.js（用于直接调用客户端内置 `cli-node.js`）。

### 4.2 运行 3 个可复现测试用例与审计/导出

```bash
cd /Users/yongchenji/Documents/PCBdraw/EasyEDA_Workspace/pd64-easyeda-agent

# 0. 可选：重新解析并校验 37 颗立创官方库器件
python3 tools/resolve_parts.py

# TC1：单通道 TIA + OPA320 + MCP33131 AFE 最小验证工程
python3 cases/tc1_single_tia_afe.py

# TC2：非对称低噪声 LDO 电源树 + ADR4525 基准与抗浮空偏置工程
python3 cases/tc2_asymmetric_power_tree.py

# TC3：PD64_EasyEDA_Rev1 64 通道完整采集板（6 页原理图 + 6 层 PCB 布局、铺铜、审计与制板导出）
python3 cases/tc3_pd64_full_board.py
python3 tools/route_local_stars_and_pours.py
python3 tools/audit_and_save_pcb.py
python3 tools/export_fab_and_renders.py
```

### 4.3 实测运行结果汇总

| 测试用例 | 工程名称 | 实测规模与验证结果 | 实测结果文件 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **TC1** | `TC1_SingleCh_TIA_AFE_Demo` | 14 器件 / 51 引脚连线 / 0 报错 | `audits/tc1_report.json` | **PASS** |
| **TC2** | `TC2_Asymmetric_PowerTree_v1` | 38 器件 / 109 引脚连线 / 0 报错 | `audits/tc2_report.json` | **PASS** |
| **TC3** | `PD64_EasyEDA_Rev1` | 6 页 / **486 器件 / 1,386 连线 / 325 网络 / 0 报错** + 4×4 模拟紧耦 6 层 PCB（**5,823 铜线 / 622 过孔 / 0 飞线 / 9/9 实心铺铜重建 / 0 DRC 错误 / 43/43 Pin-1 丝印 / 0 焊盘粘连**） | `audits/tc3_pd64_schematic_report.json`, `audits/tc3_pd64_pcb_build.json`, `audits/tc3_pd64_pcb_audit.json`, `fab/` | **PASS (0 DRC & FAB READY)** |

---

## 5. 新增本地技能说明（`easyeda-pcb-audit`）

参考 KiCad 10 成熟工作流中的 `pcb-route-audit` 与 `kicad-board-review`，本仓库新增了可复用的 `skills/easyeda-pcb-audit/SKILL.md`（同步安装于 `EasyEDA_Workspace/.agents/skills/easyeda-pcb-audit/SKILL.md`），针对 EasyEDA Pro 填补以下审查盲区：
- **GATE-DRC**：调用 `eda.pcb_Drc.check(true, false, true)` 并结构化输出各类型 DRC 错误计数，要求重载后清零。
- **GATE-PAD-CLR**：针对 `easyeda-api-skill#29` 漏报的跨位号同网络焊盘桥连问题，遍历 `PCB_PrimitiveComponent.getAllPinsByPrimitiveId` 逐对计算真实旋转矩形边缘净距。
- **GATE-ANGLE-01**：遍历所有铜膜走线共享端点，拦截 90° 与锐角走线，配合 `tools/optimize_pcb_angles.py` 执行防同网交叉 45°/120° 精修。
- **GATE-PIN1-DOT**：核查所有 IC/连接器（含长封装 2×20 接插件）Pin-1 焊盘外侧丝印方向点覆盖（防贴片遮挡与压焊盘）。
- **GATE-STATS & GATE-VISUAL**：汇总器件、焊盘、走线、过孔、铺铜与飞线统计，并导出分层视觉渲染图与 Gerber/BOM/CPL 制板包。

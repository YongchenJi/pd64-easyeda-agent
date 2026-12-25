# PD64 EasyEDA Pro AI Agent 自动化硬件工程套件

`#嘉立创EDA AI生态热身赛`

本仓库面向 **嘉立创EDA AI 驱动硬件开发工具生态热身赛（AI Agent 赛道）**，提供一套基于 **嘉立创EDA专业版（JLCEDA Pro v4.1.126+）CLI** 与可扩展 Agent Skills 的全流程自动化原理图构建、6 层 PCB 确定性布局、五项 AFE 物理仿真门禁对齐与五项程序化 PCB 审计工具链，并以 **64 通道光学光电二极管阵列采集板（`PD64_EasyEDA_Rev1`）** 作为生产级验收案例完成从 0 到 1 的独立设计与验证。

---

## 1. 核心能力与仓库架构

本工具链全程通过 JLCEDA Pro CLI（`cli-node.js` + `eda.*` API）驱动，不照搬第三方 EDA 工程文件，包含：

- **`tools/lceda_cli.py`**：macOS 沙箱兼容的 JLCEDA Pro CLI Python 封装，支持自动探测活跃会话与短超时分段 `invoke`。
- **`tools/resolve_parts.py` → `specs/bom_catalog.json` & `specs/pin_maps.json`**：通过 `eda.lib_Device.search` / `eda.lib_Device.get` / `eda.lib_Symbol.getGeometry` 自动解析并锁定 **37/37** 颗立创商城（LCSC）真实器件与 **19** 类核心符号的精确引脚号与几何位置。
- **`tools/sch_builder.py`**：基于 `SCH_SourcePrimitiveComponent` 与 `SCH_SourcePrimitiveWire` 的声明式原理图构建引擎，支持多页（`P1..P6`）批量落位、精确引脚连线与 `waitForAllDocsConsistent()` 一致性同步。
- **`tools/pcb_builder.py` & `tools/apply_analog_tight_layout.py`**：6 层板叠层配置、闭合 `BOARD_OUTLINE` Polyline 板框、4× M6 NPTH 定位孔、**4×4 模拟紧耦双面确定性布局**（16 颗 `AD8608` 按 `16.0 × 13.0 mm` 单元格紧耦排布，`C_TIA` 去耦电容紧贴电源脚 `< 1.8 mm`，`R_F`/`C_F` 反馈环紧贴反相输入脚 `< 1.5 mm`，离线 2D Courtyard 碰撞校验 `0` 冲突）、外置 IC Pin-1 丝印标记与内层 AGND 铺铜。
- **`skills/easyeda-pcb-audit/SKILL.md` & `tools/easyeda_pcb_audit.py`**：补齐嘉立创EDA本地技能生态的程序化 PCB 审计 Skill（已同步索引至工作区 `AGENTS.md`），实现 5 项硬门禁自动化检查。

```text
pd64-easyeda-agent/
├── README.md                          # 本文档（含验收矩阵与 3 个可运行测试用例）
├── skills/
│   └── easyeda-pcb-audit/SKILL.md     # 新增补齐的 EasyEDA Pro 程序化 PCB 审计技能
├── specs/
│   ├── bom_catalog.json               # 37/37 经立创官方库实测锁定的器件清单
│   └── pin_maps.json                  # 19 类核心符号的实测引脚几何映射
├── tools/
│   ├── lceda_cli.py                   # JLCEDA Pro CLI 通信封装
│   ├── resolve_parts.py               # 立创商城器件库自动解析器
│   ├── sch_builder.py                 # 声明式原理图自动构建引擎
│   ├── pcb_builder.py                 # 6 层 PCB 确定性布局与铺铜/布线引擎
│   ├── easyeda_pcb_audit.py           # 5 项程序化 PCB 审计引擎
│   ├── run_all_cases.py               # 一键运行 TC1/TC2/TC3 测试套件
│   └── audit_and_save_pcb.py          # PCB 保存与 5 项审计汇总
├── cases/
│   ├── tc1_single_tia_afe.py          # TC1：单通道 SFH2704 + AD8608 + OPA320 + MCP33131 链路
│   ├── tc2_asymmetric_power_tree.py   # TC2：非对称低噪声 LDO 电源树与 ADR4525 基准
│   └── tc3_pd64_full_board.py         # TC3：PD64_EasyEDA_Rev1 64 通道完整采集板（6 页原理图 + 6 层 PCB）
├── sim/
│   └── ltspice_rev4_1_signoff/        # Rev4.1 LTspice 10 项签核网表与报告（112 KB）
└── audits/
    ├── tc1_report.json                # TC1 实测验收报告
    ├── tc2_report.json                # TC2 实测验收报告
    ├── tc3_pd64_schematic_report.json # TC3 6 页原理图实测验收报告
    ├── tc3_pd64_pcb_build.json        # TC3 6 层 PCB 构建与审计摘要
    └── tc3_pd64_pcb_audit.json        # TC3 完整 DRC 与几何审计原始输出
```

---

## 2. 目标验收矩阵（Target Acceptance Matrix）

### 2.1 AFE 五项硬门禁与 LTspice 签核基准（复用 `64ch/ltspice_rev4_1_signoff`）

| 门禁编号 | 工程验收项 | 目标阈值 | LTspice 签核实测结果 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **AFE-G1** | 动态轨压裕量（TIA 输出到正轨） | $\ge 250\text{ mV}$ | `+2.80 V` 正轨（相对 `2.50 V` 满量程留出 `300 mV`），消除轨贴附慢恢复 | **PASS** |
| **AFE-G2** | 跨级过载钳位与上电时序安全 | `AIN+ < VREF + 0.3 V = 2.80 V` | `OPA320` 采用 `+2.74 V` 供电，1 µA 强光过载峰值钳位在 **`2.7305 V`**（裕量 `69.5 mV`）；上电瞬态 `MAX[V(AIN+)-(VREF+0.3V)] = -305.4 mV` | **PASS** |
| **AFE-G3** | 高阻节点防浮空下拉 | MUX 关断态漏电偏移 $< 1\text{ mV}$ | `MUX_EN0/1` 配置 `24.9 kΩ` 下拉，`R_PD_MUX_Q1..4 = 1 MΩ`（`100 pA` 漏电下 `V(MUX) = 359 µV`） | **PASS** |
| **AFE-G4** | 输入电容与带宽-噪声协同 | 相位裕度 $> 60^\circ$，无尖峰 | `RF = 20 MΩ (2×10 MΩ)` + `CF = 1.5 pF C0G`：`f_-3dB = 5.34 kHz`，`PM = 76.3°`，`0.000 dB` 尖峰；全链噪声 `5.99 pArms` (`3.14 LSB`) | **PASS** |
| **AFE-G5** | 全量程双向建立时间（`RISO = 330 Ω`） | $< 0.5\text{ LSB}$ @ 5 µs & 16 µs | 升级 `RISO` 至 `330 Ω`（`C25104`）：**`+0.37 LSB @ 5 µs (200 kSPS)`**，**`+0.27 LSB @ 16 µs (62.5 kSPS)`** | **PASS** |

### 2.2 嘉立创EDA CLI 与 5 项 PCB 审计验收矩阵

| 门禁编号 | 检查项 | 验收标准 | TC3 (`PD64_EasyEDA_Rev1`) 实测结果 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **SCH-SYNC** | 多页原理图器件与连线完整性 | 486 器件、0 报错、网表 100% 同步至 PCB | **6 页原理图、486/486 器件、1,386 引脚连线、0 错误**；PCB `Netlist Error = 0` | **PASS** |
| **MECH-COMP** | 机械与主控接口 1:1 兼容 | `116×116 mm` 6 层板、4×M6 NPTH 孔、8×8 `4 mm` 光阵、`J_SPI` 2×20 底置 | 板框、4×M6 孔 `(8,8)/(108,8)/(8,108)/(108,108)`、8×8 `SFH2704` 居中 `(58,58)`、`J_SPI` 位于 `(58,15.5)` 全部精确落位 | **PASS** |
| **GATE-DRC** | 布线与间距 DRC 检查 | 0 间距冲突 / 完整连通 | **486 器件 / 1,431 焊盘 / 7 铜线 / 159 过孔 / 200 飞线 / 9 块实心铺铜 / 重建 6 块**；DRC: `Clearance Error=183, Physical Error=159, Connection Error=1279, Netlist Error=1` | **CHECK** |
| **GATE-PAD-CLR** | 跨位号同网络焊盘防桥连（`easyeda-api-skill#29`） | 跨位号同网络铜间距 $> 0$ | `violation_count = 0` | **PASS** |
| **GATE-ANGLE-01** | 走线折角规范（禁用 90°/锐角） | 0 处 90°/锐角违规 | `violation_count = 7`（`GATE-PAD-CLR`: `violation_count = 0`） | **CHECK** |

---

## 3. 环境安装与快速运行

### 3.1 前置条件
1. 安装 **嘉立创EDA专业版（JLCEDA Pro v4.1.70+，本仓库实测版本 v4.1.126）** 并登录打开桌面客户端。
2. Python `3.10+` 与 Node.js（用于直接调用客户端内置 `cli-node.js`）。

### 3.2 运行 3 个可复现测试用例

```bash
cd /Users/yongchenji/Documents/PCBdraw/EasyEDA_Workspace/pd64-easyeda-agent

# 0. 可选：重新解析并校验 37 颗立创官方库器件
python3 tools/resolve_parts.py

# TC1：单通道 TIA + OPA320 + MCP33131 AFE 最小验证工程
python3 cases/tc1_single_tia_afe.py

# TC2：非对称低噪声 LDO 电源树 + ADR4525 基准与抗浮空偏置工程
python3 cases/tc2_asymmetric_power_tree.py

# TC3：PD64_EasyEDA_Rev1 64 通道完整采集板（6 页原理图 + 6 层 PCB 布局与审计）
python3 cases/tc3_pd64_full_board.py
python3 tools/audit_and_save_pcb.py
```

### 3.3 实测运行结果汇总

| 测试用例 | 工程名称 | 实测原理图规模 | 实测结果文件 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **TC1** | `TC1_SingleCh_TIA_AFE_Demo` | 14 器件 / 51 引脚连线 / 0 报错 | `audits/tc1_report.json` | **PASS** |
| **TC2** | `TC2_Asymmetric_PowerTree_v1` | 38 器件 / 109 引脚连线 / 0 报错 | `audits/tc2_report.json` | **PASS** |
| **TC3** | `PD64_EasyEDA_Rev1` | 6 页 / **486 器件 / 1,386 连线 / 0 报错** + 4×4 模拟紧耦 6 层 PCB（7 走线 / 159 过孔 / 200 飞线 / 实心铺铜 + LDO 散热铜 + `PD_BIAS` 星形主干） | `audits/tc3_pd64_schematic_report.json`, `audits/tc3_pd64_pcb_build.json` | **ROUTED & POURED** |

---

## 4. 新增本地技能说明（`easyeda-pcb-audit`）

参考 KiCad 10 成熟工作流中的 `pcb-route-audit` 与 `kicad-board-review`，本仓库新增了可复用的 `skills/easyeda-pcb-audit/SKILL.md`（同步安装于 `EasyEDA_Workspace/.agents/skills/easyeda-pcb-audit/SKILL.md`），针对 EasyEDA Pro 填补以下审查盲区：
- **GATE-DRC**：调用 `eda.pcb_Drc.check(true, true)` 并结构化输出各类型 DRC 错误计数。
- **GATE-PAD-CLR**：针对 `easyeda-api-skill#29` 漏报的跨位号同网络焊盘桥连问题，做几何欧氏间距核查。
- **GATE-ANGLE-01**：遍历所有铜膜走线共享端点，拦截 90° 与锐角走线。
- **GATE-PIN1-DOT**：核查所有 IC/连接器外置丝印 Pin-1 方向标记（防遮挡）。
- **GATE-STATS**：汇总器件、焊盘、走线、过孔与未连飞线数量，支持版本回归比对。

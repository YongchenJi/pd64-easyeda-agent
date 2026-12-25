# PD64 EasyEDA Pro AI Agent 自动化硬件工程套件

`#嘉立创EDA AI生态热身赛`

本仓库面向 **嘉立创EDA AI 驱动硬件开发工具生态热身赛（AI Agent 赛道）**，提供一套基于 **嘉立创EDA专业版（JLCEDA Pro v4.1.126+）CLI** 与可扩展 Agent Skills 的全流程自动化原理图构建、6 层 PCB 确定性布局、星形低阻配电与 45°/120° 走线精修、五项 AFE 物理仿真门禁对齐与 **11 项可执行程序化 PCB 审计引擎**，并以 **64 通道光学光电二极管阵列采集板（`PD64_EasyEDA_Rev1`）** 作为生产级验收案例，完整跑通 **“首版 0-DRC → 独立 9 门禁 / KiPI / FYTA 审出隐藏缺陷 → 二轮硬件整改闭环清零 → 双格式制板包签核”** 的真实工程迭代。

---

## 1. 核心能力与仓库架构

本工具链全程通过 JLCEDA Pro CLI（`lceda-pro` / `cli-node.js` + `eda.*` API）驱动，不照搬第三方 EDA 工程文件，包含：

- **`tools/lceda_cli.py`**：macOS 沙箱兼容的 JLCEDA Pro CLI Python 封装，支持自动探测活跃会话与分段 `invoke`。
- **`tools/resolve_parts.py` → `specs/bom_catalog.json` & `specs/pin_maps.json`**：通过 `eda.lib_Device.search` / `eda.lib_Device.get` / `eda.lib_Symbol.getGeometry` 自动解析并锁定 **37/37** 颗立创商城（LCSC）真实器件与 **19** 类核心符号的精确引脚号与几何位置。
- **`tools/sch_builder.py`**：基于 `SCH_SourcePrimitiveComponent` 与 `SCH_SourcePrimitiveWire` 的声明式原理图构建引擎，支持多页（`P1..P6`）批量落位、精确引脚连线、`waitForAllDocsConsistent()` 一致性同步与逐页落盘校验。
- **`tools/pcb_builder.py` & `tools/apply_analog_tight_layout.py`**：6 层板叠层配置、闭合 `BOARD_OUTLINE` Polyline 板框、4× M6 NPTH 定位孔、**4×4 模拟紧耦双面确定性布局**（16 颗 `AD8608` 按 `16.0 × 13.0 mm` 单元格紧耦排布，`C_TIA` 去耦电容紧贴电源脚 `< 1.8 mm`，`R_F`/`C_F` 反馈环紧贴反相输入脚 `< 1.5 mm`，实测跨位号最小焊盘净距 `0.3785 mm` / `14.9 mil`）。
- **`tools/polish_pours_thermal_star.py` & `tools/add_ep_and_decap_vias.py`**：实时 PCB 焊盘网名白名单校验（杜绝 EasyEDA API 静默创建空铜皮）、9 块实心铺铜重建（4 层 `AGND` + 5 颗 LDO 顶层高优先级散热铜皮：`VDD_TIA_2V80`、`VSS_TIA_N2V10`、`VDD_BUF_2V74`、`VDD_3V3_ADC`、`VDD_1V8_ADC`）、3 颗 MSOP-EP 裸露焊盘正下方 **2×2 免费盘中散热孔**（`0.20 / 0.35 mm` POFV，含 `U_LDO_N.13` 的 `N5V_IN` 非地散热焊盘）及全板去耦电容就近回地过孔（`≤ 1.5 mm`）。
- **`tools/clean_agnd_and_loops.py`、`tools/close_agnd_pockets.py`、`tools/polish_routing_all_gates.py` & `tools/finalize_routing_zero.py`**：二轮布线几何全项精修流水线——清除外层冗余 `AGND` 长地线与闭合地环、清理 LDO 散热铜皮内部重叠走线与发夹折返、将 495 颗信号过孔缩孔为嘉立创 6L 免费 `0.20 / 0.35 mm` POFV 以清零非端点擦边、拉直全部 `> 2.0×` 绕线，并将全板 90°/锐角/微倒角彻底清零（`GATE-ANGLE-01 = 0`）。
- **`skills/easyeda-pcb-audit/SKILL.md` & `tools/easyeda_pcb_audit.py`**：升级至 **11 门禁可执行程序化审计套件**（`GATE-DRC`、`GATE-PAD-CLR`、`GATE-NET-EXIST`、`GATE-ANGLE-01` 含微倒角折叠、`GATE-LOOP-01`、`GATE-PLANE-01`、`GATE-PWRVIA-01`、`GATE-VIA-01`、`GATE-DETOUR-01`、`GATE-BROADSIDE-01`、`GATE-PIN1-DOT` 及可选 `GATE-REGR-01`），强制 `save → closeDocument → openDocument → fresh readback` 落盘签核。
- **`tools/export_fab_and_renders.py`**：一键导出 6 层 Gerber ZIP（并解包至 `fab/gerber/` 供离线释放审计）、**双格式 BOM（`.xlsx` + UTF-8 `.csv`）**、**双格式 SMT 坐标 CPL（`.xlsx` + UTF-8 `.csv`）**、Allegro `.tel` 网表与 4 张高清分层视觉渲染图。

```text
pd64-easyeda-agent/
├── README.md                          # 本文档（含 R1->R2 对比矩阵、多物理场签核与渲染自检图）
├── skills/
│   └── easyeda-pcb-audit/SKILL.md     # 升级版 EasyEDA Pro 11 门禁程序化 PCB 审计技能
├── specs/
│   ├── bom_catalog.json               # 37/37 经立创官方库实测锁定的器件清单
│   └── pin_maps.json                  # 19 类核心符号的实测引脚几何映射
├── tools/
│   ├── lceda_cli.py                   # JLCEDA Pro CLI 通信封装
│   ├── resolve_parts.py               # 立创商城器件库自动解析器
│   ├── sch_builder.py                 # 声明式原理图自动构建引擎
│   ├── pcb_builder.py                 # 6 层 PCB 确定性布局引擎
│   ├── apply_analog_tight_layout.py   # 4×4 模拟紧耦背面 TIA 单元格布局器
│   ├── route_local_stars_and_pours.py # 6L 过孔规则、实心铺铜重建与星形主干核验
│   ├── polish_pours_thermal_star.py   # 实时网名校验版 9 块实心铺铜与 MSOP-EP 盘中散热孔脚本
│   ├── add_ep_and_decap_vias.py       # 12 颗 EPAD 盘中孔 + 52 颗去耦电容就近回地过孔脚本
│   ├── clean_agnd_and_loops.py        # 外层冗余 AGND 走线环与非地发夹折返清理器
│   ├── close_agnd_pockets.py          # 局部孤岛 AGND 焊盘最短过孔直连器
│   ├── polish_routing_all_gates.py    # 495 颗信号过孔缩孔 + 全局 45°/120° 几何精修器
│   ├── finalize_routing_zero.py       # 终局 0-ANGLE / 0-VIA-GRAZE / 0-DRC 精修与写入器
│   ├── easyeda_pcb_audit.py           # 11 门禁可执行程序化 PCB 审计引擎
│   ├── audit_and_save_pcb.py          # 铺铜重建、save->reload->fresh readback 与 11 门禁汇总
│   ├── export_fab_and_renders.py      # 双格式 Gerber/BOM/CPL/网表与分层渲染导出器
│   └── run_all_cases.py               # 一键运行 TC1/TC2/TC3 测试套件
├── cases/
│   ├── tc1_single_tia_afe.py          # TC1：单通道 SFH2704 + AD8608 + OPA320 + MCP33131 链路
│   ├── tc2_asymmetric_power_tree.py   # TC2：非对称低噪声 LDO 电源树与 ADR4525 基准
│   └── tc3_pd64_full_board.py         # TC3：PD64_EasyEDA_Rev1 64 通道完整采集板（6 页原理图 + 6 层 PCB）
├── projects/
│   └── PD64_EasyEDA_Rev1_77131.eprj2  # 最终 Round-2 0-DRC / 11-Gate PASS 完整工程包（10 MB）
├── fab/
│   ├── PD64_EasyEDA_Rev1_Gerber.zip   # 6 层制板 Gerber + PTH/NPTH 钻孔 + 飞针测试（20 文件）
│   ├── gerber/                        # 解包后的 6 层 Gerber 与钻孔文件（供 audit_release.py 校验）
│   ├── PD64_EasyEDA_Rev1_BOM.xlsx     # 立创 SMT BOM 清单（Excel）
│   ├── PD64_EasyEDA_Rev1_BOM.csv      # 标准 UTF-8 BOM 清单（CSV，37 物料行 / 486 位号）
│   ├── PD64_EasyEDA_Rev1_CPL.xlsx     # 立创 SMT 坐标文件（Excel，mm）
│   ├── PD64_EasyEDA_Rev1_CPL.csv      # 标准 UTF-8 SMT 坐标文件（CSV，486 单行位号）
│   └── PD64_EasyEDA_Rev1_PCB.tel      # Allegro 导出网表（325 网络，与原理图 100% 对齐）
├── docs/renders/
│   ├── pd64_top_render.png            # 顶层铜皮、5 颗 LDO 散热铜岛、8×8 光阵与 Pin-1 丝印自检图
│   ├── pd64_bottom_render.png         # 底层 AGND 铜皮、4×4 TIA 紧耦阵列与 EPAD 散热过孔自检图
│   ├── pd64_inner_stars_render.png    # Inner2/Inner4 四组 16 mil 45° 星形拓扑主干自检图
│   └── pd64_full_6l_render.png        # 6 层全视图自检图
├── sim/
│   └── ltspice_rev4_1_signoff/        # Rev4.1 LTspice 10 项签核网表与报告（112 KB）
└── audits/
    ├── tc1_report.json                # TC1 实测验收报告
    ├── tc2_report.json                # TC2 实测验收报告
    ├── tc3_pd64_schematic_report.json # TC3 6 页原理图实测验收报告
    ├── tc3_pd64_pcb_build.json        # TC3 Round-2 11 门禁 PCB 审计摘要
    ├── tc3_pd64_pcb_audit.json        # TC3 Round-2 11 门禁完整审计输出
    └── tc3_pd64_round2_signoff_summary.json # Round-1 vs Round-2 独立 9 门禁 / KiPI / FYTA / 交付核验对比摘要
```

---

## 2. 实测验收矩阵与 Round-1 → Round-2 硬件签核演进

### 2.1 AFE 五项硬门禁与 LTspice 签核基准（`sim/ltspice_rev4_1_signoff`）

| 门禁编号 | 工程验收项 | 目标阈值 | LTspice 签核实测结果 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **AFE-G1** | 动态轨压裕量（TIA 输出到正轨） | $\ge 250\text{ mV}$ | `+2.80 V` 正轨（相对 `2.50 V` 满量程留出 `300 mV`），消除轨贴附慢恢复 | **PASS** |
| **AFE-G2** | 跨级过载钳位与上电时序安全 | `AIN+ < VREF + 0.3 V = 2.80 V` | `OPA320` 采用 `+2.74 V` 供电，1 µA 强光过载峰值钳位在 **`2.7305 V`**（裕量 `69.5 mV`）；上电瞬态 `MAX[V(AIN+)-(VREF+0.3V)] = -305.4 mV` | **PASS** |
| **AFE-G3** | 高阻节点防浮空下拉 | MUX 关断态漏电偏移 $< 1\text{ mV}$ | `MUX_EN0/1` 配置 `24.9 kΩ` 下拉，`R_PD_MUX_Q1..4 = 1 MΩ`（`100 pA` 漏电下 `V(MUX) = 359 µV`） | **PASS** |
| **AFE-G4** | 输入电容与带宽-噪声协同 | 相位裕度 $> 60^\circ$，无尖峰 | `RF = 20 MΩ (2×10 MΩ)` + `CF = 1.5 pF C0G`：`f_-3dB = 5.34 kHz`，`PM = 76.3°`，`0.000 dB` 尖峰；全链噪声 `5.99 pArms` (`3.14 LSB`) | **PASS** |
| **AFE-G5** | 全量程双向建立时间（`RISO = 330 Ω`） | $< 0.5\text{ LSB}$ @ 5 µs & 16 µs | 升级 `RISO` 至 `330 Ω`（`C25104`）：**`+0.37 LSB @ 5 µs (200 kSPS)`**，**`+0.27 LSB @ 16 µs (62.5 kSPS)`** | **PASS** |

### 2.2 嘉立创EDA 11 门禁实测验收矩阵（`save → reload → fresh readback` 实测）

| 门禁编号 | 检查项 | Round-1 基线 (`463255d`) | Round-2 整改后实测 (`PD64_EasyEDA_Rev1`) | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **SCH-SYNC** | 6 页原理图器件与连线同步 | 486 器件 / 1,386 连线 / 325 网络 | 6 页全部持久化保存，重载后 PCB `Netlist Error = 0` | **PASS** |
| **GATE-DRC** | 嘉立创EDA 原生 DRC + 飞线 | `0` 错误 / `0` 飞线（5,823 线 / 622 孔） | **`0` 错误 / `0` 飞线**（4,941 铜线 / 723 过孔 / 9/9 重建铺铜，重载验证通过） | **PASS** |
| **GATE-PAD-CLR** | 跨位号同/异网络焊盘净距（`#29`） | `0` 违规，最小 `0.3785 mm (14.9 mil)` | **`0` 违规**，1,427 焊盘最小净距 **`0.3785 mm (14.9 mil)`** | **PASS** |
| **GATE-NET-EXIST** | 铺铜网名实时焊盘白名单校验 | 3 块 LDO 铜皮网名写错（静默空铜） | **9/9 实心铺铜 100% 命中实时网表**（已修正 `VDD_BUF_2V74`/`VDD_3V3_ADC`/`VDD_1V8_ADC`） | **PASS** |
| **GATE-ANGLE-01** | `≤ 95°` 折角 + 微倒角折叠锐角 | `71` 违规（含 `24` 处 `SUM`/`TIA`） | **`0` 违规**（`corner_le_95 = 0`, `micro_chamfer = 0`, `sum_tia = 0`） | **PASS** |
| **GATE-LOOP-01** | `180°` 折返发夹线与共线自重叠 | 未纳入首版脚本（独立审计检出 `211` 处） | **`0` 违规** | **PASS** |
| **GATE-PLANE-01** | 外层 `AGND` 冗余长桥接 / 闭合地环 | 未纳入首版脚本（独立审计检出 `26` 处） | **`0` 违规**（外层局部短连接最大 `3.42 mm`，零闭合环） | **PASS** |
| **GATE-PWRVIA-01** | EPAD 盘中孔 + 去耦电容回地过孔 | 3 颗 MSOP-EP `0` 盘中孔；26 颗去耦超标 | **3/3 MSOP-EP 全部 4 颗 2×2 盘中孔**（含 `U_LDO_N.13 N5V_IN`）；74 颗去耦电容 `65` 颗 `≤ 1.5 mm`、最远 `3.082 mm`，**`0 ERROR / 0 WARN`** | **PASS** |
| **GATE-VIA-01** | 非电源信号非端点过孔擦边 | 未纳入首版脚本（独立审计检出 `55` 处） | 495 颗过孔缩为 `0.20/0.35 mm` POFV + 1-hop Y 精修，**`0 ERROR`** | **PASS** |
| **GATE-DETOUR-01** | 2/3-pin 信号绕线比（`> 2.0×` MST） | `4` 条超标（最高 `2.38×`） | **`0` 违规**（`SCK_DRV_Q2`/`MUX_IN_22`/`42`/`43` 全部拉直，最大 **`1.92×`**） | **PASS** |
| **GATE-BROADSIDE-01** | 未屏蔽相邻内层平行宽边重叠 | `0 ERROR / 2 WARN` | **`0 ERROR / 1 WARN`**（仅 `MUX_A2`/`SPI_SCK_Q3` `9.26 mm` 提示） | **PASS** |
| **GATE-PIN1-DOT** | 全部 IC 与连接器外置 Pin-1 丝印点 | `43/43`（漏检 `J1`/`J2` 电源端子） | **`45/45`**（补齐 `J1`/`J2` 外置 Pin-1 防反插圆点，**`0` 缺失**） | **PASS** |

### 2.3 独立离线 9 门禁 / 交付包 / KiPI DC / FYTA 六层热 FEM 前后实测对比

在 `.gitignore` 隔离的 `work/` 中，通过解析导出 `Gerber (G04 Track Start..End) + Drill + FlyingProbe + .tel` 构造 1:1 忠实只读桥梁（精确匹配全部 **4,941** 段走线、**723** 颗过孔与 **9** 块填充铜区），运行完全独立的离线物理场与规则审计工具（完整数据见 [tc3_pd64_round2_signoff_summary.json](audits/tc3_pd64_round2_signoff_summary.json)）：

| 独立签核工具与维度 | Round-1 首版 (`463255d`) | Round-2 整改后实测 | 改善幅度 / 结论 |
| :--- | :---: | :---: | :--- |
| **`route_audit.py`（9 门禁总计）** | `458 ERROR / 96 WARN` | **`0 ERROR / 15 WARN`** | **ERROR 100% 清零（`-458`），`ROUTE AUDIT PASSED`** |
| ├ `LOOP-01`（发夹/重线/微环） | `211 ERROR` | **`0 ERROR`** | `-100%` |
| ├ `ANGLE-01`（90°/锐角/微倒角） | `136 ERROR / 3 WARN` | **`0 ERROR / 0 WARN`** | `-100%` |
| ├ `VIA-01`（非端点过孔擦边） | `55 ERROR / 82 WARN` | **`0 ERROR / 13 WARN`** | ERROR `-100%`，WARN `-84.1%` |
| ├ `PLANE-01`（外层冗余地线/地环） | `26 ERROR` | **`0 ERROR`** | `-100%` |
| ├ `PWRVIA-01`（EPAD/去耦地孔） | `26 ERROR / 9 WARN` | **`0 ERROR / 0 WARN`** | `-100%` |
| ├ `DETOUR-01`（`> 2.0×` 超长绕线） | `4 ERROR` | **`0 ERROR`** | `-100%` |
| └ `BROADSIDE-01`（相邻信号宽边） | `0 ERROR / 2 WARN` | **`0 ERROR / 2 WARN`** | `0 ERROR` |
| **`audit_release.py --layers 6 fab/`** | 缺 CSV BOM/CPL | **`files=26, errors=0, warnings=0`** | **6L Gerber + 钻孔 + 双格式 BOM/CPL 0 报错通过** |
| **FYTA 6L 热 FEM（`25 °C` 静止空气，`0.881 W`）** | `T_max = 33.68 °C` | **`T_max = 33.07 °C`** | **`-0.60 °C`**（整板温升仅 `8.07 °C`） |
| ├ `U_LDO_N`（`201 mW`, `N5V_IN` EPAD） | `33.52 °C` \| 过孔导热 `0.0 mW` | **`32.96 °C`** \| 过孔导热 **`64.78 mW (32.2%)`** | 盘中孔解锁 32.2% 纵向导热，降温 `-0.56 °C` |
| ├ `U_LDO_P`（`154 mW`, `AGND` EPAD） | `33.33 °C` \| 过孔导热 `0.0 mW` | **`32.63 °C`** \| 过孔导热 **`60.40 mW (39.2%)`** | 盘中孔解锁 39.2% 纵向导热，降温 `-0.70 °C` |
| ├ `U_LDO_4V0`（`25 mW`, `AGND` EPAD） | `30.42 °C` \| 过孔导热 `0.0 mW` | **`30.26 °C`** \| 过孔导热 **`9.59 mW (38.3%)`** | 修正 `VDD_BUF_2V74` 铜皮 + 盘中孔，降温 `-0.16 °C` |
| └ `U_LDO_3V3` / `U_LDO_1V8`（修正散热铜皮） | `30.64 / 27.76 °C` \| `0.0 / 0.0 mW` | **`30.44 / 27.74 °C`** \| **`6.56 / 1.30 mW`** | 修正 `VDD_3V3_ADC`/`VDD_1V8_ADC` 散热铜皮生效 |
| **KiPI v1.0.2 DC 压降（60 负载 / 8 VRM）** | `VREF 0.058 mV`, `1V8 0.960 mV`, `2V74 2.331 mV`, `3V3 9.030 mV`, `2V80 5.706 mV`, `-2V10 5.294 mV` | **`VREF 0.059 mV`**, **`1V8 0.955 mV`**, **`2V74 2.342 mV`**, **`3V3 8.984 mV`**, **`2V80 6.543 mV`**, **`-2V10 5.367 mV`** | 全部 6 路电源最差压降 `< 0.28%` 额定轨压，`VREF` 压降仅 `59 µV` |

---

## 3. 视觉渲染自检图（`docs/renders/`，Round-2 实测导出）

| 顶层铜皮、5 颗 LDO 散热铜岛、8×8 光阵与 Pin-1 丝印 (`Top`) | 底层 AGND 铜皮、4×4 TIA 紧耦阵列与 EPAD 散热过孔 (`Bottom`) |
| :---: | :---: |
| ![Top Layer Render](docs/renders/pd64_top_render.png) | ![Bottom Layer Render](docs/renders/pd64_bottom_render.png) |
| **Inner2 / Inner4 四组 16 mil 45° 星形拓扑主干** | **6 层完整叠层与布线全视图 (`Full 6L`)** |
| ![Inner Star Trunks Render](docs/renders/pd64_inner_stars_render.png) | ![Full 6L Render](docs/renders/pd64_full_6l_render.png) |

---

## 4. 环境安装与快速运行

### 4.1 前置条件
1. 安装 **嘉立创EDA专业版（JLCEDA Pro v4.1.70+，本仓库实测版本 v4.1.126）** 并打开桌面客户端。
2. Python `3.10+` 与 Node.js（用于直接调用客户端内置 `cli-node.js`）。

### 4.2 运行 3 个可复现测试用例与 11 门禁审计/导出

```bash
cd /Users/yongchenji/Documents/PCBdraw/EasyEDA_Workspace/pd64-easyeda-agent

# 0. 可选：重新解析并校验 37 颗立创官方库器件
python3 tools/resolve_parts.py

# TC1：单通道 TIA + OPA320 + MCP33131 AFE 最小验证工程
python3 cases/tc1_single_tia_afe.py

# TC2：非对称低噪声 LDO 电源树 + ADR4525 基准与抗浮空偏置工程
python3 cases/tc2_asymmetric_power_tree.py

# TC3：PD64_EasyEDA_Rev1 64 通道完整采集板（6 页原理图 + 6 层 PCB 布局、铺铜、11 门禁审计与双格式制板导出）
python3 cases/tc3_pd64_full_board.py
python3 tools/polish_pours_thermal_star.py
python3 tools/add_ep_and_decap_vias.py
python3 tools/audit_and_save_pcb.py
python3 tools/export_fab_and_renders.py
```

### 4.3 实测运行结果汇总

| 测试用例 | 工程名称 | 实测规模与验证结果 | 实测结果文件 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **TC1** | `TC1_SingleCh_TIA_AFE_Demo` | 14 器件 / 51 引脚连线 / 0 报错 | `audits/tc1_report.json` | **PASS** |
| **TC2** | `TC2_Asymmetric_PowerTree_v1` | 38 器件 / 109 引脚连线 / 0 报错 | `audits/tc2_report.json` | **PASS** |
| **TC3** | `PD64_EasyEDA_Rev1` | 6 页 / **486 器件 / 1,386 连线 / 325 网络 / 0 报错** + Round-2 6 层 PCB（**4,941 铜线 / 723 过孔 / 0 飞线 / 9/9 实心铺铜校验 / 0 DRC 错误 / 11/11 EasyEDA 门禁 PASS / 独立 9 门禁 `route_audit.py` 0 ERROR PASS / `audit_release.py` 0 错误 0 警告 / FYTA 33.07 °C**） | `audits/tc3_pd64_schematic_report.json`, `audits/tc3_pd64_pcb_build.json`, `audits/tc3_pd64_pcb_audit.json`, `audits/tc3_pd64_round2_signoff_summary.json`, `fab/` | **PASS (11/11 & 0-ERR SIGNOFF)** |

---

## 5. 本地技能演进说明（`easyeda-pcb-audit` v2.0）

针对 Round-1 0-DRC 后经独立多物理场与 9 门禁审查暴露的真实工程盲区，本仓库将 `skills/easyeda-pcb-audit/SKILL.md` 与 `tools/easyeda_pcb_audit.py` 升级为完整的 **11 门禁可执行审计套件**：
- **实时铺铜网名白名单（`GATE-NET-EXIST`）**：堵死 EasyEDA Pro 铺铜 API 对拼错网名静默不报错、生成空铜皮的隐患。
- **EPAD 盘中孔与去耦回地过孔门禁（`GATE-PWRVIA-01`）**：同时覆盖地网 EPAD（`AGND`）与非地散热 EPAD（如负压 LDO `N5V_IN`），并核验全部 2-pin SMD 去耦电容到最近内层地过孔的边缘距离。
- **外层平面冗余桥接与地环拦截（`GATE-PLANE-01` & `GATE-LOOP-01`）**：识别并清除多层板外层长距离 `AGND` 走线与闭合地环、180° 折返发夹线及共线重叠。
- **零 90°/锐角/微倒角折叠与非端点过孔擦边（`GATE-ANGLE-01` & `GATE-VIA-01` & `GATE-DETOUR-01`）**：与独立 `route_audit.py` 几何判定对齐（含微倒角桥接折叠与 1-hop `0.45 mm` 倒角豁免），彻底消除酸蚀陷阱、过孔擦边与超长绕线。
- **焊盘粘连盲区、全量 Pin-1 外置丝印点与双格式交付核验（`GATE-PAD-CLR`、`GATE-PIN1-DOT`、`GATE-VISUAL`）**：覆盖 `easyeda-api-skill#29` 同网跨位号粘连盲区、全部 IC 与电源/信号接插件 Pin-1 外置防反插方向点，以及 `save → reload → fresh readback` + 双格式 `.xlsx`/`.csv` BOM/CPL 交付闭环。

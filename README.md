# PD64 EasyEDA Pro AI Agent 自动化硬件工程套件

`#嘉立创EDA AI生态热身赛`

本仓库面向 **嘉立创EDA AI 驱动硬件开发工具生态热身赛（AI Agent 赛道）**，提供一套基于 **嘉立创EDA专业版（JLCEDA Pro v4.1.126+）CLI** 与可扩展 Agent Skills 的全流程自动化原理图构建、6 层 PCB 确定性布局、弱光 TIA 模拟前端参数化重构（单孔直达 `SUM_CH` + 四运放中心 `V_BIAS_MID` 等电位保护环 + `B.Cu`/`In1.Cu` 局部 `NO_POURS` 铺铜挖空）、五项 AFE 物理仿真门禁对齐与 **11/14 门禁可执行程序化 PCB 审计引擎**。

以 **64 通道弱光光电二极管阵列采集板（`PD64_EasyEDA_Rev1`）** 为生产级验收案例，本仓库完整保留 **“Round-1 首版 0-DRC → 独立 9 门禁 / KiPI / FYTA 审出隐藏缺陷 → Round-2 几何/电源/热全项整改清零 → Round-3 弱光 TIA 3 项噪声门禁补齐 + 参数化自主重构 + 14 门禁/多物理场全量闭环签核”** 的真实三轮工程演进历史。

> **工程基线来源与诚实边界声明（Baseline Provenance）**
>
> - **实板基线（`PD64_Rev4.1`）**：本仓库收录的 [PD64_Rev4_1_Hardware_Acceptance_Report.md](docs/baseline/PD64_Rev4_1_Hardware_Acceptance_Report.md) 记录了此前由 **KiCad + AI Agent** 完成设计并已完成实板打样与弱光实测的工程基线——在 Artix-7 FPGA 主机与 **50 cm 排线** 条件下实测全 64 路暗噪底中位 **`8.57 pArms`（`4.49 LSB`）**、2 帧平均 **`6.13 pArms`（`3.22 LSB`）**，在 `+5.10 nA` 室内背景光下精确还原 **`31.5 pA`（`16.5 LSB`）/`500 µs`** 弱光脉冲方波与 **`τ ≈ 33–36 µs`** 真实 TIA 阶跃沿，并实现 **`200 kSPS` 全速流采 `12,505 / 12,505` 帧零丢包**。
> - **本仓库自主复现工程（`PD64_EasyEDA_Rev1`）**：展示的是将这套弱光 AFE 物理规范（复用唯一物理真源 `pin-pd-tia-pcb`，不另建重叠 Skill）与自动化门禁体系完整迁移至 **嘉立创EDA专业版（JLCEDA Pro CLI）** 工具链后，由 AI Agent 读取当前 EasyEDA PCB 自身实时焊盘坐标**参数化自主设计**（严禁从 KiCad 工程复制或反推绝对坐标），并通过 **14 门禁 EasyEDA 审计 + 独立 9 门禁 + KiPI DC/AC 电源完整性 + FYTA 六层热有限元** 闭环验证的复现工程。
> - **实测边界标注**：`PD64_EasyEDA_Rev1` 在弱光 TIA 寄生参数（`64/64` `SUM_CH` 单孔直达且 `0/64` 进内层、中位 `10.89 mm` / 最大 `16.18 mm`）、`16/16` 中心 `V_BIAS_MID` 保护栏、`128` 处 `B.Cu`/`In1.Cu` 局部挖空、电源压降（`60/60` 负载 PASS）与 6 层散热仿真指标上已全面对齐原版 `PD64_Rev4.1` 实测基线；**EasyEDA 复现版本身的实板暗噪声与弱光实测数据待后续打板焊接后复测确认**。

---

## 1. 核心能力与仓库架构

本工具链全程通过 JLCEDA Pro CLI（`lceda-pro` / `cli-node.js` + `eda.*` API）驱动，不照搬第三方 EDA 工程文件，包含：

- **`tools/lceda_cli.py`**：macOS 沙箱兼容的 JLCEDA Pro CLI Python 封装，支持自动探测活跃会话与 `--code-file` 大载荷分段 `invoke`。
- **`tools/resolve_parts.py` → `specs/bom_catalog.json` & `specs/pin_maps.json`**：通过 `eda.lib_Device.search` / `eda.lib_Device.get` / `eda.lib_Symbol.getGeometry` 自动解析并锁定 **37/37** 颗立创商城（LCSC）真实器件与 **19** 类核心符号的精确引脚号与几何位置。
- **`tools/sch_builder.py`**：基于 `SCH_SourcePrimitiveComponent` 与 `SCH_SourcePrimitiveWire` 的声明式原理图构建引擎，支持多页（`P1..P6`）批量落位、精确引脚连线、`waitForAllDocsConsistent()` 一致性同步与逐页落盘校验。
- **`tools/pcb_builder.py` & `tools/apply_analog_tight_layout.py`**：6 层板叠层配置、闭合 `BOARD_OUTLINE` Polyline 板框、4× M6 NPTH 定位孔与初始双面布局。
- **`tools/polish_pours_thermal_star.py` & `tools/add_ep_and_decap_vias.py`**：实时 PCB 焊盘网名白名单校验（杜绝 EasyEDA API 静默创建空铜皮）、9 块实心铺铜重建（4 层 `AGND` + 5 颗 LDO 顶层高优先级散热铜皮：`VDD_TIA_2V80`、`VSS_TIA_N2V10`、`VDD_BUF_2V74`、`VDD_3V3_ADC`、`VDD_1V8_ADC`）、3 颗 MSOP-EP 裸露焊盘正下方 **2×2 免费盘中散热孔**（`0.20 / 0.35 mm` POFV，含 `U_LDO_N.13` 的 `N5V_IN` 非地散热焊盘）及全板去耦电容就近回地过孔（`≤ 1.5 mm`）。
- **`tools/apply_weak_light_tia_guard.py`** *(Round-3 核心)*：通用参数化弱光 TIA 模拟前端重构引擎——动态读取当前 EasyEDA PCB 自身 64 颗 `SFH2704`、16 颗 `AD8608`、`R_F*`、`C_F*`、`R_ISO*` 实时焊盘坐标（零外部坐标抄袭）：
  - 将 16 组 `B.Cu` TIA 单元格紧耦压实至光阵质心正下方 `10.2 × 12.0 mm` 网格（跨位号最小焊盘净距进一步提升至 **`0.4623 mm` / `18.2 mil`**）；
  - 重构全部 **64 条 `SUM_CH01..64` 单孔直达**（每通道严格 `1` 颗过孔、`0/64` 进内层，仅走 `F.Cu`+`B.Cu`，中位长度由 `20.50 mm` 压缩至 **`10.89 mm`**、最大由 `39.37 mm` 压缩至 **`16.18 mm`**）；
  - 为全部 **16 颗 `AD8608` 中心生成 `V_BIAS_MID` 星形过孔 + 4 路对称 120° 辐射线（Pin 3/5/10/12）+ 4 侧等电位保护栏**（隔离 `SUM_CH` 反相输入脚与 Pin 4/11 电源脚）；
  - 通过 `eda.pcb_PrimitiveRegion.create(..., [7], ...)`（`NO_POURS`）在 `B.Cu`（`64` 处）与 `In1.Cu`（`64` 处）生成共 **`128` 处 `SUM_CH` 局部禁止覆铜挖空区**；
  - 同步重构 `PD_BIAS`（16 组 `2×2` 120° 对称簇）、`VDD_TIA_2V80`、`VSS_TIA_N2V10`、`V_BIAS_MID`、`MUX_IN_01..64` 及 16 颗 `U_TIA_Q*` 外置底层 Pin-1 丝印方向点。
- **`skills/easyeda-pcb-audit/SKILL.md` & `tools/easyeda_pcb_audit.py`**：升级至 **11 门禁 + 按需自动激活 3 项弱光 TIA 门禁（共 14 门禁，`schema v3.0`）**，复用工作区 `pin-pd-tia-pcb` 唯一物理真源，强制 `save → closeDocument → openDocument → fresh readback` 落盘签核。
- **`tools/export_fab_and_renders.py`**：一键导出 6 层 Gerber ZIP（并解包至 `fab/gerber/` 供离线释放审计）、**双格式 BOM（`.xlsx` + UTF-8 `.csv`）**、**双格式 SMT 坐标 CPL（`.xlsx` + UTF-8 `.csv`）**、Allegro `.tel` 网表与 4 张高清分层视觉渲染图。

```text
pd64-easyeda-agent/
├── README.md                                  # 本文档（含 R1->R2->R3 演进矩阵、多物理场签核与渲染自检图）
├── skills/
│   └── easyeda-pcb-audit/SKILL.md             # 升级版 EasyEDA Pro 11/14 门禁程序化 PCB 审计技能（复用 pin-pd-tia-pcb）
├── specs/
│   ├── bom_catalog.json                       # 37/37 经立创官方库实测锁定的器件清单
│   └── pin_maps.json                          # 19 类核心符号的实测引脚几何映射
├── tools/
│   ├── lceda_cli.py                           # JLCEDA Pro CLI 通信封装（支持 --code-file）
│   ├── resolve_parts.py                       # 立创商城器件库自动解析器
│   ├── sch_builder.py                         # 声明式原理图自动构建引擎
│   ├── pcb_builder.py                         # 6 层 PCB 确定性布局引擎
│   ├── apply_analog_tight_layout.py           # 4×4 模拟紧耦背面 TIA 单元格初始布局器
│   ├── route_local_stars_and_pours.py         # 6L 过孔规则、实心铺铜重建与星形主干核验
│   ├── polish_pours_thermal_star.py           # 实时网名校验版 9 块实心铺铜与 MSOP-EP 盘中散热孔脚本
│   ├── add_ep_and_decap_vias.py               # 12 颗 EPAD 盘中孔 + 52 颗去耦电容就近回地过孔脚本
│   ├── clean_agnd_and_loops.py                # 外层冗余 AGND 走线环与非地发夹折返清理器
│   ├── close_agnd_pockets.py                  # 局部孤岛 AGND 焊盘最短过孔直连器
│   ├── polish_routing_all_gates.py            # 495 颗信号过孔缩孔 + 全局 45°/120° 几何精修器
│   ├── finalize_routing_zero.py               # Round-2 0-ANGLE / 0-VIA-GRAZE / 0-DRC 精修器
│   ├── apply_weak_light_tia_guard.py          # Round-3 参数化单孔 SUM_CH、V_BIAS_MID 中心保护环与 128 处 NO_POURS 挖空重构器
│   ├── easyeda_pcb_audit.py                   # 11/14 门禁可执行程序化 PCB 审计引擎（自动触发 3 项弱光 TIA 门禁）
│   ├── audit_and_save_pcb.py                  # 铺铜重建、save->reload->fresh readback 与 14 门禁汇总
│   ├── export_fab_and_renders.py              # 双格式 Gerber/BOM/CPL/网表与分层渲染导出器
│   └── run_all_cases.py                       # 一键运行 TC1/TC2/TC3 测试套件
├── cases/
│   ├── tc1_single_tia_afe.py                  # TC1：单通道 SFH2704 + AD8608 + OPA320 + MCP33131 链路
│   ├── tc2_asymmetric_power_tree.py           # TC2：非对称低噪声 LDO 电源树与 ADR4525 基准
│   └── tc3_pd64_full_board.py                 # TC3：PD64_EasyEDA_Rev1 64 通道完整采集板（6 页原理图 + 6 层 PCB）
├── projects/
│   └── PD64_EasyEDA_Rev1_77131.eprj2          # 最终 Round-3 0-DRC / 14-Gate PASS 完整工程包（15 MB）
├── fab/
│   ├── PD64_EasyEDA_Rev1_Gerber.zip           # 6 层制板 Gerber + PTH/NPTH 钻孔 + 飞针测试（20 文件）
│   ├── gerber/                                # 解包后的 6 层 Gerber 与钻孔文件（供 audit_release.py 校验）
│   ├── PD64_EasyEDA_Rev1_BOM.xlsx             # 立创 SMT BOM 清单（Excel）
│   ├── PD64_EasyEDA_Rev1_BOM.csv              # 标准 UTF-8 BOM 清单（CSV，37 物料行 / 486 位号）
│   ├── PD64_EasyEDA_Rev1_CPL.xlsx             # 立创 SMT 坐标文件（Excel，mm）
│   ├── PD64_EasyEDA_Rev1_CPL.csv              # 标准 UTF-8 SMT 坐标文件（CSV，486 单行位号）
│   └── PD64_EasyEDA_Rev1_PCB.tel              # Allegro 导出网表（325 网络，与原理图 100% 对齐）
├── docs/
│   ├── baseline/
│   │   └── PD64_Rev4_1_Hardware_Acceptance_Report.md # 原 KiCad + AI Agent PD64_Rev4.1 实板弱光实测验收基线报告
│   └── renders/
│       ├── pd64_top_render.png                # 顶层铜皮、5 颗 LDO 散热铜岛、8×8 光阵、16 组 PD_BIAS 簇与 Pin-1 丝印
│       ├── pd64_bottom_render.png             # 底层 AGND 铜皮、紧耦 4×4 TIA 阵列、16 处中心保护环与 64 处 SUM_CH 挖空
│       ├── pd64_inner_stars_render.png        # Inner2/Inner4 45° 电源星形树与 MUX_IN 通道自检图
│       └── pd64_full_6l_render.png            # 6 层全视图自检图
├── sim/
│   └── ltspice_rev4_1_signoff/                # Rev4.1 LTspice 10 项签核网表与报告（112 KB）
└── audits/
    ├── tc1_report.json                        # TC1 实测验收报告
    ├── tc2_report.json                        # TC2 实测验收报告
    ├── tc3_pd64_schematic_report.json         # TC3 6 页原理图实测验收报告
    ├── tc3_pd64_pcb_build.json                # TC3 Round-3 14 门禁 PCB 审计摘要
    ├── tc3_pd64_pcb_audit.json                # TC3 Round-3 14 门禁完整审计输出
    ├── tc3_pd64_round2_signoff_summary.json   # Round-1 vs Round-2 历史留痕对比摘要
    └── tc3_pd64_round3_signoff_summary.json   # Round-1 -> Round-2 -> Round-3 全量 14 门禁 / 9 门禁 / KiPI / FYTA 对比摘要
```

---

## 2. 实测验收矩阵与 Round-1 → Round-2 → Round-3 硬件签核演进

### 2.1 AFE 五项硬门禁与 LTspice 签核基准（`sim/ltspice_rev4_1_signoff`）

| 门禁编号 | 工程验收项 | 目标阈值 | LTspice 签核实测结果 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **AFE-G1** | 动态轨压裕量（TIA 输出到正轨） | $\ge 250\text{ mV}$ | `+2.80 V` 正轨（相对 `2.50 V` 满量程留出 `300 mV`），消除轨贴附慢恢复 | **PASS** |
| **AFE-G2** | 跨级过载钳位与上电时序安全 | `AIN+ < VREF + 0.3 V = 2.80 V` | `OPA320` 采用 `+2.74 V` 供电，1 µA 强光过载峰值钳位在 **`2.7305 V`**（裕量 `69.5 mV`）；上电瞬态 `MAX[V(AIN+)-(VREF+0.3V)] = -305.4 mV` | **PASS** |
| **AFE-G3** | 高阻节点防浮空下拉 | MUX 关断态漏电偏移 $< 1\text{ mV}$ | `MUX_EN0/1` 配置 `24.9 kΩ` 下拉，`R_PD_MUX_Q1..4 = 1 MΩ`（`100 pA` 漏电下 `V(MUX) = 359 µV`） | **PASS** |
| **AFE-G4** | 输入电容与带宽-噪声协同 | 相位裕度 $> 60^\circ$，无尖峰 | `RF = 20 MΩ (2×10 MΩ)` + `CF = 1.5 pF C0G`：`f_-3dB = 5.34 kHz`，`PM = 76.3°`，`0.000 dB` 尖峰；全链噪声 `5.99 pArms` (`3.14 LSB`) | **PASS** |
| **AFE-G5** | 全量程双向建立时间（`RISO = 330 Ω`） | $< 0.5\text{ LSB}$ @ 5 µs & 16 µs | 升级 `RISO` 至 `330 Ω`（`C25104`）：**`+0.37 LSB @ 5 µs (200 kSPS)`**，**`+0.27 LSB @ 16 µs (62.5 kSPS)`** | **PASS** |

### 2.2 嘉立创EDA 14 门禁实测验收矩阵（`save → reload → fresh readback` 实测）

| 门禁编号 | 检查项 | Round-1 (`463255d`) | Round-2 (`7ff66bf`) | Round-3 弱光 TIA 重构后实测 | 状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **SCH-SYNC** | 6 页原理图器件与连线同步 | 486 器件 / 1,386 连线 / 325 网络 | 6 页持久化保存，PCB `Netlist Error = 0` | 6 页持久化保存，PCB `Netlist Error = 0` | **PASS** |
| **GATE-DRC** | 嘉立创EDA 原生 DRC + 飞线 | `0` 错误 / `0` 飞线（5,823 线 / 622 孔） | `0` 错误 / `0` 飞线（4,941 线 / 723 孔） | **`0` 错误 / `0` 飞线**（**3,908** 线 / **588** 孔 / 9/9 铺铜 / 128 挖空，重载校验通过） | **PASS** |
| **GATE-PAD-CLR** | 跨位号同/异网络焊盘净距（`#29`） | `0` 违规，最小 `0.3785 mm` | `0` 违规，最小 `0.3785 mm` | **`0` 违规**，1,427 焊盘最小净距提升至 **`0.4623 mm (18.2 mil)`** | **PASS** |
| **GATE-NET-EXIST** | 铺铜网名实时焊盘白名单校验 | 3 块 LDO 铜皮网名写错（静默空铜） | 9/9 实心铺铜 100% 命中实时网表 | **9/9 实心铺铜 100% 命中实时网表**（325 活跃网络） | **PASS** |
| **GATE-ANGLE-01** | `≤ 95°` 折角 + 微倒角折叠锐角 | `71` 违规（含 `24` 处 `SUM`/`TIA`） | `0` 违规 | **`0` 违规**（`corner_le_95 = 0`, `micro_chamfer = 0`, `sum_tia = 0`） | **PASS** |
| **GATE-LOOP-01** | `180°` 折返发夹线与共线自重叠 | 独立审计检出 `211` 处 | `0` 违规 | **`0` 违规** | **PASS** |
| **GATE-PLANE-01** | 外层 `AGND` 冗余长桥接 / 闭合地环 | 独立审计检出 `26` 处 | `0` 违规（最大 `3.42 mm`） | **`0` 违规**（外层局部短连接最大 `3.42 mm`，零闭合环） | **PASS** |
| **GATE-PWRVIA-01** | EPAD 盘中孔 + 去耦电容回地过孔 | 3 颗 MSOP-EP `0` 孔；26 颗去耦超标 | 3/3 MSOP-EP 4 孔；65/74 去耦 `≤ 1.5 mm` | **3/3 MSOP-EP 全部 2×2 盘中孔**；**69/74** 去耦 `≤ 1.5 mm`（最远 `3.082 mm`，**`0 ERR / 0 WARN`**） | **PASS** |
| **GATE-VIA-01** | 非电源信号非端点过孔擦边 | 独立审计检出 `55` 处 | `0 ERROR` | **`0 ERROR`**（仅 `4 WARN`） | **PASS** |
| **GATE-DETOUR-01** | 2/3-pin 信号绕线比（`> 2.0×` MST） | `4` 条超标（最高 `2.38×`） | `0` 违规（最大 `1.92×`） | **`0` 违规**（最大压降至 **`1.82×`**） | **PASS** |
| **GATE-BROADSIDE-01** | 未屏蔽相邻内层平行宽边重叠 | `0 ERR / 2 WARN` | `0 ERR / 1 WARN` | **`0 ERROR / 4 WARN`** | **PASS** |
| **GATE-PIN1-DOT** | 全部 IC 与连接器外置 Pin-1 丝印点 | `43/43`（漏检 `J1`/`J2`） | `45/45` | **`45/45`**（16 颗重构 `U_TIA_Q*` 底层方向点同步更新，**`0` 缺失**） | **PASS** |
| **GATE-TIA-SUM** *(新增)* | 64 路 `SUM_CH` 单孔直达、0 进内层、中位 `≤14`/最大 `≤18 mm` | 仅 14/64 单孔；50/64 进内层 | `FAIL`（14/64 单孔、50/64 进内层、中位 `20.50 mm`、最大 `39.37 mm`） | **`PASS`**：**`64/64` 单孔直达、`0/64` 进内层、中位 `10.89 mm`、最大 `16.18 mm`**（最小 `5.76 mm`） | **PASS** |
| **GATE-TIA-GUARD** *(新增)* | 16 颗 `AD8608` 中心 `V_BIAS_MID` 星孔 + 4 辐射线 + 4 侧护栏 | 未约束（0/16 完整） | `FAIL`（0/16 完整：6 中心孔 / 3 四臂 / 2 四护栏） | **`PASS`**：**`16/16` 中心星孔、`16/16` 四路 120° 辐射线、`16/16` 双侧等电位护栏** | **PASS** |
| **GATE-TIA-KEEPOUT** *(新增)* | 64 路 `SUM_CH` 节点 `B.Cu`/`In1.Cu` 局部 `NO_POURS` 挖空 | `0 / 0` | `FAIL`（`0 / 0` 挖空区） | **`PASS`**：**`64` 处 `B.Cu` + `64` 处 `In1.Cu`（共 `128` 处 `NO_POURS` 挖空，`64/64` 双层全覆盖）** | **PASS** |

### 2.3 独立离线 9 门禁 / 交付包 / KiPI DC / FYTA 六层热 FEM 全量对比

在 `.gitignore` 隔离的 `work/` 中，通过解析导出 `Gerber (G04 Track Start..End) + Drill + FlyingProbe + .tel` + `128` 处实时 `NO_POURS` 挖空区构造 1:1 忠实只读桥梁（精确匹配全部 **3,908** 段走线、**588** 颗过孔与 **137** 个 KiCad 铜区/挖空区），运行完全独立的离线物理场与规则审计工具（完整数据见 [tc3_pd64_round3_signoff_summary.json](audits/tc3_pd64_round3_signoff_summary.json)）：

| 独立签核工具与维度 | Round-1 (`463255d`) | Round-2 (`7ff66bf`) | Round-3 弱光 TIA 重构后实测 | 对比结论 |
| :--- | :---: | :---: | :---: | :--- |
| **EasyEDA 14 门禁总计** | — | `11/14 FAIL`（3 项 TIA 全红） | **`14/14 PASS`** | **弱光 TIA 3 项噪声硬门禁 100% 闭环清零** |
| ├ `SUM_CH` 中位 / 最大长度 | — | `20.50 / 39.37 mm` | **`10.89 / 16.18 mm`** | 中位缩减 **`-46.9%`**，最大缩减 **`-58.9%`** |
| ├ `SUM_CH` 单孔直达 / 进内层 | — | `14/64` 单孔 / `50/64` 进内层 | **`64/64` 单孔 / `0/64` 进内层** | 彻底消除内层参考平面电容耦合 |
| ├ `AD8608` 保护环 / Keepout | — | `0/16` 完整 / `0` Keepout | **`16/16` 完整 / `128` Keepout** | `64 B.Cu + 64 In1.Cu` 双层全挖空覆盖 |
| **`route_audit.py`（9 门禁总计）** | `458 ERR / 96 WARN` | `0 ERR / 15 WARN` | **`0 ERROR / 11 WARN`** | **保持 `0 ERROR` PASS，且 WARN 再降 `-26.7%`（`VIA-01` WARN `13 → 4`）** |
| **`audit_release.py --layers 6 fab/`** | 缺 CSV BOM/CPL | `files=26, 0 ERR, 0 WARN` | **`files=26, 0 ERROR, 0 WARN`** | 6L Gerber + 钻孔 + 双格式 BOM/CPL 零报错通过 |
| **KiPI v1.0.2 DC FEM（60 负载 / 8 VRM）** | 60/60 PASS | 60/60 PASS | **`60/60 LOADS PASS`** | 全部电源轨裕量充足（详见下表） |
| ├ `VREF_2V50` / `VDD_1V8_ADC` / `VDD_BUF_2V74` | `0.058 / 0.960 / 2.331 mV` | `0.059 / 0.955 / 2.342 mV` | **`0.059 / 0.955 / 2.342 mV`** | `VREF` 压降仅 `59 µV`（`0.0024%`） |
| └ `VDD_3V3_ADC` / `VDD_TIA_2V80` / `VSS_TIA_N2V10` | `9.030 / 5.706 / 5.294 mV` | `8.984 / 6.543 / 5.367 mV` | **`8.982 / 18.543 / 14.867 mV`** | 最差 `VDD_TIA = +2.7815 V`（仍留 **`281.5 mV > 250 mV`** AFE-G1 裕量），`VSS_TIA = -2.0851 V` |
| **FYTA 6L 热 FEM（`25 °C` 静止空气，`0.8807 W`）** | `T_max = 33.68 °C` | `T_max = 33.07 °C` | **`T_max = 33.70 °C`** | 计入 128 处 `NO_POURS` 挖空后温升仅 **`+8.70 °C`**，3 颗 EPAD 过孔导热进一步提升 |
| ├ `U_LDO_N`（`201 mW`, `N5V_IN` EPAD） | `33.52 °C` \| `0.0 mW` 过孔 | `32.96 °C` \| `64.78 mW (32.2%)` | **`33.57 °C` \| `66.16 mW (32.9%)`** | `routes['vias'] > 0 W` 持续生效 |
| ├ `U_LDO_P`（`154 mW`, `AGND` EPAD） | `33.33 °C` \| `0.0 mW` 过孔 | `32.63 °C` \| `60.40 mW (39.2%)` | **`33.06 °C` \| `67.01 mW (43.5%)`** | 过孔纵向导热占比提升至 `43.5%` |
| ├ `U_LDO_4V0`（`25 mW`, `AGND` EPAD） | `30.42 °C` \| `0.0 mW` 过孔 | `30.26 °C` \| `9.59 mW (38.3%)` | **`30.41 °C` \| `10.44 mW (41.8%)`** | 过孔纵向导热占比提升至 `41.8%` |
| └ `U_LDO_3V3` / `U_LDO_1V8` | `30.64 / 27.76 °C` \| `0 / 0` | `30.44 / 27.74 °C` \| `6.56 / 1.30 mW` | **`30.68 / 27.76 °C` \| `8.10 / 1.57 mW`** | 5 颗 LDO 散热铜皮与过孔导热全部有效 |

### 2.4 与原 KiCad `PD64_Rev4.1` 实板验收基线对照说明

- 原版硬件验收报告已完整归档于 [docs/baseline/PD64_Rev4_1_Hardware_Acceptance_Report.md](docs/baseline/PD64_Rev4_1_Hardware_Acceptance_Report.md)（实板基线由 KiCad + AI Agent 设计并已完成打板实测：暗噪底中位 **`8.57 pArms` / `4.49 LSB`**，2 帧平均 **`6.13 pArms`**，50 cm 排线 `200 kSPS` 零丢包准确还原 **`31.5 pA` / `500 µs`** 弱光脉冲及 **`τ ≈ 33–36 µs`** TIA 阶跃常数）。
- 本仓库 `PD64_EasyEDA_Rev1` 通过 Round-3 自主重构，已在 **求和节点单孔直达（0 进内层、中位 `10.89 mm`）、16 颗运放中心 `V_BIAS_MID` 等电位保护栏、128 处 `B.Cu`/`In1.Cu` 铺铜挖空、电源压降及 6 层热仿真** 等物理设计指标上对齐原版基线；EasyEDA 复现版本身的实板暗噪声实测待后续流片焊接后补齐。

---

## 3. 视觉渲染自检图（`docs/renders/`，Round-3 实测导出）

底层渲染图（右上）清晰可见紧耦重构后的 `4×4` `AD8608` 阵列、每颗运放中心的 `V_BIAS_MID` 星形保护环、围绕全部 64 个 `SUM_CH` 节点切出的紫框黑色 `NO_POURS` 铺铜挖空区及全部外置 Pin-1 丝印方向点：

| 顶层铜皮、5 颗 LDO 散热铜岛、8×8 光阵、16 组 `PD_BIAS` 簇与 Pin-1 丝印 (`Top`) | 底层 AGND 铜皮、紧耦 4×4 TIA 阵列、16 处中心保护环与 64 处 `SUM_CH` 挖空 (`Bottom`) |
| :---: | :---: |
| ![Top Layer Render](docs/renders/pd64_top_render.png) | ![Bottom Layer Render](docs/renders/pd64_bottom_render.png) |
| **Inner2 / Inner4 45° 电源星形树与 `MUX_IN` 内层通道** | **6 层完整叠层与布线全视图 (`Full 6L`)** |
| ![Inner Star Trunks Render](docs/renders/pd64_inner_stars_render.png) | ![Full 6L Render](docs/renders/pd64_full_6l_render.png) |

---

## 4. 环境安装与快速运行

### 4.1 前置条件
1. 安装 **嘉立创EDA专业版（JLCEDA Pro v4.1.70+，本仓库实测版本 v4.1.126）** 并打开桌面客户端。
2. Python `3.10+` 与 Node.js（用于直接调用客户端内置 `cli-node.js`）。

### 4.2 运行 3 个可复现测试用例、弱光 TIA 重构与 14 门禁审计/导出

```bash
cd /Users/yongchenji/Documents/PCBdraw/EasyEDA_Workspace/pd64-easyeda-agent

# 0. 可选：重新解析并校验 37 颗立创官方库器件
python3 tools/resolve_parts.py

# TC1：单通道 TIA + OPA320 + MCP33131 AFE 最小验证工程
python3 cases/tc1_single_tia_afe.py

# TC2：非对称低噪声 LDO 电源树 + ADR4525 基准与抗浮空偏置工程
python3 cases/tc2_asymmetric_power_tree.py

# TC3：PD64_EasyEDA_Rev1 64 通道完整采集板（6 页原理图 + 6 层 PCB + 弱光 TIA 重构 + 14 门禁审计与双格式导出）
python3 cases/tc3_pd64_full_board.py
python3 tools/polish_pours_thermal_star.py
python3 tools/add_ep_and_decap_vias.py
python3 tools/apply_weak_light_tia_guard.py --apply
python3 tools/audit_and_save_pcb.py
python3 tools/export_fab_and_renders.py
```

### 4.3 实测运行结果汇总

| 测试用例 | 工程名称 | 实测规模与验证结果 | 实测结果文件 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| **TC1** | `TC1_SingleCh_TIA_AFE_Demo` | 14 器件 / 51 引脚连线 / 0 报错 | `audits/tc1_report.json` | **PASS** |
| **TC2** | `TC2_Asymmetric_PowerTree_v1` | 38 器件 / 109 引脚连线 / 0 报错 | `audits/tc2_report.json` | **PASS** |
| **TC3** | `PD64_EasyEDA_Rev1` | 6 页 / **486 器件 / 1,386 连线 / 325 网络 / 0 报错** + Round-3 6 层 PCB（**3,908 铜线 / 588 过孔 / 128 `NO_POURS` 挖空 / 0 飞线 / 9/9 实心铺铜 / 0 DRC 错误 / 14/14 EasyEDA 门禁 PASS / 独立 9 门禁 `route_audit.py` 0 ERROR / `audit_release.py` 0 ERR 0 WARN / KiPI 60/60 PASS / FYTA 33.70 °C**） | `audits/tc3_pd64_schematic_report.json`, `audits/tc3_pd64_pcb_build.json`, `audits/tc3_pd64_pcb_audit.json`, `audits/tc3_pd64_round3_signoff_summary.json`, `fab/` | **PASS (14/14 & 0-ERR SIGNOFF)** |

---

## 5. 本地技能演进说明（`easyeda-pcb-audit` v3.0，复用 `pin-pd-tia-pcb`）

为防止技能膨胀，本仓库**不新建重叠的独立 TIA Skill**，而是明确以工作区既有 `pin-pd-tia-pcb` 作为弱光光电前端物理规范的唯一真源，并将 EasyEDA Pro 专属执行映射与 **3 项按需触发的弱光 TIA 硬门禁**（检测到 `SUM_CH*` 自动激活或通过 `--tia-audit` 强制开启；非 TIA 板保持标准 11 门禁）增量合入 `skills/easyeda-pcb-audit/SKILL.md` 与 `tools/easyeda_pcb_audit.py`：
- **基础 11 门禁**：`GATE-DRC`、`GATE-PAD-CLR`（`#29` 同网跨位号焊盘粘连盲区）、`GATE-NET-EXIST`（实时铺铜网名白名单防静默空铜）、`GATE-ANGLE-01`（含微倒角折叠）、`GATE-LOOP-01`、`GATE-PLANE-01`、`GATE-PWRVIA-01`（EPAD 盘中孔含非地散热焊盘 + 退耦回地过孔）、`GATE-VIA-01`、`GATE-DETOUR-01`、`GATE-BROADSIDE-01`、`GATE-PIN1-DOT` 及可选 `GATE-REGR-01`。
- **按需 3 项弱光 TIA 硬门禁（11-Gate → 14-Gate）**：
  - **`GATE-TIA-SUM`**：强制全部 `SUM_CH*` 节点每通道严格 `1` 颗过孔、`0` 通道进内层（`In1–In4`）、中位长度 `≤ 14.0 mm`、最大长度 `≤ 18.0 mm`；
  - **`GATE-TIA-GUARD`**：强制全部四运放 TIA（`AD8608` / `U_TIA_Q*`）封装中心含 `1` 颗 `V_BIAS_MID` 星形过孔、`4` 条对称辐射线直连 Pin 3/5/10/12，及隔离 `SUM_CH` 与电源脚的双侧等电位保护栏；
  - **`GATE-TIA-KEEPOUT`**：强制 `B.Cu`（`L=2`）与 `In1.Cu`（`L=15`）存在覆盖全部 `SUM_CH*` 节点的 `PCB_PrimitiveRegion`（`ruleType=[7]` `NO_POURS`）局部禁止覆铜挖空区。
- **前置锁定纪律**：调用原生自动布线器前，必须先参数化锁定 `SUM_CH` 单孔直达、`V_BIAS_MID` 保护栏与局部挖空，再执行剩余数字/电源通道布线与 `save → reload → fresh readback` 签核。

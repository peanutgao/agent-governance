---
name: continuity-transitions
description: >-
  Cross-platform UI continuity transition workflow for Web, Electron/Tauri, iOS
  (SwiftUI/UIKit), Android (Compose/View), and Flutter. Scans an existing
  codebase for jarring cuts and abrupt state jumps, ranks up to 10 high-leverage
  continuity transition opportunities, pauses for user selection, then implements
  one transition at a time using platform-native shared-element, FLIP, or
  interruptible animator APIs with accessibility and edge-case verification. Use
  when asked to optimize app animations with continuity transitions, fix jarring
  page/card/modal/list jumps, add shared-element transitions, or run the
  continuity animation workflow (连续性过渡、动画优化、生硬跳转改造、共享元素转场).
  For read-only web motion audits use improve-animations; for building a single
  custom web animation from scratch use animate.
---

# 界面连续性动画改造（Continuity Transitions）

本 Skill 用于把现有界面中的**生硬闪切、凭空弹窗、布局跳变**改造为**连续性过渡**——让用户点击的元素直接变形、位移并延续到下一状态，中途不消失、不重建，始终交代「从哪里来、去到哪里」。适用平台涵盖 Web、Electron/Tauri 桌面端、iOS（SwiftUI/UIKit）、Android（Compose/View）与 Flutter。

## 改造边界（硬约束）

- **只在现有代码库内改造**：沿用既有技术栈、组件体系、设计变量（Design Token）与布局结构。
- **行为与静止态不变**：保留每个操作原有的功能、展示内容和最终落位，**只修改状态之间的过渡过程**。
- **元素延续，禁止先消再现**：被操作元素必须变形并移入下一状态，禁止淡出销毁后再于新位置重绘。
- **禁止演示化污染**：不套用手机外框、背景幕布、测试假数据或额外字体。
- **严控架构与依赖**：未经用户明确确认，**禁止新增第三方依赖**，**禁止修改现有路由架构**。

## 强制四阶段执行流程

```text
Stage 1: 盘点现状（只读扫描页面、路由、弹窗、菜单、列表与既有动画）
   ↓
Stage 2: 诊断排序（输出最多 10 条改造清单 → 停下等待用户选号）
   ↓
Stage 3: 逐条确认与实现（按当前平台给方案 + 待改文件 → 确认后每次只改 1 条）
   ↓
Stage 4: 逐项自检与实测指引（对照验收清单自检 + 输出 3 项人工实测点）
```

### Stage 1 — 盘点现状

1. 读取项目中的页面、路由、面板、抽屉、弹窗、菜单与列表实现代码。
2. 查明并简要汇报（几句话即可）：
   - 当前平台、UI 框架与部署最低系统版本（决定可用的官方转场 API）；
   - 现有动画方案、时长曲线与弹簧参数 Token；
   - 已有的「减弱动态效果（Reduce Motion）」实现方式；
   - 各端主要输入方式（触屏手势、鼠标、键盘快捷键）。

### Stage 2 — 诊断排序（必须暂停等待选号）

1. 按需读取 [`references/patterns-and-params.md`](references/patterns-and-params.md)，对照八类连续过渡模式（`a`–`h`）识别生硬跳转点。
2. 按 **操作频率 × 用户迷失程度 ÷ 改造成本** 排序（高频、易迷失、低成本排前），输出**最多 10 条**改造清单。
3. 每条必须包含：
   - 编号、所在位置（文件路径/界面名）与触发端；
   - 当前生硬表现；
   - 对应模式编号（`a`–`h`）与延续元素；
   - 移动路径、时长与曲线参数；
   - 价值评级；
   - 预计修改范围与风险。
4. **输出清单后立即停下**，询问用户要实现哪几条编号（建议一次先挑 2–3 条高价值低成本项），收到回复前不写代码。

### Stage 3 — 逐条确认与实现

1. 按当前项目所属平台，仅按需读取 [`references/platform-recipes.md`](references/platform-recipes.md) 中对应平台的小节。
2. 针对用户选中的编号，**一次只推进 1 条**：
   - 先说明该条在本平台的具体实现方案与精确待修改文件列表；
   - 等待用户确认后再编辑代码（若用户已明确授权直接做该条则直接执行）。
3. 严守渲染与交互铁律（完整参数见 [`references/patterns-and-params.md`](references/patterns-and-params.md)）：
   - 只动画 `transform` / 官方共享元素与可打断转场，禁止在重排元素上动画 `width`/`height`/`top`/`margin`；
   - 起点独有内容前 `25%–35%` 淡出，终点独有内容过 `45%–55%` 后淡入；
   - 动画中途可随时从当前帧打断接管，不锁输入；
   - 桌面端不缩放整个窗口、Hover 不触发布局位移、窗口缩放与断点切换不做动画。
4. 改完该条后，列出实际修改的文件清单，进入 Stage 4。

### Stage 4 — 逐项自检与实测验收

1. 读取 [`references/verification-checklist.md`](references/verification-checklist.md)，逐项核对无障碍（Reduce Motion、焦点迁移与读屏）、首尾帧像素对齐、极端数据、快速打断与既有测试。
2. 汇报结果并提示用户执行 3 项最小手工实测：
   - **慢速拖拽**：核对首尾交接处有无像素闪跳；
   - **动画中途点返回/触发反向操作**：核对能否从当前帧流畅退回、不锁死；
   - **开启系统「减弱动态效果」**：核对位移与缩放已关闭，仅保留约 `150ms` 淡入淡出。
3. 本条确认验收通过后，再继续下一条编号。

## 按需参考资料（渐进加载，不整篇预读）

- 八类连续过渡模式（`a`–`h`）、渲染/时长/手势参数与手机/桌面端差异：[`references/patterns-and-params.md`](references/patterns-and-params.md)
- 各平台官方实现方案（Web / iOS / Android / Flutter / Electron & Tauri / 原生桌面）：[`references/platform-recipes.md`](references/platform-recipes.md)
- 无障碍规范、边界数据自检清单与三项人工实测指引：[`references/verification-checklist.md`](references/verification-checklist.md)

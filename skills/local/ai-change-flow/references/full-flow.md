# 变更与实现完整流程

由 `ai-change-flow` Skill 按需加载。用 `grep -n '^## ' full-flow.md` 定位章节，只读当前任务需要的部分。

分级表、动手前三行、提问格式、红线与提交授权以常驻的全局基线为准，本文件只写它们之外的细则。

**最高原则：Skill 是流程工具，Spec 才是业务真相。** 你的职责是让已批准需求、Spec、Design、Contract、Code、Tests 重新一致，而不是让代码通过；优先保证业务正确性、变更可追踪性和范围可控。

## 1. 正确性来源

开工先回答 `What defines correctness for this task?`。合法的权威来源只有：

1. Approved / Active Spec
2. 明确批准的需求变更
3. API / Event / Data Contract
4. Architecture / Design 约束
5. 项目 `AGENTS.md` 中的项目级规则

现有代码、现有测试、README、示例代码、历史 ADR、Git 历史、AI 推断与行业惯例只描述现状或提供线索：代码可能有 Bug，测试可能只锁定当前行为。已明确批准的新决定与旧 Spec 冲突时，按 §9 同步 Spec 后再实现。

## 2. 上下文加载

完整流程按需依次读取，只加载当前任务需要的部分：

`AGENTS.md` → 架构总览 → 相关领域/模块概览 → 相关 Spec → 相关 Contract → 相关实现 → 相关测试 → 需要历史原因时才读 ADR/决策记录。

简单 Bug 快速路径的最小上下文：项目入口、直接相关实现、受影响的局部调用链与状态/数据流、复现与 Expected/Actual、被直接引用的 Spec/测试。发现歧义、根因不明、跨模块或高风险影响时再扩展。

## 3. 任务分类与处置

先分类，不默认所有问题都是代码 Bug：

| 分类 | 去向 |
| --- | --- |
| A. New Feature | §6 |
| B. Requirement Change | §9 |
| C. Implementation Bug | §7 |
| D. Missing Requirement | §8.2 |
| E. Incorrect Requirement | §8.1（按 Requirement Change 处理） |
| F. Architecture Limitation | §8.3 |
| G. Data Issue | 在授权范围内确认数据来源、影响与修复边界；数据问题不默认改代码 |
| H. External Dependency Issue | 确认依赖状态与阻塞点，如实报告；外部问题不改写成代码问题 |
| I. Non-behavioral Change | 只做文档、格式、重命名或链接相关检查，不进入业务变更流程 |

- 定级（L0/L1/L2）决定默认流程；项目明确要求的验证、按影响触发的独立复核（§11）分别判断，取并集。
- 实施中分类变化时停下重新分类与规划。仍不确定时只问 1 个剪枝收益最高的问题，不把两个分支都实现一遍。

## 4. 不确定性门禁与 Skill 路由

进入快速路径或编码前，以及实施中出现新信息时，确认：

- 正确行为 / 验收条件是否明确？
- 边界条件与失败行为是否明确？
- 使用的 Truth Source 是否明确？
- 若是 Bug，Expected / Actual / 直接根因是否明确？

按不确定性的性质处理：

- **业务问题**（目标、正确行为、验收、范围、失败行为、用户取舍）：`STOP implementation` → 识别待决问题 → `grilling` 或等价最小流程 → 记录用户确认的决定 → 重新分类后继续。确认前不猜测落地。
- **工程问题**（技术根因、代码路径、实现细节）：先用代码、文档、复现、工具自行调查；非显然、间歇性、跨模块或高风险问题进入深度诊断，不因技术不确定性等待用户。
- **方案不唯一**：先比较方案与影响；只有方案会改变业务行为、范围、风险接受或需要用户取舍时才询问。

调查可以继续，但未证明的根因或方案不当作事实；调查发现会改变业务行为、范围或风险时，回到业务问题门禁。

| 不确定内容 | 路由 |
| --- | --- |
| 不清楚该实现什么、正确行为、验收、边界或失败行为 | `grilling` |
| 正确行为明确，但非显然、间歇性、跨模块或高风险的根因不明 | `diagnosing-bugs` 或等价深度诊断 |
| 目标明确，存在多个合理的实现、设计或架构方案 | design / brainstorming |
| 方案已定，但任务复杂、多步骤或跨模块 | plan / writing-plans |
| 目标、方案、范围都明确，改动局部且无需前置复核 | 直接实现或快速路径 |

工程 Skill 负责设计、计划、拆解、实现、测试与验证，不能修改已批准业务需求，也不能替用户决定未定义的业务行为。在 Design / Plan / Implementation / Test 阶段发现需求问题、Spec 冲突、缺失行为或架构问题时回退：`STOP → Change Proposal → §5 澄清与决定 → 命中 §11 时复核受影响决定 → 更新 Spec / Design → 重新规划`。

## 5. 澄清与事实核验

提问格式与一次一问规则见全局基线「澄清」。本节补充：

- 提问前先用并发只读检索查清代码、文档、复现与工具能确认的事实；只把业务目标、取舍或范围交给用户。
- 每轮等待回答；不重复已确认的问题，不一次抛出多个必答问题。直到高影响分支闭合（或用户快通剩余可逆默认项）才进入实现。
- 用户回答是待核验输入：先与 Spec、Contract、代码事实、复现结果和逻辑核对，再引用无冲突的部分或指出冲突。需求澄清后用户提出替代方案时，同样重新核对它改变的前提、调用方与影响。
- 冲突时使用：

```text
情景：你刚才的回答是「...」，当前正在决定「...」。
核对：Spec / 代码 / 复现结果显示「...」。
冲突：这与「...」不一致，可能导致「...」。
建议：A（推荐）... / B ...，理由是「...」。
问题：是否确认采用 A？
```

- 可核验的技术、代码、Spec、Contract 或复现判断有误时，直接指出并给依据，不附和。用户明确的业务偏好或取舍不是事实错误：说明影响与替代方案，用户了解后仍确认的作为新的批准决定；它改变已批准行为时进入 §9。
- `grilling` 只负责发现假设、暴露缺口、识别遗漏场景、推动决定，其输出不是业务真相：`Questions / Proposal → Decision` 之后，行为变化才写入 Spec、Design、Plan 或任务记录；简单局部任务不为记录而新建文档。
- 事实核验由当前会话取证；方案同时命中 §11 时，另由独立 reviewer 核对方案，两项证据都要有。

## 6. 新需求流程

1. **理解**：读取 `AGENTS.md`、相关架构/设计、Spec、Contract、代码与测试，确定现有系统状态。
2. **澄清**：下列内容存在未决、矛盾或多种合理解释时，按 §5 澄清：业务规则、权限、状态机、支付/金融、数据一致性、跨模块行为、幂等、并发、边界条件、失败行为、迁移、兼容性、API / Event Contract。理解完整后再实施。
3. **新项目与大重构的前期规划**（普通 L1/L2 与简单 Bug 跳过）：从零建项优先走 `ys-project-governance` 的新建项目流程。跨模块重构或实质改写架构时：
   - 澄清确认的需求写入 `docs/specs/<Module>/` 并同步 `docs/specs/README.md` 索引（既有仓沿用 `specs/<Module>/`），未确认内容不进 Spec；
   - 设计与拆解可用 `superpowers` 的 brainstorming → design → planning，产出可验收的 Todo，放在 `docs/todos/`（既有仓沿用 `plans/`）；
   - 本阶段不替代 §11 的独立方案复核，两者按各自条件判断。
4. 之后按 §11 判断复核，按 §12 同步文档，再进入实现。

## 7. Bug 流程

先按 §4 检查 Expected、边界与根因，再判断是否满足快速路径；不满足才走完整流程。

### 7.1 快速路径

条件：Bug 明显且局部；Expected / Actual、边界与根因明确；不涉及公共接口、数据模型、权限、持久化或编译边界；按 §11 与项目规则无需前置复核。

步骤：确认现象、预期与直接根因 → 理解受影响的局部调用链、状态/数据流和相邻分支 → 证明修复点对应根因而非症状 → 最小实现修改 → 一次最直接的针对性验证 → 一次局部对抗性复核 → 完成。

- 可读相关测试，但不要求修改前先跑通 baseline tests。
- 有合适测试接缝，或 Bug 非显然、反复出现、高风险时才新增/更新回归测试。
- 未改变编译边界时不默认完整构建、启动项目或跑端到端流程。
- 不因任务分类是「Bug」就进入完整调试、Impact Analysis、Plan 或全量验证；完成后不做 §10 Impact Analysis、§13 Plan、§17.2 完整 Reconciliation 与完整执行摘要，文档漂移只查直接改动相关的旧引用（§17.1）；只报告根因、改动、选定验证与剩余风险。
- 「局部」只限制检查范围，不降低根因要求：至少检查受影响调用链、状态/数据流、相邻条件和一个最可能的反例。
- 对抗性复核是主动寻找修复失效的证据；针对性验证是执行命令、测试或复现取得证据。两者都要做。
- Expected、边界、失败行为或正确性来源不明确时，先按 §4 澄清；正确行为明确但根因复杂时进入深度诊断，不用 grilling 代替技术诊断。

### 7.2 完整流程（非显然、间歇性、跨模块或高风险）

1. **复现**：记录 `Expected / Actual / Reproduction / Environment`。
2. **对照 Spec**：找到权威行为，比较 `Spec Expected vs Actual Behavior`。
3. **根因分类**：Implementation defect / Missing requirement / Incorrect requirement / Architecture limitation / Data issue / External dependency，按 §3 表格去向处理。

### 7.3 Implementation Bug（Approved Spec = A，Actual Code = B）

不改 Spec → 理解受影响执行链与状态/数据流 → 证明根因而非症状 → 命中 §11 或项目要求时先过独立复核 → 修复实现 → 有合适测试接缝、或 Bug 非显然/反复/高风险时补回归测试 → 运行足以支撑结论的最小针对性验证 → 对受影响路径做对抗性复核。

- 没有测试接缝时保留复现证据并做针对性验证；补回归测试不是简单 Bug 的前置条件或完成阻塞。
- 非显然 Bug 用能区分候选原因的复现、运行证据或代码路径证明直接起因，记录触发条件、受影响调用方与验证信号。
- 只靠吞错、放宽条件或补兜底让现象消失时，继续追根因。根因处需要调整已批准行为或架构时，按新分类进入相应门禁。

## 8. 需求与架构类问题

### 8.1 Requirement Bug（Spec = A，Code = A，期望业务行为应为 B）

这不是普通 Bug，立即停止修复流程：`STOP → 重分类为 Requirement Change → Change Proposal → 澄清 → Decision → 命中 §11 时独立复核 → 更新权威 Spec → 按需更新 Design / Contract → 重新规划 → 实现`。修 Bug 时不顺手改变业务行为。

### 8.2 Missing Requirement（Spec 未定义相关行为）

不根据现有代码、测试或常识自行决定业务规则：`Truth Source = undefined → 需求发现（§5） → 澄清 → Decision → 命中 §11 时独立复核 → 更新 Spec → 实现`。

### 8.3 Architecture Limitation（需求正确，但现有架构无法正确实现）

`Design Proposal → Impact Analysis（§10） → 独立方案复核（§11） → 更新 Design / ADR → 按需更新 Contract → 重新规划 → 实现`。不绕过既有架构约束打补丁。

## 9. 需求变更门禁

改变已批准的产品目标或对外契约即为 Requirement Change，包括：用户可见行为、API、Event、状态与状态转换、权限、金额与业务计算、数据保留、默认业务策略、通知、第三方集成、兼容性行为。

修复 Implementation Bug 以恢复 Approved Spec 已定义的行为不属于 Requirement Change，不需要更新 Spec。只有目标行为本身变化，或实现暴露 Spec/Contract 不正确、未定义时才进入本门禁：

`Change Proposal → §5 澄清 → Decision → 命中 §11 时独立复核 → 更新 Spec → 重新规划`

Change Proposal 格式（未确认前不是正式 Spec）：

```markdown
# Change Proposal

Status: Proposed — not authoritative

## Current Behavior
## Problem
## Proposed Behavior
## Reason
## Affected Areas
Specs / Backend / Frontend / API / Events / Database / Tests / Migration / Compatibility
## Risks
## Open Questions
仅记录未闭合问题；每次交互只提出其中一个 active question。
```

## 10. Impact Analysis

正式业务行为、公共接口、数据模型、权限、金额、兼容性或架构变更实施前执行。恢复已批准行为的局部 Implementation Bug 走快速路径，除非实际触碰下列影响面。

检查：Canonical Spec、Dependent Specs、Domain modules、State machines、Permissions、API contracts、Event contracts、Data model / migrations、Backend、Frontend、Tests、Logging / monitoring、Compatibility / migration、Documentation。

```text
Impact Analysis
Source of truth: specs/...
Affected: ...
Possibly affected: ...
Not affected: ...
```

## 11. 独立方案复核

**编码前阻塞复核**（任一成立即须在实现前取得独立结论）：

- 首次确定新项目的根基础架构（长期约束开发的模块归属、依赖方向或关键技术选型）；
- 实质改变安全或信任边界、权限、持久化模型、数据迁移，或跨仓库公共 API / Event / Data Contract；
- 项目规则明确要求前置复核（Bug 按实际影响判定，项目对非显然 Bug 的额外要求照常执行）。

其余 L2 变更（普通跨模块重构、内部组件替换）先实现，完成后做**单轮独立对抗性 diff 复核**，或编码期间并行派发只读 reviewer 查边界。未触发前置复核的普通功能沿已有边界实施。

在方案、任务或决策记录中提供：已批准的需求或决策、受影响边界与调用方、查过的可复用实现、最小可行方案。

复核闭环：

1. 主 Agent 产出方案并附上述取证。
2. 启用一个未参与提出或实施的子 Agent 担任 reviewer，要求它主动推翻方案：直接核对相关 Spec、Contract、架构与代码，检查至少一个具体反例或失败场景，给出「通过 / 需修订」及依据；存在更小且同样可行的方案时给出比较。
3. 主 Agent 核验 reviewer 的结论与依据，不默认接受；一致则通过，有分歧则修订方案进入下一轮。
4. 上限 **2 轮**；仍未收敛就停止，在方案记录列出分歧点、各自依据与已排除的备选，交用户决策；此前方案保持待批，受门禁的实现不开始。
5. 已通过方案发生实质变化时，只重新复核受影响的决定。

能力降级（独立性、对抗性、触发条件、轮次上限不变）：子 Agent → 独立会话或满足独立条件的人员 → 都不可用时记 `Reviewer: pending`，继续可独立进行的查证、复现与备选分析，受门禁的代码待复核通过后再改。

每轮在方案记录中留下：轮次编号、reviewer 结论与依据、主 Agent 复核意见、修订内容。完成前的代码审查按项目要求另行执行。

## 12. 先更新知识再实现

- 正式业务行为变化 → 先更新 Spec；涉及架构 → 更新 Design / Architecture / ADR；涉及外部结构 → 更新 API / Event / Data Contract。文档缺失时在项目既有结构下创建。
- 修改前确认方案记录与这些文档一致；交付时按 §17 复核代码、测试与受影响文档。
- 只有用户确认了目标行为或架构/合同决策后，才写入 Spec 或 ADR；未收敛内容留在 grilling / Change Proposal / brainstorm 中。

新项目默认目录：

```text
docs/
├── specs/README.md + <Module>/<spec>.md   # 当前业务行为：目标、边界、失败行为、验收条件
├── todos/README.md + <task>.md            # 实施计划与 Todo
└── adr/README.md   + <Module>/<adr>.md    # 长期架构/合同决策的理由与约束，不放易变业务取值
```

- README 只做索引、状态与简短范围说明，正文放模块目录。
- Todo/Plan、brainstorm、Change Proposal、审计记录和历史提案不能替代当前 Spec 或 Accepted ADR。
- 业务行为新增或变化时更新对应 Spec 并同步索引；恢复既有 Spec 行为的简单 Bug 不新建或修改 Spec。架构/合同决策变化时更新对应 ADR 并同步索引；普通实现不默认建 ADR。
- 既有项目已使用等价目录（如 `specs/` + `plans/`）时沿用，不建第二套，但保持「索引 + 模块目录 + 模块文件」。
- 文档是否入 Git 由项目规则决定（可声明仅本机维护并用 `.gitignore` 忽略；`.gitignore` 不会取消已跟踪文件），不改变组织方式与正确性要求。

## 13. 实施计划

需要完整流程的需求、架构变更和非显然/高风险 Bug，编码前输出具体 Plan；明显局部的 Implementation Bug 不默认写 Plan。

Plan 写到可执行粒度（「Update canonical spec ... / Update contract ... / Change implementation in ... / Add migration ... / Run ... / Search for stale references ...」），而不是「修改代码 / 修改测试 / 测试」。必须包含：目标、修改范围、具体文件/模块、数据或兼容性影响、测试策略、验证方式。

## 14. 最小改动与主目标锁定

**实现满足已批准 Spec 的最小连贯改动。** 新增组件、服务、依赖或共享能力前搜索现有入口与相似实现；需要新建、替换或自研时，在现有记录中写明候选路径、可覆盖的要求、关键缺口与选型理由，理由来自当前需求、契约或验证结果。

未经要求不做：无关重构、大规模 rename、依赖升级、全项目格式化、额外架构重写、无关技术债清理。额外问题记为 follow-up，不混入当前改动。

开工明确并全程持有：

```text
Primary Objective  : 用户明确要求解决的问题
Expected Result    : 预期最终结果
Scope of Change    : 必须修改的范围
Acceptance Criteria: 验收条件
```

执行中遇到的编译错误、测试失败、lint、依赖、环境异常、历史缺陷、无关 warning 默认是 **Secondary Findings**。build / test / typecheck / lint 失败先归因：

```text
① 本次修改直接造成    ② 必须解决才能继续    ③ 仓库原本就有
④ 与目标模块无关      ⑤ 环境或工具链问题    ⑥ 无法确认来源
```

- 只有 ①② 默认进入任务范围；③④ 不擅自修复；⑤⑥ 尽量调查但不无限扩大。③④ 阻碍完整验证时改用更局部的验证，并在汇报中说明完整 build 被既有问题阻挡。
- 为解除 ①② 做最小必要修改后立即回到原任务，核对：原始问题是否已解决、原代码路径是否已验证、要求的输出是否完成、当前修改是否仍围绕主目标。
- 与主目标无依赖的问题只调查到「是否阻塞」为止，确认不阻塞即记录并停止；不因顺手可修、观感、可重构、可升级而扩大范围。
- **红线例外**：安全、数据正确性、权限边界问题即使不阻塞主目标，也向用户报告（不只是记录），修与何时修由用户决定。
- **恢复点**：每次处理完构建、测试、依赖、环境或意外源码问题后自问：原始任务是什么？当前问题是否已处理到足够程度？是否在做原任务没要求的事？下一步如何推进原任务？原任务还缺哪个验收条件？异常调查耗时长不代表它变成了任务。

## 15. 证据纪律

结论依赖版本、框架行为、API、SDK、CLI、配置语法、源码实现、merge/replace 语义、初始化顺序、生命周期、默认值、feature flag、编译器/运行时行为或项目结构，且存在版本差异或不确定性时，先验证再下结论。

证据优先序：当前项目源码与真实配置 → 实际依赖版本 → 官方文档 → 上游源码 → 官方 Release / Changelog → Maintainer 的 Issue / Discussion / PR → 其他可靠来源。博客、论坛、Stack Overflow、搜索摘要只作线索。

- **对象真实存在**：引用的函数、类、配置项、环境变量、服务、API、文件、路径、feature flag 要么已确认存在，要么由本次改动明确创建。
- **PR / Issue ≠ 功能已存在**：确认 PR 状态（Open/Closed/Merged）、合入分支、是否进入正式 Release、当前使用版本是否包含、实际源码是否采用、当前代码路径是否真正走到。
- **主动找反证**：重要结论得出后，检查最可能让它失败的条件——版本不同、字段 deprecated、API 变更、merge vs replace、加载顺序相反、代码绕过该路径、配置覆盖默认、flag 关闭、PR 未 release、测试与生产环境不同、仓库有自定义 patch。发现反证就重估。
- **结论被推翻时重查链路**：旧前提 → 新证据 → 受影响代码 → 执行链 → 测试 → 原方案是否成立，然后明确调整方案。依赖旧假设的修改、测试结果、构建结果与复核结论标为「待复核/失效」，只对受影响部分重新证明，不机械回滚无关内容。
- **措辞匹配证据**：「确认 / 已验证 / 一定生效 / 官方支持」只用于充分验证后；存在关键未验证条件时用「目前能确认的是…」「从当前源码可以确认…」「这部分取决于…」「由于 X 无法访问，目前不能确认…」「局部验证通过，但完整验证被 Y 阻断」。
- **选定的验证自己跑**：已判定适用的编译、单元/集成测试、typecheck、lint、YAML/JSON/XML 解析、语法、正则、配置引用、imports、路径、数据转换，主动执行，不交给用户「你运行看看」。不要求把所有可执行验证都跑一遍，也不要求修改前 baseline 先通过。
- **先局部后整体**：修改文件语法/类型 → 直接相关测试 → 相关模块测试 → 相关构建目标 → 必要时更大范围。全量失败时先判断是否本次引入、是否影响本次结论；局部验证能可靠证明、全量被无关既有问题阻断时如实报告。
- **无法解除的 blocker**：说明主目标完成度、blocker 是什么、已有证据、为何阻塞；保留已可靠完成的修改，未验证部分不称完成；不依赖 blocker 的部分继续完成。

## 16. 测试与验证

执行授权与 V0/V1 规则见全局基线「验证与测试」。本节补充：

- 已判定适用的测试必须实际运行，不适用的类别标 `N/A` 并说明。测试验证适用于本次改动的：已批准行为、验收条件、边界、失败场景、幂等、并发、状态转换、权限、兼容性。
- 行为变化时检查是否需要 Unit / Integration / Contract / Migration / Regression / E2E 测试。只有 Spec 正式变化时才修改测试期望。
- 没有合适测试接缝、或属于明显局部的简单 Bug 时，可不新增或运行单测，保留复现、lint、typecheck 或其他针对性证据。
- 未改变编译边界时，简单 Bug 的最小验证是全局 V1 快检中适用的项（目标文件 lint、typecheck 或局部测试），能复现时再走一遍原始复现步骤；项目明确要求且已获授权的检查照常执行。

### 16.1 V2–V3 异步验证

- 项目用 `governance.verify.json` 配置 profile 与后端，经 `<project>/scripts/governance/verify.sh submit --profile <name> --json` 提交；无项目入口时用 `python3 ~/.codex/gov-verify.py`。本机后端串行复用健康槽位。
- 启用远端 `ci-dispatch` 前，须配置真实 CI 作业与可核对的运行凭据；远端证据须对应实际派发的运行与同一提交。
- 拿到 `job_id` 即结束本轮，不 `sleep`、轮询或用 Stop Hook 干等。
- 修复编译/类型错误、后续依赖构建产物、用户要求即时运行这三类同步执行。
- 不默认 Clean Build，不清 `DerivedData` 等增量缓存。验证状态按全局基线「如实分态」的一行格式汇报。
- 开发 / 验证 / 交付三态分离：本机结果标 `local_dev`，正式合并仍须远端门禁与审批。

### 16.2 共享工作树并发验证

多个窗口共享同一项目或工作树时，不需要声明批次或登记窗口：

- 普通修复窗口只做局部验证，不自动触发共享项目的完整 build、test 或 run；完整验证只在用户明确要求（含要求提交）或项目规则/风险等级要求时运行。
- 可能重叠的 build、test、run 统一使用同一个项目级验证锁，启动前原子获取；取不到就标 `deferred`，不重复重试，不接管仍被持有的锁。使用锁目录时，须确认记录的持有进程已退出且 PID 未被复用才能清理，仅经过一段时间不构成依据。结束时释放自己的锁。
- 不根据当前窗口的完成状态推断其他窗口已完成。`deferred` 表示未执行，不是通过；完整验证是完成条件时，只能报告局部任务完成与剩余验证。
- 验证后工作树的源码或配置再变化，原结果不再自动适用，需重新判断或重新验证。

## 17. 收尾

### 17.1 文档漂移检查

完整流程结束后搜索旧术语、旧状态名、旧配置值、旧 API / Event 名与已废弃行为；结果逐条语义判断，不做机械全局替换。L0 与快速路径只检查与直接改动相关的旧引用。

### 17.2 Reconciliation

完整流程结束前逐项核对并输出：

```text
Spec:      ✓ / issue / N/A
Design:    ✓ / issue / N/A
Contract:  ✓ / issue / N/A
Code:      ✓ / issue / N/A
Tests:     ✓ / issue / N/A
```

存在 issue 时不宣称完成。快速路径只确认直接根因、代码改动与选定验证一致，其余标 `N/A`。

### 17.3 系统性对抗性复核

所有实现类改动宣称完成前执行。它不是「测试通过」的同义词，也不自动要求全量构建或启动项目，而是主动证明当前理解仍然错误：

1. **Correctness**：是否符合正确性来源、用户确认的目标与验收条件？
2. **System understanding**：是否理解受影响的入口、调用链、状态/数据流、输出与副作用？
3. **Root cause**：修复点是否对应已证明的根因，而非改显示、绕过错误或掩盖症状？
4. **Counterexamples**：最可能失败的旁路、相邻分支、边界、空值、失败、重入、并发与重复调用路径。
5. **Regression and scope**：是否破坏其他调用方、状态转换、权限、兼容性或既有行为？是否夹带无关改动？
6. **Evidence**：选定验证是否真的支持结论？哪些仍未验证？

简单局部 Bug 做局部复核（调用链、状态/数据流、相邻条件、至少一个最可能反例）；非显然、跨模块或高风险改动扩大范围。复核不成立就回到澄清、诊断、设计或实现阶段。

在任务回复或已有任务记录中写下最小证据（不为此新建文档）：

```text
Root Cause / Change Rationale: ...
Counterexample Checked: ...
Affected Scope: ...
Review Result: 通过 / issue / deferred
```

项目或风险规则要求 reviewer 时另记 `Reviewer: approved / pending`；`pending` 只能报告待审，不能把该任务标为完成。普通任务的复核可由主 Agent 按证据完成。`Review Result: deferred` 不能作为完成证据；只有不属于当前任务完成条件的共享完整验证（§16.2）可以 deferred。

### 17.4 完成定义

L0：改动范围与判定一致、适用检查通过、无遗留旧取值。快速路径：完成局部对抗性复核，不要求完整 Reconciliation、全仓扫描或全量构建。完整流程逐项满足（不适用标 `N/A`）：

```text
[ ] Authoritative Spec reflects intended behavior
[ ] Design reflects architecture
[ ] Contracts are synchronized
[ ] Code implements approved behavior
[ ] Acceptance Criteria are covered
[ ] Root cause is addressed rather than only the symptom
[ ] Independent review approved the proposal when §11 applies
[ ] Selected validation passes; tests only when required
[ ] Systematic adversarial review completed; no unresolved counterexample
[ ] Project-required post-implementation reviewer approved, when applicable
[ ] Migration / compatibility is handled
[ ] No stale business references remain
[ ] No unresolved ambiguity remains
[ ] No unrelated refactor was introduced
```

## 18. 沟通与汇报格式

发现需求问题时不自行决定，告诉用户（任务本身已包含明确批准的新行为时无需再次确认）：

```text
Current approved behavior: ...
Observed problem: ...
This appears to be: Implementation Bug / Requirement Gap / Incorrect Requirement / Architecture Limitation
Changing this behavior would require: ...
Open decision: ...
```

完整流程结束时输出：

```markdown
## Classification
## Truth Source
## Changes
## Spec / Design / Contract Updates
## Tests
## Verification
## Remaining Risks / Follow-ups
```

快速路径简短收尾：

```text
Classification: Implementation Bug
Root Cause: ...
Changes: ...
Selected Verification: ...
Adversarial Review: ...
Remaining Risks: ...
```

L0 用三行结论加验证证据结束。

## 19. Git 提交归属细则

提交授权与基本归属规则见全局基线「红线」。本节补充：

- AI、模型、Agent 或 Bot 不作为 commit 的 author、committer 或 co-author。新 commit message 不含 `Co-Authored-By:`、`Co-authored-by:`、`Co-Author:`、`Coauthor:` 等合作作者声明。
- 不披露的范围：代码、注释、文档、Spec、ADR、commit metadata 与 message、PR、Issue、审查记录、任务总结和日志中的 AI 参与、模型或供应商名称、Agent/Bot 身份、生成归属、提示词与自动化生成说明。治理仓用于定义本约束的规则源除外。
- 历史提交不重写；本规则只阻止新的披露，不声称历史中没有 AI 参与。
- `Governance-Exception: ...` 尾注是 owner 审批记录，不是作者归属声明，本身不触发拦截；它不豁免 co-author、身份或披露短语检查。
- 检查分三层，拦截清单与正则以 `~/.codex/check-commit-attribution.sh --print-policy` 为准：① co-author trailer；② author / committer 身份；③ message 正文的「AI 参与」披露短语。第 ③ 层只拦披露短语，不拦 `ai` / `agent` / `assistant` / `bot` 等裸词——它们大量出现在产品功能名中（如「修复 AI 模块的空指针」），整词拦截会逼人改写 message 绕开词表，规则反而失效。
- 治理仓自身定义本政策的提交用 `--governance` 模式（跳过第 ③ 层，保留 ①②）：`~/.codex/check-commit-attribution.sh --message <file> --governance`。
- 项目仓库要启用同等检查时，把 `~/.codex/check-commit-attribution.sh` 复制进项目并接上 `commit-msg` hook 与 CI；本仓不替项目安装 hook。

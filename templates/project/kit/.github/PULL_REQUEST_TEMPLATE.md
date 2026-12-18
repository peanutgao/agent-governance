## 变更摘要

- **变更级别**：`L0` / `L1` / `L2`
- **关联 Spec / 契约**：`docs/specs/...` 或 `docs/contracts/...`
- **Spec 豁免（仅 L0 / L1-bug / internal-refactor）**：<!-- Spec-Exempt: L1-bug | reason=恢复既有 Spec 行为 -->
- **关联 Todo**：`docs/todos/...`（如有）
<!-- 若项目在 governance.config.json 显式开启 governance.commitCheck.prLabel.enabled，仅在右侧打内部统计 PR 标签（默认关闭），不在 commit 或正文中披露工具/模型信息。 -->

## 规范与复用自查

- [ ] 已检索 `docs/architecture/tech-stack.md` 及封装/公共目录，优先复用已有 Token、二次封装组件、既有方法与批准开源库（未手写已装开源库自带能力）
- [ ] 未绕过项目封装层，未遗留未引用旧实现/死代码/大段复制块，原生 Linter 与构建/测试均已真实通过
- [ ] 如新增第三方依赖，已在 `docs/architecture/tech-stack.md`（或 ADR）记录候选对比与选型结论
- [ ] 如新增需求或修改需求，已同步更新对应 `docs/specs/`（含 `Code-Anchors` / `Test-Anchors`）或 `docs/contracts/`，文档链接检查通过；已完结 Todo 已移入 `docs/todos/archive/`
- [ ] 冲突核查：已核对 `git log` / 历史 PR，代码 / Spec / 测试一致，未误回退历史需求
- [ ] 价值驱动测试：优先复用既有行为测试覆盖关键边界，未静默弱化核心断言

## 验证证据

### 提交前全量检查真实输出

```text
# 粘贴提交前同步执行的项目全量检查命令与真实输出（项目未定义全量命令时写 N/A）
```

### V2–V3 重构建证据 / verify job_id（如有）

```text
# 粘贴 verify.sh submit 返回的 job_id、状态摘要或 CI 构建链接（如有）
```

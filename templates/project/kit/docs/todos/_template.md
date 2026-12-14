# <任务名称> 实施计划与 Todo

- **Status**: `in-progress`（收尾待合入改为 `ready-to-close`）
- **Related Spec**: `docs/specs/<Module>/<feature>.md`
- **Level**: `L1` / `L2`

## 1. 调研与复用确认
- 已查封装/公共目录（`docs/architecture/tech-stack.md`）：
- 新增依赖对比（如有）：

## 2. 可执行 Todo 清单
- [ ] 方案对齐（涉及跨仓公共契约时先锁契约）
- [ ] 如涉及新公共能力，先落基建封装与原生 Linter 规则
- [ ] 完成核心实现与单元测试
- [ ] 通过构建、测试与原生 Linter 验证
- [ ] 提交/收尾前同步更新对应 `docs/specs/<Module>/`（含 `Code-Anchors`、`Test-Anchors` 与索引）

> 合入后将本清单移入 `docs/todos/archive/`（状态改为 `archived`）或直接删除，仅保留 Spec 沉淀。

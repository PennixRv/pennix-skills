# 输出质量 Skill 组件合同

只改 `SKILL.md` 的输出前检查和 `references/agent-output-quality.md` 的现有格式复核与例子。按来源能力区分原生引用与可携带出处；中文排版继续委托现有 Skill。

## 实施步骤

- [ ] 1.1 修改主入口和参考｜根任务明确批准｜文案和 Markdown 边界可复查｜不把引用编号变成链接。
- [ ] 1.2 运行集合 verify 和目标检查｜1.1 完成｜记录当前源码与结果｜失败不得交付。

## 验收覆盖

| 接受条件 | 工作包 | Owner | 验证入口 | 交付证据 | 停止条件 |
| --- | --- | --- | --- | --- | --- |
| A1 | Skill 文案 | `pennix-skills` | 复核主入口、参考与对照例 | 源码差异 | 职责冲突或坏链接 |
| A2 | 集合验证 | `pennix-skills` | `scripts/collection.py verify` | 验证记录和提交 | 静态验证不通过 |

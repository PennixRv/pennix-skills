# 明确输出质量 Skill 的 Markdown 与引用检查

## Goal

根仓 12-02-pennix-codex-citation-rendering 已授权：补充已有输出前检查和参考示例，验证集合，交付可被 Lifecycle 固定的提交。

## 需求

在 `pennix-agent-output-quality` 主入口加入 Markdown 与引用的输出前检查，在既有参考内说明宿主能力未知时如何保住可定位出处。中文双星号裸露的具体定界写法放在中文技术写作 Skill，不引入解析器或重复规则。

## Acceptance Criteria

- [ ] A1：主入口能直接发现检查条件，参考有引用和中文加粗正反例，保护代码和字面量，保留正常原生引用和普通 Markdown。
- [ ] A2：集合验证、引用检查及源码差异通过；由根任务按精确提交接入 Lifecycle。

## Notes

根任务 `12-02-pennix-codex-citation-rendering` 已收到用户补充和实施指令，负责隔离集成及安装。

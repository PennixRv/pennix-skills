# 来源与适配

- 上游：[Fenng/Tech-Doc-Style-Chinese](https://github.com/Fenng/Tech-Doc-Style-Chinese)。
- 导入基线：`b119d01c9bb7cd132b3c62fafdff34227c4410d1`。后续另核对正式 `v0.4.0`（`f70cd3ab`）和 `main@cde3a472`，择取自然表达与显式排版检查的方法，不整体同步。
- 原 Skill 名称：`tech-doc-style-chinese`。
- 许可：MIT，Copyright (c) 2026 Fenng；完整原文保留在 [LICENSE](LICENSE)。

`PennixRv/pennix-skills` 以 `pennix-chinese-tech-writing` 维护适配版；它不是自动同步快照，也没有独立 fork 仓库。

原有四份参考来自固定上游提交。术语参考调整引号与称呼约定，说明准确组件名称和通行英文术语，并以原生语义编辑接口替代上游段落改写命令。入口覆盖中文技术内容；新增的 `references/workflow-assets.md` 是本仓库自定义参考，明确新增文档语言、Trellis 原生机械惯例优先以及用户规则、Skill、思源笔记的写作边界。写作方法不授予持久化或生命周期权限；项目覆盖参考仍只是示例。

`scripts/lint_copy_rules.py` 和测试已作本地适配：保留弯引号、可见正文和字面量保护，并提供显式的只读 `--typography` 提示。默认检查和 `--strict` 的原有行为不变；不引入上游 `--fix`、写入型 `unwrap_md_paragraphs.py` 或上游 CI。提示需要人工判断，不覆盖项目原生格式门禁。

后续更新先对照固定提交审查上游变化，保留许可、本地接口及格式优先边界，测试只读脚本并更新本记录；不自动覆盖适配入口或项目约定。

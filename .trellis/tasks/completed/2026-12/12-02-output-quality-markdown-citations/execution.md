# 集合源码交付

主入口加入格式与引用检查，现有参考补充正常 Markdown 与裸编号反例。中文技术写作参考另有双星号边界正反例，由输出质量参考链接过去。`python3 -B scripts/collection.py verify` 通过 21 项 Skill 和 1 项命令校验；GFM 渲染生成 `格式与引用`、`中文加粗定界` 锚点；Pandoc CommonMark 与固定 Paseo v0.18.2 的 Web 解析器都对两组中文正反例产生预期结果。Pandoc 还验证了相邻中文、强调包含标点时的分隔及行内代码字面量。`git diff --check` 通过。未在生产客户端运行测试。

根协调任务按提交验收并负责安装。这里仅归档 Skill 源码实施，不声称集合已部署。

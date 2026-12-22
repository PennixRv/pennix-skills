# 在保留原稿的前提下修改

用户指定 PPTX 是实际交付底稿时，原主题、母版、版式、占位和未改对象都是约束。先用只读脚本及原稿的隔离渲染确认目标页、文字与备注；保留原件，输出新副本。不把“参考这个风格”误认成必须保留母版，也不把“只改两处”改成重新制作全稿。

1. 通过固定后端的 `pptx_to_svg.py /work/source.pptx --roundtrip -o /work/imported` 导入已选副本。先读取配套工具手册确认选项。
2. `sources/source.pptx` 是不可变原件；编辑源位于 `authoring-svg-flat/`，不能套用新稿的 `svg_output/`。保留工具生成的原生对象、关系和分析资料。
3. 只改已确认目标；新文字继承原占位或源文字的字体和样式，不把新稿默认字体推到品牌稿。导入预览的图表可能是占位，应对照原文件实际渲染，不能据此删对象。
4. 沿工具的 roundtrip 终检和导出路径输出暂存稿；导出必须保留 `--native-charts-and-tables`，修改原生表图时不能只导出 SVG 预览。核对最终报告，而不只看退出码。不能支持的目标明确指出页与对象，不开危险 SVG 模式、不静默栅格化。
5. 用 `office/validate.py candidate.pptx --original source.pptx` 检查文件；核对母版／版式关系、占位类型与索引、未改页、图表和工作簿，以及备注正文。演示用动画、媒体和品牌对象按实际支持保留。
6. 渲染实际候选，与原稿比较改动页及相关页，再核对顺序和讲稿。只有通过才交付新副本；失败不提升暂存稿，不动用户已有输出。

```bash
python3 /actual/skill/scripts/backend.py svg_quality_checker --workspace "$WORK" -- \
  /work/imported --roundtrip --receipt json
python3 /actual/skill/scripts/backend.py svg_to_pptx --workspace "$WORK" -- \
  /work/imported --roundtrip --native-charts-and-tables -o /work/revised.pptx
```

强制母版没有所需版式、缺可用底稿或必保留特性不能验证时，列出具体冲突，请用户选挪内容、提供合规版式或改为风格参考。首版不产出新母版或占位库。宏、外链和嵌入程序不执行、不联网；不能用保真承诺掩盖其风险或运行需求。

# 从材料到可编辑成稿

新稿沿固定 PPT Master 的工具合同编译，不叠加上游完整 Quick 工作流，也不再造页面协议。先完成主线和页清单，用最难页验证布局、测量及原生对象后做全稿。七页及以上按上游 early 检查先排除方法级问题，不等到最后才发现整套不合格。

## 准备独占工作区

通过 `pennix-agent-scratch` 管理临时源；正式成果另放用户指定位置。`backend.py status` 只读核对配套运行时；不就绪用其错误和 Lifecycle 原生入口处理，不下载依赖、不猜路径。用 `backend.py docs --workspace /absolute/work -- scripts/docs/native-data.md` 等读取所用固定版手册。

工作区沿上游目录：`svg_output/<页键>.svg`、`notes/<同名页键>.md`。页键按最终顺序编排，保留它与材料和口播的对应；不得依赖任意目录枚举顺序。独立讲稿的元信息另存为 JSON 数组，每项包含实际导出 `part`、`title`、`seconds`、`sources`、`speech`；具体格式见 `speaker_notes.py --help`。

## 制作和检查

以下参数均相对隔离区 `/work`，实际工作区由 `--workspace` 绑定。先从配套手册及 `--help` 读取接口，不凭记忆猜 schema。

```bash
python3 /actual/skill/scripts/backend.py text_measure --workspace "$WORK" -- --help
python3 /actual/skill/scripts/backend.py data_visual_svg --workspace "$WORK" -- --help
python3 /actual/skill/scripts/backend.py text_measure --workspace "$WORK" -- \
  calibrate /work/deck --role 'body:MiSans Latin, MiSans:34' \
  --role 'serif:Source Han Serif SC:64:bold' \
  --role 'code:JetBrains Mono, MiSans:37' --sample '灰度 P95 5% rate_limit_v2 = on' --json
python3 /actual/skill/scripts/backend.py svg_quality_checker --workspace "$WORK" -- \
  /work/deck --quick-generate --canonical-authoring --stage final --receipt json
python3 /actual/skill/scripts/backend.py svg_to_pptx --workspace "$WORK" -- \
  /work/deck --quick-generate --native-charts-and-tables --no-animations --with-notes \
  -o /work/candidate.pptx
```

按实际角色校准 MiSans／MiSans Latin、思源宋 SC、JetBrains Mono 的字号和字重；上例的字号应随实际稿调整。混排角色保留完整拉丁／东亚字体栈，只写拉丁字体会让上游推断非预期的东亚默认。检查校准结果的 `font_diagnostics`：非预期替代或缺字先修正角色与字体，不能忽略。中文注释单独用 MiSans；不是给东亚字也写 JetBrains Mono 再依赖系统回退。不安装或修改字体，不在导出后全局替换 XML。

图表与表格用 `data_visual_svg` 同一数据产生视觉和原生元数据，保留单位、数值及内嵌工作簿。背景、文字及表图同时应用选定主题。字体、数据或源改变后重做受影响测量和终检，旧报告不能复用。导出关闭动画仅针对新稿，不能用于删编辑稿原动画。

## 回读和发布

检查上游最终报告和 `pptx_delivery_check`，区分 failed、passed、passed-with-advisories；未知结构、缺报告、失败不提升为成品。字体提醒只能由实际环境与目标客户端证据处置，不全局静音。

用 `speaker_notes.py` 核对实际 PPTX 的页序、备注及口播，再输出独立讲稿。备注只写口播正文；标题、预计时间和备查另列。回读保留真正页面顺序，不按备注文件数量判断成功。

实际渲染最终 PPTX，逐页看裁切、缺字、换行和表图，全套缩略图看连贯；读出关键口播。只有 PPTX、备注和讲稿都通过后才复制到交付目录。旧同名文件不覆盖。保留缺口与估计的真实含义，不用漂亮版式或机械通过代替内容与审美验收。

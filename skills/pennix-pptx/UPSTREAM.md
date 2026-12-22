# 上游来源与本地维护

`pennix-pptx` 是 Pennix 的演示文稿入口，吸收原 `pptx` 的只读、校验及隔离渲染，制作由独立受管 PPT Master 后端完成；不保留旧显式名称或第二制作方法。

保留的文件来自 [anthropics/skills](https://github.com/anthropics/skills/tree/2c5958ecac7cee2b583967a2c4981d0f4a75c579/skills/pptx)，固定提交 `2c5958ecac7cee2b583967a2c4981d0f4a75c579`、子目录 `skills/pptx`，原始 Apache 2.0 `LICENSE.txt` 完整保留。它不是 collection.json 的 materialized 项。PPT Master 来自 `hugohe3/ppt-master` 官方 `v7.4.0`，源提交 `54e7cf09fe9ce31d82360ab84c9e54a20865c460`；官方包、精确摘要及依赖见 `sources.json`，配对合同见 `backend.json`。

## 文件与差异

Anthropic 原始 56 个文件的完整清单与摘要仍保留在 `upstream-files.sha256`。其中 `scripts/add_slide.py`、`scripts/clean.py` 不再交付；旧制作、手工解包改稿和 PptxGenJS 方法已退役。保留文件除以下适配外仍为原始字节；`tests/test_pennix_pptx.py` 检查完整保留集合、删除与新增项和许可，不假称整个原子树原样迁入。

- `SKILL.md` 重写为阅读、新做、参考风格和保真编辑的唯一入口，演示方法在本地新增的 `references/`，不复制上游整套角色流程。
- `scripts/office/soffice.py` 移除 AF_UNIX shim、C 编译和 `LD_PRELOAD`；保留网络／文件系统隔离、独占 profile、禁宏、失败和输出保护。制作验收可显式传入受管字库，原只读调用不新增前置。
- `scripts/office/helpers/__init__.py` 与新增的 `slide_text.py` 按命名空间和真实关系检查页序；`thumbnail.py` 复用解析，拒绝失效、重复关系及缺页，不再依赖固定 XML 前缀。
- 本地新增 `speaker_notes.py` 以最终页序核对单源口播并生成独立讲稿；`backend.py` 只消费 Lifecycle 公共定向状态，配对后在断网隔离区调用固定工具。

PPT Master 不内嵌源码树；`scripts/build-pptx-bundle.py` 从固定官方 ZIP 重建制作载荷，保留原 MIT、SKILL、SPONSORS、归属检查、技术资料和第三方声明。仅在 DrawingML 字体助手增加 MiSans 东亚识别，并让显式 `Source Han Serif SC` 保留原名，而不是转成 SimSun；这同时保护新稿和既有稿中被修改的宋体文字。其他字体映射不变，roundtrip 不套用新稿默认字体。按确切文本应用，源码变化则失败，不模糊打补丁、不删除上游归属要求。

保留 Anthropic 的相关第三方声明和 OOXML schema 头部；Pillow、系统软件、PPT Master 及其 DrawingML 数据来源沿各自许可，不以 Apache 2.0 覆盖。MiSans 使用小米官方协议，不是 OFL；本软件使用 MiSans 字体。字体文件从官方为本站取得，不提交源码、不随公开载荷分发、不改造字形。思源宋 SC 和 JetBrains Mono 沿官方 OFL 资产保留许可。制作载荷保留各自原文件及声明。

## 升级和核验

固定材料进入登记的临时目录，用 `python3 scripts/build-pptx-bundle.py --materials /absolute/cache --output /absolute/payload.tar.gz` 重建；材料摘要不符、补丁上下文改变或输出已存在时失败。MiSans 不进入制作载荷。运行集合、迁入文档、演示专用及评估离线测试；实际出稿、客户端和三端安装另验。升级用完整提交和确切发行，先复核源码与许可再改固定清单，不覆盖安装副本，不用可变 HEAD。安装、状态和上一代恢复仍归 Lifecycle。

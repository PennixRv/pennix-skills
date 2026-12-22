# pennix-skills

这是用户维护的 Codex 工作流 Skills 源码仓库。`collection.json` 是本集合唯一交付
清单，拥有成员路径、许可、命令和物化来源；lifecycle 只固定本仓库提交并验证清单，
不复制成员白名单。组件模板、owner 动作和发行物由独立的
`PennixRv/pennix-lifecycle` 仓库维护。

## 工作流部署

新机按 [Pennix Lifecycle 的原生安装说明](https://github.com/PennixRv/pennix-lifecycle#readme) 选择已验收的正式发行，核验该发行的 `bootstrap.sh`，并把同一标签显式传给 `--release`。以该版本的 catalog 固定 Skill 集合提交，不使用集合默认分支代替。需要 `pennix-agent-scratch` 时，同时确认所选发行物的主集合含此 Skill，并由 `pennix scratch --help` 核对对应 Lifecycle 入口。

安装成功后，再初始化并应用配置：

```bash
pennix config init
pennix config edit
pennix plan
pennix apply
```

`workflow.config` 是带格式主版本的 Linux Kconfig 文件。`config edit` 和无
TTY 的配置式执行使用同一模型；`pennix secrets edit` 打开权限为 `0600` 的私有
`secrets.toml`，秘密不进入任务、输出、JSON 或 Git。通常通过编辑配置后
`pennix apply` 取消组件；共享用户 Skill 集合取消选择后仍保留，须显式卸载，且会影响同一用户的全部宿主配置。一次性 `pennix uninstall` 不修改配置。

本集合不复制 lifecycle catalog、执行器、模板、暂存、receipt 或组件适配器，也不
通过多轮 Agent 对话引导安装。安装后的 Skill 只描述正确入口和 owner 边界，不在
安装副本形成第二个源码权威。Trellis 任务、Teamwork、交接、Codex 原生登录、插件、
Hook/MCP/TUI、项目初始化和外部检索继续使用各自原生入口。

Codex 自定义 Responses API URL 属于 `workflow.config`，静态 API Key 属于私有 `secrets.toml`；运行时通过 Lifecycle 生成的 `auth.command` 读取 Key。这一路径不要求 ChatGPT 浏览器登录。

`pennix` 支持 Linux Arch 和 Arch WSL2；不受支持或无法证明能力的环境只报告阻断。
服务、自启动、远端 relay、真实网络/付费测试均由配置显式选择；relay 反代策略只依
赖 paseo-relay 仓库文档，Android 配对由用户按 Paseo 原生输出完成。

## Skill 维护

`docx`、`pdf`、`xlsx` 是 Anthropic 官方固定提交的本地衍生版本。`pennix-pptx` 吸收原 `pptx` 的只读、校验和隔离渲染，完整退役旧入口；显式调用改用 `$pennix-pptx`，旧安装路径 `pptx/scripts/` 改为 `pennix-pptx/scripts/`。各来源与许可见对应 `UPSTREAM.md`；读取不修改原件，依赖缺失不临时安装。

`pennix-pptx` 用固定 PPT Master 后端制作可编辑演示文稿、逐页备注及独立讲稿，支持参考风格和保真修改，不依赖项目是否安装 Trellis。默认字体为 MiSans／MiSans Latin、思源宋 SC、JetBrains Mono；本软件使用 MiSans 字体。MiSans 由 Lifecycle 按官方协议为本站取得，不随本仓库或公开制作载荷分发。制作运行时、字体、安装与恢复由 Lifecycle 管理，首次制稿不下载。只读仍不要求制作载荷。新版本不保留旧名称、兼容 Skill 或 PptxGenJS 制作路线；恢复旧版沿 Lifecycle 原生上一代恢复入口。

`pennix-windsurf-code-search` 是发布集合中的物化目录；其
上游源码和固定提交由 `collection.json` 声明。项目 AGENTS
治理、CodeGraph 集成、中文技术写作、Context Mode 集成和知识操作继续由对应 Skill 负责。

本仓的 `skills/<name>` 是源码路径；安装后的集合层级和 Skill 声明路径由宿主提供。加载时保留主集合、extra 集合或项目 Skill 的实际目录，相对引用从实际 `SKILL.md` 所在目录解析，不按名称猜测平铺路径。

共享集合安装在 `$HOME/.agents/skills/pennix-skills` 和 `$HOME/.agents/skills/pennix-skills-extra`；`CODEX_HOME` 继续管理 Codex 配置，不切换共享集合版本。旧目录通过 Lifecycle 的同版本 `repair` 迁移，再用 `update` 升级内容；不要手动移动安装树或 receipt。

任务需要可丢弃的脚本、缓存或中间产物时，使用 `pennix-agent-scratch`，由 Pennix Lifecycle 建立私有临时范围并判断何时可以回收。盘点已有的任务、会话、索引或备份等工作流资源时，使用 `pennix-resource-cleanup`，再由各资源的原生入口处理。两者都不从文件名或修改时间推断用户文件可以删除。

维护时运行 `python3 scripts/collection.py verify`；同步工作流先用 `python3 scripts/collection.py sources` 验证并读取固定来源，按声明的 `archive` 或 `npm-pack` 模式生成目录，再验证完整集合。修改先进入真实来源仓库，物化目录不直接编辑。集合、各 Skill 与 `evaluations/` 的离线测试分别运行；离线检查不代表模型实际路由通过。

演示运行时实装后，可在登记的空临时目录运行 `python3 evaluations/smoke_presentation.py --workspace /absolute/empty --skill /actual/declared/pennix-pptx --document-python /verified/markitdown/bin/python`。它通过真实 owner 接口完成三类样稿、字体校准、备注／独立讲稿、断网制作与渲染，以及保留未改对象的局部修订；人工仍须查看实际生成页面。该测试不安装依赖、不代签 Windows PowerPoint 兼容。

## 评测失败、预算与恢复

`python3 -B -m unittest discover -s evaluations -p 'test_*.py'` 运行既有离线
driver 回归。真实模型评测须另外获准，固定来源、原生所有权与隔离校验仍是前置。
runner 将 `native_failure` 等非完成状态写入 summary 并以非零退出；同一例默认不重复
执行，明确使用 `--case <ID> --retry` 才追加新尝试，旧轨迹与预算保留。

中断请求的 ACK 只记录 `interrupt_requested`；目标 thread/turn 真正以
`interrupted` 终结才记录 `interrupt_observed`。未触发、请求后仍正常完成或未收到终态
均不能作为中断续跑通过。工具、提问及完成次数只统计目标用户 turn，压缩与叶子轨迹
仍保留在原始记录中；来源发现、宿主保护失败和压缩观察单独记录。

四臂 schema 2 的 `--initialize-request-limit 192` 同时受现有运行锁与原子预算锁保护。
首次运行预留 `installed:codex`、`installed:paseo`；初始化中断后重试只补缺槽，保留
原会话 ID、已用请求和批准记录。已完整初始化的账拒绝重置；不足两槽时不部分预留。
正式运行拒绝未初始化的 48 请求账或缺失正式入口槽，不能将其视为完整的 16/192 授权。
已有消费的旧账须使用带准确计数与批准引用的原有 extension 入口，不自动增加额度。

正式 handoff 的消费者回归位于 `skills/pennix-session-handoff/tests/`。
`test_native_handoff.py` 从相邻 Trellis 源码仓只读提取固定的原生 producer 提交，在私有合成
项目运行真实 producer CLI，核完整分页、源 retire、接纳及 claim/consume。没有该源码
时明确跳过；同机 fixture 不证明跨物理机器迁移，也不证明真实模型已采用该 Skill。

`pennix-siyuan-knowledge` 只在用户明确要求时通过思源原生 MCP 检索、整理、导入或
保存知识；它不替代 Trellis task、正式交接或 `trellis mem` 历史。

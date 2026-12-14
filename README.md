# pennix-skills

这是用户维护的 Codex 工作流 Skills 源码仓库。`collection.json` 是本集合唯一交付
清单，拥有成员路径、许可、命令和物化来源；lifecycle 只固定本仓库提交并验证清单，
不复制成员白名单。组件模板、owner 动作和发行物由独立的
`PennixRv/pennix-lifecycle` 仓库维护。

## 工作流部署

新机使用 Pennix Lifecycle `v0.3.84` 的发行脚本，再通过 Kconfig 选择并应用组件。这个发行版的 catalog 将 `pennix-skills` 固定到 `0438bef436321646f95b27fe5a2b06a2be914029`，将 `pennix-skills-extra` 固定到 `95360509a79e88cb3caf3ea0d2c0e862f27e6528`。复现此组合时，使用同一发行版，不用两个集合的默认分支代替固定提交。

```bash
(
  bootstrap=$(mktemp -t pennix-bootstrap.XXXXXX) || exit
  trap 'rm -f -- "$bootstrap"' EXIT
  curl --proto '=https' --tlsv1.2 -fsSLo "$bootstrap" https://github.com/PennixRv/pennix-lifecycle/releases/download/v0.3.84/bootstrap.sh &&
    printf '%s  %s\n' 15d4dd056eb81d471337dfa1f134fdede570241c8ec02d2a3268f4d00b85cfde "$bootstrap" | sha256sum -c - &&
    bash "$bootstrap" install --release v0.3.84
)
```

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

`docx`、`pdf`、`pptx`、`xlsx` 是 Anthropic 官方固定提交的本地衍生版本，使用各自 Apache 2.0 许可。来源、文件比较及本地适配见各自 `UPSTREAM.md`。默认入口用于本地阅读；Python、OCR 和 Office 转换依赖由 Lifecycle 管理，Skill 不临时安装包，也不自动改写原件。完整生成方法保留，但不代表生成依赖已经安装或全面验收。

`pennix-windsurf-code-search` 是发布集合中的物化目录；其
上游源码和固定提交由 `collection.json` 声明。项目 AGENTS
治理、CodeGraph 集成、中文技术写作、Context Mode 集成和知识操作继续由对应 Skill 负责。

本仓的 `skills/<name>` 是源码路径；安装后的集合层级和 Skill 声明路径由宿主提供。加载时保留主集合、extra 集合或项目 Skill 的实际目录，相对引用从实际 `SKILL.md` 所在目录解析，不按名称猜测平铺路径。

共享集合安装在 `$HOME/.agents/skills/pennix-skills` 和 `$HOME/.agents/skills/pennix-skills-extra`；`CODEX_HOME` 继续管理 Codex 配置，不切换共享集合版本。旧目录通过 Lifecycle 的同版本 `repair` 迁移，再用 `update` 升级内容；不要手动移动安装树或 receipt。

任务需要可丢弃的脚本、缓存或中间产物时，使用 `pennix-agent-scratch`，由 Pennix Lifecycle 建立私有临时范围并判断何时可以回收。盘点已有的任务、会话、索引或备份等工作流资源时，使用 `pennix-resource-cleanup`，再由各资源的原生入口处理。两者都不从文件名或修改时间推断用户文件可以删除。

维护时运行 `python3 scripts/collection.py verify`；同步工作流先用 `python3 scripts/collection.py sources` 验证并读取固定来源，按声明的 `archive` 或 `npm-pack` 模式生成目录，再验证完整集合。修改先进入真实来源仓库，物化目录不直接编辑。集合、各 Skill 与 `evaluations/` 的离线测试分别运行；离线检查不代表模型实际路由通过。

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

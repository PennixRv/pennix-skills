# W2 实施与验证

## 授权与原生任务

承接根 D17 及已接受合同 W2，原有 main 元数据提交保留。首次 authorize 明确要求原生覆盖表，补独立派生合同后又要求短路线证据包含该合同；已回读源码，按 native route 将证据补齐、刷新同一派生要求接受并 authorize／start。没有修改根接受对象，没有向用户重复询问基线或伪造状态。当前 route revision 为 2，实施阶段有效。

## 已实施

- 决策方法明确同范围补充直接落文档并收敛；同步原生提问不先制造 needs_user_input／resume 仪式；自由答复不是接受。
- 输出方法明确保留 Ponytail full 等强制报告尾段，精简正文重复但不删合同。
- 复用 WorkflowBudget 增加可选原生线程绑定，保留旧格式／旧账；父线程在首次请求前绑定，真实叶子在首次上游转发前原子预留独立 session。重复通知／resume 不增额，单父只准一个叶子，16 会话及请求上限均保留。
- MeteredResponses 识别 native thread-id 与父关系；未知身份按 protection failure 拒绝，不冒充预算耗尽。session-id 或父 token 继承不作为叶子已计数的证明。
- 复用现有 sealed transport、AppServer 和 workflow-fault runner 增加四臂／两类多轮输入、完整固定插件及 Main/Sub、受限叶子角色；旧 suite 仍拒绝新增配置。初始化新 16/192 账时先预留正式重装后的两个新入口，不重置旧历史。

## 真实无模型协议证据

真实 Codex 0.172.0 + bubblewrap + 本地 fake SSE，无外部模型调用。初始探针暴露两项夹具错误：bundled 第一项是 code_mode_only，不能用传统 function_call 假装工具已实际执行；V1 名称空间必须使用 protocol namespace，不能将点号拼在 name。已分别校验传统工具夹具与真实 code-mode 路径，不把 unsupported call 当作派发成功。

修正后实际 V1 叶子请求的 thread-id 与父不同，而 session-id 仍为父；另有 x-codex-parent-thread-id 和 collab_spawn。预算守卫据真实 thread-id 计叶子，首次出站预留、并发去重及未知身份拒绝均有测试。实际 code-mode resume／compact 在预绑定守卫下通过，保留一个原生父线程，逐次实际请求均计账。

V2 code-mode 探针进一步发现旧 bubblewrap 入口只挂载 Codex 主程序，遗漏同目录 root 所有的 `codex-code-mode-host`。现仅追加该精确可执行文件的只读挂载，不开放安装目录；新四臂 manifest 同时固定其 SHA-256。实际 V2 配置由 `features.multi_agent_v2` 结构承载，不能用无效顶层字段冒充并发限制；受限叶子 fixture 各臂统一显式启用、允许 code-mode 工具并限制根加叶子共两线程，生产配置保持不变。V2 真实叶子的首次 fake 上游请求已被独立预留；没有使用改模型／effort 的方式绕过。原生 code-mode 的 fetch／Deno／process 全局不可用，node:net 导入被拒；对应无模型测试通过，原有 native 命令沙箱拒绝网络的测试保留。

## 验证进度

- 首轮 evaluations 73 项通过、3 跳过；这是后续四臂封闭配置测试加入前的结果，不代表当前全部差异通过。
- 四臂来源／Ponytail 一致、受限叶子、完整资产／污染拒绝及新 192 预算初始化／最终入口预留的 5 项新增测试已通过；所有预算为临时合成账，不是根 D13 的真实消耗。
- 父子预算及 Meter 19 项局部通过；后续异常分类改动还需完整重跑。
- 尚未准备正式冻结的八份场景、运行真实四臂／Paseo 对照、取得人工体验接受或发布。真实预算尚未开始消耗；不能据本地合成通过宣称体验改善。
- 最新 evaluations 81 项通过、3 跳过，包含 V1、code-mode V2、父子前置计量、四臂封闭输入及新账初始化；随后又加入 code-mode 直接网络／OS 模块边界用例并单独通过，待最后完整重跑。集合原生 verify 为 21 Skills／1 command，根 tests 12 项通过；决策方法原有 12 项及路由 8 项通过。按现有质量规范不新增锁定中文整句的测试，方法新段落经语义复核并由真实序列验证行为。
- 当前最终源码回归为 83 项、3 跳过，无失败；日志位于私有临时目录 `/tmp/continuation-final-source.Bz7q1M/skills-evaluations.log`。集合 verify、根 tests 12 项和决策方法原有 12 项再次通过。初始化／扩额输出来自单测临时账，不是本次真实预算；尚未发真实模型请求。
- 原生候选准备暴露真实 owner 的附加字段：`codex_config` 即使只选择 Main 也管理 `features.goals=false`。新 suite 仅允许这个明确关闭值，仍拒绝 goals=true；不手删 owner 字段伪装密封通过。84 项 evaluations、3 跳过再次全部通过，日志 `/tmp/continuation-owner-features-tests.log`。
- 首次原生 Ponytail 公网全量 clone 超过 180 秒，保留失败输入，改在准备进程中让原生 Git 复用已核验 clean／同提交的公开 checkout；精确 URL、提交与原生 installer 不变，不手写缓存，运行沙箱不继承该重写。另一次夹具统一权限处理改变集合可执行位，正确被 source_identity 拒绝；保留该失败夹具，后续不修改 owner 已物化集合的模式或 receipt。两次均在真实预算初始化与模型请求之前。
- T2 原生初始化保留项目生成的 agents=false；私有 AppServer 原有 argv 已在明确叶子 fixture 覆盖它。密封器原先错误要求该生成文件也改成角色表，现只允许原生 false 默认或完全相同的封闭角色表，不允许泛化的 agents=true。Codex 对项目 config/batchWrite 返回 configLayerReadonly，故未绕过 writer 或手改生成块。85 项 evaluations、3 跳过全部通过，日志 `/tmp/continuation-project-default-tests.log`；根项目 agents=false 始终不动。
- 真实 T2 暴露新的评测 owner 缺陷：collect 只按事件方法结束，误把叶子 turn/completed 作为主控完成并关闭主控；B0/T2 原始事件明确先出现叶子终态，主控尚无终态。不能拿该 completed 评价模型或 Taste。已在共享入口同时核对目标 threadId／当前 turn.id；压缩按目标线程且成功才继续，主控预设答案不答复其他线程，实际中断也限定当前目标。
- 新增四项离线身份／压缩／问答负例，以及真实 Codex code-mode V2、本地 fake SSE 的父子终态先后回归。假上游原先直接读父 header，因 Meter 正确不向上游转发这些内部 header 而失败；改在原生入口按实际 header 关联请求摘要，并以真实叶子终态事件解除父响应等待，不靠文案猜身份或固定 sleep。最终 evaluations 90 项／3 跳过全部通过，日志 `/tmp/continuation-parent-terminal-final.log`。无真实模型调用。
- 旧 collector、原始模型轨迹和计数保留。后续对修正 collector 的审阅仍采用原生 WorkflowBudget／CLI，保持 16／192，不清账；已完成的无叶子 T1 输入不变，错误的 T2 主控完成标记作废，仅可复用有独立原生终态的叶子证据。评测器变化不要求重新确认需求基线，不把未通过的体验判为通过。
- 根用户 D18 明确授权为完整正确验证按需任意扩展额度，直接继续且不回退进度、不判定基线变更。原生 owner 已在同一 12 槽／115 次账上先提升请求上限至 256；所有旧请求、绑定与原始 suite marker 逐项保持一致。后续同目的额度不重复索取批准，仍保持前置计量及真实证据。
- 独立复核正式入口预留与实际叶子 rollout：新增 `resume_session(..., native_threads=True)`，使预留但尚未绑定的入口也先拒绝出站；保留旧调用默认。真实 B1 叶子是原生 fork，自身 session_meta 后附带所声明父线程的历史 metadata，旧审计取最后 metadata 因而误拒绝。现锚定首条自身身份、只接受明确祖先链并以自身 provider 审计，拒绝无关、重复、循环元数据；不按名称重建身份。最终 evaluations 93 项／3 跳过通过，日志 `/tmp/continuation-native-fork-tests.log`。B0／B1 已完成叶子的实际模型、provider、high effort 及终态均单独核实，不再派发替代叶子。
- D18 允许后续扩额；为保留全部失败请求并完成剩余矩阵与正式入口，将既有受审阅请求硬上界从 256 提至 1024，读取上界对应提升，旧默认／会话数／身份保护不变。新增实际写满 1024、重启回读、marker／既有请求保留及第 1025 次拒绝测试。最新全量 evaluations 为 94 项、3 跳过，无失败，日志 `/tmp/continuation-evaluation-large-budget-tests.log`。本地真实账仍先保持 256，运行结束后再以原生精确计数审阅扩额；未手改 ledger。
- 正式源码 CI 的 evaluations 入口改为 unittest discover 全集，避免只运行单个旧 driver 文件漏掉新增 Meter／预算／冻结配置回归；沿既有只读 job、权限和依赖，不新增安装、发布或凭据。
- 显式绑定本地已构建 Trellis CLI 后，全部 94 项通过、零跳过。根用户 D19 已接受行为候选及已披露限制，允许继续正式发布与 HomeWSL 重装。
- 首次公开 CI `46746681088` 的集合／Skill 检查通过，但新全集入口缺少真实 Codex／bubblewrap，触发 29 个 None 路径错误及一个隔离预期错误；不是产品行为失败，不把缺依赖改为跳过。改为 Ubuntu 22.04 原生运行隔离评测，明确安装同一 Codex 0.172.0、bubblewrap、zsh、PyYAML／tomlkit，并从受 npm 完整性校验的根所有安装中定位唯一 native ELF 与 companion。避免嵌套 Docker 的 namespace 限制，不放宽沙箱或 Runner 权限；未提供跨仓 Trellis candidate 的三项仍按原显式条件跳过，本地已完整运行。
- 第二次 CI `46748272057` 已运行全部 94 项，剩余两个失败：native sandbox 找不到 `codex-linux-sandbox`，中断例没有进入命令执行。确切 `rust-v0.172.0` 的 `codex-rs/arg0/src/lib.rs` 证明该 helper 是同一 native ELF 的原生 argv0 入口；临时 CODEX_HOME 禁止生成 PATH aliases，因此在 CI 的受控安装步骤增加这一根所有标准别名，不改缓存、不关闭 sandbox、不放松断言。再次以真实 CI 核对结果，不将中断问题未经复验便归因。
- 最终公开 CI `46749516984` 成功，代码 `7f0dd573e7bd6f26a49f06877dfeea3f3233a292`；前述两个失败均不再出现。CI 全集含明确缺少跨仓 Trellis candidate 的三项跳过；本地显式 candidate 的 94 项全通过、零跳过，两者分别记录。集合、根及 Skill 原有检查同样通过，没有用跳过掩盖已有运行环境中的失败。
- 根四臂 T1/T2 全部有效步骤及两组 Paseo 完成，累计 16 槽／328 次，两个正式入口保持零请求预留。四个叶子各有实际自身终态和同模型／effort 审计；原始父子误判、provider 失败、全部消耗及修订 collector 均保留。D19 已由根实际接受当前行为候选和已展示限制。本 owner 的 R1–R5／A1–A4 交付完备，正式安装由根与 Lifecycle 继续；不把资源授权当作整体完成。

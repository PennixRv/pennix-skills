## 当前 Trellis fork 并行工作流

本节只分流入口。「Trellis 团队协作」("Trellis Teamwork") 的会话、成员、任务分配、报告和处置由当前 `trellis-teamwork` 和原生 CLI 管理。

「Paseo 协作」("Paseo Collaboration") 使用 `trellis-worktree-delegation`，在获准的现有 checkout 或独立工作树执行完整实施工作包。Trellis 管理任务绑定、准备和实施许可、恢复及接受；Paseo 管理同一宿主的工作区、Agent 和提供方会话。没有该 Skill、新协议脚本或可选 `trellis-paseo-adapter` 时，使用 Lifecycle 和 Trellis 的原生更新入口，不退回旧的一步启动。

主控或委派节点的源码检索各自遵守 CodeGraph 的本树绑定与能力合同；共享全局安装不等于共享索引。全局 AGENTS 由宿主原生加载，固定委派角色、按次合同投影和每 turn 指示分开提供，不复制整套主控环境。未知创建/发送只核验并接回既有资源，不能重放；主控接受和目标 owner 集成不交给节点或 Teamwork。

1. 按当前合同和实际授权，由主 Agent 直接执行，或派发「Trellis 团队协作」的只读工作包、「Paseo 协作」的实施工作包。工具可用、实例空闲及历史执行记录与恢复摘要不授予派发权限；不得改用宿主原生代理或裸 CLI 进程恢复已移除路线。
2. 「Trellis 团队成员」只提供报告，不写源码、主任务状态或接受结果。主 Agent 核验证据、受保护目标和接受条件后记录处置；执行结束不等于验收通过。不新增 sandbox 或权限隔离门槛。
3. general 是协作模式，batch 是需要已验证 adapter 的受控入口。未具备 adapter 就明确拒绝 batch，不用交互 run/spawn 替代；模型和 reasoning 配置读取当前原生 profile，不写死旧映射。
4. 派发、等待、恢复、资源处置及临时任务选择均使用当前 Trellis 原生接口。身份、归属、阶段和实施授权分别核验；不伪造状态、复制旧队列协议、用轮询替代原生等待或自动重启已停止任务。普通继续与压缩恢复沿已知断点推进。

# GitHub Actions 取证与配置

- **检查不一定来自 Actions。** 先从有权限的 PR 检查记录看提供方和详情；`gh pr checks` 支持按仓库和 PR 核对。只有详情对应 Actions 且能绑定同一提交时，再用受支持的 `gh run view` 和具体 job 查询状态及失败步骤。`--log-failed` 不完整时说明限制，按已确认 job 取得最小必要片段；外部检查只引用其提供方或已给出的详情。
- **运行身份。** 分别核对仓库、事件、head SHA、run ID、attempt 和 job ID。不能把另一次成功重跑覆盖这次失败；pending、skipped、cancelled 和 failure 各有不同含义。

例如详情指向 `OWNER/REPO` 的 run `123`、第二次尝试：先用 `gh run view 123 --repo OWNER/REPO --attempt 2 --json headSha,event,jobs` 核对绑定，从 `jobs` 找出该次尝试的 job ID，再用 `gh run view 123 --repo OWNER/REPO --attempt 2 --job 456 --log-failed` 取已核实编号 `456` 对应的失败片段。对 GitHub Enterprise 使用已核实的同一主机。

- **配置检查。** 对照实际 `.github/workflows/`、复用工作流及 action 固定引用，核对事件、路径过滤、job 依赖、Runner、权限和环境保护。项目已有 `actionlint` 时可用其本地验证；语法通过不证明事件触发、作业能运行或有部署权限。
- **副作用。** 不为取日志触发工作流、重跑，或扩大令牌能力。不要将 PR 标题、分支名、日志或评论直接代入 shell；修改时保留现有审批与最小权限。

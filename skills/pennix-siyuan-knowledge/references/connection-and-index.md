# 连接与索引归属
可选的 Lifecycle 连接目标 `siyuan` 配置原生 Streamable HTTP MCP 入口，依赖 `pennix-skills` 集合；它不部署内核，也不启用强制性的知识后端。安装与配置按 `$pennix-component-lifecycle`：首次缺配置时运行 `pennix config init`，已有配置用 `pennix config edit` 选择 `PENNIX_TARGET_SIYUAN` 并设置 `PENNIX_SIYUAN_URL`、`PENNIX_SIYUAN_NOTEBOOK`；经 `pennix plan` 审阅后才运行 `pennix apply`。不再使用旧 discover 或连接目标名。
在目标内核的 `设置 → 鉴权 → API token` 中取得令牌。连接 NAS 内核时，使用 NAS 内核的 Web 客户端，不要使用独立桌面客户端的设置。系统默认会生成令牌，也可以复用已有令牌。它与 Web 登录密码、模型 API 密钥和 S3 凭据相互独立，授予对应内核管理员权限。操作者通过 `pennix secrets edit` 在本机私有中央库填写 `siyuan.api_token`，用 `pennix secrets check` 检查缺失状态；编辑器会显示用户正在编辑的明文，不是隐藏终端提示。不要把令牌输入聊天或argv，不读取配置正文诊断、不复制NAS完整配置；选择性跨机导入仅走Lifecycle已授权的原生秘密入口。
私有归属记录位于 `${XDG_CONFIG_HOME:-~/.config}/pennix-siyuan/connection.json`，目录权限为 0700，文件权限为 0600。记录包含 schema 1、`url`、`api_token` 和 `default_notebook`。原生 `http_headers_helper` 在连接时读取该记录，并直接向 Codex 输出 Authorization 请求头；辅助程序不负责 HTTP、采集或笔记写入。只有 `--metadata` 模式适合诊断。凭据必须留在 Git 之外。`required=false` 允许知识服务不可用时继续普通项目工作。

配置核验检查的是本地归属记录和配置完整性，不等于服务器握手成功。配置后重新连接原生 MCP，并核对实际工具、版本和选定内核；读取笔记本须另符合当前知识访问范围，不能为了验收配置自动读取内容。使用旧工具目录的会话可能需要重启。轮换令牌时通过Lifecycle中央库和原生apply更新自有记录；不要输出header helper内容或普通模式结果来检查令牌。

NAS 与其他思源笔记客户端是彼此独立的内核和工作区。S3 保存同步对象，不是中央 MCP 或共享 SQL 数据库。AI、模型和 MCP 配置属于各自内核；确认每个受影响客户端都经过有意配置。工作流知识使用 NAS 内核，人类客户端继续使用客户端原有的 S3 同步方式。本 Skill 不重配客户端同步。

## Lifecycle 的同操作配对恢复

私有连接 owner 的入口仍为 `connection.py lifecycle <action> --json`，请求从 stdin 读取，响应为单个 JSON 对象。`protocol_version` 保持 1，`capabilities` 新增 `paired-recovery`；原 `validate`、`execution-effect` 能力保留。没有 `paired: true` 时，原单 owner 的 configure／unconfigure 用法不变。Lifecycle 拥有 MCP 配置及自己的 journal，本入口只管理私有连接及其归属收据，不读写 Codex MCP 配置，也不联网。

Lifecycle 必须先只读检查两个 owner 的能力，再开始配对写入。旧安装未声明 `paired-recovery` 时，应在任一 owner 写入前拒绝配对并提示升级，不能退回单 owner 写入来模拟配对成功。显式传入 `protocol_version` 时只能是整数 1。

### 请求绑定同一个 operation

配对请求都带有 `target: "siyuan"`、`paired: true`、`operation_id` 和 `operation`。`operation_id` 为 1–200 个 ASCII 字符，以字母或数字开头，其余允许字母、数字、`.`、`_`、`:`、`-`；`operation` 为 `configure` 或 `unconfigure`，必须与写动作一致。

- configure 和首次 configure validate 继续使用已有的 `values`、`secrets`、`desired_digest` 及必要时的 `adopt_existing: true`。摘要仍是 `target`、`values`、`secrets` 的既有规范 JSON 的 SHA-256，不另换候选标识。实际凭据只由 Lifecycle 的私有 stdin 输入提供。
- unconfigure 不要求凭据或 `desired_digest`。如果提供摘要，首次预检／写入必须匹配现有归属收据；同 operation 的后续请求必须保留该值。省略摘要的请求始终省略，不在恢复时补造一个摘要。
- inspect、complete、restore 只需上述身份字段；configure operation 还必须保留原 `desired_digest`，不需要重传秘密。如果提供 configure 的完整输入，也会重新校验摘要。相同 ID 不能换 operation 或候选。

configure 已返回后，调用方可从原请求 `request` 构造非秘密的读回／结算／补偿输入，复用原身份和摘要：

```python
recovery_request = {
    "target": "siyuan",
    "paired": True,
    "operation_id": request["operation_id"],
    "operation": "configure",
    "desired_digest": request["desired_digest"],
}
```

### 先读回，再决定结算或补偿

配对支持 `validate`、`inspect`、`configure`、`unconfigure`、`complete`、`restore`。validate／inspect 不创建目录或恢复材料；存在写锁时受控拒绝，不读取跨文件中途状态。写入和恢复使用同一个 `.pennix-lifecycle.lock`，原单 owner 写入口也受该锁约束。

配对写成功后，业务 `state` 为真实的 `current`／`absent`，而 `transaction.state` 为 `pending`。响应中的 `transaction` 只包含：

- `operation_id`、`operation`：被读回的准确操作身份。
- `state`：`prepared`、`writing`、`pending`、`completed` 或 `restored`。
- `effect`：当前可确认的 `none`、`changed`、`restored` 或 `unknown`，并与顶层 `effect` 一致。

`prepared` 表示基线已持久化、尚未开始文件写入；`writing` 表示正在写入或补偿。连接文件与归属收据之间的已知中间态返回业务 `state: "pending"`，效果为 `unknown`。写入后态已全部匹配、但进程尚未来得及记录 pending 时，同 operation 的 inspect 可只读确认 `transaction.state: "pending"`。恢复后的业务状态可能仍为原有的 drifted、adoptable 或 orphaned，不会将它们伪报为 current。

无未结操作时，普通 inspect 保留原合同。存在未结配对时，不带同一配对身份的普通 inspect 明确返回 `state: "pending"`；旧单 owner 写入／validate 和另一 operation 的请求均被拒绝。未知 operation 的配对 inspect 不返回本次 `transaction`，`effect` 为 `none`，即使当前业务配置恰好匹配，也不能认领其他操作的效果。

Lifecycle 应先冻结同一 operation 的两个 owner 身份，再写 SiYuan、写并读回 MCP owner，最后调用 SiYuan complete。complete 仅在同 operation 的私有后态仍准确匹配时结算；重复 complete 或丢失响应后重新 inspect，均可读回 completed。它不证明另一 owner 已完成，跨 owner 的判断仍由 Lifecycle 负责。

第二个 owner 拒绝、超时或响应丢失时，先读回两个 owner 的同 operation。能够确认第二个 owner 未写入时，调用 restore 恢复 SiYuan 的原 before；两个 owner 均已达到新后态时可以 complete。restore 支持从 prepared、写入中间态、pending 及补偿中间态继续，重复 restore 可读回 restored。已 completed 的操作不再提供补偿；已 restored 的操作不会因重试 configure 而重新执行。不要在未知结果下换新 ID 重发。

### 恢复材料留在私有 owner

`.pennix-lifecycle-operation.json` 在首次受管文件写入前持久保存 before／预期 after 的精确字节、文件指纹、身份和阶段；目录为 0700，所有私有文件及锁为 0600。文件替换使用同目录临时文件、文件 fsync、原子 rename 和目录 fsync。该文件可能含当前和旧凭据，只能留在本 owner 的私有目录，不得输出或复制到 Lifecycle journal、诊断日志、任务记录或聊天。

complete／restore 先持久化终态身份，再移除 operation 记录中的秘密快照，并清理能由本操作身份或准确文件指纹认领的原子写暂存文件；不删除未知文件。进程在这些步骤之间退出时，同 operation 的读回仍能确认终态，重复相同结算动作会继续清理。仅保留最近一笔的终态证据；开始下一笔前，调用方应已消费并结清上一笔结果，不依靠此文件查询历史操作。

每次替换／删除前核对当前受管字段。受管连接或归属收据字段出现外部冲突时，返回 `state: "unknown"`／`effect: "unknown"` 并保全恢复材料，不覆盖外部内容；不安全的权限或路径也受控拒绝。修复准确冲突后，仍可用同 operation 再读回和继续。归属收据的无关字段保留；撤回只移除本 owner 的收据字段，补偿也不撤销其他字段的并发修改。`connection.json` 仍保持原 schema 1 的精确字段集合，不接受新增任意字段。

响应码 0 表示返回了可读的业务／操作状态；响应码 2 表示 blocked 或 unknown，错误文案不回显输入或私有文件。`effect: "none"` 的身份／协议拒绝不意味着磁盘上不存在别的未结操作。未知结果、保留下来的恢复入口和跨 owner 联合验收均须由调用方准确承接，不能仅凭一个 current 响应将配对标为 verified。

## 语义索引范围

进行语义读取或写入前，为选定笔记本设置并核验原生 `data/.siyuan/embeddingignore`，然后通过原生设置重建派生向量。规则依赖上游匹配器和真实笔记本 ID，二者都必须核对。对于匹配的上游 gitignore 实现，先排除全部路径，再显式重新包含选定笔记本的后代路径。范围核验完成前，不要调用可能读取其他笔记本的查询。重建会移除旧的派生向量，但不能撤回已经发送给模型服务的内容。保留用户选定的嵌入维度和重排端点。索引维护属于内核所有者操作，不通过 MCP SQL 或直接修改数据库完成。

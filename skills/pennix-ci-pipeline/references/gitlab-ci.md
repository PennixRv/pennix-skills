# GitLab CI 取证与配置

- **精确对象。** 确定 GitLab 实例、项目和 MR IID。`glab ci get --merge-request` 可在当前 CLI 支持时取得绑定 MR 的流水线信息；同名分支的最新 pipeline 不等于 MR head pipeline。用实际 help 核对当前版本的参数和作用域，再按精确 job 查询 trace。拒绝访问时不要猜测结果或切账号。
- **例：** 若用户给的是项目 `group/subgroup/app` 的 `!42`，读取同实例 `GET /projects/group%2Fsubgroup%2Fapp/merge_requests/42` 核对 `head_pipeline.id` 及其提交，再按该流水线和已核实的 job ID 取 trace。项目内编号 `42` 只用于定位 MR，不当作 pipeline 或 job ID。
- **区分规则与运行。** 核对 `.gitlab-ci.yml`、实际采用的 `include`、`workflow:rules`、job `rules` 与 `needs`，确认受到哪种 pipeline source 和提交身份影响。依赖 job 可能不存在时检查 `needs` 的适用条件，不在未核验 include 的情况下承诺执行计划。
- **认真标记验证层级。** 对本地事实可做静态分析；GitLab CI Lint 可校验配置，在适用版本和权限下可模拟创建 pipeline。调用会向对应 GitLab 服务提交配置，先确认是获授权的相同实例与项目；模拟不代表 Runner 或部署已实际执行。
- **取证范围。** 区分 Runner 未领取、job 运行失败、被规则跳过、缓存未命中及制品缺失。保留原 pipeline 与 job 身份；不自动触发、retry、取消或部署。

---
name: pennix-git-workflow
description: "核对 Git 工作树、暂存区、分支与历史；用于准备提交、分支同步、定位引入提交或判断如何撤销，保留现有改动。不用于托管平台评审或流水线。"
---

# Git 工作流

先确定用户要看的是**提交内容、分支关系还是恢复选项**。简单术语解释不需要检查仓库。评审讨论用对应 GitHub／GitLab 方法，流水线归因用 `pennix-ci-pipeline`。

1. 在指定目录确认 `git rev-parse --show-toplevel` 和当前 HEAD；涉及多个 checkout 时再用 `git worktree list --porcelain` 核对目标。分开当前分支、detached HEAD、本地引用、远端跟踪引用和服务器引用。不给没有远端的仓库推定托管平台或上游。
2. 提交前先看 `git --no-optional-locks status --short --branch`。分别检查 `git diff --cached --`（拟提交内容）和 `git diff --`（尚未暂存的改动）；按状态单独列未跟踪文件。遇到同一文件同时有两类改动、冲突、已有别人的暂存或子模块 gitlink，只报告确切范围，不用 `git add -A` 合并它们。提交格式以项目约定为准。
3. 若任务是比较分支、定位引入提交或选择恢复措施，按 [历史与恢复](references/history-and-recovery.md) 核对精确引用和祖先关系。区分本地现状与需要刷新的远端证据；不要为了解释现状自动 fetch、切分支或新建工作树。
4. 汇报仓库和 HEAD、实际证据、所涉路径或提交、最小可逆下一步及未核实项。普通检查不改暂存区或引用。用户明确要求写操作时，先核对实际变更范围和项目授权；发现混合暂存、引用歧义或可能丢失数据时，停在执行前。

不要在输出中回显 remote URL 内嵌的凭据；把用户输入作为参数而非 shell 语句。项目的分支、工作树委派、提交、发布和系统重装仍走各自原生流程。

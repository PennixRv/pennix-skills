#!/usr/bin/env python3
"""将一个 ready 的 Pennix 会话交接包渲染为配对入口提示词。"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

from handoff import ContractError, _core


SCRIPT_PATH = Path(__file__).with_name("handoff.py")
PROMPT_NAME = "session-handoff-prompt.md"
# Each native pass can scan 100k events; the whole resource gate remains 180s.
HELPER_TIMEOUT_SECONDS = 60


class PromptError(RuntimeError):
    """Raised when a handoff cannot safely become a new-session prompt."""


def parser() -> argparse.ArgumentParser:
    argument_parser = argparse.ArgumentParser(description=__doc__)
    argument_parser.add_argument("--project-root", required=True, help="规范 Trellis 项目根目录")
    argument_parser.add_argument("--handoff", required=True, help="项目相对的带时间戳交接 JSON 路径")
    return argument_parser


def _helper_path() -> Path:
    if SCRIPT_PATH.is_symlink() or not SCRIPT_PATH.is_file():
        raise PromptError("pennix-session-handoff 辅助程序不可用")
    return SCRIPT_PATH


def _run_validate(root: Path, handoff: str) -> Mapping[str, Any]:
    try:
        result = subprocess.run(
            [sys.executable, str(_helper_path()), "--project-root", str(root), "validate", "--handoff", handoff],
            text=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=HELPER_TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PromptError("无法完成 handoff validate") from exc
    try:
        receipt = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise PromptError("handoff validate 返回了无效 JSON") from exc
    if result.returncode != 0 or not isinstance(receipt, Mapping) or receipt.get("status") != "ready":
        status = receipt.get("status") if isinstance(receipt, Mapping) else None
        raise PromptError("handoff 未就绪%s" % (": " + str(status) if status else ""))
    return receipt


def _run_lifecycle_status(root: Path, handoff: str) -> Mapping[str, Any]:
    try:
        result = subprocess.run(
            [sys.executable, str(_helper_path()), "--project-root", str(root), "status", "--handoff", handoff],
            text=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=HELPER_TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PromptError("无法完成 handoff lifecycle status") from exc
    try:
        receipt = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise PromptError("handoff lifecycle status 返回了无效 JSON") from exc
    if result.returncode != 0 or not isinstance(receipt, Mapping) or receipt.get("status") not in {"absent", "ready"}:
        status = receipt.get("status") if isinstance(receipt, Mapping) else None
        raise PromptError("handoff lifecycle 未就绪%s" % (": " + str(status) if status else ""))
    return receipt


def _payload(root: Path, relative: str) -> Mapping[str, Any]:
    try:
        return _core(root, relative)[2]
    except ContractError as exc:
        raise PromptError("handoff 文件无效：%s" % exc) from exc


def _markdown_list(values: Any) -> str:
    if not isinstance(values, list) or not values:
        return "- 无\n"
    return "".join("- %s\n" % str(value) for value in values)


def _render_document(root: Path, relative: str, payload: Mapping[str, Any]) -> str:
    source = payload["source"]
    pending = payload["pending"]
    work_context = payload["work_context"]
    task = work_context.get("task") if isinstance(work_context, Mapping) else None
    task_text = "未记录当前任务。"
    if isinstance(task, Mapping):
        task_text = "`%s` (%s, %s)" % (task.get("path"), task.get("id"), task.get("status"))
    git = source["git"]
    rollout = source["rollout"]
    history = payload["history"]
    memory = payload.get("memory_projection", {})
    if not isinstance(memory, Mapping):
        memory = {}
    lines = [
        "# Pennix 会话交接", "",
        "这是导航包，不是转录、任务数据库或继续执行的授权。",
        "下一位协调代理必须重新核验本包，再读取当前项目事实。", "",
        "## 身份", "", "- 交接 ID：`%s`" % payload["handoff_id"], "- 创建时间：`%s`" % payload["created_at"],
        "- 项目：`%s`" % root, "- 包 JSON：`%s`" % relative, "- 会话标签：%s" % source["session_label"], "",
        "## 新会话必经路径", "",
        "1. 读取 `AGENTS.md` 和 `.trellis/workflow.md`。",
        "2. 对精确的包 JSON 运行 `$pennix-session-handoff` 核验。",
        "3. 只有结构核验和源生命周期 receipt 为 `ready` 时，才用 `handoff read --view core` 从 offset=0 开始，沿 next_offset 逐页完整阅读到 complete=true，再完整阅读本交接提示词；历史按需读取。索引、摘要或单页成功不等于完整阅读。",
        "4. 运行 `$trellis-start`，再将捕获的任务、Git 状态、证据和 pending action 与当前事实比较。",
        "5. 初次接纳期间不要调用 `task.py start` 或 claim 归属，也不要从此快照关闭任务。核心视图缺页、输出截断或中断时不得声明已读；完整的必读和协调序列结束前不要记录接纳。",
        "6. 后续用户指令授权继续此任务时，先依次执行归属 `claim` 和 `consume`；两者只完成当前直接目标会话的任务归属变更，不推进阶段。随后使用 `$trellis-continue` 按实际分类和阶段继续。只读研究不以 task.py start 推定实施授权；变更工作只有在当前阶段授权与接受门禁满足时才开始；已经运行的工作恢复其检查点。后续授权后的继续或会话内压缩不重跑初次接纳的停止步骤。",
        "7. 任务推进和收尾按 Trellis 当前生命周期处理：`$trellis-delivery-review-and-closeout` 核验后使用原生 `complete` 或 `cancel`；`$trellis-finish-work` 仅记录进展。历史封存按已有清理授权先预览 `retention archive`，核对具体 ID 和当前 digest 后才确认；归档保留源，purge 是独立批准的源退出，restore/reopen 不恢复接管权限。",
        "8. 协调后停止。没有后续用户指令时，不执行 pending next action，也不开始实施。",
        "9. 当前用户指令、Trellis、Issue 状态、Git 和当前文件是更高优先级事实。", "",
        "## 已核验项目快照", "", "- 任务：%s" % task_text,
        "- Git 分支：`%s`" % git.get("branch"), "- Git HEAD：`%s`" % git.get("head"),
        "- 捕获时工作树：`%s`" % git.get("worktree_state"),
        "- 最近提交：%s" % ", ".join("`%s`" % value for value in git.get("recent_commits", [])), "",
        "### 事实", "", _markdown_list(payload["verified"].get("facts")), "### 核验", "",
    ]
    validation = payload["verified"].get("validation", [])
    lines.extend("- `%s`: %s" % (item.get("command"), item.get("result")) for item in validation)
    if not validation:
        lines.append("- 无")
    lines.extend(["", "### 证据快照", ""])
    lines.extend("- `%s`" % item["path"] for item in source["evidence"])
    lines.extend([
        "", "## Rollout 覆盖范围与候选", "", "- 来源：`%s`" % rollout["path"],
        "- 捕获边界：字节 %d；记录数：%d" % (rollout["capture_end"], rollout["record_count"]),
        "- 解析器：`%s`" % rollout["parser_version"],
        "- source.rollout 路径仅是捕获来源 provenance，不要求目标重新打开原始文件；源归档或移动不等于包损坏。通过 handoff read 读取已绑定历史，不扫描会话目录或猜测新路径；core/history 绑定损坏仍必须拒绝。",
        "- 这些只是在本地对话中形成的候选，不能覆盖上面的已核验快照。", "",
        "## 语义交接摘要", "",
        memory["semantic_capsule"], "",
        "### 本地引用", "",
        _markdown_list(memory.get("local", [])),
        _markdown_list(memory.get("archive_refs", [])),
        "### 决策时间线", "",
    ])
    lines.extend([
        "- 完整时间线保留在配对历史 JSONL 的 `timeline` 记录中；数量：%d。" % history["counts"]["timeline"],
        "- 时间线通过 event_index 引用用户候选；重建重要决定、修正和撤销时按需查阅其依据。",
        "", "### 对话候选", "",
        "- 完整候选保留在配对历史 JSONL 的 `candidate` 记录中；数量：%d。" % history["counts"]["candidate"],
        "- 用 `handoff read --view history --event-index <n>` 按需读取候选；默认分页 4096 字符，沿 next_offset 续读到 complete。",
        "", "### 覆盖范围说明", "",
        "- 历史文件：`%s`；SHA-256：`%s`；记录数：%d。程序核验整包，代理按需查阅历史。" % (history["path"], history["sha256"], history["records"]),
        "- 程序校验不等于代理语义阅读；使用 core_view_read 和 history_read/history_refs 如实声明实际范围。",
        "- core JSON 和配对历史 JSONL 共同组成规范资产；本提示词只是紧凑导航视图。",
        "", "## Pending", "", "- 下一步：%s" % pending["next_action"],
        "", "### 阻塞项", "", _markdown_list(pending["blockers"]), "### 风险", "", _markdown_list(pending["risks"]),
    ])
    return "\n".join(lines).rstrip() + "\n"


def _atomic_prompt(destination: Path, content: str) -> None:
    encoded = content.encode("utf-8")
    if destination.exists():
        if destination.is_symlink() or not destination.is_file():
            raise PromptError("交接 prompt 路径不安全")
        if destination.read_bytes() != encoded:
            raise PromptError("配对 prompt 已存在且内容不同")
        return
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("wb", dir=destination.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
        directory_fd = os.open(destination.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError as exc:
        if temporary is not None and temporary.exists():
            temporary.unlink()
        raise PromptError("无法写入配对交接 prompt") from exc


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        root = Path(args.project_root).expanduser().resolve(strict=True)
        _run_validate(root, args.handoff)
        _run_lifecycle_status(root, args.handoff)
        payload = _payload(root, args.handoff)
        prompt_relative = str(Path(args.handoff).with_name(PROMPT_NAME))
        _atomic_prompt(root / prompt_relative, _render_document(root, args.handoff, payload))
        entry = (
            "当前会话位于 %s。先读取 `AGENTS.md` 和 `.trellis/workflow.md`，再使用 "
            "`$pennix-session-handoff` 对 `%s` 运行 `handoff validate --handoff %s`；只有 receipt 为 `ready` 才继续。"
            "再核验源生命周期 status 为 ready。随后用 `handoff read --handoff %s --view core` 逐页完整阅读必读核心视图，沿 next_offset 续读到 complete，再完整阅读 `%s`；完整历史保留并按需读取。按 `$trellis-start` 严格核对并收敛交接 task；不得执行 pending next action，停在可继续交接前会话任务的现场。"
            % (json.dumps(str(root), ensure_ascii=False), args.handoff, args.handoff, args.handoff, prompt_relative)
        )
        print("可直接复制到新会话的短提示词：\n\n```text\n%s\n```" % entry)
        return 0
    except (OSError, PromptError, UnicodeError, RecursionError, MemoryError, sqlite3.Error) as exc:
        reason = str(exc) if isinstance(exc, PromptError) else "无法完成本地交接包读取或写入"
        print("pennix-session-handoff：%s" % reason, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

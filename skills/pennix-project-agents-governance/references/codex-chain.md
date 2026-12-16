# Codex 指令来源链

依据：[OpenAI 官方 AGENTS 指南](https://developers.openai.com/codex/guides/agents-md)及实际对照的 [Codex 0.177.4 源码](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/core/src/agents_md.rs)。项目根到 cwd 每层优先选第一个实际文件：override、AGENTS、配置 fallback；空项目 override 会遮蔽同层普通文件，读取为空才不注入。项目预算只扣实际读取并纳入的项目指令字节，不扣用户层和渲染分隔符。没有项目根时仅检查 cwd。

本 Skill 的 `scripts/inspect_chain.py` 只读输出路径、字节量、遮蔽来源与潜在截断，不输出正文，不仿造宿主加载回执。先确认宿主根目录及实际有效 `project_doc_fallback_filenames`、`project_doc_max_bytes`；配置层/profile/CLI 覆盖或不可见宿主状态无法核验时保持 `configuration=unknown`。

```bash
python3 <skill>/scripts/inspect_chain.py --project-root /absolute/project \
  --cwd /absolute/project/subdir --codex-home /absolute/codex-home \
  --max-bytes 32768 --config-confirmed
```

有 fallback 时按实际顺序重复 `--fallback NAME`。没有可确认项目根时省略 `--project-root`，只检查 cwd；不要猜测父目录或穿越独立 submodule。读取失败给 `unknown`；符号链接只读解析并报告。工具只模拟已确认的本地项目预算，不能判断其他环境、信任状态或实际装载；静态 `candidate` 不能冒充 `loaded`。

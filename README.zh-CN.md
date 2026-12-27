# herdr-freehand-plugin（中文说明）

[English README](README.md)

本仓库是一个 [Herdr](https://herdr.dev) 本地插件，用于接入 [FreeHand](https://github.com/microsoft/FreeHand)，让 Herdr 侧边栏和 `herdr agent list` 实时显示 FreeHand 的工作状态，并支持 Herdr 重启后恢复原会话。

## 提供的 Action

- `start` — 将当前 pane 向右分屏（沿用当前工作目录 `cwd`）并运行 `freehand`。如果选中的文本是 FreeHand 会话 ID 或其唯一前缀，则改为运行 `freehand --resume <id>`。
- `install-hooks` — 把 `hooks/herdr_agent_state.py` 复制到 `~/.freehand/hooks/`，并向 `~/.freehand/config.json` 写入 `on_session_start` / `post_turn` 两个 hook（幂等；首次写入前会把原配置备份为 `config.json.bak-freehand-plugin`）。
- `status` — 查看 hook 是否已安装，以及当前有哪些 pane 正在上报 `agent=freehand`。
- `remove-hooks` — 移除上述 hook 配置和已部署的脚本。

环境要求：Herdr 0.9.2+（依赖 `--agent-session-id` / `resume_argv`）、`PATH` 中可找到 `freehand`。仅支持 macOS 和 Linux（状态上报使用 Unix socket 和 `fcntl`）。

## 安装

```bash
herdr plugin install zh-liang-cn/herdr-freehand-plugin --yes
herdr plugin action invoke freehand.install-hooks
herdr plugin action invoke freehand.status
```

本地开发时，可以直接 link 当前工作目录而不必走远程安装：

```bash
git clone https://github.com/zh-liang-cn/herdr-freehand-plugin
herdr plugin link ./herdr-freehand-plugin
herdr plugin action invoke freehand.install-hooks
```

> 注意：hook 脚本是**复制**到 `~/.freehand/hooks/` 的。更新插件代码（包括 `git pull` 本地开发目录）后，需要重新执行一次 `freehand.install-hooks` 才会把新脚本同步过去；已经在运行的 FreeHand 窗口需要重开（或 `/new`）才会加载新脚本。

## 使用

```bash
herdr plugin action invoke freehand.start        # 在聚焦 pane 的工作目录下新开一个 pane 运行 FreeHand
```

也可以直接从 Herdr 的 Action 面板里选择 “Start FreeHand”。

运行后，FreeHand 会通过 Herdr 的 socket API 上报状态（`pane.report_agent` / `pane.release_agent`），Herdr 重启后会用 `freehand --resume <session-id>` 恢复原会话。整个过程不需要修改 Herdr 二进制；唯一受限的是 `herdr agent start --kind freehand` 快捷方式不可用，因为 Herdr 的 agent kind 枚举是编译进二进制的。

### 工作原理

- `hooks/herdr_agent_state.py` 作为 FreeHand 用户级 hook 运行：
  - `on_session_start`：上报 `idle` 并附带会话 ID 和恢复命令，然后为当前 pane 启动一个后台 journal 监听进程（读取 `log/journal.jsonl`）。
  - journal 监听：每收到一条非 context 的 `kind: "user"` 就上报 `working`（每条用户消息都报，因此外部 `post_turn` 报 `idle` 后不会出现本地状态失步）；收到 `turn_end` / `interrupt` 上报 `idle`；检测到 FreeHand 进程退出时调用 `pane.release_agent` 释放 pane。
  - `post_turn`：回合结束时上报 `idle`。
  - FreeHand 祖先进程识别支持带 `--resume <id>` 等参数或 `python -m freehand` 启动方式。
- 所有逻辑都以 `HERDR_ENV=1` 为前提；无头模式（`-p` / web / ACP）和 Herdr 之外的会话一概不上报、不产生副作用。

### 运行测试

```bash
python3 -m unittest discover -s tests -v
```

## 卸载

```bash
herdr plugin action invoke freehand.remove-hooks
herdr plugin unlink freehand        # 或：herdr plugin uninstall freehand
```

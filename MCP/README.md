# Hotseat MCP v0.6.0 · 安装配置 / Setup

将本文件所在的整个 `MCP` 文件夹复制到游戏安装目录，确认 `MCP` 和 `uoc2.exe` 并列。保留 `.runtime` 目录。包内已含 Windows x64 便携 Python 和 `native/bridge.dll`，无需另装 Python。此工具需要本地 MCP 客户端和你自己的 AI 模型。

Copy this entire `MCP` folder into the game directory, alongside `uoc2.exe`. Keep the `.runtime` directory. The package includes portable Python for Windows x64 and `native/bridge.dll`. You supply an MCP client and an AI model.

## MCP 客户端 / MCP client

选择本地 stdio 服务。将下方所有 `<MCP_DIR>` 替换为安装后 MCP 文件夹的绝对路径。JSON 路径可使用正斜杠。请合并到现有配置中，保留其他服务。`axis` 为轴心国，`allies` 为同盟国，同一对局只配置一个 AI 阵营。

Use a local stdio server. Replace every `<MCP_DIR>` with the full path of the installed MCP folder. Use forward slashes in JSON. Merge this entry into your client configuration and keep any existing servers. Choose one AI side per game, either `axis` or `allies`.

```json
{
  "mcpServers": {
    "uoc2": {
      "command": "<MCP_DIR>/.runtime/python3146/python.exe",
      "args": ["<MCP_DIR>/run_mcp.py", "--seat", "axis", "--auto-launch"],
      "cwd": "<MCP_DIR>"
    }
  }
}
```

重新连接客户端并调用 `uoc2_status`。`--auto-launch` 会在第一次调用时启动游戏。请由玩家选择热座场景、完成战前部署和点击交接画面的“继续”。只在 `can_act=true` 时让 AI 行动。使用 DSH 的玩家也可参考 [DSH 配置](dsh-bundle/README.md)。

Reconnect the client and call `uoc2_status`. With `--auto-launch`, the first call starts the game if needed. The player chooses a hotseat scenario, handles pre-battle deployment and clicks Continue at each handoff. The agent should only act when `can_act=true`. DSH users can also follow the [DSH instructions](dsh-bundle/README.md).

## 本地数据 / Local data

默认在 `observations/` 记录对局调用，可在参数中追加 `--no-observe` 关闭这项记录。请勿分享 `.state/`、`logs/`、`observations/` 或日志文件。`.state/bridge.json` 含本机会话令牌。更新后请完全退出游戏并重启服务。

The client records game tool calls in `observations/` by default. Append `--no-observe` to the arguments to disable this recording. Keep `.state/`, `logs/`, `observations/` and log files private. The file `.state/bridge.json` contains a session token. After updating, fully exit the game and restart the server.

## 离线检查 / Offline checks

在 MCP 文件夹内打开 PowerShell，运行以下命令。它们不会启动游戏。 / Run these commands in PowerShell from the MCP folder. They do not launch the game.

```powershell
.\.runtime\python3146\python.exe -B .\run_mcp.py --version
.\.runtime\python3146\python.exe -B -m unittest discover -s tests -q
```

[Python 许可 / Python license](.runtime/python3146/LICENSE.txt)

# Unity of Command 2 | 和你的 AI Agent 打一局 · Play Against Your AI Agent
Hotseat MCP · v0.6.0

![Hotseat MCP v0.6.0](assets/hotseat-mcp-banner.jpg)

**Download / 下载：** [GitHub Release](https://github.com/woozie724/uoc2-hotseat-mcp/releases/tag/v0.6.0) · [Steam Workshop](https://steamcommunity.com/sharedfiles/filedetails/?id=3862321693)

## 中文

如果让你的 AI Agent 指挥轴心国，它能守住防线吗？这个非官方工具让你和自己的 Agent 在《Unity of Command 2》本地热座模式中各指挥一方。它根据己方视野调兵、进攻、管理补给。你可以实时观看游戏原生动画，也可以在回合结束后问它为什么这么打。

### 怎么开始

1. 准备好 64 位 Windows 版游戏，以及能访问本地文件、支持 MCP 的 AI Agent。从 [GitHub Releases](https://github.com/woozie724/uoc2-hotseat-mcp/releases/latest) 或 [Steam Workshop](https://steamcommunity.com/sharedfiles/filedetails/?id=3862321693) 取得 Windows x64 ZIP，解压后把其中的工具文件夹交给 Agent，发送下面这段话。想让它指挥同盟国，把 axis 换成 allies 即可。

> “请帮我安装并配置这个 Unity of Command 2 热座 MCP。把 MCP 文件夹放在 uoc2.exe 旁边，检查 Python 和 native/bridge.dll，按 [MCP/README.md](MCP/README.md) 用本机实际路径配置 run_mcp.py，参数为 --seat axis --auto-launch。用 uoc2_status 验证连接，等我说‘轮到你了’再行动。如果需要我重启客户端或手动确认，请告诉我。”

2. 在游戏里新建或载入热座场景。按上面的示例，你指挥同盟国，Agent 指挥轴心国。如果有战前部署，请手动完成。

3. 每次交接都由你点击“继续”。轮到 Agent 时，告诉它：“轮到你了，请打完这一回合，结束后告诉我。”

### 观战与提醒

- Agent 行动时，按住左键拖动地图，滚轮缩放，单击可见单位查看资料。右键或 Esc 关闭资料并恢复镜头跟随。观战时不能替它下令。
- 工具会将 bridge.dll 加载到游戏进程中，请只使用可信来源的文件。实时观战仍在测试，第一次玩建议单独存档。更新后请完全退出游戏并重启 MCP 服务。


## English

Could your AI agent hold the line as the Axis? This unofficial tool lets you face your own agent in a local hotseat game of Unity of Command 2. It moves troops, launches attacks and manages supply using what its side can see. Watch the game's native animations in real time, then ask your agent to explain its decisions.

### Getting started

1. You'll need the 64-bit Windows version of the game and an AI agent with local file access and MCP support. Get the Windows x64 ZIP from [GitHub Releases](https://github.com/woozie724/uoc2-hotseat-mcp/releases/latest) or [Steam Workshop](https://steamcommunity.com/sharedfiles/filedetails/?id=3862321693), extract it, give your agent access to the extracted tool folder and send it the message below. To have it play the Allies, change axis to allies.

> “Please install and configure this Unity of Command 2 hotseat MCP. Place the MCP folder next to uoc2.exe. Check Python and native/bridge.dll, then follow [MCP/README.md](MCP/README.md) to configure run_mcp.py using the actual paths on my PC and the arguments --seat axis --auto-launch. Verify the connection with uoc2_status. Wait until I say ‘your turn’ before acting. Let me know if I need to restart the client or confirm anything.”

2. Start or load a hotseat scenario. In this example, you command the Allies and your agent commands the Axis. Handle any pre-battle deployment yourself.

3. Click Continue at every handoff. When your agent is up, say, “Your turn. Play the full turn and tell me when you're done.”

### Spectating and precautions

- During your agent's turn, hold the left mouse button to drag the map, scroll to zoom and click a visible unit to inspect it. Right-click or press Esc to close the panel and resume camera follow. You can't issue orders while spectating.
- The tool loads bridge.dll into the game process. Use trusted downloads only. Live spectating is still experimental, so make a separate save before trying it. After updating, fully exit the game and restart the MCP server.

## License / 许可

Copyright (c) 2026 woozie724. Original project code and documentation are licensed under the **MIT + NO CLAUDE License (MITNC-1.0)** (`LicenseRef-MITNC-1.0`); the full terms are in [LICENSE](LICENSE). This is a source-available custom license, not an OSI-approved open-source license.

The bundled portable Python runtime in `MCP/.runtime/python3146/` is third-party software under its own license and is **not** relicensed by this project; see [MCP/.runtime/python3146/LICENSE.txt](MCP/.runtime/python3146/LICENSE.txt). Scope and the game-trademark disclaimer are detailed in [NOTICE.md](NOTICE.md). This is an unofficial project and is not affiliated with or endorsed by 2x2 Games.

本项目的原创代码与文档采用 **MIT + NO CLAUDE License（MITNC-1.0，源码可得，非 OSI 认证的开源许可证）**，完整条款见 [LICENSE](LICENSE)。`MCP/.runtime/python3146/` 是第三方便携 Python 运行时，继续适用它自己的许可证，本项目并未将其改许可；详见 [MCP/.runtime/python3146/LICENSE.txt](MCP/.runtime/python3146/LICENSE.txt) 与 [NOTICE.md](NOTICE.md)。本项目为非官方社区工具，与 2x2 Games 无从属或背书关系。

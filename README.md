# Unity of Command 2 | 和你的 AI Agent 打一局 · Play Against Your AI Agent
Hotseat MCP · v0.7.2

![Hotseat MCP v0.7.2](assets/hotseat-mcp-banner.jpg)

**Download / 下载：** [GitHub Release](https://github.com/woozie724/uoc2-hotseat-mcp/releases/tag/v0.7.2) · [Steam Workshop](https://steamcommunity.com/sharedfiles/filedetails/?id=3862321693)

### v0.7.2 更新：开局操作指南

- 修复 v0.7.1 中通过 MCP 或 Esc 关闭开局指南时缺少 `sender` 的错误；鼠标点击仍使用原生按钮。
- AI 回合观战时，可以直接点开局指南的关闭、翻页按钮或按 Esc；只有手动勾选“不再显示”才会修改偏好。
- Agent 可在自己的空闲行动阶段调用新工具 `uoc2_close_game_tips`，只关闭当前的非模态开局指南；`uoc2_status.spectator.game_tips_open` 和回合摘要会报告指南是否打开。其他弹窗、交接和游戏状态不会由该工具处理。
- 修正目标控制方：回合简报、综合态势和目标变化报告中的 `controlled_by` 改取当前座位的可见格实际归属，不再误用剧本里的静态阵营；目标易手或夺回后显示当前控制方，没有可靠格归属时为 `null`。`for_faction` 仍是该目标的归属阵营。

### v0.7.2 / What's new

- Fixes the missing-`sender` error when closing the startup guide through MCP or Escape in v0.7.1. Mouse clicks continue to use the native buttons.
- While spectating an AI turn, you can use the guide's close/page buttons or press Escape. Preferences change only when you manually opt out of showing the guide again.
- Agents can call the new `uoc2_close_game_tips` during their own idle action phase to dismiss only the current non-modal startup guide. `uoc2_status.spectator.game_tips_open` and the turn digest report whether it is open. Other dialogs, handoffs and game state are left to the human.
- Objective control is corrected: `controlled_by` in turn briefs, the integrated situation and objective-change reports now uses the current seat-visible hex owner instead of the scenario's static `faction`. Captured or retaken objectives report their live controller, and unknown ownership is `null`. `for_faction` remains the objective's owning side.

### v0.7.0 新内容（仍包含）

- 新增只读工具 `uoc2_get_support`：按需查询舰炮覆盖与撤离倒计时、HQ 指挥范围、单点补给、各司令部补充池及到达时间、增援详情和剧本简报。
- 回合摘要会列出可见的现役防御舰；单位详情、移动预览与战斗预报也会标出相关舰炮支援和有效回合。
- 战斗预测覆盖可见守军的普通空降、战术空降和战术海袭；移动目的地的合法性按当前指挥范围判定。
- `uoc2_preview_action(kind="set_trucks")` 可在不改变战局的情况下模拟补给车调整，返回覆盖变化、受影响单位和卡车余量。

### v0.7.0 highlights (still included)

- New read-only `uoc2_get_support` tool: naval gunfire coverage and withdrawal timers, HQ command range, single-hex supply, replacement pools and arrival times, visible reinforcements, and the scenario briefing.
- Turn digests list visible active defense ships; unit details, move previews and combat forecasts identify the supporting naval gunfire and how long it remains available.
- Combat forecasts now cover ordinary and tactical airborne drops and tactical naval assaults against visible defenders. Move destinations are checked against the current command range.
- `uoc2_preview_action(kind="set_trucks")` simulates a supply-truck change without altering the game, reporting coverage changes, affected units and remaining trucks.

已安装旧版的用户：先完全退出游戏，备份自己的客户端配置和存档，再将新包中的 `MCP` 文件夹放到 `uoc2.exe` 旁，保留其中的 `.runtime` 目录；重启游戏与 MCP 服务后生效。Existing users: fully exit the game, back up your client configuration and saves, install the new `MCP` folder beside `uoc2.exe`, and keep its `.runtime` directory. Restart both the game and the MCP server.

## 中文

如果让你的 AI Agent 指挥轴心国，它能守住防线吗？这个非官方工具让你和自己的 Agent 在《Unity of Command 2》本地热座模式中各指挥一方。它根据己方视野调兵、进攻、管理补给。你可以实时观看游戏原生动画，也可以在回合结束后问它为什么这么打。

### 怎么开始

1. 准备好 64 位 Windows 版游戏，以及能访问本地文件、支持 MCP 的 AI Agent。从 [GitHub Releases](https://github.com/woozie724/uoc2-hotseat-mcp/releases/latest) 或 [Steam Workshop](https://steamcommunity.com/sharedfiles/filedetails/?id=3862321693) 取得 Windows x64 ZIP，解压后把其中的工具文件夹交给 Agent，发送下面这段话。想让它指挥同盟国，把 axis 换成 allies 即可。

> “请帮我安装并配置这个 Unity of Command 2 热座 MCP。把 MCP 文件夹放在 uoc2.exe 旁边，检查 Python 和 native/bridge.dll，按 [MCP/README.md](MCP/README.md) 用本机实际路径配置 run_mcp.py，参数为 --seat axis --auto-launch。用 uoc2_status 验证连接，等我说‘轮到你了’再行动。如果需要我重启客户端或手动确认，请告诉我。”

2. 在游戏里新建或载入热座场景。按上面的示例，你指挥同盟国，Agent 指挥轴心国。如果有战前部署，请手动完成。

3. 每次交接都由你点击“继续”。轮到 Agent 时，告诉它：“轮到你了，请打完这一回合，结束后告诉我。”

### 观战与提醒

- Agent 行动时，按住左键拖动地图，滚轮缩放，单击可见单位查看资料。右键或 Esc 关闭资料并恢复镜头跟随。观战时不能替它下令。
- 出现开局指南时，可以点指南的关闭、翻页按钮或按 Esc；也可以让 Agent 在自己的空闲行动阶段调用 `uoc2_close_game_tips`。其他弹窗仍由你在原生窗口处理。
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
- If the startup guide is showing, use its close/page buttons or press Esc; you can also ask your agent to call `uoc2_close_game_tips` during its idle action phase. Other dialogs still need the human at the game window.
- The tool loads bridge.dll into the game process. Use trusted downloads only. Live spectating is still experimental, so make a separate save before trying it. After updating, fully exit the game and restart the MCP server.

## License / 许可

Copyright (c) 2026 woozie724. Original project code and documentation are licensed under the **MIT + NO CLAUDE License (MITNC-1.0)** (`LicenseRef-MITNC-1.0`); the full terms are in [LICENSE](LICENSE). This is a source-available custom license, not an OSI-approved open-source license.

The bundled portable Python runtime in `MCP/.runtime/python3146/` is third-party software under its own license and is **not** relicensed by this project; see [MCP/.runtime/python3146/LICENSE.txt](MCP/.runtime/python3146/LICENSE.txt). Scope and the game-trademark disclaimer are detailed in [NOTICE.md](NOTICE.md). This is an unofficial project and is not affiliated with or endorsed by 2x2 Games.

本项目的原创代码与文档采用 **MIT + NO CLAUDE License（MITNC-1.0，源码可得，非 OSI 认证的开源许可证）**，完整条款见 [LICENSE](LICENSE)。`MCP/.runtime/python3146/` 是第三方便携 Python 运行时，继续适用它自己的许可证，本项目并未将其改许可；详见 [MCP/.runtime/python3146/LICENSE.txt](MCP/.runtime/python3146/LICENSE.txt) 与 [NOTICE.md](NOTICE.md)。本项目为非官方社区工具，与 2x2 Games 无从属或背书关系。

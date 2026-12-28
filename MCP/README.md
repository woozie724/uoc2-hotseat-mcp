# Unity of Command 2 热座 MCP

## v0.7.2 开局操作指南

修复 v0.7.1 中 MCP 和 Esc 关闭指南时缺少 sender 的错误。鼠标点击继续使用原生按钮。

AI 回合观战时可直接点指南的关闭、翻页按钮或按 Esc 关闭指南。只有手动勾选不再显示才会修改偏好。AI 可在自己的空闲行动阶段调用 uoc2_close_game_tips 关闭当前指南。uoc2_status 的 spectator.game_tips_open 报告指南是否打开。其他弹窗仍需人类处理。

同时修正目标控制方：`turn_brief`、`uoc2_get_situation` 和目标变化报告中的 `controlled_by` 使用当前座位可见格的实时归属，不再使用剧本静态 `faction`；没有可靠格归属时为 `null`，`for_faction` 仍表示目标的归属阵营。

## v0.7.0 热座对局内信息

回合摘要自动列出可见的现役防御舰。turns_left 含本回合，last_active_turn 为最后有效回合，withdrawal_turn 为首个失效回合。例如第 8 回合剩 2 回合，第 9 回合仍有效，第 10 回合撤走。多舰重叠时逐舰计时，战斗采用原生判定。单位详情、移动预览和战斗预报会标明相应支援。

按需调用 uoc2_get_support，section 每次选一项。naval 查舰炮覆盖，hq_range 加 hq_id 查己方指挥范围，hub 或 source 加 uv 和可选 side（friendly 或 enemy）查单点补给。覆盖图可加 bbox=[小u,小v,大u,大v]。pool 查各司令部补充池及到达时间，可按 hq_id 筛选。arrivals 查可见增援详情，可按 unit_id 筛选。briefing 查剧本简报。

uoc2_preview_action 对可见守军提供普通空降、战术空降及战术海袭战斗预测。移动目的地按当前指挥范围判定。set_trucks 的 simulation 给出覆盖变化、受影响单位和卡车余量，action.bbox 只裁剪格子，覆盖不保证实际补给。available=false 表示模拟不可用。仅执行指令才提交修改。


一个本地 MCP stdio 服务，让 agent 作为热座模式中的**固定一方**读取自己的可见战局、调用游戏自己的规则接口查询合法行动并执行它们；人类玩家照常在原生游戏窗口操作另一方，并负责点每一次热座交接的“继续”。

本项目是社区式的进程内集成，不是游戏官方 API。版本：`0.7.2`。v0.1 建立了规则/动作适配层，v0.2 增加玩家意图语义层和同状态基准，v0.3 补齐战区/航空/海军资产、带位置的海空/空投行动、卡牌及 `security_unit`；v0.3.1 补齐界面细节信息、原生撤销、原子补给网络编辑；v0.3.2 根据首局完整霸王行动遥测，修复事件分页、终局只读与计分板、预测措辞，并给大型选项列表加过滤/分页；v0.3.3 增加固定座位的回合快照差异报告与综合文本态势图；v0.3.4 把原生道路、铁路、河流与功能桥补进综合态势图；v0.3.5 按 UI 对齐审查补齐全图工事/天气/设施、完整单位筹码字段、目标详情、当前原生消息和可选的移动/补给覆盖层；v0.3.6 修复终局历史仍被脱敏且只取最近 50 条的问题，`history` 在 `finished` 后自动成为双方全量、无迷雾的数据回放，并支持按 actor/turn 筛选与分页；v0.3.7 按整局反馈修复补给预览的真实副作用、enroute 已占格候选、原生河路交通层、数字归属解析、选项过滤桥接、无精英库误报和动画后瞬时误判，并补全空袭实际效果报告；v0.4.0 按 GPT6.3 的 v0.3.7 审查报告补齐视野/防御/溃兵/地形表达，增加双路线模式与原生移动预测、局部态势完整裁剪、可选无损列压缩、移动落点/AP 计划守卫、战前准备阶段准确报告和按对局/座位隔离的幂等缓存；**v0.5.0 增加稳定不透明 `option_id`（工具默认附带，可关闭）、默认瘦身执行回执+按需取全量，以及按游戏/座位/场景/范围/版本绑定的态势显式增量与自动失效重建**；**v0.5.1 修复跨模块审查发现的问题：计划启动时一次性解析全部选项编号、守卫在内部使用完整回执并只返回精简摘要、不再泄露迷雾中撤退格数、态势 token 对应不可变内容快照，以及 server/bridge 版本门禁同步到当前版本**；**v0.5.2 修复综合地图把原生稀疏的特征地形误当整张地图，补齐 `CLR` 平地与海域格，并恢复落在这些格上的单位/目标、控制、视野、交通枚举和远程侦察候选**；**v0.5.3 按游戏手册纠正行动点语义：`action_points`/`action_points_after` 是原生状态码不是点数，0(none) 与1(conversion) 都等于 expended，计划守卫不再把等价已耗尽码误报为 `unexpected_action_points`**；**v0.5.4 修复桥接动作的 `uvt`：HQ 返回的是桥梁世界坐标与河流类型对，必须经原生 `coordinate_to_uvt` 转为三个整数 `[u,v,direction]`，`bridge_repair/destroy/create` 的选项、option_id 和提交参数统一使用该校验后的三元组**；**v0.5.5 修复终局战史遗漏最后由对手原生结束回合的整段行动：终局 HistoryProxy 首页为空时重开已保存在原生回合归档中的终局页，不依赖点“继续”或返回主菜单，并保持 live 脱敏**。设计契约见 [docs/SEMANTICS.md](docs/SEMANTICS.md)。基准测试的原始快照、报告和脚本属于开发资料，不随发行包分发。

## 目录

| 路径 | 内容 |
|---|---|
| `run_mcp.py` | MCP stdio 入口 |
| `uoc2_mcp/server.py` | MCP JSON-RPC、工具定义与校验、长轮询等待 |
| `uoc2_mcp/planner.py` | 计划步骤的停止条件守卫 |
| `uoc2_mcp/compact.py` | 高频列表的可选无损列式编码/解码（只改展示，不删字段） |
| `uoc2_mcp/session.py` | 查找/启动游戏、注入桥接、连接与版本检查 |
| `uoc2_mcp/winject.py` | 用 Windows `CreateRemoteThread` + `LoadLibraryW` 加载桥接 DLL |
| `bridge/bridge.cpp` | 原生引导：连接游戏已加载的 `python314.dll`，用 `Py_AddPendingCall` 把请求排队到游戏主线程 |
| `bridge/bridge.py` | 游戏内线程、认证会话文件、本机回环连接、幂等缓存 |
| `bridge/domain.py` | 固定己方视角、战局查询、合法选项枚举、动作执行、回合交接 |
| `bridge/domain.py` 的语义部分 | 玩家语言摘要、按目标排序的单位引导、语义事件 |
| `native/bridge.dll` | 已编译好的 x64 桥接 DLL；`native/build.ps1` 可从源码重建 |
| `.runtime/python3146/` | MCP 服务使用的便携式 Python 3.14.6；无需系统安装依赖 |
| `dsh-bundle/` | 可选的 DSH 配置型 bundle，按其中的 README 填入本机路径 |
| `tests/` | 不依赖游戏进程的单元与协议测试 |
| `docs/SEMANTICS.md` | 上层语义契约与边界 |
| `tools/mcp_smoke.py` | 通过真实 stdio 调工具的调试客户端 |
| `.state/` | 运行时会话文件、PID 与测试产物；`bridge.json` 含本机认证令牌，不要外传 |
| `logs/` | MCP、游戏内桥接和注入日志 |
| `observations/` | 每次 MCP 服务进程的游戏测量记录：`calls.jsonl`、`turns.jsonl`、`meta.json`（本地数据，不纳入版本控制） |

## 启动方式

### 直接运行 MCP 服务

服务本身使用 stdin/stdout 的 MCP JSON-RPC，不是给人交互的普通终端程序。正常使用时由 MCP 客户端启动：

```text
command: <MCP_DIR>\.runtime\python3146\python.exe
args:    ["<MCP_DIR>\run_mcp.py", "--seat", "axis", "--auto-launch"]
cwd:     <MCP_DIR>
```

`--seat` 只能是 `axis` 或 `allies`，它决定 agent 控制哪一方，不会随游戏当前视角自动改变。默认示例用 `axis`；要让 agent 玩同盟国，把参数改成 `allies`。不要给同一个 agent 同时暴露两个 seat。

`--auto-launch` 表示第一次工具调用若找不到游戏就自动启动。若不想自动启动，可去掉它，先由人启动游戏，再调用 `uoc2_launch_game` 或任意工具（会附加到已运行且可见的 `uoc2.exe`）。

### 注册到 DSH（可选）

`dsh-bundle/` 是可选的 DSH 配置型 bundle。先把其中 `cordis.patch.yml` 的 `<MCP_DIR>` 占位符换成你本机 `MCP` 文件夹的绝对路径（末尾不要加反斜杠），并把 `--seat` 设为 `axis` 或 `allies`，再按 [DSH 配置说明](dsh-bundle/README.md) 把这个文件夹添加为 DSH 插件。安装或修改后，在新会话确认 `uoc2-hotseat-mcp` 已启用，工具名前缀为 `mcp__uoc2__`。DSH 会在 `MCP` 之外维护自己的 profile 配置，不会改游戏文件。其他 MCP 客户端可以用上面的 command/args/cwd 直接配置。

### 第一次使用

1. 若之前有旧版本的游戏窗口，先完全关闭它。然后让 agent 调用 `uoc2_status`（启用自动启动时它会打开游戏并等待主菜单）。
2. 人在原生游戏窗口里点“新场景”或“继续”，选“热座”，确认 agent 控制的座位。使用“继续”时，独立场景的自定义存档通常在场景列表后续页。
3. 等游戏进入正常地图后，让 agent 调用 `uoc2_status`。只有返回 `phase: "agent_turn"` 且 `can_act: true` 才能开始。
4. 每回合先读 `uoc2_turn_digest` 的 `since_last_turn`、`supply_alerts`、`logistics_alerts` 和 `command_alerts`。用 `uoc2_get_situation` 看地图，通过 `uoc2_get_strategic_options`、`uoc2_get_hq_options` 和 `uoc2_unit_guidance` 查询可用行动。用 `uoc2_execute_plan` 或 `uoc2_execute_action` 执行，用 `uoc2_get_events` 续读事件。结束前调用 `uoc2_check_end_turn`，检查尚未入场的增援和紧急事项。若继续行动，行动后重新检查。准备交接时把最新 `revision` 作为 `expected_revision` 传给 `uoc2_end_turn`。
5. `uoc2_end_turn` 成功后 agent 应停下并告诉人“到你了”。人点原生交接画面的“继续”开始自己的回合。人结束自己的回合后，也要再点一次原生交接画面的“继续”，才轮到 agent。agent 不通过 MCP 点交接。

如果 agent 不是当前行动方，`uoc2_status` 只返回阶段、回合、哪一方行动等最小信息，`can_act=false`；`uoc2_turn_brief`、`uoc2_list_units`、`uoc2_get_unit_options`、`uoc2_execute_action` 等会返回 `not_your_turn`，**不返回棋盘细节**。人结束回合后，在交接画面被点掉之前，状态是 `phase: "handoff"`，同样不可行动。唯一例外是 `phase: "finished"`：局面已冻结且不再属于人类回合，纯读取（摘要/简报/单位/地图/HQ/扩展信息）仍可用并附最终战报，所有动作与动作枚举仍被拒绝。

## 工具

| 工具 | 用途 |
|---|---|
| `uoc2_turn_digest` | **默认开局**：一句话态势、**`since_last_turn` 座位可见变化报告**（上次 `end_turn` 快照对比）、未完成主要目标、断供/低兵力警报、在图上 HQ 指挥点、己方待入场 HQ/单位与可部署状态、**敌方可见待入场日程**、**顶栏战区补给/卡车预报**、最多三条带 projected 游戏预测的攻击候选、最近语义事件；附 `situation_hint`。终局仍可读并返回 `final_result`、总分与分数明细 |
| `uoc2_unit_guidance` | 默认单位视图：按目标距离/保留移动力排序的最多 `limit` 个移动候选、攻击的玩家语言预测；每项带 `ext` 及 **`option_id`**。无目标时是近距启发式，完整候选用 `uoc2_get_unit_options`；可传 `compact:true`，`include_option_ids:false` 可省略句柄 |
| `uoc2_execute_plan` | 在一次性调用里按顺序执行 1–20 个动作；步骤可为带 `option_id` 的原选项、仅 `{option_id}` 或直接 kind 动作。**只要任一步含 `option_id`，执行第一步前就在起始 revision 上一次性解析全部句柄；预检失败 0 步执行；随后逐步提交纯原生参数并由游戏重新验证**。server 向桥接内部取完整回执评估守卫（包含原生 `action_record` 的永久步损/目标变化），只向模型返回精简步骤摘要，不回传大记录。在战斗（含四种 HQ 战斗动作）、落点/MP/AP 偏离预览、新敌/新情报标记、己方步损/失单位、目标变化时停；可选 `any_hq_change`。每步摘要带真实 `move_outcome`/`intel_marker_changes` 及下一索引；`option_ids_resolved` 给预检解析数 |
| `uoc2_get_events` | **v0.3.2 轻量记忆/分页**：只返回 `event_id > since_event_id` 的新增移动/战斗/HQ/目标/回合结束事件；带 `has_more/next_since_event_id`。续页原样传 `next_since_event_id`；`cursor` 是全局高水位，不是页尾 |
| `uoc2_status` | 热座阶段、是否轮到、`can_act/can_read/capabilities`、回合与版本。自己的 `agent_deployment` 准备阶段只读可查、`can_act:false`，明确不支持准备动作/购买/整编/结束准备；不会把它误报为交接或抛 `UnboundLocalError` |
| `uoc2_launch_game` | 启动游戏并附加桥接；游戏已在运行则直接附加 |
| `uoc2_turn_brief` | 旧版完整回合简报；保留作回退，日常优先 `turn_digest`。新增 `total_score` 与 `since_last_turn`；终局仍可读并附 `final_result` 原生战报 |
| `uoc2_get_support` | 舰炮覆盖与撤离、指挥范围、单点补给、补充池、增援详情和简报。见页首。 |
| `uoc2_get_situation` | **v0.5.2 综合态势（只读）**：十一层等宽文本（含独立 `visibility` `V/?/K/I`）+ `transport`、`forts/weather`、设施、`stragglers[]`、`ui_messages`。**地形底图包含原生完整分配格：`CLR` 平地、`SEA/COAST` 水域以及 `CTY/FOR/SWP/BOC` 等特征格，单位/目标所在格不会再被误画成空格；无地图格只表示真正没有分配地形。** 完整结果带 `view_token`，它绑定游戏/座位/场景/范围/revision **和完整公开内容（含瞬时 `ui_messages`）**；同 revision 通知变化也会得到新 token，旧快照不会被覆盖。传 `delta:true,since_view_token:<上一个token>`（bbox/overlays不变）只返回显式 `delta.changes`，并给新 token。基线缺失/被逐出/上下文或范围不同/版本回退会自动返回完整快照，`delta.applied:false`+`reason`；未变化不重发。详见下文 v0.5.2 |
| `uoc2_list_units` | 己方可见单位与已侦察到的敌军；可按 `all/friendly/enemy/actionable` 过滤；`compact:true` 返回无损列式表 |
| `uoc2_get_unit` | 一个可见单位的详细属性：除原有字段外，包括弱化、行动点状态、装备/品质、专家上限与详细专家、损失队列、原始/扩展移动力、能否侦察等界面明细。v0.5.3 起 `action_points` 明示为原生枚举码、`action_points_state` 才是手册的 `available/locked/expended`（0/1 都等于 expended；每回合一个 AP，不是 0–3 点）。终局仍只读可用，`actionable:false` |
| `uoc2_get_unit_options` | 完整选项：双原生路线 `ext:true/false`，同终点同路径才合并（`also_legal_with`），不同路径各留。每项默认带稳定 `option_id`；含所有合法攻击，支持 `verbose`、无损 `compact:true`、`include_option_ids:false` |
| `uoc2_list_hqs` | 己方在图上 HQ 的指挥官/指挥点/位置，以及仍待入场的 HQ（`status: enroute`、`delay`、`deployable_now`、合法落点 `positions`）；另附己方待入场单位、敌方待入场 HQ/单位日程（只读）。在图上 HQ 另带详细页字段、分支等级和 `action_flags` |
| `uoc2_get_hq_options` | HQ 合法参谋行动、目标、过河、修桥/炸桥/架桥、补给、重组/调拨、部署、转移等；场外己方 HQ 返回 `enroute_hq`。每项带 `option_id`；支持 `kind/offset/limit`、`compact`、`include_option_ids` 与各种计数。**v0.5.4：桥动作 `uvt` 是原生校验后的三个整数 `[u,v,direction 0..2]`，不再把桥梁世界坐标/河流类型对误作 uvt。** `query_errors/option_status/empty_reason` 区分原生查询失败/不支持/无合法目标 |
| `uoc2_get_strategic_options` | 当前合法战区资产/航空/海军、手牌/卡牌、空投/登陆/抢滩、安全部队、待入场、补给车、精英补员、HQ 升级、待选卡牌及原生 `undo`；每项带 `option_id`。`option_counts_by_group` 与 `option_counts_by_kind` 按真实行分开计数，`option_counts` 是纯分组。可按 `group/kind`、`offset/limit` 筛页，`compact` 无损压缩；`include_option_ids:false` 可去掉句柄开销 |
| `uoc2_get_map` | 按 bbox 或全图读取**完整地形分配层**（v0.5.2 起含默认 `CLR` 平地与 `SEA/COAST` 水域，不再只返回城镇/森林/沼泽等特征格）、工事、归属；`rich:true` 附带游戏底层 tile 原始字段 |
| `uoc2_get_extra_info` | **只读补充**：`map`（补给枢纽、敌我公开补给源、桥/河桥、机场、脱敏后的情报标记、断供枢纽）、`overlays`、`logistics`、`topbar`、`rewards`、`hq_upgrades`、`history`、`debrief`。对局中 `history` 脱敏；`phase:"finished"` 后同一调用成为双方完整数据回放并支持 `history_*` 分页。子查询错误保留在 `errors`；人类回合仍受保护 |
| `uoc2_preview_action` | 只读重验；接受原选项、`{option_id}` 或直接 kind 动作。移动用同模式 `route_to_data` 给 AP/`undoable`/相邻目标损失压制预测；探测失败显式 `preview_available:false`+`preview_error`。战斗预测非保证；`set_trucks` 仍不改局 |
| `uoc2_execute_action` | 执行恰好一个合法行动。**默认 `detail:"summary"` 瘦身回执**：`receipt_id/action_type/summary/state_revision/move_outcome/intel_marker_changes/target`、精简变化与动画；`action_record`/原始 events/大快照不入默认正文。`detail:"full"` 立即取完整，或随后用 `uoc2_get_action_detail`。语义事件与 `uoc2_execute_plan` 的停止守卫由完整记录在内部生成/评估；单次 `execute_action` 本身只返回摘要，要立刻检查记录用 `detail:"full"` |
| `uoc2_get_action_detail` | **v0.5.0 新工具（只读）**：`receipt_id → 完整、已按实时座位可见性过滤的原生回执`。绑定 issuing game/seat；最多保留最近 256 份，淘汰明确 `receipt_expired`，未知/重启后 `receipt_not_found`，其他座位/游戏 `receipt_context_mismatch`。不要求仍轮到 agent，不重新执行动作 |
| `uoc2_check_end_turn` | 只读复核待入场单位和 HQ、断补风险、枢纽断供与指挥问题。返回当前版本号，不会触发交接 |
| `uoc2_end_turn` | agent 显式确认结束自己的回合；启动游戏原生交接协程 |
| `uoc2_wait_for_turn` | 单次调用内最多等 50 秒，直到轮到 agent 或超时；避免客户端反复轮询 |

### 行动对象

单位/HQ/战略选项中的每个动作都带一个 `option_id`（如 `o123456789`）和直接执行所需的 `kind` 参数。可以把整个对象原样（或只带 `{option_id}`）传给 `uoc2_preview_action`、`uoc2_execute_action`，或放入 `uoc2_execute_plan.steps`；不引用句柄的直接 kind 动作也继续支持。`option_id` **不编码地图秘密，也不是权限令牌**：它由桥接注册表绑定到具体游戏对象、固定 seat、revision 和规范化动作（移动含 `ext`）。同一状态重复读取/分页/过滤/紧凑表保持同 ID；单个 `preview/execute_action` 里版本一变即过期，跨游戏/座位被拒。**`execute_plan` 是受控例外：开始时先把同一起始快照的全部 `option_id` 一起解析成普通原生参数，然后每一步以新 revision 重新验证；所以第二至第 20 步仍可使用计划起始快照发出的句柄，但计划开始后/第一步后的过期编号不能用；预检任一失败则整份计划 0 步执行。** 仅当不需要句柄时可用 `include_option_ids:false` 去掉它（见下文开销）。`kind` 及直接动作参数：

- 普通单位：`move`（`unit_id`, `to`, 可选 `ext`；`true` 为默认原生扩展路线，`false` 为普通路线；直接复制选项中的 `ext`）、`combat`（`unit_id`, `target_id`）。
- 单单位 HQ 指令：`no_retreat`、`entrenchment`、`rearguard`、`elastic_defense`、`supply_emergency`、`supply_dump`、`motor_pool`（`hq_id`, `unit_id`）。
- 指定交战对象的 HQ 指令：`pindown`、`set_piece_attack`、`suppressive_fire`、`assault_crossing`（`hq_id`, `unit_id`, `target_id`）。
- 指定落点的 HQ 指令：`recon_in_force`、`river_crossing`（`hq_id`, `unit_id`, `to`）；`hq_move`（`hq_id`, `to`）。
- 工兵：`bridge_repair`、`bridge_destroy`、`bridge_create`（`hq_id`, `uvt`）。`uvt` 必须是三个整数 `[u,v,direction]`，direction∈{0,1,2}；`uoc2_get_hq_options` 已把原生桥梁位置归一化为此格式，直接提交该选项/`option_id` 即可，不要自己填桥梁的浮点世界坐标或 `(坐标,河流类型)` 对。
- 人事/装备池：`reorg`、`deploy`（`hq_id`, `unit_id`, `fp_identifier`）；`transfer`（`hq_id`, `unit_id`, `to_unit_id`, `fp_identifier`）。
- 安全部队：`security_unit`（`hq_id`, `nationality`, `to`, `steps`）；内部按游戏 HQ 当前给养池和下一个番号生成名称，调用方不需要拼名称。
- 战区资产：`air_attack`、`saturation_strike`、`flying_artillery`、`naval_bombardment`（`target_id`）；`air_supply`（`unit_id`）；`long_range_recon`（`to`）；`precision_bombing`（`uv` 打补给枢纽，或 `uvt` 打桥）。
- 预制登陆/空投资产：`naval_landing`、`para_drop`（`unit_id`, `to`）。目前从游戏可见的 `lci` / `para_plane` 预制资产生成；不是每个剧本都有。`lci` 会先看目标格：空格才给 `naval_landing`；被敌军占据时，若装载的是非虚弱、非绿色的步兵，则给 `naval_assault`（`unit_id`, `target_id`，另带 `to`、`unit_name`、`target_name` 供查看），不再伪装成可登陆；己方占格或缺席的单位不会给选项。`naval_assault` 预览会用游戏预测确认目标并返回预测。
- 战术卡牌投放：`tactical_para_drop`、`tactical_naval_landing`、`tactical_naval_in_fow`（`card_position`, `to`）；`tactical_naval_assault`（`card_position`, `target_id`）。
- 卡牌：`play_card` 使用会授予战区资产次数的卡（`card_position`）；`card_truck`、`power_hq`（`card_position`, `hq_id`）；`card_elite_store`、`card_espionage`、`card_arty_prep`（`card_position`）；`card_sabotage`（`card_position` + `uv` 补给枢纽或 `uvt` 桥）；`recoup_card`（`card_position`）；`change_card_position`（`from_position`, `to_position`）。
- 入场部署：`enroute_hq`（`hq_id`, `to`）把待入场 HQ 放到合法位置；`enroute_unit`（`unit_id`, `to`）同理用于待入场单位。选项只由游戏的 `enroute_hqs_all_turns(True)` / `enroute_units_all_turns(True)`、`allow` 和对应 `enroute_*_positions()` 生成。`get_hq_options(hq_id)` 也可直接用于仍在外面的 HQ。
- 补给车：`deploy_truck`（`to`）从可用车池在合法位置新建补给枢纽并投入一辆车；`reorg_truck`（`to`）把己方可见补给枢纽的车辆收回车池。位置来自 `possible_supply_hub_positions()` 与可见补给枢纽所有权过滤。
- 精英补员：`elite_store_deploy_to_unit`（`unit_id`, `fp_identifier`）。只为 `elite_store_deployable_to_unit(unit_id)` 返回的 ForcePoolInfo 中 `allow=true` 的实际选项生成，`fp_identifier` 原样取 `ident`。
- HQ 升级：`hq_upgrade`（`hq_id`, `upgrade`）。`upgrade` 是 `get_next_hq_upgrade(hq_id)` 中 `enabled=true` 的候选类型（如 `cp_upgrade`、`paid_specialization`、`free_specialization`、`prestige`），不是任意字符串。
- 待选卡牌奖励：`add_pending_card`（`position`, `card_type`, `unit_id`）。`position` 只能是当前空手牌槽（1 起始）；`card_type/unit_id` 来自 `get_pending_cards()`，不能自行添加不存在的牌。
- 撤销：`undo`（无参数）。仅当**当前原生 UI proxy 的 undo 栈非空**时出现在 `uoc2_get_strategic_options().options.undo`；执行走原生 `slot_undo`，会同步刷新界面，受游戏自己的战斗/战争迷雾撤销限制，不是任意回滚。`uoc2_get_strategic_options().undo_available` 给出当前窗口。
- 批量补给网络编辑：`set_trucks`，`changes=[{uv:[u,v], delta:int}, ...]`。这是把原生 Supply Network 的 Accept 操作一次提交的同一个 `action_set_trucks`：`delta` 是**车辆变化量**（+1 新建/增派，-1 撤车/重组，不是最终数量），整批原子验证与应用；同一次调用每个位置只能出现一次。`uoc2_get_strategic_options().supply_network` 提供当前卡车数、未来预报、`owned_hubs`（真实己方枢纽）、`possible_new_hub_positions`（原生 traffic 新址）、`reinforceable_hub_positions`（原生 hubs，现有枢纽可再加车）及拒绝原因。v0.7.0 的 `uoc2_preview_action(kind="set_trucks")` 调用原生 `SetTrucks.check_action` 后在独立草稿上计算变化，**不调用 `game.action_set_trucks`，不改补给、不扣车、不改 revision**，返回 `read_only:true`。它不保留 GUI 的临时草稿状态，最终提交仍是等价的原子批量。

**HQ `action_flags` 不是独立动作。** 基础 HQ JSON 数据里的 `super_transfer`、`kampfgruppe`、`oversupply`、`set_piece_with_engineers` 是原生 UI 给同一底层动作的替代表现，分别由 `transfer`、`security_unit`、`supply_dump`、`set_piece_attack` 的 `check/apply` 内部读取 HQ 标志实现；并没有单独的原生 `action_super_transfer` 等方法。旧审查把它们误列为“未映射”。现在在 HQ 详情中返回 `action_flags`，并在对应合法选项上返回 `action_variant`（例如普通 `transfer` 选项带 `action_variant:"super_transfer"`），仍调用同一个规范 kind。`set_piece_with_engineers` 更是单位条件/HQ 标志，不是可独立点击的第五个按钮。

执行时服务端会**重新从游戏**枚举合法选项，匹配参数后才调用游戏自己的 UI 动作分发器 `play_game_action`。不是直接改存档，也不是仅凭模型填的坐标硬改对象。

状态版本 `revision` 由游戏的全局行动序号生成。把之前读到的 `expected_revision` 传给 `uoc2_execute_action` / `uoc2_end_turn`；若人类或别的操作已改了战局会返回 `revision_conflict`，此时重新读选项。`idempotency_key` 用于传输超时后的同一次重试；缓存按**游戏对象、座位、操作种类、key**隔离并校验完整请求摘要。相同请求返回原结果且 `replayed:true`；同一 key 换成另一动作/修订参数会返回 `idempotency_key_conflict`，不会把旧局/另一座位的回执当成新动作已执行。

### 可选的无损列式输出（v0.4.0）

`uoc2_list_units`、`uoc2_unit_guidance`、`uoc2_get_unit_options`、`uoc2_get_hq_options`、`uoc2_get_strategic_options` 支持 `compact:true`。它只把顶层列表（战略工具还包括 `options` 各组）中连续的同类字典行编成自描述表：`{ "__uoc2_table__":"uoc2.table.v1", "blocks":[...] }`。块要么是 `{"plain":[原行...]}`，要么是 `{"shared":{固定字段},"columns":[...],"rows":[[按列的值...],...]}`；逐块还原 `{**shared, **dict(zip(columns,row))}`，保持顺序、重复、`null` 和全部字段。`uoc2_mcp.compact.unpack_rows/decode_data` 提供同逆变换。短建议通常不能明显节省，只有整包至少缩短约 10% 才使用表，否则原样返回详细 JSON，不会为了“紧凑”反而变大。原始数据、动作合法性、revision 和桥接参数均不因 `compact` 改变。

### `option_id` 的稳定性、失效与开销（v0.5.0）

- 以上五个列表工具默认 `include_option_ids:true`，每个 `move/attack/options` 动作有 `option_id`；guidance 的 `action` 也带。其规范动作只取 `kind` 与实际参数：显示用 `odds/target_name/cp_cost/action_variant/route_mode` 等不改变 ID；`move` 的 `ext` 不同则 ID 不同。id 由进程随机偏移后的短数字句柄构成（非坐标/ID 编码），内部注册表保存规范动作与上下文，稳定映射在状态/座位/scope 不变时跨调用保持。
- 解析顺序在原生验证之前：`option_expired`（revision 改变，带 issued/current revision）、`option_context_mismatch`（换了游戏对象或 seat，不泄露旧动作）、`option_payload_conflict`（同时带 kind/参数却与绑定动作不一致）、`option_not_found`（未知或超过 20,000 条有界注册表被逐出）。只传 `{option_id}` 时取注册表中规范动作；原样选项带附加显示字段不会冲突。域热重载或桥接/游戏重启会清空内存注册表，旧 ID 失效而不是猜测重建。
- **批量计划（v0.5.1）。** `uoc2_execute_plan` 在第一步之前调用桥接预检，将全部 `option_id` 与同一次读取到的起始 revision 一起解析；同一个 `plan_key` 的相同重试从桥接有界记忆取回原解析，使各步幂等回放仍可用。预检后的执行只带纯 `kind+参数`，没有旧句柄，随后每步仍经过原有的原生合法性匹配和 revision 链校验，不是一次性预验证后就绕过游戏。任一步句柄无效/冲突时 `executed_count:0`，`stopped_reason:"action_error"`、`stopped_detail.during:"option_preflight_resolution"` 并给失败步；已执行步数永远不会被预检错误伪装成零。
- 该保证不是跨版本持久化，也不是授权凭证（权限仍来自当前固定 seat 的合法查询）；它的用途是省去模型复制大坐标对象、在分页/压缩/短建议中保持引用稳定。**token 成本真实存在**：用自带卡塞林快照加同形随机 9 位数字 ID、`o200k_base` 离线估算，完整单位选项从 15422 增至约 **20390 tokens（+32%）**；HQ 选项 +588、短 guidance +485 tokens，单位列表不含动作故不变。搭配 `compact:true` 仍比原始 v0.4 无 ID 快照小，详见 v0.5.0 节；若不需要引用，`include_option_ids:false` 可恢复原 8045 tokens 的紧凑视图。短 guidance 默认带 ID 后也可能略大于旧版，不接受这笔开销时显式关掉。

### 默认瘦身回执与全文取回（v0.5.0）

`uoc2_execute_action` 默认 `detail:"summary"`，返回决策级回执：`receipt_id/detail/detail_available`、`action_type/summary/state_revision`、全部变化的精简单位/己方 HQ（已有变化保留小字段 diff，新看见的单位的完整 big snapshot 只留关键计数器）、`changed_headquarters`、`intel_marker_changes`、`move_outcome`、攻击的 `target/target_name/observed_effect/outcome_note`、`visualization`。不放入默认正文的包括完整 `action_record`、原始 `changes.events`、body 中未精简的 `now_visible` 大字典；`omitted_from_summary` 明示。`state_revision/receipt_id` 与摘要本身仍保留，因此下一步决策不必取全文。

需要完整原样字段时：执行时传 `detail:"full"` 立即拿完整回执；或默认调用后拿 `receipt_id` 再调用 `uoc2_get_action_detail`。该工具不需要仍在 agent 回合，只要求同一游戏实例和 seat；返回 `receipt` 是已经在动作时做过可见性过滤的完整 `_execute_and_summarise` 记录（含 `action_record`、`move_outcome`、`target`、完整 diff），不会再与当前 fog 混合。缓存上限 256，超过逐出最旧：被逐出的 ID → `receipt_expired`，从未签发或进程重启后的旧 ID → `receipt_not_found`，其他游戏/座位 → `receipt_context_mismatch`。已经返回的 summary 不会删除，丢失全文不会破坏已完成动作；桥接用内部完整记录生成语义事件。**v0.5.1 修正计划守卫：** server 在每一步向桥接内部请求 `detail:"full"`，用完整原生 `action_record` 评估 `friendly_step_loss`/`objective_change` 等停止条件，再把 `summarize_plan_step` 的精简摘要放进计划返回；`action_record` 与原始事件不会进入模型正文。`evaluate_stop_conditions` 对启用目标/步损守卫却缺 `action_record` 的摘要明确报错，不再静默当作“未触发”；若执行后才发现输入异常，计划保留已执行前缀并返回 `stopped_reason:"guard_error"`，不继续下一步。`detail:"full"` 或新 receipt 的 idempotency 参数不同会按 v0.4.0 的摘要校验视作不同请求（同 key 重试请参数完全一致）。

### 状态增量读取：`get_situation(delta:true)`（v0.5.1 不可变快照）

完整响应新增 `view_token:"view_..."` 与 `view_cache`（`format:"uoc2.situation.v2"`）：token 绑定游戏实例、seat、scenario、**当前实际 scope（bbox + 排序后的 overlays）**、revision **和完整快照内容摘要**，并保存一份深拷贝的完整基线到内存（最多 16 个快照；LRU 逐出）。**token 不再只由 revision 决定：同一 revision 下 `ui_messages` 或其他可见内容一变就生成不同 token；同一 token 的槽永不覆盖，重复相同内容只复用原槽。** 响应装饰字段和 token 不写进基线，调用方改响应也不影响已存快照。下一次调用保持相同 seat/game/bbox/overlays，传 `delta:true, since_view_token:<上次 view_token>`（或在同 scope 省略 token 用该 scope 最近基线），返回小型 delta：

```json
{"mode":"delta","revision":"...","base_revision":"...","view_token":"view_新","base_view_token":"view_旧",
 "delta":{"applied":true,"changed":true,"summary":"Visible changes: ...","changes":{...},"changed_sections":[...]}}
```

`delta.changes` 只含真正变化的项：`map_cells`（按实际 `uv` 的每个变化层 `{from,to}`，含 `visibility/forts/weather/facilities` 等，不是整张地图行）；`notable_hexes:{added:[new完整],changed:[new完整],removed:[[u,v]]}`；`visibility_changes:{appeared,no_longer_visible,moved}`（`no_longer_visible` 只是失去观察，带 last_known_uv，不宣称被歼灭）；`forts/weather/stragglers/facilities` 的键控 `added/removed/changed`；`transport` 边增删/available/counts；显式 `overlays` 变化小节；以及变了的 `ui_messages/topbar/totals/alerts` 新整值。地图层未变的字段不重发，`legend/notes/read_only/seat` 等不重复；`delta.changed:false` 时 `changes:{}`。用 delta 返回的新 `view_token` 作为下一次的 `since_view_token`，别再用旧 token。

**同 revision 的瞬态变化不会丢（v0.5.1）：** 若两次读取之间棋盘 revision 相同但 `ui_messages` 变了，第二次完整读取得到新 token、两个不可变基线并存；再用旧 token 查询仍会把通知差异列在 `delta.changes.ui_messages`，重复同一旧 token 的重试也会再次返回同一变化，而不是“无变化”。token 仍是不透明 HMAC，不编码可见内容。基线不可用或不该继续做增量时**自动回退完整快照**，不会丢任何状态或拿旧状态猜：`delta:{requested:true,applied:false,full_returned:true,reason,...}` 与完整字段同返、`view_token` 是新 token。reason 包括 `baseline_not_found/baseline_expired`（未知/被限界逐出）、`baseline_context_changed`（其他 game/seat/scenario）、`scope_changed`（bbox/overlays 不同）、`state_rewound_rebuild`（revision 数字回退，如读旧档/撤销）、`baseline_revision_unreadable`。通过 MCP 执行的 `undo` 还在动作后主动清除该 game/seat 的所有态势基线，并记入 expired；重开游戏/桥接或热重载后既无基线也无 token，只能完整重建。反之间一游戏跨回合/人类回合向前的 revision 可在同 scope 做差分（人类 FOW 变化会表现为看不见/新看见/丢失视野，不是全知路线）。未传 `since_view_token` 的 `delta:true` 找该 scope 最近基线；仅传 token 不传 `delta:true` 的服务端校验会拒绝，避免误以为已拿到差分。

重要边界：**目前是在返回层做状态基线+差分，仍会先构建当前完整座位可见快照来求差**；它节省的是回给模型的 tokens，不是宣称计算/原生读取本身变快。基线只保存在游戏进程内存、带 16 个有界槽；**内容寻址后，频繁变化的瞬时通知也会各占槽，旧 token 更可能 LRU 逐出并明确回退完整，这是诚实的有界取舍**；本轮未实机验证丢弃基线的内存峰值；若并发客户端大量切不同 scope，LRU 逐出会回退完整，这是正确性优先的预期行为。范围不同的 delta 不尝试猜测/转换坐标，直接完整重建。

### AI 回合实时观战（v0.6.0）

**首次使用请彻底退出已加载旧桥接的游戏并重启 MCP 服务。** 用 `uoc2_launch_game` 启动，或在游戏已打开时调用 `uoc2_status`，让桥接识别 MCP 配置的阵营。热座对局进入该阵营的行动阶段后，`uoc2_status` 中的 `spectator.active` 应为 `true`。同一游戏进程请使用一个固定的 AI 阵营。

- 在地图上按住左键拖动，滚轮缩放。游戏设置中的镜头平移和旋转快捷键也可使用。
- 左键单击当前可见的单位打开原生资料面板，单击另一单位切换。再次点击同一单位或空地关闭。单位数据随行动更新，单位阵亡或离开视野后自动关闭面板。
- 手动移动镜头后，接下来 5 秒内 AI 的行动不会主动把镜头拉走。查看单位期间保持手动镜头。右键或 Esc 关闭详情，下一次 AI 行动即可自动跟随。
- 观战期间游戏继续执行 AI 指令、刷新地图并播放原生动画。本地输入只用于上述查看操作，无法下达命令、撤销或结束回合。交接弹窗按原流程处理，人类回合恢复正常操作。
- `spectator.inspecting_unit_id` 记录当前查看的单位，`auto_follow` 表示是否允许自动跟随，`error` 记录观战出错信息。观战绑定在游戏进程内持续生效。若 MCP 中断，可重连同一阵营，彻底退出游戏可清除绑定。
- 旧版战斗动画会清空原生选中对象，镜头移动时路线预览可能访问已经失效的对象。v0.6.0 单独显示单位资料，不创建行军路线选择状态。已在离线环境复现旧错误并验证新路径，仍需实机对局验证。
- 动画期间 `uoc2_status` 返回 `phase: agent_animating`、`animating: true`、`can_act: false`；MCP 在每步之后轮询状态，等动画结束才交回模型。结果中的 `visualization` 记录 `played/native_animation/wait_ms`；若用 `enabled=False` 调用辅助函数可临时隔离（返回 `played:false`、`reason: native replay quarantined...`）。规则动作始终先由游戏验证并应用，动画失败不回滚规则结果。

### 战斗预测字段

预测来自游戏的战斗计算对象，`raw_odds`、`odds`、`att_loss_odds`、`dfe_loss_odds` 是游戏内部的战斗判定索引/表索引，不等同于屏幕上“几比几”的文字，也不是概率；`*_killed`、`*_suppressed`、`*_stragglers` 是游戏计算出的预期结果项，`retreat_prob`、`overrun_prob`、`destr_prob` 才是对应概率。接口原样暴露这些数值供 agent 做决策，不另造一套赔率公式。

**预期不是承诺。** 整局实测反馈确认，部分预测步损/压制与随机结算的实战结果不同。v0.3.2 不改原生数值或公式，只修正表述：`_combat_forecast` 的 `summary` 以 “projected, not guaranteed” 开头，返回 `guaranteed:false` 和 `forecast_note`；`turn_digest` 的短预测以 `projected:` 开头并带 `forecast_note`，`unit_guidance.game_forecast` 的 brief 也保留该声明。`att_killed/dfe_killed` 等是预测表值，不应被当作必然的精确结果；撤退/突破/消灭的显式百分比才是原生给出的概率字段。

除原有总览外，`_combat_summary` 现在保留 `GameProxy.combat_odds()` 本来就带回的 `native_details`（例如 `armor_shifts`、`terrain_shifts`、`arty_shifts`、`combat_shifts`、各类损失/撤退修正等），并把战斗面板的 `information`/`conditions` 行规范为 `{name_id, params, text?}`。这使 agent 能看到人类战斗面板上“为什么这样判定”的说明，而不只是胜负预测数字。

### 玩家提示

[提示清单及使用示例](docs/AI_PLAYER_ALERTS.md)涵盖补给、指挥、战斗损失和回合结束前检查。战斗回执的 `combat_losses` 给出阵亡、溃兵和暂时压制。单位详情的 `strength` 显示当前状态，缺编点数不能用来推算本回合阵亡。

### 断补预警

每回合先看 `uoc2_turn_digest.supply_alerts`。即使某单位不能行动或已经离场，也要检查它的提示。`uoc2_turn_brief` 提供相同清单，单位详情和行动建议中的 `supply_warning` 提供单个单位的断补信息。

按本机游戏手册第 29 页，连续断补第 2 回合失去行动点并压制部分战力，第 3 回合全压制，再断补时每回合最多损失 3 点战力，转为溃兵或阵亡。战力耗尽时单位离场。可在 `uoc2_get_hq_options` 和 `uoc2_get_strategic_options` 中分别检查紧急补给和空投补给是否可用。

`newly_suppressed_by_supply` 是本回合断补新增的压制点数，含专家。缺少结算记录时该值为 `null`，不能把 `suppression_limit` 或当前总压制数当作实际新增值。失踪单位的 `supply_loss` 为 `confirmed` 时可以确认断补损失，`possible` 时仍需考虑战斗等其他原因。详见 [断补提示字段](docs/SEMANTICS.md#supply-alerts)。

### 回合开始的可见变化报告（v0.3.3）

`uoc2_turn_digest.since_last_turn`（以及 `uoc2_turn_brief` 同名字段）回答“上回合结束后，我的固定座位能看到什么变化”。它不是把对手历史反脱敏，也不声称知道全部人类行动：

- **采集时点**：`uoc2_end_turn` 校验 revision 通过后、启动原生退回合协程前，读取当前固定座位视图的可见单位、HQ、目标和状态，只保存在游戏进程内存中。返回值 `turn_report_baseline_captured` 表明是否成功。首回合、桥接/游戏重启、热重载丢失内存后，报告返回 `available:false` 并说明原因；不会编造一个无基线报告。
- **比较对象**：下个 agent 回合读 `turn_digest` 时，再取一次同座位的可见快照做差异。所以只有两次快照中都由 `visibility="faction"` 返回的实体能进入报告。当前不可见的敌军不会有坐标，已从视图消失的敌军只写 `enemy_no_longer_spotted` 和 `last_known`，不推断它被消灭还是移到某处。
- **字段**：`summary` 是短句，`changes` 是逐项变化，`counts` 是按 kind 的计数，`baseline/current` 是起止 turn/phase/revision，`caveats` 说明边界。kind 包含 `visible_enemy_moved`、`visible_enemy_changed`、`enemy_newly_spotted`、`enemy_no_longer_spotted`、`friendly_unit_changed`、`friendly_unit_missing_from_view`、`hq_changed`、`objective_changed` 等。移动给 `from/to`；兵力/压制/工事/补给/HQ 指挥点/目标状态变化给 `field_changes:{field:{from,to}}`。
- **不是因果日志**：它比较的是起止可见状态。己方掉步/被压制可能来自战斗，也可能夹带回合开始时的恢复/补给变化；敌方单位从旧可见坐标直接到新可见坐标只说明两次看见的位置不同，不暴露中间路线、隐藏单位或未侦察到的攻击。对于完全在视野外的操作，它和座位玩家一样不可知。

这修复的是旧版只有“自己 MCP 动作事件”而完全没有人类回合可见变化的问题；事件账本 `uoc2_get_events` 仍是 AI 自己动作的语义记忆，不会凭空出现未经桥接的原生人类动作事件。

### 综合战场态势：`uoc2_get_situation`（v0.4.0，只读）

人类 UI 把地形、控制方、单位筹码、工事、目标和警报放在一张图里；旧版 MCP 要拼 `get_map`、`list_units`、`get_hq_options`、`overlays` 等多个响应。新工具给文本模型一个整合视图，并且只在固定座位可见代理上读取：

- `map_layers`：每个 v 一行，v0.4.0 起为**十一个**等宽层：`terrain/control/forces/visibility/roads/rail/rivers/bridges/forts/weather/facilities`。`terrain` 用 `. T # r b t ^ % : ~` 等映射原生代码：`CTY` 城镇 `#`、`CDES` 城市废墟 `r`（沿海 CDES 也保留原码）、`SWP/FSWP` `%`、`BOC` `b`、`TUN` `t`、`FOR` `T`、`HIL/MTN/ALP` `^`、`CLR` `.`、`DES/DUN` `:`、`SEA/COAST` `~`；未映射才 `?`，原始 `terrain_name` 始终保留。`control` 用 `+/-/.`；`forces` 仍用 `F/E/!/*/.`，但 E 只代表此刻看见的对象。**`visibility` 来自 `view.get_viewer_fow_method()`**：`V` 当前可见、`?` 当前被雾遮蔽、`K` 被遮蔽但 Movement View 认定已知无敌军、`I` 被遮蔽但有可见情报标记；探测不可用时整列省略且 `visibility_available:false`，不把未观测格说成空地。`roads/rail/rivers/bridges` 用 `= R ~ B`。`forts` 用 `1–9` 等级、`F` 完好工事、`x` 已毁工事（`_fort_symbol("destroyed")` 不再与 intact 混为 F）；`weather` 的 `F` 仍明确是气象雾，不是 FOW。`facilities` 的 `H/S/A/I` 是可见设施/情报标记（完整分类查 `facilities{}`）。`scope` 给 bbox、范围、hex 数；`legend` 给全部代码。
- `transport`：原生交通网络明细。`available` 分项说明该环境是否能探测 roads/rail/rivers/bridges，而不是把“探测不到”误报为空。`roads`、`rail`、`rivers` 每个条目含 `from:[u,v]`、`to:[邻格u,v]`（原生 `HexMap` 能解析时；否则 `null`）、`direction`（原生 `uvt[2]`）、`uvt:[u,v,direction]`；`rivers` 另有 `kind:minor/major/wadi/impassable/ridge/escarpment`；`functional_bridges` 列出当前可用桥的原生两侧与方向。`counts` 是 bbox 触达范围内的边数。符号层是“触及”标记，精确边方向和类型看 `transport`；`bbox` 会保留任一端落在范围内、或与范围内格相接的边，并仍标亮两个端点（若端点在范围内）。
- `notable_hexes`：列出可见单位/HQ/目标的完整明细。单位含原生席位可见的 **`hq_defense`**（死守/后卫/弹性防御等已设标记，仅读 view unit 的属性，不读取 `hidden_defense` 或 raw 隐藏标志）、行动点（原始码 `action_points` 及规范状态 `action_points_state`）、扩展移动力等完整字段和派生的 `status_flags`。己方 `friendly_hqs` 的完整 `_hq_summary` 新增 `next_intel_prisoner_target`（`view.hq_prisoner_target`，下次俘虏换情报门槛，读不到时 null）；`visible_enemy_hqs` 提供公开 `supply`，仍不给敌方指挥点/队内隐藏状态。目标继续用完整 `_objective_summary`。
- `forts/weather/facilities/stragglers`：`forts[]`/`weather[]` 覆盖 bbox 内所有地形格；`facilities{}` 镜像可见补给枢纽、己方 `get_visible_supply_sources(view.phase)` 与对手公开的 `get_enemy_visible_supply_sources()`、机场、`get_intel_markers(False)`、断供枢纽，子项失败进 `facilities.errors`。情报标记只公开 `uv/nationality/faction/desc_unit_type/weak`，**剔除原生对象中的 `hq_id`**（避免把地图标记未展示的隶属关系喂给模型）；该脱敏同时用于 `get_extra_info(map)`。`stragglers[]` 来自 `get_visible_stragglers()`，只给公开的 `uv/faction/steps/nationality/equipment/blocks_movements`，并受 bbox 裁剪。补给设施对象仍附 `*_text`。
- `ui_messages`：通过原生 `GameWorldCtrl.msg_ctrl.messages` 读取**当前仍显示在左下角的通知队列**，含 `text/msg_type/msg_id/metadata`（icon 等标量）。这是瞬时 UI 队列，到期/被移除的消息无法由此接口找回；`available:false` 明确表示当前屏幕没有该原生控制器。
- `totals/alerts/topbar`：我方/敌可见单位、HQ/目标、可见溃兵计数，己方断供/低兵力 ID，顶栏补给/卡车/声望。**v0.4.0 的 bbox 对所有逐格数据生效**：地图行、`transport` 触达边、`notable_hexes`、`forts[]/weather[]`、`facilities{}` 各列表、`stragglers[]` 及显式 `overlays` 均不含区外逐格项；`scope.per_hex_data_scoped:true` 标明此约定。只有 `totals/alerts/topbar/ui_messages` 是整支可见力量的全局摘要。
- `overlays`（可选，v0.4.0 起按 bbox 裁剪）：默认不返回大表。`overlays:["movement"]` 追加原生 Movement View `cells` 的 zoc/min_3/is_empty 及三组 UV；`overlays:["supply"]` 追加 `own_supply_view/enemy_supply_view`（hex_icons/uvs/断供格/单位/HQ/补给源/可布枢纽等）。每个坐标型条目都限制在 bbox 内，`overlays.scope` 明示范围并重算列表；子项失败入 `overlays.errors`。仅显式请求时读取。
- `finished` 后仍可读，`human_turn/handoff` 仍完全拒绝；自己的 `agent_deployment` 只允许只读态势，动作层拒绝并说明 `deployment_unsupported`。地形/视野层是原生字段的文本编码，**不是地图截图或逐图标复刻**；FOW 原始谓词和交通/桥来自同一固定座位 view。`ui_messages` 只反映此刻仍显示的原生消息；已消失通知不持久保存。未改动电脑控制/截屏权限，也不做屏幕拦截。

### 终局无迷雾全局回放（v0.3.6）

**旧问题不是存档、终局识别或原生 HistoryProxy 出错，而是 MCP 没实现终局解禁。** v0.3.5 及以前，`_history_from_view` 无论游戏是否结束都把非本 seat 的 phase 记录换成 `opponent_redacted`，所以即使在 `phase:"finished"` 也只能看到己方细节和敌方序号；同时内部固定 `limit=50`，只取最新 50 条。另一个对话在终局调用 `uoc2_get_extra_info(include=["history"])` 得到脱敏行正是这个旧实现的结果，不是调用方式错误。原生 HistoryProxy 本身已经保存了双方记录。

**用法（不需要新工具，也不需要切到上帝视角）：**

```json
{"name":"uoc2_get_extra_info","arguments":{"include":["history"]}}
```

- 对局进行中保持原契约：`mode:"fog_safe"`、`fog_redacted:true`，只返回本 seat 的详细动作，对手记录脱敏；不会因这次修复提前泄露。
- `phase:"finished"` 后同一调用自动变为全史：`mode:"postgame_full_replay"`、`fog_redacted:false`、`complete:true`。`records` 是原生 HistoryProxy 暴露的全部玩家行动记录，按 `ordinal` 升序、不再被隐藏的 50 条上限截断；`groups` 按 `turn/phase/actor_faction` 分组，并带每组 `record_count`。当前实测这一局为 **602 条玩家行动、21 个 turn/phase 组，覆盖 turn 1–11**。原生 HistoryProxy 的 `_filter_ar_list` 不把 `start_turn/end_turn/end_game/...` 这类回合边界标记当作行动记录；边界由 `groups` 的 turn/phase 给出。
- 每条记录有 `ordinal`、`turn`、`phase`、`actor_faction`、`visibility:"postgame_full"`、原生 `record`。`record` 保留 `ar_type`、单位/HQ/目标 ID、移动与 HQ 移动的 `route`、战斗的 `location/att_id/dfe_id/att_killed/dfe_killed/retreat/overrun/...`、空袭/炮击压制、补给车、部署/卡牌等原生字段；字符串形式的坐标数组已递归解码为整数数组。敌方移动路线和战斗结果现在与己方记录同一格式，不再有 `redacted:true` 行。当前实测按行动方统计为同盟国 222 条、轴心国 380 条。
- 顶层有 `actor_counts/action_type_counts/turn_range`。它是由原生记录整理的**逐行动数据时间线**，不是原生界面动画，也不是把动作重放到一个可继续操作的存档；要观看画面仍需原生历史界面。

**v0.5.5 终局最后一页修正：** 原生 `EndTurn.apply()` 先把含最后半回合的 `ar_list` 写入本局回合归档，再清空内存 `game.ar_list`；无下一回合时 `HistoryProxy` 的初始页因此为空。旧 MCP 只向后翻页，漏掉已归档的终局页却仍报 `complete:true`。现在仅在 `finished` 且初始页为空时用原生 `_set_on_turn()` 重开该页，并在结果标记 `terminal_snapshot_reloaded_from_archive:true`。本局只读修复后恢复轴心第11回合的39条行动（ordinal 734–772），全史由691条恢复为730条（allies 298、axis 432）。无需点原生“继续”再回主菜单，未改存档或游戏状态。

**分页/筛选（新会话加载 v0.3.6 工具定义后可用）**：`history_actor` 仅 `allies`/`axis`，`history_turn` 从 1 起，`history_offset` 从 0 起，`history_limit` 为 1–200。`pagination` 给出 `filters/offset/limit/returned/matched_records/total_records/native_total_records/has_more/next_offset/next_call_hint`；续页把 `next_offset` 原样传给 `history_offset`，并保持 actor/turn/limit 不变。`actor_counts/action_type_counts` 统计筛选命中的记录，`groups/records` 只包含当前页；顶层与 `pagination` 的 `total_records` 都是筛选后总数，`native_total_records` 是未筛选的全局总数，`complete` 仅在本页确实包含全部记录时为真。不传任何 `history_*` 选项时仍一次返回全部（本次约 443 KB 的桥接 JSON），所以旧版 MCP 进程只要热加载了 `domain.py` 也能立刻调出全史；分页是本轮新增 server 端功能，需重启 MCP 会话加载新版。

实现位置：终局解禁/全量遍历在 `bridge/domain.py` 的 `_is_finished_view`、`_history_from_view`、`_public_history_record`；分页在 `uoc2_mcp/server.py` 的 `_apply_history_query` 与 `uoc2_get_extra_info` 参数路由。桥接进程不需要重启即可热加载 domain；server 的旧进程不会自动获得新参数，但 `include:["history"]` 的同一调用会立即得到全量解禁结果。

### v0.5.0 稳定选项句柄、瘦身回执与状态增量

本版继续在 `bridge/domain.py`、`bridge/bridge.py`、`uoc2_mcp/server.py` 实现，新增第 21 个只读工具 `uoc2_get_action_detail`；不改游戏规则，也不新增依赖。工具表/上文已给调用契约，这里记录实现与验收边界。**以下是 v0.5.0 历史记录；其中计划守卫/多步 ID/撤退步数/态势 token 的旧实现已被上面的 v0.5.1 节明确修正，当前契约以工具表、操作说明和 v0.5.1 节为准。**

1. **稳定不透明选项 ID（默认附带、可关闭）。** `get_unit_options`（moves/attacks）、`unit_guidance`（每项 `action`）、`get_hq_options`（含 enroute）、`get_strategic_options`（全部组，含 undo/security_unit）都走 `_issue_option_id`。规范动作经 `_canonical_option_action` 只取执行字段，忽略展示字段；注册表按 `(游戏实例, seat, revision, 规范动作)` 的哈希索引到短数字句柄，重复读取/分派同一动作返回同 ID，跨同终点不同 ext 不同 ID。游戏实例身份用随机 token + 弱引用，避免 Python 重用对象地址；seat/version/game 任一变化即失配。预览/执行先解析句柄，再走原有 native 校验；支持只传 `{option_id}`，也支持原选项带描述字段。注册表最多 20,000 项、逐出最旧；重启/热重载清空。`include_option_ids:false` 在 server 输出层剥离句柄，保留全部动作并恢复前版 token 规模。ID 不是安全令牌，不用于授权。
2. **默认瘦身执行回执 + 显式全文。** `execute_action` wrapper（`_execute_action_core` 外）先生成并深拷贝保存完整结果到 `_RECEIPT_REGISTRY`（上限 256），默认返回 `_build_slim_receipt`：保留动作类型/摘要/新 revision、精简单位差异（已有差异全留，新 `now_visible` 只留关键状态字段）、HQ 差异、脱敏后的情报标记变化、`move_outcome`、目标战报、动画状态、`receipt_id` 与取全文提示；省略 `action_record`、原始 `changes.events` 和 bulk snapshots。`detail:"full"` 立即返原完整记录加 receipt 元数据；`get_action_detail` 在后续/交接/即使不是自己回合也能按同一 game/seat 取回，不重跑动作。上下文/seat 错配、缓存逐出/未知/重启分别明确错误。桥接的语义事件账本在内部取回完整结果再生成，所以模型默认看短回执但仍得到完整事件与正确计划守卫。回执保留已做过的实时可见性裁剪（含撤退前缀），全文不会变成上帝视角。
3. **状态范围基线 + 显式增量。** `get_situation` 的完整结果现在总是带 `view_token` 并保存基线（`_SITUATION_BASELINES`，最多 16 个，逐出 token 记入 `_SITUATION_EXPIRED`）。token/键绑定随机游戏实例 token、seat、scenario、scope 签名（bbox + overlays 排序）、revision；请求 `delta:true` 可显式传 `since_view_token` 或同 scope 取最近基线。`_diff_situation` 是纯确定性差分：地图按真实 uv 给出变化字符、notable 按 uv 给 added/changed 全新记录与 removed uv、可见对象单列 appeared/no_longer_visible/moved、设施/工事/天气/溃兵/交通键控增删改、覆盖层与摘要变化项；不重发静态 legend/未变全图，`changed:false` 为空。`_execute_action_core` 的 undo 成功后在 wrapper 主动失效该 game/seat 全部态势基线；同游戏向前的 revision/回合可以跨回合差分（视野丢失显式），回退、换游戏/座位/场景/scope、缺失或逐出都自动返回完整快照 `delta.applied:false/full_returned:true/reason`，不拿旧状态猜。server 对 `since_view_token` 未配 `delta:true` 直接报参数错误。
4. **选项 ID/回执/增量对 token 的量化。** 在 v0.4.0 已用的 25 份卡塞林 v0.2.0 离线快照上追加同形的随机 9 位数字 ID（默认 `include_option_ids:true` 形状），用 `o200k_base` 对整个 `{"ok":true,"data":...}` 和 v0.4 的 `compact_data` 重新计数（这是离线形状估算，不是 v0.5 真实战局或账单）：完整单位选项 **15422（无 ID 旧原始）→20390（+32.2% 句柄开销）→11196（compact+ID，比旧原始少27.4%，比全 ID 少45.1%）→8045（compact+include_option_ids:false，恢复 v0.4 的47.8%降幅）**；HQ 选项 3168→3776→2224→1790；单位列表无句柄变化 2532→1148（compact）；短 guidance 4765→5250（ID）→5166（compact 未能抵消 ID）→4681（关 ID 且仅长表压缩）。结论：默认 ID 不是零成本，大列表应配 `compact:true`，不需要引用时关 `include_option_ids`；没有把“多给 ID”冒充无损压缩收益。

**v0.5.0 验证（2026-12-21）**：新增 `tests/test_v050.py` 14 项，覆盖：短 ID 在同状态重复/分页/紧凑输出中稳定、不同 ext/seat/game/新旧版本/逐出/显式参数冲突、HQ/战略/guidance 实际 attach；guide→plan→execute只传 option_id 的原生模拟执行；summary 不含大记录/原始 events、完整 retrieval 与原 full 逐字段相同、上下文拒读、256→2 槽强制淘汰 expired、未知/重启 not_found、非法 detail 不执行；完整→delta changed:false、变化后 map/notable/visibility/facility/fort/weather/straggler/overlay/topbar 的明确 patch、delta 再读、scope 变/缺 token/他 seat/revision 回退/LRU 逐出/undo 失效的自动 full 回退、transport edge diff；server/bridge 对新 delta/detail/receipt 路由与 schema。全套 **148 tests OK**、ruff/py_compile 通过。**边界**：本轮没有执行任何游戏动作；末尾仅尝试只读 `uoc2_status`，却被当前旧 MCP 会话以 `bridge_version_mismatch: running 0.5.0 / expected 0.3.0` 拒绝，未得到可用实时棋盘响应。因此默认短回执与真实 bridge 事件/动画、真实原生选项的句柄 attach/过期、实际态势差分的端到端 token/内存仍未实机实测；所有验证来自纯逻辑/模拟控制器/原生形状核对。这也再次说明**重开 MCP 会话/让客户端加载 server 0.5.0 是必需的**，旧的活跃工具句柄不等于新 server。增量目前每次仍构建完整当前快照再求差，仅节省返回量，不保证原生读取/计算更快；注册表/回执/基线是游戏进程内存(20k options / 256 receipts / 16 views)，重启或 `domain.py` 热重载会清空，旧 ID 报失效而非恢复。仍需下一局实测：交接时取回 receipt、长局多 scope 的内存/命中率、真实紧凑输出与模型对短 ID/行表的误读率。改动不涉及存档、游戏原始数据、CUA 或截屏权限。

### v0.5.1：审查交叉问题的修复

根据用户转来的 GPT 对 v0.5.0 的抽查，本轮修复除“战前准备写动作”外的四项问题；没有把准备动作或其他未实现功能混进本版。当时版号为 server/包 **`0.5.1`**，`BRIDGE_VERSION="0.5.1"`，`EXPECTED_BRIDGE_VERSION` 改为直接取包版本（此前残留 `0.3.0` 会让新 server 错拒新桥接）。**v0.5.2 起两者按实际兼容性分离：包/服务器 `0.5.2`，bridge 协议仍 `0.5.1`，`EXPECTED_BRIDGE_VERSION="0.5.1"`，使仅 domain 的热修可直接用于当前游戏进程。**

1. **计划守卫不再读取被精简掉的记录。** `uoc2_execute_plan` 每一步向桥接发内部 RPC 时明确 `detail:"full"`，用完整结果的 `action_record` 评估 `friendly_step_loss`（永久损失，`att_killed`）和 `objective_change`（`captured_objectives/freed_objectives`）等所有守卫，再用 `summarize_plan_step` 生成只给模型的步骤摘要。测试用“移动占目标”与“单独启用永久步损”各自确认第一步后停、第二步 RPC 根本没发、输出无 `action_record`/大记录。`evaluate_stop_conditions` 不再对缺少记录的摘要静默返回未触发：启用记录依赖守卫却无 `action_record` 时抛 `ValueError`；若已执行后才发现异常，保留该步摘要并停为 `guard_error`，不会丢失已执行事实或误说动作没发生。单步 `execute_action` 的默认瘦身回执保持不变。
2. **多步计划统一解析 `option_id`。** server 在任何执行前调用新的内部 RPC `bridge.resolve_plan_actions`；domain 用同一视图/revision 一次性解析全部含 `option_id` 的步骤，任一失效/冲突则 0 步执行，`stopped_detail.during:"option_preflight_resolution"`、给失败步且 `actions_executed:0`。解析结果是把句柄换成纯 `kind+规范参数` 的动作：第一步改变 revision 后，第二步仍能执行自己的旧句柄动作，但每一步仍进原有 `execute_action` 原生匹配/合法性与 expected_revision 链校验，并非跳过规则。桥接按 game/seat/plan_key 校验完整原步骤/起始 revision 摘要并设 256 有界记忆：相同计划重试取回原解析，让原每步幂等回放继续有效；同 key 改步骤返回 `idempotency_key_conflict`。
3. **撤退公平性收紧。** `_fog_safe_retreat_route` 与 `_redact_live_retreat_route` 不再生成或转发 `retreat_route_hidden_steps`（包括 0/null）；live history 也主动剔除任何遗留同名字段。只保留可见前缀、`retreat_route_redacted` 和通用可见性提示。两条可见部分相同、后续分别隐藏 1/3 格的路线现在返回完全相同的公开路线/元数据。
4. **态势 token 对应不可变内容快照。** token 的 HMAC 输入从“上下文+revision”扩展为“上下文+完整快照的 SHA-256”，响应格式 `uoc2.situation.v2`。`get_situation` 对未装饰快照求 token/差分并深拷贝存基线，永不覆盖已有 token 槽；响应额外加 `view_token/view_cache/delta` 不会污染基线。同一 revision 下 `ui_messages` 变化→新 token、新旧基线并存、旧 token 再查仍正确报告通知差异、重复同旧 token 重试仍报告该差异。所有既有检查（scope/seat/game/revision 回退/LRU/undo）不变。取舍：瞬时通知变化也消耗 LRU 槽，频繁通知下旧 token 可能更早被逐出并诚实回退完整。

**v0.5.1 验证（2026-12-21）**：新增 `tests/test_v051.py` 11 项组合回归，全套 **159 tests OK**；ruff 与 py_compile 通过。覆盖 domain 全量预检且单步/混合步骤、bridge 同 plan_key 记忆与异参冲突、server 两步均使用起始快照 ID 且内部取全回执/外部只给摘要并链式 revision、后置坏 ID 预检零执行、默认目标守卫停止、关闭 combat 后独立永久步损守卫停止、缺记录 `guard_error`、两条同可见前缀路线元数据相等且无步数字段（含历史/回执入口）、同 revision 通知变化不可变基线与旧 token 重试、版本门禁一致。**边界：** 这是离线/模拟/原生形状测试，未启动或推进真实战局，因此未实机验证修复后的多步计划/真实原生验证；仍需在下一场加载新 server+bridge 后先小计划复验。本轮未改存档、游戏原始数据或 CUA。v0.5.0 的 ID 成本/增量仍只是返回层收益、准备阶段仍未实现的边界继续有效。

### v0.5.2：完整地形层修复“有单位但无地图格”

**现象与已确认根因。** 用户在霸王行动（盟军、第1回合、revision `1:0:1`、0 动作）发现单位列表在 `(30,29)/(32,29)/(33,29)/(36,29)` 有部队，但综合地图所有图层为空白。只读复现 bbox `[28,27,38,31]`：修复前 `get_map`/`get_situation` 都只有 15/55 个地形格，缺口全是原生码 `CLR` 的默认平地。根因不是坐标换算或单一图层错误，而是 **MCP 把原生 `Game.get_terrain_data()` 的稀疏“特征地形+工事”索引误当整张地图**：该原生方法经 `VectorMapBase.get_terrain_data` 过滤 `CLR` 与水域，再补工事/天气/废墟名称；`CLR` 格根本不在返回字典里，于是依赖其键的 terrain/control/forces/visibility 全部输出空格，`notable_hexes` 也因先 `continue` 丢掉这些格上的单位/目标。

**修复。** 新增 `bridge/domain.py:_full_terrain_data(view)`：保留 `view.get_terrain_data()` 的富化对象（真实工事、雪地 `FSWP`、城市废墟 `CDES` 等），同时从原生向量地图底层取完整已分配地形格 `VectorMapBase._get_terrain_data(get_terrain(), lambda _: False)`，补回 `CLR`/`SEA`/`COAST` 等被过滤项；对仅含工事而 `terrain_name=None` 的占位格合并真实地形名且不修改原生对象。若底层完整层探测不可用，保留已取得的真实稀疏数据并返回，不乱造地形或让读取失败。四个消费点全部改用完整层：`get_map`、`_situation_from_view`、`_collect_transport` 的起点枚举、`get_strategic_options` 的 `long_range_recon` 候选枚举；后两者此前也会漏掉平地起点的道路/河流边和远程侦察候选（本条不把新增枚举数冒称人工核对过的唯一真值）。

**当前战局实测（只读）。** 热加载修正后的 domain 后用新 MCP 进程重读同一战局：`uoc2_status` 仍 `allies/turn1/revision 1:0:1`、0 动作；bbox 内地形从 15 格恢复到 **55/55 格**（11×5，含 `CLR`、`SEA`、`COAST`），`notable_hexes` 从 3 恢复到 7。逐格返回：`(30,29)` 地形`.`/控制`+`(己方)/兵力`F`/视野`V`（unit 556 美国第2游骑兵营）；`(32,29)` 地形`.`/控制`-`/兵力`E`/视野`V`（unit559）；`(33,29)` 同为`.`/`-`/`E`/`V`（unit558）；`(36,29)` 同为`.`/`-`/`E`/`V`（unit560）；另有 `(28,28)/(34,30)` 原有特征格与 `(28,29)` 目标格。`notable_hexes` 中这些坐标均带正确 `terrain:"CLR"`、可见单位对象。同一 bbox 的 `get_map` transport 枚举由 roads 7→14、rail 8→13、rivers 16→23（bridges 6 不变），证明影响不止显示层。此次仅 MCP 只读工具，不执行动作、不结束回合、不改存档。

**版本与部署。** 本修复只在 `bridge/domain.py`（及 schema/文档/测试），不改变 bridge.py 协议，所以服务器/包版本为 **`0.5.2`**，`BRIDGE_VERSION` 与 `EXPECTED_BRIDGE_VERSION` 保持 **`0.5.1`** 兼容；运行中的 v0.5.1 游戏进程热加载 domain 后已验证可由新启动的 v0.5.2 server 正常读取，无需为这次修复重启游戏。旧活跃 MCP 工具进程本身仍是旧 server，必须开新会话/让客户端重新启动 `run_mcp.py` 才能加载 v0.5.2。以后完全重启游戏也加载源文件里兼容的 bridge 0.5.1。

**v0.5.2 验证。** 新增 `tests/test_v052.py` 6 项：完整层补齐且保留 fort/雪/废墟富化、探测失败安全回退、综合地图缺失坐标的 terrain/forces/visibility/notable 与可见性、`get_map` 全格、平地起点的道路 probing、远程侦察候选含 `CLR` 格。全套 **165 tests OK**；ruff、py_compile、版本探测通过。除上述只读实机复查外未做正式对局动作验证；仍没有修改战前准备实现。

### v0.5.3：行动点状态码与 `unexpected_action_points` 误报修复

**结论：不是移动路线/MP 预测错，也不是游戏允许剩 1 AP；是原生 AP 枚举的两个已耗尽码被 MCP 当成数值比较。** 用户报告美国第90步兵师（unit 237）第2回合从 `[28,28]` 移到 `[29,29]`：路线、终点、MP 3→0 全一致，已确认无新敌/情报，但 predicted AP 0、observed AP 1 触发 `unexpected_action_points`。只读核对当前战局 `2:0:89`：unit 237 仍在 `[29,29]`、MP0，原生 `unit.ap=1`；修复后的单位读取给出 `action_points:1, action_points_state:"expended", actionable:false`。

**手册规则。** 游戏手册 `Manual - Unity of Command II - Revision 9.pdf` §3.2（PDF第19–20页）写明：每单位每回合恰好获得一个 AP；AP 状态只有 **available / locked / expended** 三类，可用于攻击或把 AP 换成 Extended Movement 额外 MP；只有移动实际需要 extended movement 时才消耗 AP。原生常量 `ap_none=0, ap_conv=1, ap_lock=2, ap_full=3`。`GameProxy.is_unit_actionable` 对 `ap in {ap_none, ap_conv}` 的处理相同（除非仍有 MP），只有 `ap_lock/ap_full` 可攻击；因此 0 和 1 都是“AP 已耗尽”，1 只是说明它被转换成机动 MP。此前 MCP 把 `action_points` 原始码宣传/比较成 AP 数值（“3→1”看起来像剩1点），实际数值3表示 available，不是3点。

**原生两路径的原始码差异。** 静态读取本机同版本 pyc：`Game.route_to_data` 经 `UnitNode.get_unit_mp_ap`，延长机动耗尽时返回 `ap_none(0)`；实际 `Move._move_traverse` 在 `_ap_used` 时写 `ap_conv(1)`，`_apply_unit_move` 写入 unit.ap。所以预览原始码0、实际原始码1是原生预测器与结算器选了两个等价已耗尽码；二者在原生 actionability 上完全一样，没有违反手册。只读实测未改局：unit 113 有一条 extended-only 合法候选 `[30,31]`，修复后 preview 返回 raw `action_points_after:0, action_points_after_state:"expended", action_points_after_native_state:"spent_or_unavailable", attack_forecast_available_after_move:false`；对可由普通 MP 完成的 `[30,29]` raw预测3、`available`。未执行该候选。

**修复契约。**
1. `_AP_STATE_LABELS` 规范为手册三态：0/1→`expended`、2→`locked`、3→`available`；新增 `_AP_NATIVE_STATE_LABELS` 保留 0 `spent_or_unavailable`、1 `conversion`、2 `locked`、3 `available` 的细码。新增 `_ap_state_label` / `_ap_native_state_label` 统一解释。
2. 单位摘要/详情/态势 notable/内部 `_unit_state` 同时在 raw `action_points` 旁给 `action_points_state`；新看见单位的 slim now_visible 也保留 state。raw 数值仍是原生枚举码（兼容），不要再把它当0–3点。
3. preview 增 `action_points_before_state/action_points_before_native_state/action_points_after_native_state`，`action_points_after_state` 改为手册三态；攻击预测可用性按 `locked/available` 判断，不再按 raw `not in {0,1}`。
4. `move_outcome` 增 `planned/observed_action_points_after_state`（手册三态）、对应 `_native_state`（细码）、`action_points_raw_codes_match`、`action_points_comparison:"manual_state_not_raw_enum_code"` 与说明。**`action_points_match_plan` 与 `unexpected_action_points` 比手册三态；raw 0 vs1 仍如实返回但 `raw_codes_match:false`，不再误停。**真实状态差（如预测 locked 实际 available，或 expended 实际 available）仍为 false 并触发守卫。

**验证与部署。** 新增 `tests/test_v053.py` 3 项：四常量的三态/细码映射；用户事故形状（unit mp3/ap3/xmove1，extended-only preview raw0 vs actual raw1）的预览、执行全链路断言 `planned/observed state` 同为 expended、raw不同、语义匹配true、不触发 AP守卫，同时 raw diff仍可见；真实 locked→available 差异仍触发。全套 **168 tests OK**，ruff/py_compile 通过。只读实机复查当前 unit 237 状态及 unit 113 extended-only 预览，未执行动作、结束回合或改局；`uoc2_status` 仍 `2:0:89`。本修正只在 `domain.py`/server说明/测试/文档，包/server/bundle **`0.5.3`**，bridge协议与期望仍兼容 **`0.5.1`**；运行中的游戏已热加载 domain，新开 MCP 会话加载 `0.5.3` 即可，不需为本次修复重开游戏。准备阶段写动作仍未实现。

### v0.5.5：终局最后一页战史遗漏修复

**现象与定位。** 用户在 `phase:"finished"`、revision `11:1:774`、停于原生失败结算框时读到691条全史，最后是盟军第11回合的 `ar_ord=731`，之后没有任何轴心第11回合行动；终局地图却显示德军已完成最后一轮。只读探针确认这不是“原生没保存”：原生 `game.ar_list` 此时为空、`ar_ord=774`、`completed=true`，最后动作对象是 `EndTurn`；但该回合归档页仍有完整记录。原生 `Game.apply_action_record` 把动作追加到 `ar_list`；`EndTurn.apply` 在结束玩家回合时先 `save_archive_ar_list()`，再把 `game.ar_list=[]`，最后在 `turn==num_turns`、`phase==1` 时 `end_this_game(false)`。因此没有“下一回合开始”来重建当前页。`HistoryProxy.__init__` 只复制当前为空的 `game.ar_list`；正常原生翻史通过 `_set_on_turn()` 回读归档，MCP旧实现却只从空首页向前遍历，漏掉终局页并错误地仍标 `complete:true`。

**修复。** `bridge/domain.py` 新增 `_reload_saved_terminal_history_page(history)`：只在原生终局已确认、且新 HistoryProxy 的终局 `_ar_list` 为空时，调用同一原生对象的 `_set_on_turn(当前turn,当前phase)` 重开保存页。若终局发生在半回合中，内存页非空，绝不拿较旧的归档覆盖它；未终结的任何对局也不走该分支，fog-safe 脱敏不变。成功恢复时结果多一个 `terminal_snapshot_reloaded_from_archive:true` 证据字段；数据仍是原生 HistoryProxy 动作记录经原有逐字段序列化/脱敏出口，不是 MCP 猜测或重建动作。

**只读实机复查（未点击“继续”、未改档、未改游戏对象）。** 当前原生归档的终局页有39条非边界行动，ordinal **734–772**，第一轴心行动为 `suppressive_fire(att=218,dfe=213,hq=20)`，最后为 `deploy(unit=232)`；`end_turn`的773及回合边界不属玩家行动，原生 `_filter_ar_list` 照旧不列出。修复后同一 `include:["history"]` 返回 **730条**（allies 298、axis 432），`turn_range:{first:1,last:11}`，`terminal_snapshot_reloaded_from_archive:true`；筛选 `history_actor:"axis",history_turn:11` 返回 **39条**（move 24、combat 9、deploy 5、suppressive_fire 1），不再为0。**数据在点击原生结算框“继续”或回主菜单之前就已可读；不应为读取它而离开当前终局。**

**验证与部署。** 新增 `tests/test_v055.py` 3项：归档型终局代理从空首页恢复最后整页且原生日序/统计/同组完整；半回合中非空终局页不被旧归档覆写；live对局即使当前页为空也不调用归档回读、只继续原有己方脱敏。全套 **174 tests OK**，ruff/py_compile通过。包/server/bundle **`0.5.5`**，仅 `domain.py`/测试/文档（及版本元数据）改动，bridge协议/`BRIDGE_VERSION`/`EXPECTED_BRIDGE_VERSION`仍 **`0.5.1`**；当前游戏已由文件热加载修复后的domain，**新开MCP会话加载0.5.5后直接重读历史即可，不需要重开游戏或点继续**。未改存档、游戏原始数据、CUA；按要求未编写战报。

### v0.5.4：HQ 桥动作的 `uvt` 归一化修复

**错误与根因。** 用户已加载 0.5.3，以 `option_id o642119528` 提交 `bridge_repair` 报 `MultipleInvalid: None for dictionary value @ data['uvt']`，动作未生效（当前仍 turn2、revision `2:0:95`、event_cursor60）。只读复现 `get_hq_options(hq_id=22,kind=bridge_repair)`：修复前选项的 `uvt` 是 `[[44.79861933349609,53.358208125732425],1]`。原生 `HQState.repeairable_bridges()` 返回 `(existing_bridge.position, river_type)`：前者是桥梁世界坐标，**第二个数是河流类型，不是方向**。`GameProxy.hq_bridge_*_positions` 给出的是这组原始 HQ 对；MCP 却直接 `tuple(position)` 当 `uvt`，且 option_id 注册的规范动作也是这个错误嵌套值。原生 `tools.data_validation.uvt_schema` = `All(ExactSequence(nonnegative_int,nonnegative_int,In(0,1,2)),Coerce(tuple))`，只收三个非负整数；嵌套浮点坐标对经 schema 归一化失败，产生该 MultipleInvalid。原生 UI 的 `on_lmbd__bridges` 正是先调 `vector_map.hexmap.coordinate_to_uvt(bridge.position)` 再发 `(hq_id,uvt)`。

**修复。** `domain.py` 新增 `_normalise_native_uvt`（精确校验三个非负整数、方向0/1/2并转 Python int tuple）与 `_native_bridge_uvt(view,position)`：优先接受已经是合法三元组的形式（包括 `(uvt,rt)` 的第一项），否则取原生 `(coordinate,river_type)` 的第一项世界坐标，经 view/vector_map 的 `hexmap.coordinate_to_uvt` 转成规范 uvt；第二个 river_type 从不被当方向。`_hq_internal_options` 对 `bridge_repair/bridge_destroy/bridge_create` 全部使用该归一化，无法转换则跳过并在 `query_errors` 记该位置诊断，不发布毒选项；public `uvt` 是 `[u,v,direction]`，内部传给 `action_bridge_*` 的参数是同一 int tuple。`_normalise_hq_lookup` 也强制该校验，错误旧式/直接动作 uvt 在 MCP 层返回 `invalid_argument`，不会以含糊的 voluptuous MultipleInvalid 泄漏。option_id 的规范动作、`_hq_match` 匹配和实际原生分发现在都使用正确三元组。

**只读实机复查。** 热加载后同版原生位置列表转成：HQ21 的四个 repair 选项为 `[37,31,1]、[38,30,1]、[29,30,1]、[33,30,2]`；原错误位置（世界坐标 `[44.7986,53.3582]`, river_type1）现在 HQ22 的选项是 **`uvt:[29,30,1]`**，说明旧第二项1只是巧合；HQ21 原第二项 river_type2 的位置转换后 direction是1（`[38,30,1]`），也证明原字段顺序完全错误。`get_hq_options` 返回的所有 bridge_destroy/create 新 shape 也都是整数三元组，`query_errors:[]`。新的 HQ22 repair 选项用只读 `uoc2_preview_action({option_id})` 验证 `legal:true, uvt:[29,30,1]`；未实际提交修桥，未改变战局。旧 `o642119528` 绑定的是修复前的错误规范动作且热重载已清空注册表，**必须重新读取 HQ 选项并使用新 option_id，不能复用该旧编号**；新编号由当前进程重新签发，本说明不把诊断中的临时编号当固定地址。

**验证与部署。** 新增 `tests/test_v054.py` 3 项：报告事故的 `(世界坐标, river_type)` 对转 `(37,31,1)` 并拒绝旧嵌套值/浮点/错误方向；三类桥动作均输出三个精确 int 且匹配 args tuple；`_hq_match` 和 canonical lookup 绑定合法 uvt 且旧格式在 MCP 层报 `invalid_argument`。全套 **171 tests OK**、ruff/py_compile 通过。这是 `domain.py`/server说明/测试/文档的 domain-only 修复：包/server/bundle **`0.5.4`**，bridge协议/`BRIDGE_VERSION`/`EXPECTED_BRIDGE_VERSION` 仍 **`0.5.1`**；当前游戏已热加载，新开 MCP 会话加载0.5.4后重新读选项即可，不必重开游戏。未改存档、游戏数据或 CUA；准备阶段写动作仍未实现。

### v0.4.0 按 v0.3.7 审查报告优化

依据外部只读审查报告（工作区 `D:\dsh\uoc2_review_037`，未改报告原文件），本轮先补决策信息/公平性与可解释的失败，再加可选的无损输出压缩和计划反馈；不把尚未实机验证的动作说成已跑通。核心实现见 `bridge/domain.py`、`bridge/bridge.py`、`uoc2_mcp/server.py`、`uoc2_mcp/planner.py` 与新增 `uoc2_mcp/compact.py`。

1. **视野、地形与工事表达。** `get_situation` 新增独立 `visibility` 层，调用原生 `view.get_viewer_fow_method()` 返回的固定座位谓词，而不从控制权/可见单位猜：`V` 可见、`?` 被雾遮蔽、`K` 遮蔽但 Movement View 的 `is_empty` 为已知空格、`I` 遮蔽处的公开情报标记；空值 fail closed（探测不可用则省略该层）。`terrain` 直接映射游戏原码：`CTY→#`、运行时废墟 `CDES→r`、`SWP/FSWP→%`、`BOC→b`、`TUN→t`、`FOR/HIL/MTN/ALP/CLR/DES/DUN/SEA/COAST` 均有映射，未知才 `?`，原码保留。工事 `intact→F`、`destroyed→x`，不再都把 truthy 画 `F`；气象 `F` 仍只是雾天，不与 FOW 混用。
2. **玩家可见的防御、俘虏门槛、溃兵与公开后勤。** 单位详情/态势新增 `hq_defense`（只读原生席位 view unit 的该字段，不碰 `hidden_defense`）和完整 AP 信息；完整 HQ 摘要新增 `next_intel_prisoner_target`（原生 `hq_prisoner_target`），敌 HQ 观测新增公开 `supply`。`get_situation.stragglers[]` 来自 `get_visible_stragglers()`，给 `uv/faction/steps/nationality/equipment/blocks_movements`；`facilities.enemy_supply_sources` 来自 `get_enemy_visible_supply_sources()`，并保留己方来源与断供枢纽。**公平性收紧：** 两份只读出口中的情报标记只留 `uv/nationality/faction/desc_unit_type/weak`，不再序列化原生附带的 `hq_id` 等未在地图标记上展示的字段。
3. **bbox 现在真的裁剪所有逐格数据。** 之前只切地图行、交通/notable/部分全图层，设施和显式覆盖层仍是全图。v0.4.0 把 `facilities{}` 各列表、`stragglers[]`、 `forts/weather`、`notable` 以及 `overlays:["movement","supply"]` 的所有坐标项都限制在 bbox 内，并重算 overlay UV 汇总；`scope.per_hex_data_scoped` 和 `overlays.scope` 明示。`totals/alerts/topbar/ui_messages` 明确保持全局，不再假称整个 payload 都已裁剪。
4. **两种原生移动模式与箭头预测。** `_unit_options` 分别读 `view.move_route(unit_id, ext=True/False)`：每个移动带 `ext` 与 `route_mode`，同终点且**整条路径完全相同**才合并并写 `also_legal_with:["normal"]`；同终点不同路径各留一项。`unit_guidance` 的行动保留 `ext`。`preview_action(move)` 对所选模式使用 `Game.route_to_data(unit_id, route, ext)` 的原生返回：`mp_after`、`action_points_after`（原生码）、`action_points_after_state`（v0.5.3 起规范为手册的 `available/locked/expended`，原生0/1均expended）、`action_points_after_native_state`（原细码 `spent_or_unavailable/conversion/locked/available`）、`undoable`、`adjacent_attack_previews`（仅相邻可见目标的 `target_*` 与 own/target losses/suppression）。`preview_available:false` 时给 `preview_error`，不静默省略。`execute_action(move)` 以同一 `ext` 找路线、过原生校验并执行；不是只接受“看起来可达”的目标。
5. **计划现在能识别真实落点/AP 差异。** `_execute_and_summarise` 在移动结果加 `move_outcome`：`requested_to/actual_to`、`reached_requested_destination`、`stopped_short_of_requested_destination`、计划/实际路线、计划/观测 MP、计划/实际规范 AP 状态、原生码与细码、`route_matches_plan/movement_points_match_plan/action_points_match_plan` 和 `still_visible_after`（v0.5.3 起 AP 匹配按手册状态而非原始码；见 v0.5.3 节）。`_unit_state` 纳入 AP/防御标记，执行结果另给 `intel_marker_changes.new/no_longer_visible`（已脱敏）。`execute_plan` 默认新增 `unexpected_position`、`unexpected_action_points`、`new_intel_marker`，并把 `pindown/set_piece_attack/suppressive_fire/assault_crossing` 纳入 `combat`；`friendly_step_loss` 同样适用于这些战斗类。每步摘要带真实 `move_outcome`、`changed_unit_ids`、`new_enemy_ids/lost_contact_enemy_ids` 和标记变化。审查指出的霸王行动 turn2 例（请求[30,33]实到[30,32]）现在会触发默认停止而不是仅报成功。
6. **战前准备阶段不再误判/崩溃。** `active.deployment` 与 `active.phasing`+`is_in_deployment_phase()` 都归 `agent_deployment/human_deployment`，不再落 handoff。准备阶段 `can_act:false`、`can_read:true`，`capabilities.normal_actions/deployment_actions/end_deployment` 全部明示；只读工具可用，动作/枚举返回带 `details` 的 `deployment_unsupported`，修掉之前 `_require_agent_turn` 引用未赋 `details` 的 `UnboundLocalError`。**本轮没有实现购买、整编、准备动作或结束准备**，所以不再声称 `can_act:true`。
7. **候选计数与查询失败可分辨。** `get_strategic_options` 把分组计数与动作 kind 完全分开：`option_counts_by_group`、`option_counts_by_kind` 各数真实行，`option_counts` 为分组计数；修掉 `undo`/`security_unit` 同组同名重复计数（仅一次 undo 时为 total=matching=returned=1）。`get_hq_options` 收集 `query_errors:[{kind,query,error}]` 并给 `option_status:ok|partial|native_query_failed`、`empty_reason:no_legal_options|only_unsupported_actions|native_query_failed`；原生查询抛错不再伪装成“当前没有合法目标”。`kind/offset/limit` 分页与桥接转发沿用 v0.3.7。
8. **实时回执公平性：撤退路线与幂等作用域。** 原生 `GameAction._retreat_visible_route(fow,route)` 是终点可见则全路、否则到首个被遮蔽格的前缀；v0.4.0 的 `_fog_safe_retreat_route` 镜像同一语义处理 `execute_action.action_record.retreat_route`，缺失/探测失败则置 null 并标 `retreat_route_redacted`/`retreat_route_visibility:"unavailable_fail_closed"`。**v0.5.1 彻底删除 `retreat_route_hidden_steps`（包括 null/0）：是否截断用 `retreat_route_redacted` 和通用可见性提示表示，不再透露迷雾后缀有多少步；同一个可见前缀不论后续隐藏1格还是3格，返回的路线和元数据完全相同。历史脱敏和回执入口也不会转发该计数字段。**进行中的己方历史不能用今天的视野重建当时路径，因此 live history 对 `retreat_route` fail-closed；`finished` 的 postgame_full_replay 仍完整返回全部原文（不删终点情报，也不影响终局取证）。桥接的 `_EXECUTIONS/_END_TURNS` 缓存改为按游戏对象、seat、操作种类、key 分区并校验参数摘要；同 key 改参数返回 `idempotency_key_conflict`，新局/另一座位不会收到旧局 `replayed:true`。
9. **可选无损列压缩。** 新增 `uoc2_mcp/compact.py`，上述五个高频工具可传 `compact:true`；把连续同结构行变成共享固定字段 + 列名 + 数据行，保留所有字段/空值/重复/顺序，`unpack_rows/decode_data` 可逐字段还原。整包不足约 10% 字符节省则原样返回详细 JSON（短建议尤其容易因表头亏本），压缩在后端数据已生成后才做，不删候选、不改变动作参数或 native 验证。离线对自带卡塞林 v0.2.0 快照、`o200k_base` 的整个 `{"ok":true,"data":...}` 文本计量：完整单位选项 **15422→8045 tokens（−47.8%，11/11 份）**；HQ 选项 **3168→1790（−43.5%，2/2）**；单位列表 **2532→1148（−54.7%，1/1）**；短引导 4765→4681（−1.8%，仅 2/11 份采用表，其余保持原 JSON）。25 份响应都通过 JSON 编码/还原逐字段相等验证；这是旧快照的参考分词结果，不是下一局或真实账单的保证。

**v0.4.0 验证边界（2026-12-21）**：本轮静态读取本机同版本游戏 `.pyc` 确认了 `VisibilityFaction.is_uv_visible/get_viewer_fow_method`、`get_visible_stragglers` 的 Stragglers 字段、`hq_prisoner_target`、`Game.route_to_data`（`route/mp/ap/combats/undoable`，AP 常量 0/1/2/3）、`GamelikeProxy.move_route(...,ext)` 与 `GameAction._retreat_visible_route` 的实际代码形状；全部新行为由离线原生形状视图/模拟控制器测试覆盖。**本轮未启动、接管或推进一局游戏（只读 status 为 menu），所以以上新增字段/动作在真实战局中的返回值尚未实机复验**；尤其 `route_to_data` 的相邻 combats、原生 FOW 谓词逐格输出、真实溃兵字段和准备阶段还需下一局核对。桥接 `bridge.py` 的幂等作用域改动与版本 `0.4.0` **必须完全重启游戏进程**加载；`compact` 和新 schema/描述需重开 MCP 会话。模块热加载只覆盖 `domain.py`。本轮未改存档、原始游戏数据或 CUA/截屏设置。v0.4.0 当时未实现的按状态增量/缓存读取、稳定不透明选项 ID、彻底缩短执行回执正文已由 v0.5.0 实现（见上）；准备阶段写动作仍留后续。

### v0.3.7 整局反馈复查与修复

以下逐条核对上一局（`20261217-224416-30252-70fa00`）的 MCP 原始返回、遥测、`logs/bridge.log` 与游戏原生 `.pyc`；不是猜测。该战局当前已 `finished`，所以读接口可继续实机复验，涉及动作的修复以真实一轮的原始返回 + 纯逻辑/原生类测试为证，下一局再逐项走动作。

1. **`enroute_unit` 候选含已占格（报告 1/7）——属实。** `EnrouteUnit.check_action` 原生要求 `not game.has_unit_at(uv)`，但 `view.enroute_unit_positions()` 只返回候选全集。原始 `get_strategic_options(group="enroute_units")` 在 turn 2 列出 `unit_id=3 → [28,28]`，同格仍由友军 213 占用；execute 报 `ActionNotPossibleError: Position (28, 28) is not empty!`。移动 213 离开后同一部署成功。v0.3.7 的 `_enroute_inventory` 只发布通过可见占格、席位所有权及 `is_uv_positionable` 筛选的位置；`deployable_now=false` 若筛空，并给 `filtered_out_positions:[{to,reason}]`（`occupied_by_unit`/`occupied_by_hq`/`not_owned_by_seat`/`not_positionable`）。enroute HQ 也筛 `has_hq_at`。只用固定座位可见视图，不借隐藏单位判定泄漏 FOW。
2. **`preview_action(kind="set_trucks")` 有真实副作用、且报 tuple/ar_type（报告 2/5）——属实，严重。** 旧 `_preview_set_trucks` 调 `view._game.action_set_trucks(...)`。`Game.action_*` 是应用包装器，不是纯构造函数：它真的改补给、消耗卡车并增加 `ar_ord`，返回 tuple；代码接着访问 `raw.ar_type` 才抛 `AttributeError: 'tuple' object has no attribute 'ar_type'`。原始时序：两次 preview（[34,30] +1、[35,29] +1）前 revision `3:0:151`，之后直接变 `3:0:153`，同回合后续 `execute_action(expected_revision="3:0:151")` 得到 `revision_conflict`，实际 `current_revision:"3:0:153"`。v0.3.7 不再调用任何 `game.action_*`：只构造 `SimpleNamespace(ar_type="set_trucks", trucks=...)` 并调用原生 `SetTrucks.check_action(raw_game)`，不触发生成/应用/撤销/补给变更。返回 `read_only:true` 和 `"Nothing was applied"`，revision 不变。原生 `check_action` 是否抛非法由其正常报告；异常也不会再偷偷落盘。**注意：这条修复只改了 `domain.py`，游戏进程热加载即可；但下一段过滤修复在 `bridge.py`，已运行的游戏进程不会重载它，必须重开游戏进程。**
3. **河/路/铁路层 available=false、rivers=[]、桥 to=null（报告 3/4）——属实。** 原 `_native_map_backend` 只在 `view._gamelike/view._game/view` 上找 `is_road_between/is_rail_between/river_type_between/get_traffic_between`；实际这些方法在 `GameProxy.vector_map`（原生 `uoc2.state.proxy.vector_map_read.VectorMapRead`）。所以探测整段跳过，误报 `roads:false, rail:false, rivers:false`、三数组空；`functional_bridges` 能拿到 uvt，但 `_uvt_neighbour` 同样找不到 `vector_map.hexmap.uvt_to_neighbours`，`to` 全为 null。v0.3.7 把 `view.vector_map`/`view._game.vector_map` 列为首选后端。当前真实终局 `bbox=[24,27,39,34]` 实读：**四项全部 true；roads 31、rail 26、rivers 59（minor 58 + major 1）、functional_bridges 13 条；全部 to 非 null（0 个未解析）**，`map_layers` 的 `= / R / ~ / B` 层也相应点亮。`uoc2_get_map(rich=true)` 现同时带顶层 `transport`（同一原生边集，按 bbox 触达过滤；`counts`、`available`、道路/铁路/河流/功能桥数组与 `edge_format`），不再只有基础地形/归属/堡垒。`get_map.rich=true` 仍不返回单位可见性；单位能否进入/过河仍要结合 `uoc2_get_unit_options`/原生规则，但现在能明确读出河种、方向、桥和通路。
4. **`get_strategic_options(kind/group/…)` 与 `get_hq_options(kind…)` 过滤无效（报告 5/6）——属实。** 过滤/分页逻辑本身存在 `domain.py`（纯逻辑测试一直过），但 `bridge/bridge.py` 的 `_dispatch` 分别只调用 `domain.get_strategic_options(app,seat)` 与 `domain.get_hq_options(app,seat,hq_id)`，把 MCP server 已传来的 kind/group/offset/limit 全丢掉。原始响应 `filters` 全是 null即铁证。v0.3.7 `bridge._dispatch` 全量转发。**这项要重启游戏进程（重新注入 bridge.py）才生效**；仅重启/新开 MCP server 载入 domain 不够，因为被调用方丢参。过滤仍只筛 `options`；顶层 `theater_assets/cards_in_hand/enroute_*` 等库存上下文按设计照旧保留（`filters` + `matching_option_count/returned_option_count` 区分范围）。
5. **`supply_network.owned_hubs`、`possible_new_hub_positions` 空（报告 5）——属实，两个独立 bug。** ① `view.get_uv_owner(uv)` 实际返回 NumPy `own.item(uv)` 的整数 phase index（本局盟友0/轴心1），旧代码拿 `str(0) != "allies"` 比较，永远把所有枢纽筛掉；同一 bug 还令 `map_layers.control` 从未输出己方 `+`（全图 controlled hex 都变 `-`）。v0.3.7 用 `_owner_faction`（0/1→turn_seq 的阵营名）与 `_owner_matches_view`（对 viewer_id）统一修正：控制层、notable/`get_map` 的 `owner_faction`、supply_network.owned_hubs、reorg/deploy 候选都恢复。② `view.possible_supply_hub_positions()` 实际返回 `SimpleNamespace(traffic=set, hubs=set, stragglers=set)`，不是可迭代 list；旧代码 `list(...)` 抛 TypeError 被吞成空。v0.3.7 解析：`new_hub_positions=traffic`，`reinforceable_hub_positions=hubs`，并输出 `blocked_by_stragglers`/`position_probe_error`。`deploy_truck` 只从 traffic 生成，`reorg_truck` 用数值 owner 过滤真实己方 hub。
6. **`get_extra_info(logistics).elite_store_deployable` 的 AttributeError（报告 8）——属实，但不是补给数据坏了。** 该场景没有 conference elite store，原生 `Game.conference_elite_store()` 返回 None，proxy 的 `elite_store_deployable` 直接访问 `.deploy_store` 导致 `'NoneType' object has no attribute 'deploy_store'`。v0.3.7 将它识别为“此战局无精英补员库”：`elite_store_deployable:null`、`elite_store_available:false`、`elite_store_note` 说明；不再写 errors。其他真正异常仍进 errors。当前终局 `include:["logistics"]` 实读无 errors，available_trucks=4，elite_available=false。
7. **同一时刻两个 `get_unit` 报 `not_your_turn/handoff`，紧接着 status 又 agent_turn（报告 8）——属实，是原生动画收尾的瞬时窗口，不是真交接。** 遥测 call 512/513 两个 supply_emergency 均 ok 且 animation_completed true；约 9 秒后 call514/515 各约27ms 返回 `phase:"handoff", active_faction:"allies"`，1 秒后 status 为 `agent_turn`，重读成功；bridge.log 同秒记录 `domain rejected method=get_unit code=not_your_turn: The native hotseat handoff is on screen`。原生世界控制器短暂尚未恢复 `state="active.phasing"`，而 `get_status` 把所有非 active.phasing 归成 handoff；提示语让 AI 误以为真实热座交接。v0.3.7 在 MCP server 的 `_rpc_game` 只对只读方法与 `not_your_turn/handoff(or agent_animating)/active_faction==own seat` 这一精确组合做有界等待：查 `status`，只有确认 agent_turn/agent_deployment/finished 才重试原调用（10×0.15s）。真实 handoff 的 status 仍 handoff，最终返回原错误；execute_action/end_turn 从不重试；人类回合也绝不绕过。error.details 另保留 `ui_state/animating/modal_open` 供诊断。
8. **后三次空袭 `target_name:null`、其中两次 outcome 全0且 changed_units=[]（报告 9）——两部分都属实，但含义不同。** (a) `target_name` 是纯 MCP 提取 bug：`semantic_events` 只从 `changed_units` 找名称，空变化就 null；实际目标仍可见且 ID 有效。v0.3.7 在 `_execute_and_summarise` 用动作前的 `before_names` 解析 target，结果顶层新增 `target_name/target/observed_effect/outcome_note`，即使变化为空也保留名称。(b) outcome 来自原生 `AirAttack.check_action -> air_attacks_run -> _Air.run`：按天气/地形/工事/经验修正后的 `get_odds` 加 `randrange(6)` 查游戏 table，合法空袭完全可能全零；MCP 只是原样复制 action_record，并非取错字段。真实 turn8 原始链：第一次打 SS12（225）`7→6步, suppressed 0→1`，changed_units 有值且 name 正确；随后再打225 native record 报 suppressed=1 但 before/after 与紧随的 list_units 都仍是 6步/1压制（**native_nonzero 但未观察到状态变化**）；再打第2装甲师227、SS第2装甲师229 的 native outcome 全零且状态未变；这些调用都换了 revision/消耗架次。v0.3.7 target 字段并排给 `before/after/still_visible_after/observed_state_change/native_outcome/native_outcome_nonzero/effect_consistency/weather_at_target/attempt_recorded`。`observed_effect=false` 只表示没观察到可见单位/HQ状态变化；`native_outcome_nonzero=true` 且 `observed_state_change=false` 会被明确标为不一致，不再把“suppressed=1”写成必然生效。若全零则 summary 写“native outcome was all zero…合法空袭可能无效果”，不再称有效命中。

**v0.3.7 验证边界**：当前已结束战局实读验证了 3/4（全部 transport 可用、边邻格解析、地图 rich transport）、数字归属/控制层、elite无库无errors；过滤修复的原生 `.pyc` 入口、桥接派发、server 参数路由、enroute/预览/空袭报告均有模拟回归。enroute 的占格筛选与 set_trucks 无副作用无法在 finished 局执行实际动作，分别用该局原始错误/修订号 + 下一局待复验说明，不夸称已实机跑通；真正原生 `SetTrucks.check_action` 在有无副作用方面按字节码核对为只读。测试/ruff结果见下。

### 扩展信息读取（只读）

`uoc2_get_extra_info` 的 `include` 可选 `map`、`overlays`、`logistics`、`topbar`、`rewards`、`hq_upgrades`、`history`，用来补齐人类游戏界面上能看到的信息：

- `map`：调用可见 `get_visible_supply_hubs()`、己方 `get_visible_supply_sources(view.phase)`、对手公开 `get_enemy_visible_supply_sources()`（键 `visible_enemy_supply_sources`）、`get_all_bridges()`、`get_functional_bridges_uvts()`、`get_airports_data()`、`get_intel_markers()`、`get_ct_supply_hubs_out_of_supply()`、`get_rivers_and_bridges()`；河桥几何原始可能很大，超过 160 条会标明 `truncated` 并保留前 160 条。`intel_markers` 与态势共用公开字段白名单，不回传 `hq_id`。`uoc2_get_map(rich=true)` 另并入每格原始字段和顶层 `transport`；tile 保留数字 `owner` 并解码 `owner_faction`。
- `overlays`：`weather.cells` 来自原生 `get_weather_data()`（未列出的格为干燥，符合天气视图“干燥不画图标”）；`movement` 用原生 `get_movement_view_data()` 给出逐格 `zoc`、`min_3`、`is_empty` 以及三组 UV 列表；`own_supply_view` / `enemy_supply_view` 是原生 `get_supply_values(True/False)` 的 JSON 化结果（`hex_icons`、`uvs`、`uvs_selected`、`out_of_supply`、`out_of_supply_units`、`out_of_supply_hqs`、`supply_sources`、`cities`、`bridges`、`possible_hub_positions`、`impossible_hub_positions`）。
- `logistics`：当前可用卡车 `available_trucks`、`trucks_now_and_next_three_turns`（原生 `get_available_trucks_list(view.phase)`：现在、下一回合、两回合后、三回合后）、`elite_store_deployable()` 及可补单位真实选项。v0.3.7：场景没有精英补员库时返回 `elite_store_deployable:null`、`elite_store_available:false`、`elite_store_note`，不计入 `errors`；有库时保持原值并 `elite_store_available:true`。
- `topbar`：`theater_supply_percent`（原生 `get_supply_value()`）、`trucks_now_and_next_three_turns`、`prestige`、回合/总回合。已同时放入 `turn_digest.topbar`。
- `rewards`：`get_pending_cards()` 的卡型、单位 ID，并尝试用 `get_card_type()` 解析称号。
- `hq_upgrades`：`hq_upgrades_pending()` 与每个 HQ 的 `get_next_hq_upgrade(hq_id)` 候选。
- `history`：通过原生 `HistoryProxy` 按 turn/phase 读取动作史。对局中只给本 seat 的动作，对手只留 `ordinal/redacted`；**v0.4.0 起 live own 记录的 `retreat_route` 也 fail-closed**（置 null 并标 `retreat_route_redacted:true`/`retreat_route_visibility:"live_history_fail_closed"`，因为当前 FOW 不能代表历史当刻；即时 execute 回执则用原生同语义可见前缀，且 v0.5.1 起不带隐藏步数）。`phase:"finished"` 后自动双方全量回放，原 `retreat_route` 等字段不裁剪；每个记录仍有 `ordinal/turn/phase/visibility` 与规范化坐标数组。

各子查询失败会写入 `errors`，不会让整次只读调用失败；遥测在 v0.3.2 起也记录 `included` 与 `error_keys`（但成功返回体中的错误详情仍只在 MCP 响应里，不写遥测）。**该工具全部只读。** 可执行候选由 `uoc2_get_strategic_options` 给出，并通过 `preview_action` / `execute_action` / `execute_plan` 执行。原生武器/单位详细页的字段名称以当前游戏版本的实际对象为准；旧文档中的“这些仍需要不受支持的原生 UI”已删除。`uoc2_get_extra_info(include=["history"])` 只反映原生 HistoryProxy 能访问的历史；在剧本第一回合，它没有 previous turn，因此只列当前回合的动作。

- `debrief`：仅当 `view.is_game_finished()` 为真时调用原生 `GameProxy.debrief_info()`；逐项读 `standalone、campaign_name、player_faction、win、victory_level、scenario_score、scenario_prestige、scenario_supply、enemy_kia、enemy_prisoners、milestones、losses_nationality、losses_equipment`。这是 `GameWorldCtrl._show_end_game_dialog()` 使用的同一数据源，但 MCP 不打开/操作原生模态框。未结束返回 `available:false`，不调用；缺少某字段写 `field_errors`。终局时 `turn_brief` 也同样附带 `final_result`、`total_score` 与 `scores`，`turn_digest` 同样带终局战报。

### 终局只读与安全边界

`uoc2_status` 的 `phase:"finished"` 来自原生 `is_game_finished()`；`agent_deployment` 来自 `is_in_deployment_phase()`，二者 `can_act:false` 但 `can_read:true`。旧版把“不是你的行动回合”当成统一拒绝条件，因此终局连只读工具都报 `not_your_turn`，已修复；v0.4.0 同样允许自己的准备阶段只读（`allow_finished=True` 的纯读路径），动作枚举/执行仍拒绝并给 `deployment_unsupported`。`human_turn/handoff/human_deployment` 在读取任何棋盘细节前拒绝。只读白名单是 `turn_digest/turn_brief/list_units/get_unit/list_hqs/get_map/get_situation/get_extra_info`；`get_events` 从本桥接事件账本读。`get_unit_options/unit_guidance/get_hq_options/get_strategic_options/preview_action/execute_action/execute_plan/end_turn` 要求真正可行动，不在终局或准备阶段生成/执行。视图始终是固定 seat 的 `visibility="faction"` 代理。

### 大选项的过滤与分页

`uoc2_get_strategic_options` 与 `uoc2_get_hq_options` 可传 `group/kind` 精确筛选、`offset>=0`、`limit 1–500`，`filters/has_more/next_offset` 回显和续页；`next_offset` 原样回传，不要手算。`option_count`/`returned_option_count` 是本页行数，`matching_option_count` 是过滤后总数；`total_option_count` 无筛选时为全部行数，有 `kind/group` 筛选时等于匹配总数。战略响应现在明确区分 `option_counts_by_group` 与 `option_counts_by_kind`，`option_counts` 是纯分组计数（v0.4.0 修正了 `undo/security_unit` 同名重计）；HQ 响应新增 `query_errors/option_status/empty_reason`。只过滤 `options`，顶层库存/上下文数组完整保留。**v0.3.7 修复的桥接参数转发仍在游戏进程的 `bridge.py` 中；v0.4.0 又修改了缓存作用域，下一局前必须完全重开游戏。**

## 结构化对局测量日志

每个 MCP 服务进程默认在 `observations/<run_id>/` 写三类本地文件（可用 `--no-observe` 关闭）：

- `meta.json`：run ID、服务 PID、开始时间、版本、座位、隐私说明。
- `calls.jsonl`：每次工具调用的 UTC 时间、工具名、游戏参数、成功/错误码、耗时、返回字节数、从结果里观察到的战局版本/阶段，以及动作/计划的紧凑摘要。**不记录**提示词、模型推理、原始完整返回体或桥接令牌。
- `turns.jsonl`：`game_turn_start` / `game_turn_end` 边界、回合、版本、事件游标；agent 回合结束写明 `agent_end_turn`，以及该游戏回合的工具调用次数和返回字节。
- `calls.jsonl` 的 `result_summary` 对 `uoc2_get_events` 记 `cursor/event_ids/has_more/next_since_event_id`；对 `uoc2_get_extra_info` 记 `included/error_keys`，这样“整个调用成功但有子查询失败”和“整个调用失败”可区分。仍不记录原始大响应体。

这份记录提供 MCP 侧事实。要得到**真实模型 token**，之后还要与 DSH 自己的会话日志按时间和工具调用对齐：DSH 的每条模型回复事件记录 provider usage（输入、输出、缓存命中、推理等），而 MCP 看不到这些。只玩半局也可以：没有出现 `game_turn_end` 的最后一个回合会按“进行中”解释。

给一次测量对局的最小操作：

1. 确认这里没有别的自动化在操作游戏；**新开一个对话**，正常让 agent 用 `uoc2` 工具陪你玩，可以只玩几个回合，不需要打完整局。
2. 回来后告诉我在哪个时间结束，或在会话列表里指出那一局；我读取新 run 的测量记录与对应 DSH 会话的 usage，再一起生成报告。你不需要手工抄 token 或整理日志。

## 安全与热座公平性

- `--seat` 固定后，桥接为 agent 创建独立的 `GameProxy(viewer_id=<seat 的回合顺序>, visibility="faction", has_ui=False)`，不使用随热座轮换的原生 UI proxy。它只读取游戏自己的可见性过滤结果。
- 不是 agent 的回合时，领域层在任何单位/目标序列化之前拒绝请求。不是把人类回合的数据取出来再删掉。
- 动作写入只走当前原生 UI proxy 的 `GameCtrl.play_game_action`，且要求当前是 `active.phasing`、没有模态框、行动方正是 agent 的 `seat`。
- 桥接只在 `127.0.0.1` 的临时端口监听，用会话文件中的随机令牌认证；MCP 只暴露白名单领域工具，**没有**原始 `eval`、任意文件、读档、切座位或切上帝视角的工具。
- 这套过滤只约束通过本 MCP 发起的访问。若同一个 agent 还有任意文件系统、PowerShell、控制台或内存读取工具，它可能绕过 MCP 读游戏文件或注入自己的代码；要严格执行热座隔离，请只给它 MCP 游戏工具。人和 agent 共用一块屏幕时，物理偷看同样不在软件能防的范围内。

## 已实现范围与验证

已通过真实游戏（卡塞林独立场景，Kasserine）验证：

- 用便携 Python + MCP stdio 完成 `initialize`、`tools/list`、`tools/call`，缺失游戏时自动启动并附加。
- 通过 MCP 读取状态、简报、单位、HQ、选项和 bbox 地图；从游戏返回的移动选项里避开占格错误，并实际执行移动。
- 通过 MCP 执行战斗、HQ 压制（早期桥接实测）、`recon_in_force`、`reorg`、`transfer`、`deploy`、`no_retreat`、`hq_move`；动作后的游戏界面/指挥点/单位位置同步变化。
- `uoc2_end_turn` 启动原生退回合，出现“同盟国回合”热座交接；agent 的 MCP 工具在交接和人类回合都被拒绝读取。
- 人类点原生“继续”、打完自己的回合并再交接后，agent 视图自动回到自己的新回合；`uoc2_wait_for_turn` 在一次调用内等到了该变化。
- 过期 `expected_revision` 被拒绝且不改战局；重复的成功执行返回幂等结果；重复 `uoc2_end_turn` 不重新启动协程。
- **v0.2 语义层真实对局验证**：`turn_digest`、`unit_guidance`（目标 BFS 排序）、正常 `execute_action`、两步 `execute_plan` 全部成功。计划遇到战斗会按守卫提前停止；用同一 `plan_key` 重试只重放缓存、不重复执行。
- **v0.2 事件与记忆**：每次动作生成玩家语言语义事件，`get_events(since_event_id)` 只返回增量；战斗导致的“被压制可用步数下降”已修正为不误判成永久步损。
- **v0.2 同状态基准**（卡塞林第 1 回合，11 个可行动单位、2 个 HQ）：回合定向的返回字节 **2,354→1,345（−42.9%）**，调用 2→1；焦点单位决策支持 **5,348→1,899 B（−64.5%）**；检查全部单位 **46,382→16,977 B（−63.4%）**。相关测量脚本与原始快照属于开发资料，不随发行包分发。
- **v0.3 战略能力**：卡塞林实战通过 MCP 执行 `air_attack`（空袭使敌单位被压制并扣步数）和 `long_range_recon`；在隔离测试存档中用游戏自己的 `Campaign.add_card` 放入测试牌后，实际执行 `play_card`（空袭卡→战区资产次数增加）、`card_sabotage`（破坏补给枢纽）、`card_elite_store`、`power_hq`（HQ 指挥点回满）、`recoup_card`、`change_card_position`。其余动作按游戏 UI 的真实查询/分发源码逐类映射，并由纯逻辑测试覆盖；没有把它们说成全都已在原生战役里实测。
- **v0.3.0 实战缺陷修复（霸王行动第 1 回合）**：`lci` 登陆艇的四个目标格均有敌军（包括被完全压制的守军）时，旧逻辑错误地返回 `naval_landing`，实际会被游戏以 `Position is not empty!` 拒绝，且从未生成 `naval_assault`。已按占格和 `NavalAssault` 的兵种/虚弱/经验规则改正；当前回合在 `1:0:5` 的修正后查询得到 4 个 `naval_assault`、0 个错误的 `naval_landing`，对 `unit_id=239,target_id=559` 的只读预览已通过游戏 `naval_assault_odds` 并返回预测（测试未替玩家执行这次攻击或结束回合）。
- **v0.3.0 实战缺陷修复（霸王行动第 2 回合舰炮目标）**：`naval_bombardment` 曾把 `get_air_attackable_units('naval_bombardment')` 的宽泛可见敌军列表并入射程名单，导致 `target_id=228` 被列为合法却遭游戏 `Enemy unit is not in naval bombardment range!` 拒绝。现只使用射程感知的原生 `get_naval_bombardment_units()`。修正后在 `2:0:66`（舰炮次数仍显示剩 4）查询不再给出射程外目标；此回合该资产当前结果为 0 个合法目标。这条失败在校验阶段停止，没有进入动画回放。
- **v0.3.0 能力缺口修复（待入场总部无法部署）**：HQ 列表原来只读 `get_visible_hqs()`，未公开游戏自己的 `enroute_hqs_all_turns(True)`/`enroute_hq_positions()`；结果盟军第 2 回合 21、22 号总部仍在待入场区，`list_hqs` 返回 0，`get_hq_options` 返回 `hq_not_found`，AI 无法下 `enroute_hq`。现已把待入场 HQ/单位及其 `delay/deployable_now/positions` 放进 `turn_digest`、`list_hqs`、`get_hq_options` 和 `get_strategic_options`，动作统一为 `enroute_hq(hq_id,to)` / `enroute_unit(unit_id,to)`，走原生 `action_enroute_hq`/`action_enroute_unit`。本项有模拟视图逻辑测试；写报告时人类正在德军回合，**真实数据列举与部署动作尚待回到盟军回合确认**。
- **v0.3.0 实机确认（待入场总部部署）**：2026-12-16 19:51:06–08，霸王行动第 1 回合，真实通过 MCP 执行 `enroute_hq(hq_id=22,to=[28,28])` 与 `enroute_hq(hq_id=21,to=[35,29])`，均成功使总部入场；AI 随后成功查到了 21、22 号总部的常规 HQ 选项。待入场 HQ 修复已从“仅单测”升级为实机确认。待入场单位（`enroute_unit`）仍未逐项实机验证。
- **v0.3.0 指令补齐**：`uoc2_get_strategic_options` 新增 `deploy_truck`、`reorg_truck`、`elite_store_deploy_to_unit`、`hq_upgrade`、`add_pending_card` 的可执行选项；统一走 `preview/execute/execute_plan`、重验、语义事件和原生动画。当前有模拟视图测试，**尚未在真实战局里逐项执行验证**。
- **v0.3.1 信息与指令对齐（2026-12-16 实机只读/回归）**：在仍可操作的霸王行动第 1 回合（`west_overlord.usg`）实测：`turn_digest`/`strategic_options` 返回 6 个敌方待入场单位；`overlays` 返回 17 个泥地格、ZOC/min_3 列表及双方补给视图（敌方视图 74 个 rail 图标、201 个 uvs、15 个断供格）；`topbar` 返回战区补给 50%、`[5,0,0,0]` 卡车预报、声望 100；`get_unit` 返回弱化/行动点/装备/损失队列等明细；`turn_brief` 返回目标 `model`、`reward`、得分与说明。HQ 新字段的名称和取值形状用原生 HQ 对象实际属性核对，但该回合己方 HQ 仍在场外，完整 `get_hq_options` 输出尚有模拟单测、未在本存档实机逐项显示。
- **v0.3.1 实机确认（撤销）**：在第 1 回合用真实可撤销移动 `556: [30,29]→[31,28]` 后，`get_strategic_options().undo_available=true`，`preview_action({"kind":"undo"})` 合法，`execute_action({"kind":"undo"})` 经原生 `slot_undo` 成功把单位、移动力和 revision 从 `1:0:2` 恢复到 `1:0:1`。另一个会改变归属的移动原生不允许撤销，接口也如实不提供 undo。
- **v0.3.1 实机确认（原生历史与补给干跑）**：移动后 `get_extra_info(include=["history"])` 经原生 HistoryProxy 返回带 turn/phase 的自身动作记录（路线为整数坐标），undo 后归零；对手记录严格脱敏。`preview_action(kind="set_trucks")` 在游戏进程里调用原生 `SetTrucks.check_action`：非法位置/不拥有位置由原生返回 `ActionNotPossibleError`；由于当前存档没有己方枢纽或可新建位置，**合法的 `set_trucks` 原子执行仍未实机走通**，只有单测与原生 dry-run 报错验证。
- **v0.3.2 首局整局遥测复查（2026-12-16，霸王行动，`observations/20261216-211152-27408-86a63c`）**：截至 `call_id=595` 的整局记录为 595 次 MCP 调用、11 个 agent 回合记录、565 次成功/30 次错误（复查期间同一 MCP 进程又追加了 6 条只读 `status` 探测，文件现为 601 行；不计入整局统计）。确认的接口摩擦：11 次响应超过 10 KB、最大 42,921 B；`event_id=101` 在第 4 回合第一次执行的响应中确实出现，但整局末尾从 0 分页第一页返回 1–100 后，第二次请求用了 `since_event_id=101`，因边界排除而跳过 101（不是账本丢失或生成缺口）；终局 `status.phase=finished` 后，`turn_digest/turn_brief/get_extra_info` 被旧门禁错误以 `not_your_turn` 拒绝；部分战斗预计与实际随机结算不同；30 次错误中大部分是模型提交已不合法动作（规则拒绝，不是接口失效），2 次 `ActionNotPossibleError` 也是原生规则拒绝。旧版遥测只记紧凑摘要，无法从该 run 反查 `get_extra_info` 曾出现的具体子查询错误文本；v0.3.2 起记录 `error_keys` 供后续定位。
- **v0.3.2 修复验证**：分页测试复现 `1..100 → next_since_event_id=100 → 101..200` 全量无缺；终局只读/人类回合隐私/动作仍被拒绝、最终战报字段映射、HQ 与战略选项的 kind/group/offset/limit 均有模拟回归。另在游戏进程内临时做只读反射，核对了原生 `GameProxy.debrief_info/get_scenario_score/get_score*` 与 `DebriefInfo` 的实际字节码/字段，确认 `final_result` 数据源存在；诊断代码和临时文件已移除。**但游戏已回到主菜单、最终局面未再实机载入，因此 v0.3.2 的新增终局输出、选项过滤实机响应未在真实终局对象上直接观察**，只在模拟对象与原生类形状核对层面验证。没有改动游戏原始数据或存档；测试后游戏仍在主菜单，未保存/覆盖新战局。
- **v0.3.3 回合感知与文本态势**：`end_turn` 时只在内存保存固定座位的可见快照；下回合 `turn_digest.since_last_turn` 做双快照差异，报告可见敌军的移动/状态变化/新接触/失去接触、己方变化、HQ 与目标变化，并显式标注隐藏行动不可推断。新增只读 `uoc2_get_situation`（v0.3.3 时第 20 个工具；v0.5.0 新增 action detail 后共 21 个）：三层等宽文本图 + notable hex 结构化兵力/HQ/目标/工事，可选 bbox。它只使用 `GameProxy(visibility="faction")` 的可见对象，不读历史里的脱敏对手明细、不做猜测。
- **v0.3.3 验证边界**：本版由纯逻辑/协议测试覆盖（含隐藏/KIA 单位不序列化、敌军消失只给 last_known、基线重复读取不消费、bbox 切片与已结束只读）；当前游戏停在主菜单、没有重载最终或进行中局面，**新增快照采集、真实 `turn_digest.since_last_turn` 和 `uoc2_get_situation` 的原生终局/实战输出尚未实机验证**。内存基线在桥接/游戏重启或热重载后不可用是预期行为。按用户决定，本轮不修改电脑控制/截屏权限、不实现屏幕旁路拦截。
- **v0.3.4 路网/河桥补全**：响应用户复查，初版 `uoc2_get_situation` 未画道路确实不够。`_collect_transport` 现在从原生底层的 `is_road_between`/`is_rail_between`/`get_traffic_between`（交通替代码）、`river_type_between`/`is_river_between`、HexMap 的 `uvt_to_neighbours` 与 `get_functional_bridges_uvts` 读取边，新增 `roads/rail/rivers/bridges` 四层触及标记及 `transport` 的 from/to/direction/kind 明细。没有用静态地图猜路；某项原生探测不可用时 `transport.available` 标 false。新增纯逻辑测试用可控原生接口形状覆盖公路/铁路/主次河流/桥、bbox、以及仅有 `get_traffic_between` 的降级路径。
- **v0.3.5 UI 信息对齐**：按上轮审查优先级补齐 `uoc2_get_situation`：① `map_layers` 增加全图 `forts/weather/facilities` 三层并输出全图 `forts[]/weather[]`、可见枢纽/补给源/机场/情报设施；② `notable_hexes` 的单位改用完整 `_unit_summary(detail=True)`（攻防、移动、经验、行动点、装备、专家、损失、扩展机动等）并加 `status_flags`，己方 HQ 用完整 `_hq_summary`；③ 目标改用完整 `_objective_summary`；`ui_messages` 经 `GameWorldCtrl.msg_ctrl.messages` 暴露当前仍显示的原生左下角通知（瞬时队列，不保留过期消息）；④ 新增可选 `overlays:["movement","supply"]`，显式请求时才附带全图 ZOC/Min-3/known-empty 与双方补给视图，子项错误独立收集。新增测试覆盖全图堡垒/天气/设施、消息文本/metadata、完整筹码/目标、覆盖层开关和路由参数。
- **v0.3.6 终局全局回放实测（2026-12-17，霸王行动已结束，`phase:"finished"`，turn 11）**：原生 `HistoryProxy._ar_list` 原先把对手行保留完整，是 MCP 自己脱敏。修复后同一 `uoc2_get_extra_info(include=["history"])` 在当前真实终局返回 `mode:"postgame_full_replay"`、`fog_redacted:false`、`complete:true`、`source:"native_history_proxy"`：602 条非边界玩家行动、21 个 turn/phase 组、覆盖 turn 1–11、`actor_faction` 统计 allies 222 / axis 380、`visibility` 602 条全是 `postgame_full`、`redacted` 标记 0 条。首条为 turn 1 的 `long_range_recon`，末条为 turn 11 allies 的 `combat`（ordinal 642）；轴心国的 `move` 记录带完整整数 route（ordinal 34），轴心国 `combat` 带 att_id/dfe_id/压制/推进与溃退路线（ordinal 127），证明不是仅取消外壳标记。桥接直接响应约 443 KB，经游戏主线程用时约 1.0 秒；另起真实 MCP stdio 子进程确认 server 版本 0.3.6，调用同一工具成功解析出完整 payload。分页也在同一真实终局走通：`history_actor=allies, history_limit=50` 翻 5 页取全 222 条，axis 翻 8 页取全 380 条，两方并集恰好 602 条、无重复无遗漏，每页 groups 的 record_count 之和等于该页 returned；`history_turn=11, history_limit=3` 命中 8 条 allies、第一页3条且 `has_more:true,next_offset:3`，非法 `history_limit=600` 返回 `invalid_arguments`。分页、筛选、非法参数、live 不改变脱敏另有 server 纯逻辑测试。当前已重载新 server 的客户端可传 `history_limit:50` 分页；旧活跃进程不重启也可用原调用一次取全量。
- **v0.3.7 对局反馈实测（2026-12-18，同一 finished 霸王行动）**：① 从该局 session 原始返回确认 turn2 `unit_id=3→[28,28]` 被列为 enroute_unit 时原格仍由213占据，execute返回 `ActionNotPossibleError: Position (28, 28) is not empty!`，移动213后同部署成功；② preview set_trucks原始返回确为 tuple/ar_type AttributeError，且前两次 preview 让revision151→153，之后 expected151 正式 execute 得 revision_conflict current153；③ 当前终局读 `get_situation(bbox=[24,27,39,34])`：transport四项available true，roads/rail/rivers/bridges=31/26/59/13，全部to非null，rivers minor58+major1，layers有 `= R ~ B`；④ `get_map(bbox=[34,30,35,30],rich=true)` 实读tiles含 `owner:1,owner_faction:"axis"`，顶层transport四项true，counts roads/rail/rivers/bridges=1/1/0/1且road `[34,30]→[35,29]`桥to非null；⑤ `get_extra_info(include=["logistics"])` 实读无errors，`elite_store_deployable:null, elite_store_available:false`及说明；⑥ turn8原始空袭记录证明225首次确有7→6/0→1，第二击native suppressed1但前后及随后list_units均6/1，227、229全零且状态未变，target_name null来自changed_units为空；⑦ 原始call514/515瞬时handoff与516 status agent_turn的时序确认。原生动作类bytecode与新增117项单测/ruff用于验证修复；finished局不能重做deploy/set_trucks动作，下一局应复查③④⑤读结果和①/②/⑧实际动作；游戏进程需重启加载新bridge.py过滤转发。

**尚未覆盖或有意未暴露：**

- 部署阶段 UI 的完整操作（`phase: agent_deployment` 会拒绝普通动作）；当前支持的是普通回合中游戏 HQ 接口允许的部署/补员 `deploy` 动作。
- 尚未在真实战役进程中逐一走通所有卡牌效果和全部战区资产；v0.3 的映射来自游戏自己的查询/动作分发实现，已实测范围见上。`truck`、`espionage`、`arty_prep`、各空降/两栖战术牌、其他海空/空投资产、预制登陆艇和伞兵飞机、`security_unit` 等还需要在含对应要素的剧本里逐项回归。若某类行动在该剧本没有合法目标，接口不会凭空生成选项。
- `deploy_truck/reorg_truck/elite_store_deploy_to_unit/hq_upgrade/add_pending_card` 仍待真实战局逐项回归；`set_trucks` 的合法整批执行也仍待一个拥有己方补给枢纽/可新建位置的存档验证（原生 dry-run 非法路径已实测）。`hq_reorg` 仍属于原生内部/自动动作，未暴露为单独 MCP 指令，不能用 `hq_move` 或 `reorg` 代替。
- **v0.3.1 的边界**：`overlays`/单位与目标详情/撤销/原生历史已做了上述实机只读或动作验证；HQ 详情新字段是按原生 HQ 对象实际属性核对并模拟单测；战斗 `native_details` 是按原生 `_Combat` 对象字段映射并用构造对象单测，当前验证回合没有可执行攻击，**尚未实机触发一次战斗面板明细**；历史跨回合分支由原生 HistoryProxy 提供，本存档是第 1 回合，只实测了当前回合记录。原审计把 `super_transfer/kampfgruppe/oversupply/set_piece_with_engineers` 当成四个独立 action 是误报：它们是原生基础动作的 HQ 标志/别名，不是缺失的 action class；现通过 `action_flags` 与选项 `action_variant` 显式展示。
- **v0.3.2 的边界**：整局遥测仍是紧凑摘要（无原始完整响应），所以“部分预测偏离实际”只能确认存在且原理与随机结算一致，无法逐次量化校准；不修改原生公式。终局只读/新 `debrief` 输出、选项过滤的真实终局响应需等一局结束后或载入终局存档回归；当前用纯逻辑测试和原生类 API 形状核对。事件分页修复通过旧 run 的精确参数/事件 ID 序列和单测复现，不改写旧遥测。
- **v0.3.4 的边界**：`since_last_turn` 是两次固定座位可见快照的状态差异，不是权威动作日志；它不能知道视野外行动，也不能把己方损失唯一归因于某次交战。`uoc2_get_situation` 的地形符号是从原生 `terrain_name` 归一出的文本近似；v0.3.4 起道路/铁路/河流/功能桥已是原生数据，但仍不是地图贴图/每个 UI 图标的复刻，图层是触及标记、精确边在 `transport`；精确原始 tile/overlay 仍用原有只读工具。新增交通层的方法名和读取逻辑按已反射的原生类核对，当前主菜单未重载战局，仍待下一局或可交互载入时实测。未改动通用电脑控制工具或权限，也未新增任何 MCP 之外的拦截。
- **v0.3.5 的边界**：v0.3.5 新增字段由模拟原生对象测试与 `.pyc`/原生方法名核对覆盖，但当前主菜单没有载入战局，**尚未在真实战局实机读取**；尤其 `get_airports_data()`/`get_all_forts()` 的实际结构、`ui_messages` 实际 kwargs 文本和原生 MessageCtrl 可见队列仍需下一局回归。`ui_messages` 仅此屏此刻可见队列，不保留过期提示，不等价于永久战报；`facilities` 的机场图块是从返回结构提取的 uv，若不匹配实际结构只会少标层、原始 `facilities.airports` 仍在。天气/工事符号是文本编码而非原 UI 美术；`overlays` 默认不返回全表，需显式请求。未改动 CUA 权限或屏幕拦截。
- **v0.3.6 的边界**：全量解禁只在原生 `view.is_game_finished()` 为真时启用；进行中/交接/人类回合仍严格脱敏，不改变固定座位视图。它是只读数据时间线，不是可视化播放器或可分支的存档重建；`groups` 只反映原生 HistoryProxy 的玩家行动行，回合边界不含在 `records` 中。分页是 MCP server 的展示层功能，需新会话或重载 server 才出现在 schema；活跃旧进程的 `include:["history"]` 仍会得到全量数据。未改动游戏原始数据、存档或 CUA 权限。
- v0.6.0 支持 AI 回合实时观战，操作方法和验证范围见上方“AI 回合实时观战”小节。
- 完整部署阶段仍不支持（这是下一优先级，不属于本轮清单）；战役之间的会议、完整战役流程、编辑器、多人联机、读档/存档控制、原生 undo 栈之外的任意回滚和结束后重开仍不支持。
- 其余 HQ 行动类型已实现动态枚举和同一执行分发，但测试剧本的一个回合不可能同时出现所有类型；不同剧本下的每个特殊行动仍需逐个回归。
- 不同 DSH 客户端版本可能对 MCP 结构化结果展示不同；当前桌面版 DSH 的真实工具调用已验证。切换 `--seat` 后需要重载/重装 bundle 才能改变 agent 座位。

## 故障排查

- 日志：`logs/mcp.log`、`logs/bridge.log`、`native/native.log`、`logs/game-stderr.log`。
- `game_not_running`：启动游戏，或使用带 `--auto-launch` 的服务配置 / 调用 `uoc2_launch_game`。
- `bridge_injection_failed` 或 `bridge_not_ready`：完全关闭 `uoc2.exe` 后重新让 MCP 启动。检查是否有安全软件阻止本地进程加载 `MCP\native\bridge.dll`。
- `bridge_version_mismatch`：游戏里仍是旧桥接。**先完全关掉游戏窗口**（仅关 MCP 会话不够，游戏进程仍保留 DLL），再从 MCP 重新启动。
- 注入/桥接启动失败后，可只读检查 `logs/game-stderr.log` 里的 Python traceback；需要重建 DLL 时运行 `native/build.ps1`（需要这台机器已有的 MSVC x64 工具链）。
- 卡在 `handoff`：这是游戏原生交接窗口在等**人**点击“继续”，不是 MCP 卡死；不要让人以外的自动化点掉它。
- 游戏更新可能改变内部类/方法，使其与固定编译的桥接不兼容。先关闭游戏，重建 `bridge.dll` 并运行测试；若双方函数签名变化，需要更新 `bridge/domain.py`。

卸载：先关闭游戏，再删除整个 `MCP` 文件夹；同时删除你在 DSH 或其他 MCP 客户端里注册的条目（如果装过）。项目不会改游戏的原始数据包或脚本；游戏运行时照常写自己的存档、设置和日志到 `%LOCALAPPDATA%\.uoc2`，这是游戏本身的行为。

## 测试

```powershell
cd "<MCP_DIR>"
.\.runtime\python3146\python.exe .\tests\test_domain_helpers.py -v
.\.runtime\python3146\python.exe .\tests\test_parity_fixes.py -v
.\.runtime\python3146\python.exe .\tests\test_interaction_fixes.py -v
.\.runtime\python3146\python.exe .\tests\test_turn_awareness.py -v
.\.runtime\python3146\python.exe .\tests\test_strategic_domain.py -v
.\.runtime\python3146\python.exe .\tests\test_planner.py -v
.\.runtime\python3146\python.exe .\tests\test_telemetry.py -v
.\.runtime\python3146\python.exe .\tests\test_protocol.py -v
.\.runtime\python3146\python.exe .\tests\test_review_v040.py -v
.\.runtime\python3146\python.exe .\tests\test_v050.py -v
.\.runtime\python3146\python.exe .\tests\test_v051.py -v
.\.runtime\python3146\python.exe .\tests\test_v052.py -v
.\.runtime\python3146\python.exe .\tests\test_v053.py -v
.\.runtime\python3146\python.exe .\tests\test_v054.py -v
.\.runtime\python3146\python.exe .\tests\test_v055.py -v
```

完整离线回归包括实时观战、AI 玩家提醒和历次版本测试。运行以下命令可一次检查全部用例及代码规范。

```powershell
.\.runtime\python3146\python.exe -B -m unittest discover -s tests -q
ruff check bridge uoc2_mcp tests
```

连接真实游戏的手工烟雾测试（需要已在跑一个轮随 agent 的测试局，会改测试局状态）：

```powershell
.\.runtime\python3146\python.exe .\tools\mcp_smoke.py --call uoc2_status --data-only
.\.runtime\python3146\python.exe .\tools\mcp_smoke.py --list-tools --call uoc2_turn_brief --data-only
```

开发时使用的原生窗口点击辅助脚本以及原始基准快照不随发行包分发，也不属于 MCP 运行路径。

# 上层语义契约（v0.6.0）

MCP 是传输层。本文档定义它上面“玩家意图层”的最小契约；游戏自己的规则与
`GameProxy` 仍是唯一真实来源。下层工具继续保留，用于查全量细节；默认的 agent
对局流程改用本层。

## 1. 三层边界

1. **规则事实层（游戏已有）**：`GameProxy`、可见性、合法动作校验、预测数据。
2. **语义层（本项目的 `bridge/domain.py` 与 MCP 的规划器）**：
   - 把内部记录变成玩家能理解的状态、选项、预测和变化；
   - 做有限的排序、提示、停止条件和事件记忆；
   - 不另写战斗、补给、移动规则，不替玩家选定战略目标。
3. **对话层（LLM / 客户端）**：理解人的目标、权衡取舍、解释行动、选择下一步。

排序和“值得先看”的提示只是**注意力启发式**，不是最优策略，也不改变游戏结果。

## 2. 对局摘要：`uoc2_turn_digest`

替代“先读完整状态，再决定查谁”的宽表。agent 回合返回当前态势；整局结束后
仍返回只读终局摘要（`phase: "finished"`、`can_act: false`、`final_result`）。

- `headline`：当前回合的关键事实（可行动单位数、可见敌人数、断供数）。
- `since_last_turn`：与上一个 `end_turn` 时固定座位可见快照的差异（v0.3.3）。它
  是观测报告而非完整行动日志，具体边界见 §2.1。
- `situation_hint`：指向 `uoc2_get_situation` 的整合空间视图。
- `actionable_unit_ids`：能行动的单位 ID。
- `objectives_to_take`：未完成目标的紧凑列表，不再带空字段。
- `supply_alerts` 给出断补后果和风险，按离场、断补至少 3 回合、2 回合、1 回合排序。
- `attention.out_of_supply_unit_ids` 和 `attention.low_strength` 分别列出缺少常规补给和可用战力偏低的己方单位。
- `hqs`：各 HQ 的指挥点余量。
- `attack_opportunities`：按游戏 `raw_odds` **排序的候选攻击**，最多三条，附
  `game_forecast` 的玩家语言描述。这里不把它叫作“优势”“必胜”。
- `recent_events`：最近三条语义事件的精简投影（`event_id`、`type`、`summary`），
  帮助不翻旧工具结果也知道刚发生了什么；完整字段用 `uoc2_get_events`。
- `event_cursor`：事件账本高水位，可作为“只看之后新事件”的增量起点；分页时用
  `uoc2_get_events` 返回的 `next_since_event_id`，不要手工把本页末 ID 加一。

摘要有意省略完整单位属性、完整路径表和原始表索引；需要时用下层工具按需查。

### 2.1 回合开始的座位可见变化：`since_last_turn`

AI 回合开始时，单靠“自己动作的语义事件”无法知道人的回合发生了什么。v0.3.3 在
`domain.end_turn` 校验通过后、启动原生交接协程前，对当前固定的 `visibility="faction"`
视图取快照：可见单位（含当前被侦察到的敌军）、可见 HQ、可见目标；只存在游戏进程
内存，返回 `turn_report_baseline_captured`。下个 agent 回合读 `turn_digest` 或
`turn_brief` 时，再取同座位当前快照比较，结果放在 `since_last_turn`：

- `summary/counts/changes`；每项 `kind` 区分 `visible_enemy_moved`、
  `visible_enemy_changed`、`enemy_newly_spotted`、`enemy_no_longer_spotted`、
  `friendly_unit_changed`、`friendly_unit_missing_from_view`、`hq_changed`、
  `objective_changed` 等。移动给 `from/to`，状态变化给 `field_changes`；
  `baseline/current` 带 turn/phase/revision。
- 只有两次都在固定座位可见结果里的对象能进入详细比较。已经不在当前视图的敌军只能
  报 `last_known` 和 `enemy_no_longer_spotted`，不能推断被消灭或猜它移去哪。
  `enemy_newly_spotted` 是“此刻新看见”，不宣称它是刚刚移动进来的。
- 对未变化局面明确说“未检测到可见变化；隐藏活动仍可能发生，无法从此推断”。
  首回合、桥接/游戏重启或热重载后没有内存基线，返回 `available:false` 并解释原因，
  不制造无依据的报告；同一回合重复读不消费基线，下一次 `end_turn` 才覆盖。
- **只读观测，不是上帝视角或因果日志**：己方步损/压制/工事等变化可能来自战斗或
  回合开始恢复/补给；可见敌军的 `from/to` 仅是两个可见端点，不含隐藏路线、隐藏
  单位或视野外行为。对局进行中对手的 HistoryProxy 记录仍不反脱敏；终局后的完整
  数据回放见 §11。`get_events` 也仍是 AI
  自身 MCP 动作的语义账本，不会凭空记录原生人类动作。

<a id="supply-alerts"></a>

### 2.2 断补提示

`turn_digest` 和 `turn_brief` 都返回 `supply_alerts[]`。仍在地图上的己方单位也在单位列表、详情、行动选项、行动建议和态势图的单位记录中提供 `supply_warning`。以原生 `supply_level` 为准。既有 `in_supply` 表示是否获得常规补给，紧急补给或空投后仍可能为假。

| 补给值 | 连续断补回合下限 | 提示 |
|---|---|---|
| 3 | 0 | 当前有补给，仍保留本回合已消耗储备或曾补给检定失败的记录 |
| 2 | 1 | 受压制战力不恢复 |
| 1 | 2 | 无行动点，按新兵、普通、老兵、精英分别最多新增 3、2、1、1 点压制 |
| 0 | 3 | 全压制，无行动点，少 1 移动点，移动不能占地 |
| 0 且本回合已发生断补减员 | 4 | 每次继续断补最多损失 3 点战力，能容纳的转为溃兵，其余阵亡，耗尽时移除单位 |

- `min_turns_out_of_supply` 是下限，原生补给值降到 0 后不再递减。
- MCP 在己方可操作时读取界面已经生成的同局、同阵营 `start_turn` 变化，按游戏实例、座位、回合和阶段缓存己方结算数字。只比较结算前后普通战力和专家的活跃数，不把对手回合的战斗压制算入 `newly_suppressed_by_supply`。读档、热重载或中途接入可能缺失记录，此时新增数未知，第二回合仅给经验上限 `suppression_limit`。
- `lost_to_supply` 是本次断补减员点数。原生 `shredded_unit` 事件也包含仍存活的单位。仅当核实离场时标记 `supply_loss=confirmed`。没有结算记录、上回合末补给值已为 0 且本回合消失时，标为 `possible`。不根据附近的溃兵推断来源。
- 离场说明同时出现在 `since_last_turn.changes` 的己方缺失项和态势图全局 `alerts.supply_losses`。查询该单位的详情、选项或建议仍返回 `unit_not_found`，有证据时附带 `supply_alert`。敌方失联仍仅报告失去观察。

### 2.3 后勤、指挥与战力

- `logistics_alerts.out_of_supply_hubs` 读取固定座位可见己方枢纽的 `in_supply_now`。有上回合末同一枢纽的记录时，`newly_cut_off` 指示是否新断供。无对照时为 `null`。原生 `get_ct_supply_hubs_out_of_supply()` 只提供总数，不能据此猜测枢纽编号。
- `reserve_consumed_unit_ids` 和 `supply_check_failed_unit_ids` 来自己方原生开局事件 `supply_dump_taken` 和 `not_supplied_disruption`。缺少事件记录时 `turn_start_events_available=false`，空列表不能证明未发生。当前可见单位另有 `supply_warning`，可与后续恢复补给的状态同时出现。
- `command_alerts` 列出当前、相对上回合末新脱离指挥范围的单位和受影响 HQ。HQ 的 `max_cp` 已是当前可用上限，`max_cp_sup` 只表示是否受压制。上限下降、分支受压制、断补、被冲击分别报告，正常消费指挥点不触发。单次行动及计划步骤用 `left_hq_range_unit_ids` 标出本步脱离指挥范围的己方单位。
- `strength` 中普通战力分为 `active`、`suppressed`、`understrength`，专家分为 `specialists_active`、`specialists_suppressed`。原生 `losses` 可能包含压制，缺编也可能来自初始编制。战斗回执使用 `combat_losses.attacker/defender` 或打击的 `target`。按原生结算，`steps_removed` 包含溃兵，`kia = steps_removed - stragglers`。无法拆分时 `kia=null`。另列 `temporarily_suppressed`，不计入阵亡。

### 2.4 回合结束前复核

`uoc2_check_end_turn` 从最新 `turn_brief` 读取 `end_turn_check`，仅在己方可行动时提供。摘要也包含同名检查。只有本回合允许入场且有通过筛选的落点才列入 `deployable_units/hqs`。允许入场但未找到可用落点的增援单列。读取失败时检查 `arrivals_checked` 和 `hub_status_checked`，不能把信息不全解释为没有风险。复核不会结束回合、消耗行动或增加确认门槛。若有新动作，重新复核后再提交最新版本号。

## 3. 单个单位的意图化建议：`uoc2_unit_guidance`

输入单位 ID，可选 `goal_uv` 或 `goal_objective_id`，以及最多返回多少条候选。

- 返回当前所有**攻击候选的语义预测**（原始预测仍在 `uoc2_preview_action`）。
- 移动只返回一小段经排序的候选，每项是可直接交给 `uoc2_execute_action` 的行动。
- 给了目标格子/目标 ID 时，按“离目标更近、保留更多移动力”排序；没有目标时，
  优先展示短距离且保留行动力的候选。
- 返回总数 `moves_total` 与省略提示；需要全部坐标时回退到
  `uoc2_get_unit_options`。
- `goal_objective_id` 只从当前可见目标中解析，不读取隐藏目标。

战斗的玩家语言来自游戏预测值：预计双方损失/压制步数、被迫撤退概率、突破概率、
溃散人数。`raw_odds` 等表索引不再放在默认建议里。`game_forecast` 明确带
`guaranteed: false`、`forecast_note`，文字用 “projected” 而非确定语气；步损/压制
是预测值，只有撤退/突破/消灭是显式概率，随机结算可能偏离。`turn_digest.forecast_note`
与简短攻击预测也使用 `projected:` 前缀。

## 4. 语义事件与对局记忆：`uoc2_get_events`

每次通过 MCP 成功执行的行动会在游戏进程内追加事件：

- `move`：谁从哪到哪、移动力变化。
- `combat`：双方预计/实际变化、是否撤退、缴获/伤亡等结果的语义描述。
- `hq_action`：HQ 行动类型、涉及单位和关键变化。
- `theater_asset`：空袭/炮击/海轰的结果、远程侦察位置、空中补给目标。
- `special_action`：预制登陆/空投和战术投放行动及目标位置。
- `card_action`：使用/回收/调位卡牌，记录卡槽与目标。
- `objective`：目标被攻占或解放。

每个事件有递增 `event_id`、`revision`、回合与摘要。`uoc2_get_events(since_event_id)`
只返回 **严格大于** `since_event_id` 的增量（边界本身被排除）。响应带
`returned_count/limit/has_more/next_since_event_id`，其中
`next_since_event_id` 是本页最后一条 ID（空页则原样返回 since），调用方原样用它
续页即可；`cursor` 是全局高水位而不是页尾，`oldest_available_event_id` /
`newest_available_event_id` 说明账本存活范围。`turn_digest(since_event_id=...)`
的 `new_events_paging` 使用同一语义。事件日志只保留当前桥接进程内的最近 500 条，
游戏窗口重启后会清空；它是方便连续对局的轻量记忆，不是永久回放或存档。

## 5. 带守卫的计划：`uoc2_execute_plan`

一次调用提交 1–20 个**已由本接口枚举出的动作**，按顺序执行。语义是“照这个顺序
试，出现指定情况就停”，不是不可中断的事务：

- 每一步都使用新的战局版本重新校验；某步失败或消失时立即停并返回已完成部分。
- 默认停止条件：`combat`（执行完一次战斗后）、`new_enemy`（行动后新看到敌军）、
  `friendly_step_loss`、`friendly_unit_lost`、`objective_change`。
- 也可以按需开启 `any_hq_change`。
- `plan_key` 配合每步的幂等键，使整个工具调用因传输超时重发时不重复执行已成功步骤。
- 返回值包含 `completed`、`executed_count`、`next_step_index`、`stopped_reason`、
  每步的一句摘要和最后状态；不再为每个原子动作单独让模型循环一轮。

如果模型给的后续动作建立在错误预期上，步骤会报非法并停下，不会尝试“修正”成别的
行动。规划仍是模型的责任。

## 6. 现有下层工具

`uoc2_status`、`uoc2_turn_brief`、`uoc2_list_*`、`uoc2_get_unit_options`、
`uoc2_get_hq_options`、`uoc2_preview_action`、`uoc2_execute_action`、`uoc2_get_map`
等保持兼容，作为精确查询与回退。上层工具不暴露原始 `eval`、切座位或上帝视角。
如果普通的原生弹窗（开场简报、提示或升级框）压在 agent 的回合上，状态是
`phase: "needs_human_modal"`、`can_act: false`，不会误报成热座轮到对方。
人类回合/交接中的 `can_act: false` 仍然完全拒绝棋盘读取；只有 `phase: "finished"`
（游戏自己的 `is_game_finished()`）是冻结终局，允许 `turn_digest`、`turn_brief`、
`list_units/get_unit/list_hqs/get_map/get_extra_info` 只读查询，所有动作与动作枚举
仍然禁用。`turn_brief` 新增 `total_score`，终局附原生 `final_result`（来源
`GameProxy.debrief_info()`：`win/victory_level/scenario_score/enemy_kia/
enemy_prisoners/losses_*/milestones` 等）；`get_extra_info(include=["debrief"])`
也返回它，未结束时为 `available: false`。

## 7. 如何判定“更高效”

基准使用同一局面比较旧流程（逐工具取完整数据）与新流程（摘要 + 定向建议 + 计划）。
硬指标是：工具调用数、工具返回的 UTF-8 字节数、服务器处理的墙钟时间、非法动作率、
计划被停止后需要重新决策的次数。字节数是模型 token 的近似代理而非某模型的精确
token；推理延迟和输出 token 仍由具体模型决定。对应基准原始快照与脚本仅作开发资料，不随发行包分发。

## 8. 测量记录不是模型 usage

`observations/<run_id>/` 是 MCP 侧的实测账本：调用、耗时、返回字节、参数、结果摘要、
游戏回合边界，以及动作对应的语义事件引用。它**不是**模型 token 账单。实际输入/输出
与缓存 token 由 DSH 的会话事件记录；分析时按时间/调用序列和本账本对齐。两者都不需要
游戏内隐藏信息，也不应记录模型私有思维链。

## 9. 战略选项：`uoc2_get_strategic_options`（v0.3）

这个只读工具只在 agent 回合返回，把所有不属于单个单位/HQ 普通行动的合法选择交给
调用方：

- `theater_assets`：游戏列出的资产和 `remaining_uses_turn/total`；次数已用尽的资产
  仍在清单里，但不再生成选项。
- `options.theater_assets`：直接空袭 `air_attack`、覆盖打击 `saturation_strike`、
  飞行炮兵 `flying_artillery`、海军炮击 `naval_bombardment`、空中补给 `air_supply`、
  远程侦察 `long_range_recon`、精确轰炸 `precision_bombing`。目标列表来自游戏的
  对应查询接口，不使用隐藏敌军信息来补目标。
- `options.prepositioned`：可见、激活的预制 `lci` 登陆艇与 `para_plane` 伞兵飞机，
  按它们声明的目标或游戏 `para_drop_positions()` 生成选项。对 `lci` 的目标格先查
  `get_unit_id_at(uv)`：空格才生成 `naval_landing`；敌军占据时依据原生
  `NavalAssault` 的规则（装载单位为非虚弱、非绿色的步兵）生成
  `naval_assault`（`unit_id` 是船上单位的 id，`target_id` 是守军 id，`to` 为海滩格）；
  被己方占据或装载单位不合格时不生成。已完全压制但仍有有效/被压制步数的守军
  仍然占格，不会因此变成可登陆。`naval_assault` 的预览会调用游戏
  `naval_assault_odds` 取得预测，失败则视为非法。
- `options.cards`：手牌效果动作。授予战区资产的牌用 `action_play_card`；其余按游戏
  UI 的分支映射到卡车、动力 HQ、精英储存、情报、炮兵准备、破坏、伞降/两栖战术牌。
  同时包括 `recoup_card` 和移动到空槽位的 `change_card_position`。
  `cards_in_hand` / `card_store` 是只读摘要；已用过的牌不再生成使用动作。
- `options.security_unit`（也出现在对应 HQ 的 `uoc2_get_hq_options` 中）：
  只有游戏 `HQState.security_unit_steps()` 当前可用时才生成。按国籍、可用步数和
  游戏提供的落点展开；显示名取游戏的下一个番号，调用者只用 `hq_id/nationality/to/steps`。
- `option_counts`、`option_counts_by_kind` 只用于浏览；真正执行前仍以游戏动作分发器
  的重新校验为准。`unsupported` 明确列出本版没映射的资产/牌型，不用空选项掩盖缺口。
- 选项多时可传 `group`（`theater_assets/cards/prepositioned/security_unit/enroute_hqs/
  enroute_units/undo`）或 `kind` 过滤，并用 `offset/limit` 分页；仍返回未过滤计数、
  `matching_option_count`、`returned_option_count`、`has_more/next_offset`。返回的
  行动对象与未过滤时完全相同，可直接执行。`uoc2_get_hq_options` 同样支持
  `kind/offset/limit`，`option_count` 是本页长度，`total_option_count` 是全部数量，
  `matching_option_count/next_offset` 用于续页。

### 9.1 待入场总部与单位（仍在普通回合内）

完整部署阶段仍不在范围内，但“已在编制中、等本回合/后续回合进入地图”的己方总部和
单位是普通回合行动，不能漏掉。`turn_digest.enroute_hqs/enroute_units` 和
`uoc2_list_hqs` 的 `status: "enroute"` 条目来自游戏
`enroute_hqs_all_turns(True)` / `enroute_units_all_turns(True)`。每项带 `delay`、
`deployable_now` 和游戏 `enroute_hq_positions()` / `enroute_unit_positions()` 给出的
合法位置。`uoc2_get_strategic_options` 展开为 `options.enroute_hqs` /
`options.enroute_units`；也可对某个待入场 HQ 调用 `uoc2_get_hq_options` 拿到同样的
`enroute_hq` 动作。执行均走 `action_enroute_hq(hq_id, uv)` 或
`action_enroute_unit(unit_id, uv)`，不是自造坐标，也不绕过原生入场校验。

选项是当前 `revision` 的快照；`uoc2_preview_action`、`uoc2_execute_action` 和
`uoc2_execute_plan` 都走同一个 `domain.execute_action`，用游戏自己的
`GameCtrl.play_game_action` 复核。`uoc2_get_strategic_options` 是完整列表，不伪装
成 AI 推荐的“最优”资产用法；战术判断仍由 agent 完成。目标位置型行动在回合中途
可能因控制区、可见性或前置条件变化而失效，必须接受 `illegal_action/revision_conflict`
并重新查询。

### 9.2 v0.3.1 信息与指令对齐

- 可读补充包括原生天气、Movement View（ZOC / Min-3 / known empty）、双方补给视图、
  顶栏战区补给/未来三回合卡车、更完整的单位/HQ/目标/战斗明细，以及原生
  HistoryProxy 历史。对局进行中历史读取按当前座位脱敏，不返回未验证的敌方原始
  route；v0.3.6 起终局（`phase:"finished"`）历史自动解禁双方全部玩家行动，见 §11。
- `uoc2_get_strategic_options().options.undo` 只在原生 UI proxy 的可撤销栈非空时出现；
  `undo` 走原生 `GameWorldCtrl.slot_undo`，受游戏自己的迷雾/战斗撤销规则限制。
- `set_trucks` 是原生 Supply Network Accept 使用的原子批量编辑：`changes` 中的
  `delta` 是车辆变化量，不是最终数量。`preview_action` 在游戏内调用原生
  `SetTrucks.check_action` 干跑，`execute_action` 才真正应用。
- `super_transfer`、`kampfgruppe`、`oversupply`、`set_piece_with_engineers` 不是四个
  独立原生 action；它们是 `transfer`、`security_unit`、`supply_dump`、
  `set_piece_attack` 的 HQ/单位 `action_flags` 变体。接口返回 `action_flags` 并在
  合法选项上标 `action_variant`，仍以规范 kind 调用，避免伪造不存在的 dispatcher。

### 9.3 v0.3.2 整局可用性修复

- **事件分页不再吞 101**：实测第 4 回合首个动作确实生成了 `event_id=101`；缺失的
  原因是一页 `since=0,limit=100` 返回 1–100 后，下一次错误地传了 `since=101`，
  而语义是严格大于，于是 101 被当成边界排除。现在返回明确的分页元数据并保留
  `cursor` 兼容字段；旧的 `cursor` 只是高水位，续页必须用 `next_since_event_id`。
- **结束不等于人类回合**：实测 `phase: finished` 时旧门禁误用 `not_your_turn`
  拒绝 `turn_digest/turn_brief/history/topbar`。现在终局冻结后可读己方可见棋盘、
  历史、计分板；动作类工具仍被拒绝，人类回合仍然完全不可读。
- **预测改为明确的预测口吻**：不改游戏原值、不改公式；玩家语言、brief 和工具描述
  标注 projected / `guaranteed:false`，避免把随机结算的期望/表值当承诺。
- **大选项可过滤/分页**：战略选项与 HQ 选项新增可选 narrowing/paging；不传时输出
  兼容。遥测也记录分页的 `has_more/next_since_event_id`，以及
  `get_extra_info` 的 `included/error_keys`，以后能区分“整调用失败”和“子查询部分失败”。

## 10. 综合文本态势：`uoc2_get_situation`（v0.3.5，v0.4.0 更新，只读）

这个工具不新增游戏规则、不改状态，也不是原生截图。它把其他只读工具里分散的固定
座位可见信息排成更容易做空间判断的文本视图；可传 `bbox=[u_min,v_min,u_max,v_max]`
聚焦一部分地图；不传时范围为**完整已分配地形层**（v0.5.2 起，不再使用原生
`get_terrain_data()` 的稀疏特征子集）。

- `map_layers`：按 v 递增，v0.4.0 起每行含十一个等宽字符串层：`terrain`、`control`、`forces`、
  `visibility`、`roads`、`rail`、`rivers`、`bridges`、`forts`、`weather`、`facilities`，第 i 个
  字符对应 `scope.u_range[0]+i`。
  行宽、bbox、hex 数在 `scope`；代码含义在 `legend`。
  `terrain`：`.` 开阔、`T` 森林/林地、`#` 城镇、`r` 城市废墟（原生 CDES 也可表示沿海类型）、
  `b` bocage、`t` 苔原、`^` 丘陵/山地、`%` 沼泽/冻沼泽、`:` 沙地/海滩、`~` 水域；
  原生码 `CTY/CDES/SWP/FSWP/BOC/TUN/FOR/HIL/MTN/ALP/CLR/DES/DUN/SEA/COAST` 先按表映射，
  未知才 `?`，原始 `terrain_name` 保留。`visibility` 由固定座位原生
  `get_viewer_fow_method()` 谓词逐格求得：`V` 当前可见、`?` 遮蔽、`K` 遮蔽但
  Movement View 标 `is_empty`（已知无敌军）、`I` 遮蔽处有公开情报标记；调用失败
  fail-closed，没有谓词时整列省略且 `visibility_available:false`。`control`：`+` 己方控制、
  `-` 其他方控制、`.` 中立/无归属、空格为无地形数据。`forces`：`F` 己方单位或 HQ、
  `E` 当前可见的敌方单位或 HQ、`!` 双方同格、`*` 该格有可见目标但无可见单位/HQ、
  `.` 无标记。地形符号先匹配原生短码，再退回旧 `terrain_name` 关键词归一；它不是原值，
  原值总在 `notable_hexes`/地图 tile。
- 交通层：`roads` 用 `=`、`rail` 用 `R`、`rivers` 用 `~`、`bridges` 用 `B` 标出被
  对应原生边触及的六角格，未触及为 `.`。道路/铁路/河流的边会在两端格都标亮；
  符号只表示“该格被触碰”，不编码方向。桥层只标当前 functional 桥。
- 全图层：`forts` 每个地形格读取 `.fort`，1–9 显示等级、`intact`/布尔真 `F`、`destroyed` 为 `x`、无 `.`；
  `weather` 读取原生 `get_weather_data()` 显示 M/S/R/!/F/D/H 等，未列出的格 `.` 表示
  dry/clear；`weather[]/forts[]` 给 bbox 内原值。`facilities` 用 H/S/A/I 表示可见补给
  枢纽/补给源/机场相关坐标/情报标记，仅显示优先级最高的重叠字符，完整分类见
  `facilities{}`（`supply_hubs/supply_sources/enemy_supply_sources/airports/
  intel_markers/out_of_supply_hubs/errors`）。对手公开补给源来自
  `get_enemy_visible_supply_sources()`；情报标记只保留公开
  `uv/nationality/faction/desc_unit_type/weak`，不输出原生对象的 `hq_id`。
  `stragglers[]` 来自 `get_visible_stragglers()` 的可见 billboards：
  `uv/faction/steps/nationality/equipment/blocks_movements`。补给枢纽/来源对象还带 `name*_text`。
- `transport`：`available` 分 roads/rail/rivers/bridges 报告原生探测能力，避免把
  方法不可用伪装成“没有路”。`roads`/`rail`/`rivers` 为边数组，每条含
  `from:[u,v]`、`to:[邻格u,v]|null`、`direction`（原生 uvt[2]）、
  `uvt:[u,v,direction]`；河流另有 `kind`（minor/major/wadi/impassable/ridge/
  escarpment）；`functional_bridges` 结构相同。数据来自原生 `is_road_between`、
  `is_rail_between`、`get_traffic_between`（交通替代码）、`river_type_between`/
  `is_river_between`、HexMap `uvt_to_neighbours`（解析邻格）和
  `get_functional_bridges_uvts`，不靠地图静态推测。`bbox` 保留任一相关端在范围内
  的边，`counts` 统计该范围触达的边；端点在范围内的则两格同时标亮。
- `notable_hexes`：只列有可见单位/HQ 或可见目标的格子（含这些格子的
  `terrain/owner/fort/weather/objectives`）。`friendly_units` 与
  `visible_enemy_units` 为完整 `_unit_summary(detail=True)` 加 `side/low_strength/
  status_flags`：包括步数/压制/工事、补给/HQ 范围、攻防/装甲、移动余量与上限、
  经验/XP、行动点、原生席位可见的 `hq_defense`、装备/品质、损失/后撤/损失队列、扩展机动、完整专家列表等；
  `status_flags` 为 suppressed/out_of_supply/low_strength/entrenched/weak/
  outside_hq_range/oversupply/supply_dump/specialists_active/no_actions_remaining
  等派生态。`friendly_hqs` 用完整 `_hq_summary`（旧式最小对象缺字段时回退紧凑
  `_hq_observation`），己方新增 `next_intel_prisoner_target`（原生 `hq_prisoner_target`）；
  `visible_enemy_hqs` 给公开的 `supply`，不给敌方指挥点。
  `objectives` 用完整 `_objective_summary`（全名/说明/model/reward/total_score/
  earned/points_now/turns_required/controlled_by 等）。不在可见列表中的敌人绝不补全。
- `ui_messages`：从 `app.ctrl.world_ctrl.msg_ctrl.messages` 读当前原生左下角消息
  队列的 `text/msg_type/msg_id/metadata`，来源是原生 MessageCtrl。仅此刻队列，过期/
  移除消息不保留；没有控制器的界面返回 `available:false`。这与 `turn_digest` 的
  语义事件账本不同，也不是永久 battle log。
- `overlays`（可选）：默认 `{"requested":[]}` 不带大表。显式 `overlays=["movement"]`
  才调用原生 Movement View，返回 `movement.cells` 的 zoc/min_3/is_empty 与
  `zoc_uvs/min_3_uvs/known_empty_uvs`；`overlays=["supply"]` 才调用
  `get_supply_values(True/False)` 并规范化为 `own_supply_view/enemy_supply_view`。
  各子项错误入 `overlays.errors`。v0.4.0 起每个坐标型条目按 bbox 裁剪并重算 UV 汇总，
  `overlays.scope` 明示范围。
- `totals/alerts/topbar`：整支固定座位可见部队的计数、己方断供/低兵力 ID 和顶栏。
  bbox 限制地图行、`transport` 边、`notable_hexes`、`forts[]/weather[]`、**所有
  `facilities{}` 列表**、`stragglers[]` 与显式覆盖层；`scope.per_hex_data_scoped:true`。
  仅 `ui_messages`、`topbar`、全局 `totals/alerts` 仍为全座位范围。
- 终局冻结后及自己的只读准备阶段仍可用；人类回合/交接/他人准备阶段仍由 `_require_agent_turn` 在生成任何层之前拒绝。
  返回 `read_only:true`、phase/can_act/finished/revision。v0.3.5 已加入道路/铁路/
  河流/功能桥、全图工事/天气/设施、完整单位/HQ/目标字段、当前原生消息与可选
  移动/补给覆盖层。地形/设施层仍是紧凑文本近似，不复刻贴图，重叠设施仅显示一个
  字符但完整分类保留；过期 UI 消息不可恢复。原生字段按游戏方法/pyc 结构实现，
  尚未在真实战局实机验证。按用户决定，不修改 CUA 权限，不实现屏幕旁路拦截。

## 11. 终局无迷雾全局回放：`uoc2_get_extra_info(include=["history"])`（v0.3.6）

### 11.1 旧行为与根因

原生 `HistoryProxy._ar_list` 保存双方动作记录，包含对方的完整移动路线、战斗结果和
其他字段；v0.3.5 的 `MCP/bridge/domain.py` 自己按 `phasing_faction == view.view_faction`
判断“己方 phase”，并把所有其他记录替换成 `visibility:"opponent_redacted"`。它没有
检查对局是否已经结束，并且内部固定 `limit=50` 只取最新记录。所以终局另一个对话
调用 `include:["history"]` 只能得到己方细节和对手的 `ordinal/redacted` 占位行：
**是 MCP 没实现终局解禁，不是原生历史缺失、存档坏了或工具名写错。**

### 11.2 终局全史契约

只有原生 `view.is_game_finished()` 为真才启用。同一工具、同一 `include:["history"]`
无需切换座位或启用上帝视角，返回：

- `mode:"postgame_full_replay"`、`fog_redacted:false`、`complete:true`（未分页未筛选时）、
  `source:"native_history_proxy"`；进行中仍为 `mode:"fog_safe"`、`fog_redacted:true`、
  `complete:false`，原有脱敏不变。测试用对象如果没有可调用的 `is_game_finished`，
  或调用抛错，按未结束处理（fail closed）。
  v0.5.5 补充：终局初页若被原生 `EndTurn.apply()` 清空，必须先重开本回合的归档页；
  恢复成功时带 `terminal_snapshot_reloaded_from_archive:true`。详见第19节。
- `records`：全部原生玩家行动，按整数 `ordinal` 升序，不受旧 `limit=50` 限制。
  本次真实终局为 602 条，覆盖 turn 1–11、21 个 turn/phase 组，actor 统计
  allies 222 / axis 380。
- 每条固定字段：`ordinal/turn/phase/actor_faction/visibility:"postgame_full"/record`。
  `record` 是原生动作记录的可 JSON 数据：移动/HQ 移动有 `route`（坐标字符串已递归
  解码成 `[u,v]` 整数数组），战斗/压制有 `att_id/dfe_id/location/att_killed/dfe_killed/
  retreat/overrun/suppressed/...`，也保留空袭、炮击、登陆、补给车、人事、卡牌等
  原生 `ar_type` 及参数。敌方记录现在与己方同样是完整明细，不包含 `redacted:true`。
- `groups` 按 turn/phase 分段，带 `actor_faction/record_count/records`。原生
  HistoryProxy 的 `_filter_ar_list` 本来就不把 `start_turn/end_turn/end_game` 等
  边界标记当作行动行；这些不是漏掉的玩家行动，回合/phase 边界由 groups 表示。
- `actor_counts/action_type_counts/turn_range/returned/total_records` 给完整时间线
  的汇总与计数。

这是**只读的数据回放**，不是原生可视化动画，也不是可继续操作/分支的存档重建。

### 11.3 筛选与分页

仅 v0.3.6 新启动的 MCP server 暴露以下可选工具参数；它们由 `uoc2_mcp/server.py`
的 `_apply_history_query` 处理，不需要改动正在运行的游戏桥接协议：

- `history_actor`：`allies` 或 `axis`，按每条 `actor_faction` 过滤；
- `history_turn`：>=1，按记录 turn 过滤；
- `history_offset`：>=0，默认 0；`history_limit`：1–200。省略 `history_limit`
  且没有分页/筛选时仍一次返回全量；旧 MCP 进程也以这个方式立即得到解禁全史。
- 返回 `pagination`：`filters:{actor,turn}`、`offset/limit/returned`、
  `matched_records`（筛选后总数）、`total_records`（同前）、`native_total_records`
  （未筛选总数）、`has_more/next_offset/next_call_hint`。续页传
  `history_offset=next_offset` 并保持 actor/turn/limit；不要手算偏移。
- 分页/筛选时 `records/groups` 只含当前页，`actor_counts/action_type_counts`
  描述全部筛选命中项（不是只统计当前页），`turn_range` 是命中项的 turn 范围；
  `complete:true` 仅当响应包含全局全部记录。`mode:"postgame_full_replay"` 与
  `fog_redacted:false` 表明数据源是终局全史，不表示当前页已经包含全史。

边界：不改原生存档或进行中对局的固定座位视图；终局解禁依据原生终局布尔值，不依赖
`can_act`、revision 或前端推测。分页是 MCP 展示层，不改变原生记录；它是文本/JSON
时间线而非画面播放器。按用户此前决定，不修改 CUA/截屏权限，也不加屏幕旁路拦截。

## 12. v0.3.7：整局反馈的契约修复

本节记录上一完整战局暴露的缺陷与修正后的契约；事故原始证据见 `README.md` 的
“v0.3.7 整局反馈复查与修复”。

### 12.1 enroute 候选必须已筛掉可见的非法位置

原生 `EnrouteUnit.check_action` 要求 `has_unit_at(uv)==false`；HQ 用 `has_hq_at`。
候选方法 `enroute_unit_positions/enroute_hq_positions` 本身可能列出被占格，不能把
原始列表称为“合法候选”。`_enroute_inventory` 对己方 `deployable_now` 条目逐格
过滤：席位所有权（数值 owner 对 `viewer_id`）、`is_uv_positionable`、单位用
`has_unit_at`/`get_unit_id_at`、HQ 用 `has_hq_at`。只调用固定座位视图的可见性
方法，不拿 raw Game 的隐藏占格做推断。`positions` 只剩可用格；被排
除者在 `filtered_out_positions:[{to,reason}]`，reason ∈
`occupied_by_unit/occupied_by_hq/not_owned_by_seat/not_positionable`；
候选全被筛空时 `deployable_now=false`。turn_digest、list_hqs、
get_strategic_options、get_hq_options 共用这一清单，不再在只读阶段先发布再靠
execute 拒绝。

### 12.2 `preview_action(kind="set_trucks")` 永远不改状态

旧实现调用 `view._game.action_set_trucks(...)`。`Game.action_*` 包装器会**应用**
并递增全局 ar_ord（然后返回 tuple），不是纯 record 工厂；接着对 tuple 取
`ar_type` 才产生误导性的 AttributeError。契约：preview 只做 `SetTrucks.check_action`
的只读验证，构造局部 action 数据，不调用任何 `game.action_*`、`play_game_action`、
`apply` 或 undo；成功返回 `read_only:true`，revision/车辆池/地图不得改变。
`supply_network` 来自原生 `possible_supply_hub_positions()` 的
`SimpleNamespace(traffic,hubs,stragglers)`：traffic→`possible_new_hub_positions`，
hubs→`reinforceable_hub_positions`（现有枢纽可加车），stragglers 仅诊断。
`owned_hubs` 的 owner 是原生数值 phase index，与 `viewer_id`/turn_seq 比较，
不能与 `"allies"` 字符串比较。

### 12.3 原生归属和原生交通层

- `view.get_uv_owner(uv)` 是 NumPy `Game.own.item(uv)` 的整数 phase index（本局
  allies=0/axis=1），`viewer_id=0`。`_owner_faction` 解码为
  `owner_faction:"allies"/"axis"/null`；`_owner_matches_view` 以数值/ viewer_id
  为准、字符串 owner 仅作测试/兼容。`map_layers.control` 的 `+` 现在真能出现；
  notable_hexes 与 `get_map` 同时保留 raw numeric `owner` 与解码的 `owner_faction`。
- 真实 `GameProxy.vector_map`（`VectorMapRead`）暴露 `is_road_between`、
  `is_rail_between`、`get_traffic_between`、`river_type_between`/
  `is_river_between` 及 `hexmap.uvt_to_neighbours`；`_gamelike/_game` 不含这些
  方法。`_native_map_backend` 首选 `view.vector_map`/`view._game.vector_map`。
  错误地未找到后端曾导致 `available.roads/rail/rivers=false`、三个数组空、桥
  `to:null`。修复后 `get_situation.transport` 与 `get_map(rich=true).transport`
  同源：`available` 真表示方法可探测；`from/to/uvt/direction` 为原生侧边数据，
  rivers 带 `kind`（minor/major/wadi/impassable/ridge/escarpment），
  functional_bridges 是当前可用桥；`get_map(rich=true)` 的 transport 按 bbox
  触达过滤。道路/铁路/河层仍是触及标记，单位实际可进入与否由原生选项/规则决定。

### 12.4 选项过滤必须穿过桥接

`uoc2_get_strategic_options(kind,group,offset,limit)` 与
`uoc2_get_hq_options(kind,offset,limit)` 的 domain 过滤/分页仍在；v0.3.7 修正
`bridge._dispatch` 丢掉这些参数的问题，原样传给 domain。响应 `filters` 回显即
证据。仅 `options` 组被筛/分页，顶层库存数组始终完整；`matching_option_count`
是本筛选全量数、`returned_option_count/option_count` 是当前页。**此路由在游戏
进程加载的 bridge.py 中，必须重开游戏进程；仅重启 MCP server/新会话不够。**

### 12.5 不存在的精英库不是子查询失败

`elite_store_deployable` 的 proxy 链接 `Game.conference_elite_store().deploy_store`；
独立剧本或没有精英补员库时 conference_elite_store() 为 None，旧代码错误地落
AttributeError。现在 `include:["logistics"]` 返回 `elite_store_deployable:null`、
`elite_store_available:false`、`elite_store_note`，不写 errors；有库保持原字典并
available:true。若属性错误不含 `deploy_store` 或为其他异常，仍按原样报错。

### 12.6 动画收尾的瞬时 handoff 不能当成人类交接

原生动画结束后 controller 可能短暂离开 active.phasing，get_status 分类成
handoff（active_faction 仍是自己）。MCP server 的 `_rpc_game` 对只读方法且
`not_your_turn` 的 details 为 `phase∈{handoff,agent_animating}` 且
`active_faction==seat` 时，最多10次、每次0.15s先读 status；仅 status 为
agent_turn/agent_deployment/finished 才重试原方法。真正的 handoff（status仍
handoff）经过等待后返回原错误；execute_action/end_turn 从不重试；其他座位或
其他错误不重试。`not_your_turn.details` 保留 `ui_state/animating/modal_open`。

### 12.7 空袭/海轰的命中、名称与可复核性

`semantic_events` 不再只从 changed_units 取名：执行层在动作前用
`before_names` 记住可见目标，在 result 中给 `target_name` 与结构化 `target`。
`_execute_and_summarise` 对 air_attack/saturation_strike/flying_artillery/
naval_bombardment 返回：

- `target:{unit_id,name,before,after,still_visible_after,observed_state_change,
  native_outcome,native_outcome_nonzero,effect_consistency,weather_at_target,
  attempt_recorded,note}`；`before/after` 为 `_unit_state` 步数/压制/移动/工事/
  补给/HQ范围，`native_outcome` 原样来自 action_record 的 killed/suppressed/
  stragglers/destr。`observed_effect` 只在观察到 changed_units/changed_hqs 时为真。
- `effect_consistency`：`native_outcome_with_observed_target_change`；
  `native_zero_outcome_no_observed_target_state_change`（合法随机零效果）；
  `native_nonzero_outcome_but_no_observed_target_state_change`（原生报非零但前后
  可见单位状态没变，明示差异，不能宣称生效）。
- 事件 `theater_asset` 同样带 target_name、native_outcome_nonzero、
  observed_state_change、observed_effect、effect_consistency。名称总能由动作前
  可见单位恢复；全零时 summary 写“native outcome was all zero…合法空袭可
  能无效果”，非零但无变化时写“native record reported … but no visible target
  state change”。原生 `_Air.run` 用 `get_odds`（天气/地形/工事/经验修正）+
  `randrange(6)` 查随机表，合法空袭本就可能 rolled zero；这不是解码失败，
  也不能由天气单独断言必中或必失。记录 `attempt_recorded:true` 与 revision 前移
  表明尝试已记录；是否改状态以 observed 布尔与 before/after 为准。

## 13. v0.4.0：v0.3.7 审查报告驱动的优化契约

本节是 v0.4.0 的增量契约；前文与本节冲突处以本节为准。证据与逐项实测/边界见
`README.md` 的“v0.4.0 按 v0.3.7 审查报告优化”。

### 13.1 公平信息与局势范围

- 单位详情和 notable 仅输出原生固定座位 view 已裁定的 `hq_defense`；绝不读 raw
  `hidden_defense`。完整己方 HQ 的 `next_intel_prisoner_target` 由原生
  `hq_prisoner_target` 得到；敌 HQ 只增加公开 `supply`，不增加指挥点或内部兵池。
- `facilities.intel_markers` 与 `get_extra_info.map.intel_markers` 只保留
  `uv/nationality/faction/desc_unit_type/weak`。原生 marker 对象内的 `hq_id` 既不在
  地图标记画面上，也不得进入实时 MCP 响应。`get_visible_stragglers()` 是溃兵清单
  唯一来源；不要从 `Min-3`/战斗数字猜未显示的位置。
- 对 `get_situation(bbox)`：行/notable/forts/weather/transport、`facilities{}` 每个
  逐格列表、`stragglers[]` 和显式 `overlays` 全部按 bbox；`scope.per_hex_data_scoped`
  与 `overlays.scope` 是此保证的显式标识。只有全局摘要字段可不裁剪；不能一边返回
  区外逐格设施/overlay 一边声称已聚焦。FOW 独立列不等于 `forces` 的空格。

### 13.2 移动双模式与真实反馈

- 原生 `move_route(unit_id, ext)` 两模式都要枚举。`ext:true` 为默认扩展模式，`false`
  为普通模式。同 `to` 且整条原生 route 相同才合并行（`also_legal_with` 标另一模式）；
  同终点不同 route/MP/AP 是可选的不同动作，必须分别保留。guidance 的 action 同样带
  `ext`。预览/执行必须从 action 的 `ext` 重新取得同一合法路线，不直接搬另一个模式。
- 预览的 `mp_after/action_points_after/undoable/adjacent_attack_previews` 来自同一
  route 的原生 `Game.route_to_data`。**v0.5.3 修正：raw `action_points_after` 是原生
  枚举码，不是 AP 点数；规范 `action_points_after_state` 按手册§3.2为
  `0/1→expended`、`2→locked`、`3→available`。** `action_points_after_native_state`
  保留旧细码 `spent_or_unavailable/conversion/locked/available`（见§17）；`undoable` 是原生
  箭头提示，不是对回退权限的额外承诺。相邻攻击预测只取目标/损失/压制；空列表不能
  证明没有其他攻击。原生调用失败要 `preview_available:false`+`preview_error`，不能
  伪装成数字 0。普通/扩展不是只靠终点区分，同终点也可能两种路线都合法。
- 执行移动的 `move_outcome` 是事实对照：要求落点 vs 实际 `action_record.route`/单位
  uv，计划路线 vs 实际路线，计划 MP vs 观测 before/after，计划/实际 AP **规范状态**
  vs 各自的 raw code/细码。`reached_requested_destination`
  为 false 时即使 execute 成功也要明示拦停/落点不同；不能替原生猜具体拦停原因。
  实际 AP 状态、可见防御令和情报标记变化进入 `_unit_state`/`intel_marker_changes`/计划摘要。
- 默认计划守卫新增 `unexpected_position`、`unexpected_action_points`、
  `new_intel_marker`，`combat` 包含四种 HQ 战斗动作。只在有实际差异/新标记时停止；
  缺少计划预览数据（None）不能伪造差异；**`action_points_match_plan` 必须比手册三态，
  raw 0 vs1 都是 expended，不能触发 `unexpected_action_points`（见§17）。** 停后返回已完成前缀与 `next_step_index`，
  不替调用方生成后续动作。

### 13.3 阶段、计数与失败语义

- `active.deployment` 或 `active.phasing`+`is_in_deployment_phase()` 都是部署阶段；
  `can_act=false`，自己时 `can_read=true`、`capabilities.deployment_actions=false`。
  只读纯查询能读本座位棋盘；任何动作/选项枚举返回 `deployment_unsupported`。这不等价
  于实现了准备指令；购买/整编/结束准备仍是明确缺口，不能用普通 `deploy` 冒充。
- 战略选项计数分命名空间：`option_counts_by_group[g]`、`option_counts_by_kind[k]`
  都是实际行数；`option_counts` 只是分组计数。`undo` 同时是组名和 kind 也只各算 1。
- HQ 的每个原生枚举异常进 `query_errors[{kind,query,error}]`（旧式两参测试替身兼容）；
  `option_status:ok|partial|native_query_failed`，没有行时 `empty_reason` 区分
  `no_legal_options/only_unsupported_actions/native_query_failed`。查询异常不得输出成
  一个无法分辨的普通空候选。

### 13.4 实时撤退路线与幂等边界

- 战斗 `action_record.retreat_route` 是潜在越过迷雾的字段。即时结果用
  `view.get_viewer_fow_method()` 对原生 `_retreat_visible_route` 语义复算：终点可见则
  全路，否则前缀 `route[:i+1]` 到首个被遮蔽格（边界格保留，可能成为刚产生的情报标记）；
  不捏造路径。无谓词/异常则置 null 并标 `retreat_route_redacted:true`、
  `retreat_route_visibility:"unavailable_fail_closed"`。**v0.5.1 删除
  `retreat_route_hidden_steps` 字段（任何值都不输出）：只保留可见前缀与
  “已被遮蔽”的通用提示，不能让后缀隐藏步数成为额外信息。**
  进行中 own history 不能用今天的视野重建历史，故整个 `retreat_route` fail-closed
  （`retreat_route_visibility:"live_history_fail_closed"`）；`finished` 的
  `postgame_full_replay` 不裁剪原字段，不拿它证明局中可见性。
- `execute_action`/`end_turn` 幂等缓存 entries 绑定进程唯一的游戏对象身份令牌、seat、操作种类和 key，
  并保存完整请求（动作/expected_revision）摘要。同请求重放原回执+`replayed:true`；
  同 game/seat/key 但不同动作或修订返回 `idempotency_key_conflict`，不执行第二次；
  新游戏对象或另一座位同 key 是新 scope，绝不能返回旧局结果。

### 13.5 无损列压缩

`compact:true` 只影响五个工具（list_units、unit_guidance、get_unit_options、
get_hq_options、get_strategic_options）的传输表示，由 server 在拿到完整 bridge 响应后
编码。表格式 `__uoc2_table__:"uoc2.table.v1"`，`blocks[]` 按原顺序含 `plain` 行块或
`{shared,columns,rows}`；`{**shared, **dict(zip(columns,row))}` 无损还原，重复/null/
字段/顺序全保留。短表头可能增加 token，整包不足约10%字符节省就原样返回 details；
`_compact:{format,lossless:true}` 只在采用压缩时出现。解码器 `uoc2_mcp.compact` 仅用于
展示还原，不替代原生 action 校验。该优化不以删候选/强制目标/改排序为代价。

**尚未实现（明确非契约）**：把准备阶段写动作做成可执行；静态路网/地形长期缓存和带基线
失效的自动差分；跨回复选择 ID；全量执行回执正文的重构压缩；全部 55 种动作逐项实机
验证。v0.4.0 的测试/静态原生形状核对不等于实机动作验证；下一局按 README 边界复验。

## 14. v0.5.0：稳定选项句柄、短回执与增量态势

v0.5.0 不改游戏规则或可见性边界，新增的是 MCP 的引用/缓存/表示层。与本节及
§13 冲突处以本节为准；调用示例、token 模拟与验证边界见 README 的 v0.5.0 节。
**本节保留 v0.5.0 的实现记录；§15 的 v0.5.1 修复优先于本节中关于计划守卫、
批量 `option_id`、撤退步数及态势 token/基线的旧描述。**

### 14.1 `option_id` 是绑定快照的查找句柄，不是游戏动作或权限

- 五个高频工具（unit_guidance、get_unit_options、get_hq_options、
  get_strategic_options 以及 list_units 的 compact/include 参数面）中，前者的
  每项 `action` 与后三者的每个 move/attack/option 默认带 `option_id`；
  `include_option_ids:false` 可在 server 输出层无损去掉它（不会从注册表删除）。
  直接 kind+arguments 的旧动作对象始终兼容。
- 规范动作只包含 `kind` + `_HQ_ARG_FIELDS/_GLOBAL_ARG_FIELDS` 或 move/combat/undo
  的实际执行参数；move 的 `ext` 是规范参数。`target_name/odds/cp_cost/route_mode/
  action_variant` 等显示字段不参与身份；同一规范动作在同一 game/seat/revision
  得到同一 ID。ID 是随机进程偏移起始的短数字串 `o…`，不编码坐标/隐藏信息，
  不能当授权令牌；能否执行仍由固定 seat 的原生匹配与校验决定。
- 注册表最多 20,000 条，按使用顺序逐出最旧。条目含进程随机生成且以弱引用校验
  的游戏身份 token、seat、revision、规范 action。Python 地址重用不能冒充旧游戏。
  解析在 preview/execute(:core) 的最前面：只传 `{option_id}` 或原样带显示字段都
  可。错误为 `option_not_found`（未知/被逐出）、`option_context_mismatch`（换
  game/seat；不输出旧动作）、`option_expired`（revision 不同，带新旧 revision）、
  `option_payload_conflict`（显式 kind/参数与规范动作不一致）。解析后仍走所有旧的
  原生合法性检查和 expected_revision 校验；不因有 ID 而绕过。
- ID 稳定只在同一游戏进程中的当前注册表生命周期与同一快照内；`domain.py` 热重载、
  桥接/游戏重启或 LRU 逐出后旧 ID 明确失效。它是默认开启的便利，不是零 token：
  大列表应 `compact:true`，不需引用时关 `include_option_ids`（README 给出离线模拟）。

### 14.2 先保存完整回执，再默认返回决策摘要

- `_execute_action_core` 的原结果（已做实时可见性过滤）先存入 `_RECEIPT_REGISTRY`
  得 `receipt_id`。`execute_action(detail="summary")`（默认）只返回
  `_build_slim_receipt`：`receipt_id/detail/detail_available/detail_hint`、动作类型、
  summary、state_revision、精简 changed_units/HQ（已有差异完整保留，新 now_visible
  只留 uv/步数/压制/移动/AP/hq_defense/工事/补给/指挥范围）、脱敏
  intel_marker_changes、move_outcome、target 等战报字段、visualization。完整
  `action_record`、原始 `changes.events`、大 now_visible 不默认发送，并在
  `omitted_from_summary` 明示。摘要足以判断落点、AP、新敌、新情报、失单位等；
  **但 `friendly_step_loss` 与 `objective_change` 依赖原生 `action_record`，
  不能用摘要评估。v0.5.0 计划执行器默认只取摘要导致这两个守卫静默失效；v0.5.1
  改为 server 计划执行时内部取完整回执评估，再把步骤摘要交模型（详见 §15.1）。**
- `detail:"full"` 立即返回完整核心记录加 `receipt_id/detail/detail_available`；
  默认短回执之后可调用 `uoc2_get_action_detail(receipt_id)` 得到
  `{receipt_id,detail:"full",stored_at_revision,receipt:<完整核心记录>}`。取全文
  不要求还轮到该 agent，可跨交接读回；它只从本次进程 cache 取，不发游戏动作、
  不读取当前 fog 来重算。全文与实时回执同样受制作时的可见性裁剪（含撤退路线
  fail-closed/前缀）；不是上帝视角，也不是永久日志。
- cache 最多 256 份，按发行顺序淘汰。逐出后 retrieval → `receipt_expired`
  (`reason:evicted_from_bounded_cache`)；从未发行或进程重启/热重载后的未知
  receipt → `receipt_not_found` (`unknown_or_bridge_restarted`)；读其他 game/seat
  的回执 → `receipt_context_mismatch`。之前返回的短回执仍有效可用。cache 全在游戏
  进程内存，桥接仍会在内部取完整结果生成 semantic_events/账本。单步 execute
  的短回执本身不是守卫输入：v0.5.1 的 server 计划循环显式向桥接内部请求
  `detail:"full"`，不能用 v0.5.0 的单步摘要调用路径评估损失/目标守卫。
- 幂等缓存签名含 `detail`（同 key 不同 detail/动作/revision 是 conflict）；同参数
  重试返回原短或原全回执且 `replayed:true`。非法 detail 在调用核心动作前拒绝。

### 14.3 态势增量只在同范围同上下文、明确失效时重建

- 完整 `get_situation` 返回 `view_token` 与 `view_cache`。内部 `_SITUATION_BASELINES`
  最多 16 个 token 槽，每槽保存完整座位可见结果及 game 身份 token、seat、
  scenario、scope 签名（实际 bbox + 排序后的 overlays）、revision。逐出/undo
  失效 token 记入有界 expired 集。**v0.5.1 起 token 的 HMAC 输入还包含完整未装饰
  快照的 SHA-256，`view_cache.format` 为 `uoc2.situation.v2`；槽内保存深拷贝，
  同 token 只允许同内容、绝不覆盖。** token 为本进程随机 secret 的 HMAC，不泄漏内容。
- `delta:true,since_view_token:<旧token>`：仅当同 game/seat/scenario/scope，
  revision 三元组不回退且可解析时做 `_diff_situation(previous, current)`。
  `delta=true` 无 since 时只取该 game/seat/scenario/scope 最近的存量基线；显式 since
  找不到/过期、上下文/范围变了、revision 回退均回退完整快照，顶层含完整字段并
  `delta:{requested:true,applied:false,full_returned:true,reason,...}`。没有
  `delta:true` 却给 since 被 server 拒绝。
- 成功返回 `mode:"delta"`, 当前 `revision/turn/date/scenario/phase/can_act/
  finished/scope`, `base_revision/base_view_token`, 新 `view_token`, `delta:
  {requested:true,applied:true,changed,summary,changes,changed_sections,...}`。
  changes 仅含实际变更：`map_cells:[{uv:[u,v],fields:{layer:{from,to}}}]` 用真实
  u 坐标；`notable_hexes:{added:[新完整],changed:[新完整],removed:[[u,v]]}`；
  `visibility_changes:{appeared,no_longer_visible,moved}`；`forts/weather/
  stragglers/facilities` 键控 added/removed/changed；`transport` 边增删/available/
  counts；`overlays` 仅变了的子表新值；`ui_messages/topbar/totals/alerts` 变了
  才附新整值；status 变化入 changes.status。`changed:false` 时 changes 为空。
  `no_longer_visible` 仅表示不再观察，保留 last_known_uv，不推断歼灭；新看见也
  不推断其刚移动。intel marker 的新增/消失与内容遵循 §13.1 公开白名单。
- 客户端更新规则：以返回的新 `view_token` 替换旧 token；map 按 uv/层修改；notable
  added/changed 用返回新完整记录替换/添加，removed 只删 uv；facility/fort/weather/
  straggler 键控 added/removed/changed；transport 加删边；overlays 替换变了子表；
  其他变化字段替换。delta 不重复 legend/notes/未变 sections，不能当完整独立局面。
- 通过 MCP 的成功 undo 在 wrapper 主动使该 game/seat 全部基线过期，下一次 delta
  自动完整重建；原生读档/重开改变游戏身份，revision 回退/低版本也重建。同游戏
  向前跨回合/人类回合可差分，FOW 变化表现为地图 visibility 与实体 transitions。
  缓存只影响返回量，仍需先构建完整当前快照求差，不宣称计算/原生读取耗时下降；
  常驻内存有界（16 完整快照 + 256 完整回执 + 20k 轻量 ID），未做跨进程持久化。
  **v0.5.1 更正：同一 revision 下瞬时 `ui_messages`/其他公开内容变化也会生成不同
  token，旧基线不被覆盖；重试旧 token 会重复报告该变化。因此高频通知会占更多 LRU
  槽、可能更早逐出旧 token 并显式回退完整，这是正确性优先的取舍。**

### 14.4 未实现边界（不得误称已完成）

准备阶段写动作（购买/整编/结束准备）仍未实现；本版只新增引用、回执和态势返回层。
选项 ID/回执/增量全部是离线/模拟/原生接口形状测试，尚无真实活战局端到端实测。
未做真正的静态地形/路网独立长期计算缓存、未做跨重启
持久化句柄或收据、未测模型对短数字 ID/增量补丁的误读率、未测真实长局的内存峰值
与命中率；下一局要按 README 的边界复验并记录。不修改原生存档/游戏文件或 CUA。

## 15. v0.5.1：交叉审查问题的修正契约

本节修正 v0.5.0 的跨模块缺陷；与 §13/§14 冲突处以本节为准。未改变规则、FOW
或游戏数据；准备阶段写动作仍明确未实现。版本为 server/包 `0.5.1`、bridge `0.5.1`。

### 15.1 计划守卫必须使用完整回执，输出仍保持精简

- `uoc2_execute_plan` 的每一步对桥接的内部 execute RPC 都带 `detail:"full"`。server
  用完整结果里的 `action_record` 评估 `friendly_step_loss`（永久步损 `att_killed`）
  和 `objective_change`（`captured_objectives/freed_objectives`）等守卫，然后用
  `summarize_plan_step` 构造公开步骤记录。完整 `action_record`、原始事件、大快照
  不进入计划响应；计划里也不依赖默认单步 `detail:"summary"` 回执做判断。
- `evaluate_stop_conditions` 启用 `objective_change`，或对战斗类启用
  `friendly_step_loss`，却没有字典型 `action_record` 时，抛 `ValueError`，不再
  静默返回未触发。server 在原生动作成功后才遇到该异常时，必须保留该步摘要/
  `guard_error` 与 `executed_count`，以 `stopped_reason:"guard_error"` 停住，不提交
  下一步；不得把已执行前缀报告为 0。
- 正常停止时公开 `executed_count/next_step_index/stopped_reason:"stop_condition"`、
  `stopped_detail.conditions` 和已执行步骤摘要；单步 `execute_action` 的默认瘦身
  回执/全文取回契约不变。

### 15.2 批量计划的 `option_id` 在开始时一次解析，再逐步原生重验

- 计划任一步含非 null `option_id` 时，server 在第一步前调用内部
  `resolve_plan_actions`，参数带原 `steps`、`plan_key` 和起始
  `expected_revision`（若提供）。domain 在同一个起始视图/revision 上解析**所有**
  句柄；冲突/过期/找不到返回原错误并附 `step`、`plan_preflight:true`、
  `actions_executed:0`。任一失败则整份计划 0 执行，server 返回
  `stopped_reason:"action_error"`、`stopped_detail.during:"option_preflight_resolution"`、
  失败 `step/code/details`；不会先执行有效前缀。
- 成功后 server 只提交解析出的纯 `kind+规范参数`，不再提交旧 `option_id`。
  第一个动作使 revision 变化后，后续步骤仍可执行其“计划起始快照”的编号所代表
  动作；每一步仍进入原有 execute 路径，由原生匹配/合法性检查在**当时棋盘**重新
  验证，并串接上一回执的 revision。预检不是绕过规则，也不保证后续动作一定成功。
- 桥接以 game/seat/`plan_key` 隔离有界 `_PLAN_RESOLUTIONS`（256）并校验
  `steps+expected_revision` 摘要。相同重试取回原解析（可继续命中每步幂等回放），
  同 key 改请求为 `idempotency_key_conflict`。计划公开结果附
  `option_ids_resolved`；桥接重启/逐出后旧句柄仍按原错误失效。

### 15.3 撤退路线只给可见前缀与遮蔽提示，不给隐藏步数

- 即时 `action_record.retreat_route` 继续按原生 `_retreat_visible_route` 的 FOW
  语义返回可见前缀（终点可见则全路、否则到首个被遮蔽格），探测不可用/异常则
  null + `retreat_route_redacted:true`。**v0.5.1 任何路径都不输出
  `retreat_route_hidden_steps`，包括 null/0。** 通用
  `retreat_route_visibility` 仅说明前缀/失败类别，不是长度。
- `_fog_safe_retreat_route`、实时回执 `_redact_live_retreat_route` 和 live own
  history 的 `_public_history_record` 都清理遗留的同名计数字段。可见部分相同、
  后续分别隐藏 1 格和 3 格的两条路线，公开路线与元数据必须逐字段相等。
  `finished` 的 postgame_full_replay 保持原完整回放边界，不用于局中公平性。

### 15.4 态势 token 内容寻址；基线不可变

- `get_situation` 在加入任何响应装饰前先 `deepcopy` 出未装饰快照。`view_token`
  为进程秘密 HMAC，输入含 game/seat/scenario/scope、revision 三元组和未装饰
  快照的 SHA-256。`view_cache.format:"uoc2.situation.v2"`，并含
  `snapshot_addressed:true/immutable_baselines:true`。因此同一 revision 下
  `ui_messages` 或其他公开内容改变就得到新 token；相同公开快照才复用同 token。
- `_SITUATION_BASELINES` 每槽保存深拷贝的未装饰快照（不含 token/view_cache/delta），
  已有 token 槽校验上下文与内容摘要后只移到 LRU 尾，不覆盖。响应是独立的副本，
  修改响应不会污染基线。`_SITUATION_EXPIRED` 的撤销/逐出语义保持不变。
- `delta:true,since_view_token:T_old` 永远从该不可变 T_old 与当前快照求差。若
  revision 未动但通知改变：新读取的 token 不同，新旧基线并存；旧 token 仍报告
  `delta.changes.ui_messages/new values`，重复同旧 token 的重试仍报告差异，不能因
  之前一次查询写过当前槽就变成 `changed:false`。token 本身仍不编码可见内容。
- 正确性取舍：每个不同快照（包括瞬时通知）占独立 LRU 槽，16 槽上限不变，因此
  高频通知可能更早逐出旧 token，之后明确 `baseline_expired` 并完整重建。delta
  仍先构建完整当前快照再求差，只节省返回量，不宣称原生读取/计算更快。

### 15.5 版本门禁与本轮验证边界

- v0.5.1 当时令 `uoc2_mcp/session.EXPECTED_BRIDGE_VERSION` 直接取包 `__version__`，
  server、`dsh-bundle/package.json` 与 `bridge.BRIDGE_VERSION` 都为 `0.5.1`；修正
  v0.5.0 server 仍期望 `0.3.0` 导致新桥接被错拒的门禁失配。**v0.5.2 为 domain-only
  热修：包/server 为 `0.5.2`，bridge 仍 `0.5.1`，期望常量也保持 `0.5.1`（见 §16.4）。**
- 新增 `tests/test_v051.py` 11 项组合回归；全套离线/模拟/原生形状测试 159 项通过，
  ruff/py_compile 通过。**本轮未启动或推进真实战局，新多步路径/原生重验/通知
  不可变基线尚未实机复验**；需重开 MCP 会话并完全重启游戏加载新 server+bridge，
  下一场先用小计划验证后再正式对局。未改原生存档、游戏文件、CUA 或权限。

## 16. v0.5.2：完整地形层与“有单位无地图格”修复

### 16.1 根因事实：原生 get_terrain_data 不是整张地图

- 实机霸王行动/盟军/第1回合/revision `1:0:1`（0 动作）中，`uoc2_list_units` 与
  原生单位对象给出 `(30,29)/(32,29)/(33,29)/(36,29)` 四个单位，而修复前
  `uoc2_get_map` 与 `uoc2_get_situation` 同 bbox `[28,27,38,31]` 都只有 55 格中的
  15 格，缺口全为 `CLR`。`uoc2_get_map(rich=true)` 同样少格，因此不是文本排版、
  层间坐标或单一 FOW 问题。
- 静态读取游戏 pyc：`Game.get_terrain_data()` 调用
  `vector_map.get_terrain_data(uvs=get_positionable_uvs())`；`VectorMapBase` 的该
  方法调用 `_get_terrain_data(get_terrain(), lambda t: t in _sea_types or t == T_CLR, uvs=uvs)`，
  只返回城镇/森林/沼泽等非 `CLR`、非海域特征，再由 `Game` 补工事、天气名和城市
  废墟。它是有意稀疏的**特征/富化索引**，并非地表全量。MCP 错把它当全图，按
  `terrain.get(uv)` 判空；`terrain/control/forces/visibility` 被填空格，后续
  `notable_keys` 也永不收集这些格上的单位/目标。不是游戏把单位放在无地图格，
  **数据一直都在，MCP 丢弃了默认平地。**

### 16.2 修复契约

- `bridge/domain.py:_full_terrain_data(view)` 是地图/态势/路网/远程侦察共用的
  完整地形入口。它先保留 `view.get_terrain_data()` 的真实富化对象（工事、雪、
  废墟等），再从 `_native_terrain_backend(view)` 的向量地图
  `get_terrain()` + `_get_terrain_data(array, lambda _: False)` 取已分配完整格
  （包括 `CLR/SEA/COAST`）。不传 uvs 让原生 helper 用完整 allocated hex range。
  仅当现有原生项 `terrain_name` 为空且有 fort 占位时，复制项并补取真实
  terrain_name，保留 fort 且不修改游戏原生对象。若完整层探测失败，保留已获取
  的真实稀疏数据并返回，不编造符号、不使只读工具失败。
- 四个调用点必须用完整层：`get_map` 的 tiles、`_situation_from_view` 的图层与
  notable 判定、`_collect_transport` 的探测起点、`_special_internal_options`
  里 `long_range_recon` 的候选枚举。前两者直接造成地图/单位矛盾；后两者是同一
  稀疏错误对原生路网边和侦察候选的漏枚举，一并修正。`SEA/COAST` 等并不因此
  可进入或可被侦察：仍由原生 predicate 决定；这里只是恢复原生地表输入。
- `get_situation.scope.hexes/bbox` 由完整地形分配求范围；bbox 内缺格只应表示该
  坐标真的没有分配地形（或 native 层真的未提供该类型），不能再把默认 `CLR`
  标成“no map tile”。`terrain` 的 `.` 是开阔地、`~` 是水域，不等于缺失。
  其余固定座位 FOW、控制权、单位筛选、bbox 裁剪、增量 token 等契约都不变。

### 16.3 实机只读复查结果

- 热加载修复后的 domain，用新启动的 MCP 进程对同一局再次只读调用；没有改局。
  `uoc2_status` 再读仍 `allies/turn1/revision 1:0:1`（0 动作），bbox 内
  `get_map` 从 **15→55/55** 格（11×5），`notable_hexes` 从 3→7。四坐标逐层：
  `(30,29) terrain=. control=+ forces=F visibility=V` 且 notable 有 friendly unit
  556；`(32,29)/(33,29)/(36,29)` 均为 `terrain=. control=- forces=E visibility=V`，
  notable 分别带可见敌军 559/558/560。城市 34,30 等原特征格继续正确。
- 同一 bbox 的 rich transport 边数 roads 7→14、rail 8→13、rivers 16→23，
  functional_bridges 6 不变。这证明稀疏地形还漏掉了平地起点的边探测；增加的
  枚举来自原生 predicate 对完整起点的探测，不把它冒称人工逐边验证的唯一真值。
  `uoc2_list_units` 仍为 7 个，不因修图而改单位/FOW。

### 16.4 版本、验证与边界

- 这次只改 `bridge/domain.py`（运行时热加载）+ server 工具说明/schema 文档/测试，
  不改 bridge.py 线协议。包/server 版本与 bundle 为 **`0.5.2`**，`BRIDGE_VERSION`
  仍为 **`0.5.1`**，`EXPECTED_BRIDGE_VERSION="0.5.1"`；新 v0.5.2 MCP 进程可连上
  当前 v0.5.1 bridge，已经在原进程热加载的 domain 修复可直接使用。旧活跃 MCP
  工具进程仍是旧 server 代码，需要新会话/重启 MCP client；无需仅为这个 domain
  热修重开游戏。以后重开游戏仍从源文件加载 bridge 0.5.1。
- 新增 `tests/test_v052.py` 6 项纯离线回归，覆盖：稀疏特征+fort 占位补全且不
  覆盖富化 fort/名、完整层探测失败不编造、综合层 terrain/forces/visibility/
  notable 四坐标形状、`get_map` 全格、平地起点道路枚举、远程侦察候选。
  全套 **165 tests OK**，ruff/py_compile 通过；另做了上面实际运行中游戏的只读
  复查，未执行任何动作、未结束回合、未改存档或游戏数据。战前准备写动作仍未实现。

## 17. v0.5.3：AP 是手册三态，不是可相减的点数

### 17.1 事故与规则结论

- 用户报告第2回合美军 unit 237（美国第90步兵师）从 `[28,28]` 到 `[29,29]`：
  路线、终点、MP `3→0` 一致，无新敌/情报，却因 predicted AP 0 / observed AP 1
  触发 `unexpected_action_points`。只读 `uoc2_status` 确认战后仍 `allies/turn2/
  revision 2:0:89`；`uoc2_get_unit(237)` 当前 `[29,29], mp=0, ap=1, actionable=false`。
- 查阅用户提供的手册 `D:\dsh\Manual - Unity of Command II - Revision 9.pdf`
  §3.2（PDF第19–20页）：每单位每回合恰好一个 AP，只有 **available/locked/expended**
  三态；AP 可攻击或换额外移动；**只有实际移动到需要 extended movement 的格才消耗
  AP**。切换轮廓不消耗。故扩展移动后 AP 耗尽符合规则，并不存在“尚余1 AP”。
- 原生 pyc 核对：`uoc2.constants.ap_none=0, ap_conv=1, ap_lock=2, ap_full=3`。
  `GameProxy.is_unit_actionable` 以 `mp>0 or ap not in (ap_none, ap_conv)` 判断；
  `_attack_feasible` 用 `ap_full/ap_lock`。即 0 与1都是不可再用的 expended，
  1只是记录 AP 曾被转换为机动 MP；2 locked 可用于有限行动但不能扩展移动；3 available。
- 原生两条路径原始码不同：`Game.route_to_data → UnitNode.get_unit_mp_ap` 在延长
  机动用掉额外池时返回 `ap_none(0)`；实际 `Move._move_traverse` 的 `_ap_used`
  分支写 `_new_ap=ap_conv(1)`，`_apply_unit_move` 赋给 `unit.ap`。二者都让单位
  耗尽 AP，原生行动资格判定等价。**不是路线或MP规则出错；MCP 的错误在于把原生
  状态码当 AP 点数比较，导致语义等价0→1误报。**

### 17.2 输出与守卫契约

- raw 字段 `action_points`、`action_points_after`、`planned_action_points_after`、
  `observed_action_points_after` 是原生枚举码，不是“剩余点数”，保留以兼容与取证。
  对外新增规范字段 `action_points_state`（单位摘要/详情/态势/`_unit_state`）与
  preview 的 `action_points_before_state/action_points_after_state`：
  **0/1→`expended`, 2→`locked`, 3→`available`**。再加 `*_native_state` 保留旧细码
  `spent_or_unavailable/conversion/locked/available`；slim `now_visible` state_keys
  也保留 `action_points_state`。
- 实际与计划 `move_outcome` 增 `planned/observed_action_points_after_state` 和
  `_native_state`。`action_points_match_plan` 仅比较规范三态；只有一方缺失时 None。
  `action_points_raw_codes_match` 单独保留原始码相等性（不是守卫）。
  `action_points_comparison:"manual_state_not_raw_enum_code"` 与 `action_points_note`
  明确说明。若预测0/实际1：两规范态均 expended、raw_codes_match=false、
  action_points_match_plan=true，不触发 `unexpected_action_points`；raw变化仍在
  `changed_units.changes.action_points` 及状态 from/to中可见。
- 真实语义差异仍停：预测 locked(2) 实际 available(3)、预测 expended 实际可用等
  `action_points_match_plan:false` 继续触发守卫。preview 的 `attack_forecast_available_after_move`
  按规范态是否 locked/available 判断，不按 raw 数字集合猜测。

### 17.3 验证、版本与边界

- 新增 `tests/test_v053.py` 3项：原生四码到手册三态/细码映射；用户事故形状
  mp3/ap3/xmove1，extended-only preview raw0、实际 Move 写 raw1 的 execute 全链路，
  断言 planned/observed raw0/1、两 state expended、native细码不同、raw match false、
  semantic match true、无 AP 守卫；真实 locked→available 差异仍触发。
  旧 v0.4 合成测试的预期同步纠正：raw1 的规范状态为 expended（细码 conversion）；
  raw2 locked vs raw3 available 仍为真实差异。
- 实机仅只读：热加载 domain 后 unit237 `ap1→state expended/actionable:false`；
  unit113 的 extended-only 候选 `[30,31]` preview raw0→state expended、
  `native_state spent_or_unavailable`、`attack_forecast_available_after_move:false`；
  可由普通MP完成的 `[30,29]` raw3→available。未执行动作/结束回合；状态仍2:0:89。
- 全套 **168 tests OK**，ruff/py_compile 通过。包/server/bundle **`0.5.3`**，
  bridge 协议/`BRIDGE_VERSION`/`EXPECTED_BRIDGE_VERSION` 保持 **`0.5.1`**，运行中游戏
  已热加载 domain；开新 MCP 会话加载0.5.3即可，不必因本次修复重开当前游戏。
  未改存档、游戏数据、CUA；战前准备写动作仍未实现。

## 18. v0.5.4：HQ 桥动作的 uvt 契约

### 18.1 事故、原生数据形态与根因

- 用户以 `option_id o642119528` 提交 `bridge_repair` 得
  `MultipleInvalid: None for dictionary value @ data['uvt']`，动作未生效；
  当前回合2、revision `2:0:95`、event_cursor60。
- 只读枚举 HQ22 `bridge_repair`：修复前 public option 的 `uvt` 为
  `[[44.79861933349609,53.358208125732425],1]`。原生 pyc：
  `HQState.repeairable_bridges`/`destroyable_bridges` 返回
  `(bridge.position, river_type)`；`bridge.position` 是桥梁世界坐标，第二项是
  河流类型，**不是方向**。`creatable_bridges` 同属桥位族。MCP 当时把整对
  `tuple(position)` 直接当 uvt，option_id 规范动作也记录了错误嵌套值。
- 原生 `tools.data_validation.uvt_schema` 是
  `All(ExactSequence(nonnegative_int, nonnegative_int, In(0,1,2)), Coerce(tuple))`：
  恰为三个非负整数、方向0/1/2。原嵌套浮点坐标对使 schema 转换失败，于是
  voluptuous 报该错误。原生 UI `on_lmbd__bridges` 会先调用
  `vector_map.hexmap.coordinate_to_uvt(bridge.position)` 再发送 `(hq_id,uvt)`。

### 18.2 归一化与校验契约

- 新增 `_normalise_native_uvt(value)`：拒绝布尔、浮点非整数、负数、长度不为3、
  方向不在0/1/2的值；成功返回精确的 Python `(u:int,v:int,d:int)`。
  `_native_bridge_uvt(view,position)`：若 position 本身或其第一项已经是合法三元组，
  接受为 uvt（兼容 GameData wrapper/测试替身）；否则把 position 的第一项世界
  坐标交给 `hexmap.coordinate_to_uvt`，校验后返回三元组。**绝不把第二个
  river_type 当 direction。**
- `_hq_internal_options` 对 `bridge_repair/bridge_destroy/bridge_create` 都用该函数：
  public `uvt:[u,v,d]` 是精确 ints，内部 args 的 uvt 是同一 tuple；无法转换的
  位置不发布成选项，在 `query_errors` 记 `positions_method[index]` 诊断。
  `_normalise_hq_lookup` 对直接/规范动作重复校验；非法旧格式在 MCP 层报
  `invalid_argument`，不会再把 voluptuous 内部错误泄漏给模型。
- `option_id` 的 `_canonical_option_action`、`_hq_match` 的 public→args 匹配及最终
  `action_bridge_*` 分发使用同一合法三元组。旧格式选项编号随 domain 重载清空；
  调用方必须重新枚举并使用新 ID，不能复用出错编号。public uvt 为坐标/方向，
  不是像素坐标、不是 `(xy,river_type)`。

### 18.3 实机只读复查与验证

- 热加载后同一批原生位置：HQ21 四个 repair 选项
  `[37,31,1]、[38,30,1]、[29,30,1]、[33,30,2]`；报告选项原坐标
  `[44.79861933349609,53.358208125732425]` 的 river_type=1，其 HQ22 新选项为
  **`uvt:[29,30,1]`**（原第二项为1只是巧合）。另一处原 river_type=2 的原生
  位置转换后 direction=1（`[38,30,1]`），证明旧字段顺序确实错误。HQ21的
  destroy/create 也全部为三元组，`query_errors:[]`。新 HQ22 repair 选项只读
  `preview_action({option_id})` 返回 `legal:true,kind:bridge_repair,hq_id:22,
  cp_cost:2,uvt:[29,30,1],revision:"2:0:95"`。没有实际提交修桥，状态/动作数不变。
- 新增 `tests/test_v054.py` 3项：事故 world-coordinate/river_type 对转为
  `(37,31,1)`，拒绝旧嵌套/浮点/坏方向；三类桥动作 public 与 args 都是合法三元组；
  `_hq_match` 与 `_normalise_hq_lookup` 验证三元组并拒绝旧格式。全套
  **171 tests OK**，ruff/py_compile 通过。
- 包/server/bundle **`0.5.4`**，bridge 协议/`BRIDGE_VERSION`/期望仍 **`0.5.1`**；
  运行中游戏已热加载 domain，新开 MCP 会话加载0.5.4后**重新读取 HQ 桥选项**即可，
  无需为本次修复重开游戏。未改存档、游戏数据、CUA；准备阶段写动作仍未实现。

## 19. v0.5.5：终局最后一页的原生归档回读

### 19.1 已确认的用户可见事实

- 用户报告在 `phase:"finished"`、revision `11:1:774` 已读完整历史共691条，
  最后是盟军第11回合 `ar_ord=731`，之后没有轴心第11回合行动；但终局地图显示
  轴心确实完成了最后一轮，五支盟军单位、19点战力降到只剩第79步兵师3点。
- 本次只读探针在同一现场确认：`game.turn=11`、`game.phase=1`、
  `game.completed=true`、`game.ar_ord=774`、`game.ar_list=[]`，UI代理最后动作对象
  为原生 `EndTurn(ar_type="end_turn", ar_ord=773, _complete=false)`。世界控制器停在
  `active.turn_transition`，原生失败结算模态框仍打开。未修改或代替用户点任何按钮。

### 19.2 原生保存机制与 MCP 疏漏

- 原生 `Game.apply_action_record` 在应用前先 `ar_list.append(stored_ar)` 并递增
  `ar_ord`。`EndTurn.apply` 则先把仍含终局半回合的 `ar_list` 经
  `save_archive_ar_list()` 写入**本局当前的回合归档子目录**的 `ar_list.yml`，然后
  执行 `game.ar_list=[]`。若不是最后半回合，UI随后会 `action_start_turn`；
  若是 `turn==num_turns` 且 `phase==1`，则调用 `end_this_game(false)` 直接完成。
- `HistoryProxy.__init__` 的初始 `_ar_list` 只从当前 `game.ar_list` 复制。
  `HistoryProxy._set_on_turn(turn,phase)` 调用原生
  `Game.get_start_turn_state(turn,phase,add_history=False)`；该函数在当前游戏
  `completed=true` 时会读归档的 `ar_list.yml`（不再使用内存空列表）。
  MCP旧 `_history_from_view` 新建代理后只调 `set_prev_turn()` 逐页向前，从未重开
  被清空的终局页，所以691条止于731而缺少归档中已有的39条轴心行动。
- **结论：是 MCP 读取遗漏，不是游戏原生战史未保存，也不是需要先点“继续”或回主菜单。**
  数据在停止时的现场已可读。进入主菜单可能结束世界会话，不应为诊断或读取而这样做。
- 归档页只含非边界玩家行动。`HistoryProxy._filter_ar_list` 会排除
  `start_turn/end_turn/end_game/...`，因此终局页恢复后首条是734，末条772，
  732/733等边界和773的 `end_turn`不是漏掉的玩家行动。全史730条是原生过滤口径。

### 19.3 修复契约与安全边界

- 新增 `_reload_saved_terminal_history_page(history)`。只在 `postgame_full` 为真且
  新建代理的 `_ar_list` 为空时，调用同一代理的原生 `_set_on_turn(current_turn,
  current_phase)`；否则不调用。该调用只重读已存在归档来重新绑定代理的只读快照，
  不调用游戏动作、不推进回合、不改 `game.ar_list`、不写存档。
- 若终局发生在半回合中且 `_ar_list` 非空，不得用较旧的开始回合归档覆盖它；
  live 对局即使当前页为空也绝不调用恢复路径，保留原 fog-safe 拒绝。
- 成功时返回额外字段 `terminal_snapshot_reloaded_from_archive:true`；不成功或不适用的
  既有返回形状不变。恢复出的行仍走 `_public_history_record`，终局完整明细可见，
  `actor_faction`来自对应归档页的原生 `phasing_faction`。`complete:true`在修复后才
  与730条全史一致；旧实现漏页仍称完整属于 MCP 契约缺陷。
- 仅改MCP `domain.py`、版本元数据、工具说明/测试/文档；bridge协议与原生资源未动，
  不改CUA/截屏权限，不编写战报，不自动提交或重试任何游戏动作。

### 19.4 实机只读验证、测试与部署

- 当前进程热加载修复后，原会话的 `uoc2_get_extra_info(include=["history"])` 即恢复：
  `native_total_records:730`、`total_records:730`、`turn_range:{first:1,last:11}`、
  actor统计allies 298 / axis 432、`terminal_snapshot_reloaded_from_archive:true`；
  原691条仍在，新增整页轴心行动ordinal734–772共39条，无重复无更改。
- `history_actor:"axis",history_turn:11,history_limit:200` 返回39条：
  `suppressive_fire:1, move:24, combat:9, deploy:5`；首条734
  `suppressive_fire(att_id=218,dfe_id=213,hq_id=20)`，末条772
  `deploy(unit_id=232)`，均为 `visibility:"postgame_full"`、`actor_faction:"axis"`。
  修复前同筛选为0条。状态仍 `11:1:774`，未改变游戏状态。
- 新增 `tests/test_v055.py` 3项：空终局首页从归档重开，后恢复39条并得到正确的
  总条数/ordinal顺序/组计数/actor统计/战斗字段；半回合结束且页非空不被归档覆写；
  live空页不重开归档且只返回原有己方行。全套 **174 tests OK**，ruff/py_compile通过。
- 包/server/bundle **`0.5.5`**；`BRIDGE_VERSION`/`EXPECTED_BRIDGE_VERSION`仍 **`0.5.1`**，
  当前游戏domain已热加载，新开MCP会话加载0.5.5后直接重读历史即可，不必重开游戏或点继续。

## 20. v0.6.0 热座实时观战

本版需要重启旧版游戏桥接及 MCP 服务。带阵营的首次请求会将本地输入处理绑定到当前游戏的 UI 实例，`uoc2_launch_game` 也会发送该请求。仅在热座对局的行动方、画面所属阵营和 MCP 阵营一致，且处于行动或行动动画状态时启用观战。原生弹窗、交接、部署和人类回合保留游戏自身的输入处理。

- `uoc2_status.spectator` 提供 `active`、`inspecting_unit_id`、`auto_follow` 和 `error`。客户端判断能否下令仍以 `can_act` 为准。
- 点击命中单位后只记编号。显示时从当前阵营的 `get_visible_units()` 重新查找，并用原生 `_show_sheets` 展示。行动序号或动画阶段改变时刷新。观战不进入 `*.selected`，也不产生暂停 AI、撤销或下令信号。
- 主线程在处理完输入后、运行下一轮动画和协程前调度 `execute_action` 和 `end_turn`。尚未开始的过期写入会丢弃。原有的回合、版本、幂等和动作合法性检查继续执行。
- 手动镜头只影响动作开始时的自动平移。`_play_action_animation` 和原生动画状态继续运行，镜头标志在分发结束时恢复。动作已提交后，展示失败不回滚棋局。

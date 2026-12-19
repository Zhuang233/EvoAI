# T3 会话采集

在本技能的 `scripts/` 目录运行，使用 Python 3.11+ 标准库和支持 JSON 函数及 `unixepoch()` 的 SQLite。只读本机 T3，支持紧凑文本和 JSON。工具不调用 AI、不启动巡检，也不判断发言是否构成纠偏。

## 读取范围和回查

日常流程见 [SKILL.md](../SKILL.md)。`new` 默认只读新增用户发言。第一次没有确认位置，会从现存历史的开头读取。默认覆盖本机各项目、各工作树未删除的会话，含已归档会话，排除子代理。每批默认 50 条，按会话创建顺序、会话内活动位置排列。想先小范围查看可加 `--thread 会话ID` 或减小 `--limit`。

```bash
python3 -m t3_sessions new --observer growth-assistant --limit 20
```

`new --compact` 的短序号在同一本机进度库中可跨批次使用，自该消息最近一次紧凑读取起保留 7 天。`context 12` 回查序号 12，核对数据源、位置和消息 ID。失效时重新读取，已确认的历史可用 `query` 查找。短序号回查中 `>` 标出目标，状态指各消息所在轮次。

`new` 不加 `--compact` 仍返回 JSON。每条包含 `text` 原文、`member` 所属成员、`time` 时间、`previous_status` 上一轮执行状态，以及回查用的 `thread_id`、`position` 和 `message_id`。首轮的上一轮状态为 `null`。同一轮的追加发言共用上一轮状态。状态按读取时 T3 的可见执行轮次计算。

**按需回查**。下面的会话、位置和消息 ID 均为示例，替换为实际返回值。围绕某条消息读前 4 条和后 6 条，可核对用户当时的要求、成员的做法和后续结果。若位置与 ID 不符会报错，避免读错。也可临时只找该会话里的助手回复。

```bash
python3 -m t3_sessions context example-thread 27 --message-id example-message --before 4 --after 6
python3 -m t3_sessions query example-thread --speaker assistant --limit 10
```

- `context` 的位置从 0 起，计入工具等其他活动，因此消息位置可以不连续。前后范围按消息条数算。
- `query` 默认所有发言者。若 `next_after` 非空，将该值作为下次的 `--after`，保留原筛选条件。历史变化时各次查询可能看到不同快照。
- 两者都不写进度。详细结果还含发言者、当前轮次 `run_id` 和 `status`、来源会话、继承标志与 T3 原始流式标志。无对应轮次时状态为 `null`。不读取附件内容、工具输出或推理正文。消息原文可能含敏感信息，请勿将输出重定向到仓库。

## 确认与恢复

`ack` 会重读本批，核对内容和进度版本，全部通过才一次性提交。后来追加的消息留给下一批。批次失效、并发确认冲突或数据源读取异常时命令以非零码退出，请重新读取。若上次确认时终端中断，重新执行 `new` 可从最新已提交位置恢复。

## 按成员或发言者筛选

```bash
python3 -m t3_sessions new --observer growth-assistant --member rd-engineer --speaker all
python3 -m t3_sessions new --observer growth-assistant --member unknown
python3 -m t3_sessions query example-thread --member rd-engineer --speaker user
```

- `new` 和 `query` 支持 `--speaker user|assistant|agent|system|all`。用户侧消息按 T3 的 `createdBy` 区分本人、代理转发和系统输入，助手回复为 `assistant`。
- 用户发言开头的 `$角色名` 可指定或切换角色。其他成员代为创建会话时，首条任务开头的 `$角色名` 也可指定初始角色。后续代理转发、普通技能、正文提及和助手回复都不切换角色。入口允许前置空白，名称取自本仓库指向同名角色定义的技能。未识别时标为 `unknown`。角色归属不证明技能实际执行。
- 进度按数据源路径、观察者、成员筛选、发言者筛选及会话隔离。切换筛选条件可能再次看到历史消息。只改 `--thread` 或 `--limit` 仍沿用对应会话的进度。日常巡检建议固定 `new` 的筛选条件，临时调查用 `query` 或 `context`。
- 进度库在 `${XDG_STATE_HOME:-~/.local/state}/evoai/t3-sessions.sqlite`，保存位置、消息 ID、轮次 ID、角色、版本、短序号定位信息及待确认批次摘要，无会话正文。生成新批次时清理超过 7 天的旧批次。进度仅在本机生效。

## 数据边界与恢复

默认从 `~/.t3/userdata/statev2.sqlite` 读取，支持 `T3CODE_HOME`，或在子命令前指定 `--db /path/to/statev2.sqlite`。使用 SQLite `mode=ro`、`query_only` 和单次命令内的一致快照。运行中的服务使用 WAL，需能读取相应文件。不会调用可能标记子任务已送达的接口。

- 依据 T3 v2 的轮次和活动投影还原可见位置。排队、未开始即取消和已回滚的本地轮次隐藏。未结束的匹配流式消息留待下次，失败等终态可能只留下残文。正文直接读自消息活动，工具不截断长文。终端或调用方若限制输出，可减小批量或单独回查。
- 普通分叉按 `fork_run_ids_json` 逐层还原父轮次。继承消息只供回查，增量只交付本地消息。侧聊沿用分叉点角色，位置按 T3 从本地 0 开始。分支有独立进度。
- 续读先核对位置和 ID，匹配时沿用已确认角色。旧进度中的 `unknown` 会按代启动任务补认角色，已确认的发言不会因此重新交付。位置改变时按原消息 ID 重新定位，返回 `recovery` 标记 `relocated`。找不到 ID 且原轮次有明确 `rolled_back` 证据时，标记 `rescan`，重扫该会话并恢复身份，可能重复交付。即使重扫后没有匹配消息，也要确认非空批次才保存修正。只有缺失、锁定或读取失败等信号时保留原进度。若 T3 已彻底清除证据，工具无法自动判定删除。
- 依赖本机 T3 内部投影，已核对运行服务 0.1.16、投影版本 2。未验证其他版本、远端环境和历史迁移。升级后应重新抽查位置、可见性和字段，缺少必要字段或版本不符会报错。

## 验证

在 EvoAI 仓库根目录运行测试。

```bash
python3 -m unittest discover -s tests -v
```

自动化测试仅创建临时合成投影，覆盖角色切换、首遍字段、发言者筛选、跨会话分页、长文、进程重启、确认冲突、分叉、回滚和流式中断。实机抽查与分页复核结果见 EvoAI 项目地图 #101。未在真实会话上制造回滚、删除或中断。

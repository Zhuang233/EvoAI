---
name: t3-sessions
description: 增量读取 T3 会话、回查历史对话和管理阅读进度。
---

在本技能的 `scripts/` 目录执行命令。观察者使用自己的角色名。

## 增量观察

1. 读取新增用户发言，首次使用从历史开头读取。

```bash
python3 -m t3_sessions new --observer <角色名>
```

2. 根据需要回查消息前后文，不影响阅读进度。

```bash
python3 -m t3_sessions context <thread_id> <position> --message-id <message_id>
```

3. 整批处理完毕后，确认非空 `batch`。

```bash
python3 -m t3_sessions ack <batch> --observer <角色名>
```

`has_more` 为真时继续读取。未处理完整批时不要确认。
中断后重新读取即可。

## 其他操作（按需查阅）

仅在需要按成员筛选、查询历史、调整回查范围或处理异常时，
查阅 [references/usage.md](references/usage.md)。

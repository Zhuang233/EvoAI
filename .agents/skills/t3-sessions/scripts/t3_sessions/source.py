"""T3 Code v2 本地只读适配。position 按可见活动计数，不能直接用 ordinal。"""

from contextlib import contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sqlite3


class Unavailable(Exception):
    """无法核实历史时，拒绝推断删除或更新进度。"""


def role_names():
    # 从技能实际安装源查找同级角色入口，兼容按成员安装的软链接。
    skills = Path(__file__).resolve().parents[3]
    names = set()
    for path in skills.glob("*/SKILL.md"):
        name = path.parent.name
        if f".codex/agents/{name}.toml" in path.read_text(encoding="utf-8"):
            names.add(name)
    if not names:
        raise Unavailable("未找到 EvoAI 角色入口技能")
    return names


@contextmanager
def snapshot(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        version = db.execute("""
            SELECT schema_version FROM orchestration_v2_projection_metadata
            WHERE projection_name='thread-projections'
        """).fetchone()
        if version != (2,):
            raise Unavailable("无法核实 T3 v2 投影版本")
        yield History(db)
    finally:
        db.close()


@dataclass(frozen=True)
class Message:
    position: int
    message_id: str
    run_id: str | None
    speaker: str
    time: str
    text: str
    member: str
    source_thread_id: str
    status: str | None
    previous_status: str | None
    streaming: bool

    def checkpoint(self):
        return dict(position=self.position, message_id=self.message_id,
                    run_id=self.run_id, member=self.member)


class History:
    def __init__(self, db):
        self.db = db
        self.roles = role_names()
        self.threads = {
            tid: (deleted, json.loads(lineage or "{}"), json.loads(ids) if ids else None)
            for tid, deleted, lineage, ids in db.execute("""
                SELECT thread_id, deleted_at, json_extract(payload_json,'$.lineage'),
                       fork_run_ids_json
                FROM orchestration_v2_projection_threads ORDER BY created_at, thread_id
            """)
        }

        # 只认代理新建的独立会话。按原始顺序找首条输入，回滚后不能把转发当成启动任务。
        self.launch_items = {item_id for (item_id,) in db.execute("""
            SELECT (SELECT i.turn_item_id FROM orchestration_v2_projection_turn_items i
                    WHERE i.thread_id=t.thread_id AND i.type='user_message'
                    ORDER BY i.ordinal, i.turn_item_id LIMIT 1)
            FROM orchestration_v2_projection_threads t
            WHERE json_extract(t.payload_json,'$.createdBy')='agent'
              AND json_extract(t.payload_json,'$.lineage.relationshipToParent') IS NULL
        """)}

    def targets(self, thread):
        if thread is not None:
            if thread not in self.threads or self.threads[thread][0]:
                raise Unavailable("指定会话不存在或已删除")
            return [thread]
        return [tid for tid, (deleted, lineage, _) in self.threads.items()
                if not deleted and lineage.get("relationshipToParent") != "subagent"]

    def _lineage(self, thread):
        # 从根到叶，父会话仅限分叉当时记录的轮次，不能使用父会话当前游标。
        chain = []
        runs = None
        seen = set()
        while True:
            if thread in seen or thread not in self.threads:
                raise Unavailable("无法核实分叉链")
            seen.add(thread)
            _, lineage, ids = self.threads[thread]
            chain.append((thread, runs, lineage.get("sideChat")))
            if lineage.get("relationshipToParent") != "fork":
                if ids is not None:
                    raise Unavailable("分叉元数据不完整")
                return reversed(chain)
            if not isinstance(ids, list) or len(set(ids)) != len(ids):
                raise Unavailable("缺少可靠的分叉轮次")
            runs = ids
            thread = lineage.get("parentThreadId")

    def _runs(self, thread, frozen):
        rows = self.db.execute("""
            SELECT run_id, status, json_extract(payload_json,'$.startedAt')
            FROM orchestration_v2_projection_runs WHERE thread_id=? ORDER BY ordinal
        """, (thread,))
        rows = list(rows)
        known = {rid for rid, _, _ in rows}
        runs = {rid: status for rid, status, started in rows
                if status != "queued" and (status != "cancelled" or started)}
        if frozen is not None:
            if not runs.keys() >= set(frozen):
                raise Unavailable("分叉所需的父轮次暂不可读")
            return known, {rid: runs[rid] for rid in frozen}
        return known, {rid: status for rid, status in runs.items() if status != "rolled_back"}

    def rolled_back(self, thread, run_id):
        return self.db.execute("""
            SELECT status FROM orchestration_v2_projection_runs
            WHERE thread_id=? AND run_id=?
        """, (thread, run_id)).fetchone() == ("rolled_back",)

    def _timeline(self, thread):
        # 先只取活动索引。续读时可核对位置，无须读取旧正文。
        previous = None
        position = 0
        chain = list(self._lineage(thread))
        first = max((i for i, (_, _, side) in enumerate(chain) if side), default=0)
        for index, (source, frozen, side_chat) in enumerate(chain):
            if side_chat:
                position = 0
            elif index:
                position += 1  # synthetic fork
            known, runs = self._runs(source, frozen)
            prior = {}
            for rid, status in runs.items():
                prior[rid] = previous
                previous = status
            seen = set()
            items = self.db.execute("""
                SELECT turn_item_id, run_id, type
                FROM orchestration_v2_projection_turn_items
                WHERE thread_id=? ORDER BY ordinal, turn_item_id
            """, (source,))
            for item_id, rid, kind in items:
                if rid is not None and rid not in known:
                    raise Unavailable("活动所属轮次暂不可读")
                if (rid is not None and rid not in runs) or (rid is None and frozen is not None):
                    continue
                seen.add(rid)
                if kind in ("user_message", "assistant_message"):
                    # 侧聊保留父身份，T3 活动位置只从侧聊本地开始。
                    yield (position if index >= first else None, source, item_id,
                           kind, rid, runs.get(rid), prior.get(rid))
                position += 1
            if frozen is not None and not set(frozen) <= seen:
                raise Unavailable("分叉所需的父活动暂不可读")

    def _message(self, item_id):
        row = self.db.execute("""
            SELECT i.payload_json, m.created_at
            FROM orchestration_v2_projection_turn_items i
            LEFT JOIN orchestration_v2_projection_messages m
              ON m.message_id=json_extract(i.payload_json,'$.messageId')
            WHERE i.turn_item_id=?
        """, (item_id,)).fetchone()
        if row is None:
            raise Unavailable("消息暂不可读")
        return json.loads(row[0]), row[1]

    def _role(self, body):
        entry = re.match(r"\s*\$([a-zA-Z0-9_-]+)", body)
        return entry[1] if entry and entry[1] in self.roles else None

    def messages(self, thread, checkpoint=None):
        timeline = list(self._timeline(thread))
        member = "unknown"
        if checkpoint:
            member = checkpoint["member"]
            for i, (pos, source, item_id, *_) in enumerate(timeline):
                # 旧版可能已确认过代启动会话。只补读启动任务，不重放已读消息。
                if member == "unknown" and item_id in self.launch_items:
                    launch, _ = self._message(item_id)
                    if launch.get("createdBy") == "agent":
                        member = self._role(launch["text"]) or member
                if source == thread and pos == checkpoint["position"]:
                    if self._message(item_id)[0]["messageId"] == checkpoint["message_id"]:
                        timeline = timeline[i+1:]
                        break
            else:
                # 位置失效。调用者核对整个会话的 ID，必要时查回滚证据。
                return None
        result = []
        for pos, source, item_id, kind, rid, status, previous in timeline:
            item, created = self._message(item_id)
            speaker = "assistant" if kind == "assistant_message" else item.get("createdBy")
            if speaker not in ("user", "assistant", "agent", "system"):
                raise Unavailable("无法核实消息创建者")
            body = item["text"]
            stamp = created or item.get("startedAt")
            if not isinstance(body, str) or not item["messageId"] or not stamp:
                raise Unavailable("消息字段不完整")
            if speaker == "user" or (speaker == "agent" and item_id in self.launch_items):
                member = self._role(body) or member
            if pos is not None:
                result.append(Message(pos, item["messageId"], rid, speaker, stamp, body,
                                      member, source, status, previous,
                                      bool(item.get("streaming"))))
        return result

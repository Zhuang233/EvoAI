"""增量读取与显式确认。正文只用于本次返回和批次核对，不写入进度库。"""

from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
import json
import sqlite3

from .source import Unavailable


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(data):
    return sha256(encode(data).encode()).hexdigest()


@contextmanager
def progress(path):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(path)
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS cursors(
                scope TEXT, thread TEXT, revision INTEGER, checkpoint TEXT,
                PRIMARY KEY(scope, thread))""")
            db.execute("""CREATE TABLE IF NOT EXISTS pending(
                batch TEXT PRIMARY KEY, scope TEXT, plan TEXT, created INTEGER)""")
            # 序号独立于批次和观察者，过期清理后也不能分配给其他消息。
            db.execute("""CREATE TABLE IF NOT EXISTS refs(
                id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, thread TEXT,
                position INTEGER, message_id TEXT, touched INTEGER,
                UNIQUE(source, thread, position, message_id))""")
            yield db
    finally:
        db.close()


def matches(m, member, speaker):
    return (member is None or member == m.member) and (speaker == "all" or speaker == m.speaker)


def detail(m, thread):
    return dict(asdict(m), thread_id=thread, inherited=m.source_thread_id != thread)


def query(history, thread, member, speaker, after, limit):
    history.targets(thread)
    rows = [m for m in history.messages(thread)
            if m.position > after and matches(m, member, speaker)]
    return {"messages": [detail(m, thread) for m in rows[:limit]],
            "next_after": rows[limit - 1].position if len(rows) > limit else None}


def context(history, thread, position, message_id, before, after):
    history.targets(thread)
    rows = history.messages(thread)
    for i, m in enumerate(rows):
        if m.position == position and (message_id is None or message_id == m.message_id):
            return {"messages": [detail(x, thread)
                                 for x in rows[max(0, i-before):i+after+1]]}
    raise Unavailable("指定位置没有对应消息，请按最新位置核实")


def number_messages(db, source, messages):
    """同一条消息重读时沿用序号。只保存 context 所需的定位信息。"""
    db.execute("DELETE FROM refs WHERE touched < unixepoch() - 604800")
    for m in messages:
        key = (source, m["thread_id"], m["position"], m["message_id"])
        row = db.execute("""UPDATE refs SET touched=unixepoch()
            WHERE source=? AND thread=? AND position=? AND message_id=?
            RETURNING id""", key).fetchone()
        if row:
            m["ref"] = row[0]
        else:
            m["ref"] = db.execute("""INSERT INTO refs
                (source,thread,position,message_id,touched) VALUES(?,?,?,?,unixepoch())""",
                key).lastrowid


def locate(db, source, ref):
    row = db.execute("""SELECT thread,position,message_id FROM refs
        WHERE id=? AND source=? AND touched >= unixepoch() - 604800""",
        (ref, source)).fetchone()
    if not row:
        raise Unavailable("短序号不存在、已过期或与数据源不符，请重新读取")
    return row


def resume(history, thread, checkpoint):
    rows = history.messages(thread, checkpoint)
    if rows is not None:
        return rows, checkpoint, None
    rows = history.messages(thread)
    for i, row in enumerate(rows):
        if row.source_thread_id == thread and row.message_id == checkpoint["message_id"]:
            return rows[i+1:], row.checkpoint(), "relocated"
    if history.rolled_back(thread, checkpoint["run_id"]):
        return rows, None, "rescan"
    raise Unavailable("未找到已确认消息且无回滚证据，保留进度，请重试")


def page(history, db, scope, thread, limit):
    """只在匹配的最后一条处截断。流式消息未完成时，保留下次读取机会。"""
    state = db.execute("SELECT revision, checkpoint FROM cursors WHERE scope=? AND thread=?",
                       (scope, thread)).fetchone()
    revision, checkpoint = state or (0, "null")
    _, _, member, speaker = json.loads(scope)
    rows, end, recovery = resume(history, thread, json.loads(checkpoint))
    output = []
    more = False
    for m in rows:
        if m.source_thread_id != thread:
            continue
        if not matches(m, member, speaker):
            continue
        # 失败或中断后 T3 可能留下 streaming 标志。终态的残文仍可按需回查。
        if m.streaming and m.status not in {"completed", "failed", "interrupted", "cancelled"}:
            break
        if len(output) == limit:
            more = True
            break
        if speaker == "user":
            output.append(dict(thread_id=thread, position=m.position, message_id=m.message_id,
                               member=m.member, time=m.time, previous_status=m.previous_status,
                               text=m.text))
        else:
            output.append(detail(m, thread))
        end = m.checkpoint()
    change = None
    if output or recovery:
        change = dict(revision=revision, end=end, recovery=recovery, count=len(output),
                      fingerprint=digest(output))
    return output, change, more


def collect(history, db, scope, thread, limit):
    messages, plan = [], {}
    more = False
    for tid in history.targets(thread):
        rows, change, more = page(history, db, scope, tid, limit - len(messages))
        messages.extend(rows)
        if change:
            plan[tid] = change
        if more:
            break
    batch = None
    if plan:
        batch = digest([scope, plan])
        db.execute("DELETE FROM pending WHERE created < unixepoch() - 604800")
        db.execute("INSERT OR REPLACE INTO pending VALUES(?,?,?,unixepoch())",
                   (batch, scope, encode(plan)))
    return {"messages": messages, "batch": batch, "has_more": more,
            "recovery": {t: c["recovery"] for t, c in plan.items() if c["recovery"]}}


def confirm(history, db, source, observer, batch):
    # 串行核对本地进度。任一会话失效，整批回滚。
    db.execute("BEGIN IMMEDIATE")
    entry = db.execute("SELECT scope,plan FROM pending WHERE batch=?", (batch,)).fetchone()
    if not entry or json.loads(entry[0])[:2] != [source, observer]:
        raise Unavailable("批次不存在、已过期或与观察者及数据源不符")
    scope, raw = entry
    plan = json.loads(raw)
    for thread, change in plan.items():
        history.targets(thread)
        _, actual, _ = page(history, db, scope, thread, change["count"])
        if actual != change:
            raise Unavailable("历史或进度已变化，未确认，请重新读取")
        db.execute("INSERT OR REPLACE INTO cursors VALUES(?,?,?,?)",
                   (scope, thread, change["revision"] + 1, encode(change["end"])))
    db.execute("DELETE FROM pending WHERE batch=?", (batch,))
    return {"confirmed": sum(c["count"] for c in plan.values()), "threads": len(plan)}

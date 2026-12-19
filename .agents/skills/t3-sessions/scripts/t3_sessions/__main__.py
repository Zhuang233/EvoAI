"""只读采集本机 T3 Code 会话。使用示例见 t3-sessions 技能的 references/usage.md。"""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

from .collector import collect, confirm, context, encode, progress, query
from .source import snapshot, Unavailable


def number(raw):
    value = int(raw)
    if value < 0:
        raise argparse.ArgumentTypeError("需要非负整数")
    return value


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(os.getenv("T3CODE_HOME", "~/.t3"))
                        / "userdata/statev2.sqlite", help="T3 本机数据库（只读）")
    sub = parser.add_subparsers(dest="action", required=True)
    new = sub.add_parser("new", help="按观察者读取一批新增消息")
    new.add_argument("--thread", help="仅限指定会话")
    ack = sub.add_parser("ack", help="确认整批处理完毕")
    ack.add_argument("batch")
    for cmd in (new, ack):
        cmd.add_argument("--observer", required=True)
    find = sub.add_parser("query", help="临时筛选会话消息，不影响进度")
    find.add_argument("thread")
    find.add_argument("--after", type=number, default=-1, help="排除该位置及更早的活动")
    for cmd in (new, find):
        cmd.add_argument("--member", help="角色入口名或 unknown，默认全部")
        cmd.add_argument("--speaker", choices=("user", "assistant", "agent", "system", "all"),
                         default="user" if cmd is new else "all")
        cmd.add_argument("--limit", type=number, default=50)
    around = sub.add_parser("context", help="按活动位置回查消息及执行状态")
    around.add_argument("thread")
    around.add_argument("position", type=number)
    around.add_argument("--message-id", help="同时核对位置上的消息 ID")
    around.add_argument("--before", type=number, default=2)
    around.add_argument("--after", type=number, default=2)
    args = parser.parse_args()
    if not getattr(args, "limit", 1) or not getattr(args, "observer", "-").strip():
        parser.error("limit 必须大于零，observer 不能为空")
    return args


def run(args):
    source = args.db.expanduser().resolve()
    with snapshot(source) as h:
        if args.action == "context":
            return context(h, args.thread, args.position, args.message_id, args.before, args.after)
        if args.action != "ack" and args.member not in h.roles | {None, "unknown"}:
            raise Unavailable("未知筛选成员，可用 " + ", ".join(sorted(h.roles | {"unknown"})))
        if args.action == "query":
            return query(h, args.thread, args.member, args.speaker, args.after, args.limit)
        home = Path(os.getenv("XDG_STATE_HOME", "~/.local/state")).expanduser()
        path = home.resolve() / "evoai/t3-sessions.sqlite"
        if path.resolve() == source or (path.exists() and path.samefile(source)):
            raise Unavailable("进度库不能与历史库相同")
        with progress(path) as db:
            if args.action == "ack":
                return confirm(h, db, str(source), args.observer, args.batch)
            scope = encode([str(source), args.observer, args.member, args.speaker])
            return collect(h, db, scope, args.thread, args.limit)


def main():
    os.umask(0o077)
    try:
        print(encode(run(arguments())))
    except Unavailable as error:
        sys.exit(str(error))
    except (sqlite3.Error, OSError, KeyError, TypeError, json.JSONDecodeError) as error:
        sys.exit(f"读取或校验失败（{type(error).__name__}），请核实 T3 投影及进度库后重试")


if __name__ == "__main__":
    main()

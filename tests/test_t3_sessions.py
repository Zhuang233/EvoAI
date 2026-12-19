"""只用合成的 T3 v2 投影。每次命令都重新打开历史和进度库。"""

from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools.t3_sessions.__main__ import arguments, run
from tools.t3_sessions.source import snapshot, Unavailable


PREFIX = "orchestration_v2_projection_"


def ids(page):
    return [row["message_id"] for row in page["messages"]]


class Sessions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "test #1.sqlite"
        self.state = self.root / "evoai/t3-sessions.sqlite"
        env = patch.dict(os.environ, XDG_STATE_HOME=temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.db = sqlite3.connect(self.source)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE @metadata(projection_name, schema_version);
            INSERT INTO @metadata VALUES ('thread-projections',2);
            CREATE TABLE @threads(thread_id PRIMARY KEY, created_at, deleted_at,
                                  payload_json, fork_run_ids_json);
            CREATE TABLE @runs(run_id PRIMARY KEY, thread_id, ordinal, status, payload_json);
            CREATE TABLE @turn_items(turn_item_id PRIMARY KEY, thread_id, run_id,
                                     ordinal, type, payload_json);
            CREATE TABLE @messages(message_id PRIMARY KEY, created_at);
        """.replace("@", PREFIX))
        self.thread("a")

    def sql(self, sql, *args):
        return self.db.execute(sql.replace("@", PREFIX), args)

    def thread(self, tid, parent=None, runs=None, side=False, creator="user"):
        lineage = {} if not parent else dict(relationshipToParent="fork", parentThreadId=parent,
                                              sideChat=side)
        self.sql("INSERT INTO @threads VALUES(?,1,NULL,?,?)", tid,
                 json.dumps(dict(lineage=lineage, createdBy=creator)),
                 json.dumps(runs) if parent else None)

    def turn(self, rid, text, thread="a", status="completed", **kwargs):
        ordinal = self.sql("SELECT count(*) FROM @runs").fetchone()[0] + 1
        self.sql("INSERT INTO @runs VALUES(?,?,?,?,?)", rid, thread, ordinal, status,
                 json.dumps(dict(startedAt="start")))
        self.item(rid, rid, text, **kwargs)

    def item(self, rid, mid, text, speaker="user", streaming=False):
        tid = self.sql("SELECT thread_id FROM @runs WHERE run_id=?", rid).fetchone()[0]
        order = self.sql("SELECT coalesce(max(ordinal),0)+10 FROM @turn_items").fetchone()[0]
        data = dict(messageId=mid, text=text, startedAt="fallback", streaming=streaming,
                    createdBy=speaker)
        kind = "assistant_message" if speaker == "assistant" else "user_message"
        self.sql("INSERT INTO @turn_items VALUES(?,?,?,?,?,?)", mid, tid, rid, order, kind,
                 json.dumps(data))
        self.sql("INSERT INTO @messages VALUES(?,?)", mid, f"time-{mid}")

    def cli(self, *args):
        self.db.commit()
        with patch.object(sys, "argv", ["sessions", "--db", str(self.source), *args]):
            return run(arguments())

    def new(self, *args, observer="one"):
        return self.cli("new", "--observer", observer, *args)

    def ack(self, page, observer="one"):
        return self.cli("ack", "--observer", observer, page["batch"])

    def test_roles_speakers_and_previous_run(self):
        self.turn("1", "正文 $founder-2", status="failed")
        self.turn("2", "  $growth-assistant，检查", status="interrupted")
        self.item("2", "steer", "$git-workflow")
        self.item("2", "reply", "$rd-engineer", "assistant")
        self.turn("3", "$rd-engineer", speaker="agent")
        self.turn("4", "$rd-engineer-extra")
        self.turn("5", "$rd-engineer 开始")
        self.turn("6", "继续")
        self.turn("7", "$growth-assistant")
        rows = self.new()["messages"]
        self.assertEqual([m["member"] for m in rows],
                         ["unknown"] + ["growth-assistant"]*3 + ["rd-engineer"]*2
                         + ["growth-assistant"])
        self.assertEqual([m["previous_status"] for m in rows[:4]],
                         [None, "failed", "failed", "completed"])
        self.assertEqual(rows[0]["time"], "time-1")
        self.assertEqual(set(rows[0]), {"text", "position", "message_id", "thread_id", "time",
                                       "member", "previous_status"})
        self.assertEqual(ids(self.new("--member", "rd-engineer")), ["5", "6"])
        self.assertEqual(ids(self.cli("query", "a", "--speaker", "agent")), ["3"])
        self.assertEqual(ids(self.cli("query", "a", "--speaker", "assistant")), ["reply"])
        self.assertEqual(self.cli("context", "a", "4")["messages"][0]["status"], "interrupted")

    def test_agent_launch_sets_initial_role_only(self):
        self.thread("b", creator="agent")
        self.turn("start", "  $rd-engineer 开始", "b", speaker="agent", status="failed")
        self.turn("resume", "继续", "b")
        self.turn("forward", "$founder-2", "b", speaker="agent")
        self.turn("later", "进展", "b")
        self.turn("switch", "$growth-assistant", "b")
        self.turn("more", "继续", "b")
        page = self.new("--member", "rd-engineer", "--limit", "1")
        self.assertEqual(ids(page), ["resume"])
        self.assertEqual(page["messages"][0]["previous_status"], "failed")
        self.ack(page)
        self.assertEqual(ids(self.new("--member", "rd-engineer")), ["later"])
        self.assertEqual(ids(self.new("--member", "growth-assistant")), ["switch", "more"])
        self.assertEqual(ids(self.cli("query", "b", "--speaker", "agent",
                                      "--member", "rd-engineer")), ["start", "forward"])
        first = self.cli("context", "b", "0")["messages"][0]
        self.assertEqual((first["member"], first["speaker"]), ("rd-engineer", "agent"))
        self.ack(self.new())
        self.turn("last", "继续", "b")
        self.assertEqual(self.new()["messages"][0]["member"], "growth-assistant")

    def test_agent_launch_does_not_guess_or_promote_forwards(self):
        self.turn("sent", "$rd-engineer", speaker="agent")
        self.turn("user", "继续")
        for name, text in [("b", "转达 $rd-engineer"), ("c", "$git-workflow"),
                           ("d", "$rd-engineer-extra"), ("e", "$founder-2")]:
            self.thread(name, creator="agent")
            self.turn(name, text, name, speaker="agent",
                      status="rolled_back" if name == "e" else "completed")
            self.turn(name + "2", "$rd-engineer", name, speaker="agent")
            self.turn(name + "3", "继续", name)
        self.assertEqual(ids(self.new("--member", "unknown")), ["user", "b3", "c3", "d3", "e3"])

    def test_old_unknown_cursor_inherits_launch_without_replay(self):
        self.thread("b", creator="agent")
        self.turn("start", "$rd-engineer 开始", "b", speaker="agent")
        self.turn("seen", "已读", "b")
        self.thread("c", "b", ["start", "seen"], side=True)
        self.turn("branch", "分支已读", "c")
        self.ack(self.new())
        with sqlite3.connect(self.state) as state:
            state.execute("UPDATE cursors SET checkpoint=json_set(checkpoint,'$.member','unknown')")
        state.close()
        self.assertIsNone(self.new()["batch"])
        self.turn("next", "继续", "b")
        self.turn("branch-next", "继续", "c")
        page = self.new()
        self.assertEqual(ids(page), ["next", "branch-next"])
        self.assertEqual([m["member"] for m in page["messages"]], ["rd-engineer"]*2)
        self.ack(page)
        self.assertIsNone(self.new()["batch"])

    def test_read_only_and_observer_scopes(self):
        self.turn("1", "$rd-engineer fixture_private_marker")
        self.item("1", "2", "response", "assistant")
        self.turn("3", "$founder-2")
        self.db.commit()
        original = self.source.read_bytes()
        with snapshot(self.source) as h:
            with self.assertRaises(sqlite3.OperationalError):
                h.db.execute("DELETE FROM " + PREFIX + "threads")
        self.cli("query", "a")
        self.cli("context", "a", "1")
        self.assertFalse(self.state.exists())
        page = self.new("--member", "rd-engineer")
        with self.assertRaises(Unavailable):
            self.ack(page, "two")
        self.ack(page)
        self.assertEqual(ids(self.new("--member", "rd-engineer")), [])
        self.assertEqual(ids(self.new("--member", "rd-engineer", observer="two")), ["1"])
        self.assertEqual(ids(self.new("--member", "founder-2")), ["3"])
        self.assertEqual(ids(self.new("--speaker", "all")), ["1", "2", "3"])
        self.assertEqual(ids(self.new()), ["1", "3"])
        self.assertEqual(self.source.read_bytes(), original)
        self.assertNotIn(b"fixture_private_marker", self.state.read_bytes())

    def test_installed_skill_shares_progress_with_repo(self):
        self.turn("1", "$rd-engineer 开始")
        self.item("1", "2", "收到", "assistant")
        self.db.commit()
        project = self.root / "project"
        project.mkdir()
        installer = Path(__file__).resolve().parents[1] / "install.py"
        subprocess.run([sys.executable, installer, project, "growth-assistant"],
                       check=True, stdout=subprocess.DEVNULL)
        skill = project / ".agents/skills/t3-sessions"
        self.assertTrue((skill / "SKILL.md").is_file())
        self.assertTrue((skill / "references/usage.md").is_file())

        def output(*args):
            cmd = [sys.executable, "-m", "t3_sessions", "--db", str(self.source), *args]
            return subprocess.check_output(cmd, cwd=skill / "scripts", text=True)

        def invoke(*args):
            return json.loads(output(*args))

        observer = "growth-assistant"
        page = invoke("new", "--observer", observer)
        row, = page["messages"]
        self.assertEqual(row["member"], "rd-engineer")
        view = invoke("context", row["thread_id"], str(row["position"]),
                      "--message-id", row["message_id"])
        self.assertEqual(ids(view), ["1", "2"])
        compact = output("new", "--observer", observer, "--compact")
        self.assertIn(f"batch={page['batch']} has_more=false count=1", compact)
        self.assertIn("[1] time-1 rd-engineer -", compact)
        self.assertEqual(self.new(observer=observer), page)
        invoke("ack", page["batch"], "--observer", observer)
        self.assertIn("收到", output("context", "1"))
        self.assertIsNone(self.new(observer=observer)["batch"])

    def test_compact_pagination_and_context(self):
        body = '$founder-2 fixture_private_marker🌱\n[2] "猜测的序号"'
        self.turn("first", body, status="failed")
        self.item("first", "answer", "response", "assistant")
        self.turn("second", "继续")
        self.thread("b")
        self.turn("third", "next", "b")
        stamp = "2026-12-19T14:25:00.000Z"
        self.sql("UPDATE @messages SET created_at=? WHERE message_id='second'", stamp)
        page = self.new("--limit", "1")
        compact = self.new("--limit", "1", "--compact")
        self.assertEqual(compact, self.new("--compact", "--limit", "1"))
        self.assertIn(f"batch={page['batch']} has_more=true count=1", compact)
        self.assertEqual(json.loads(compact.split(" - ", 1)[1]), body)
        self.assertNotIn("message_id", compact)
        self.ack(page)
        later = self.new("--compact")
        local = datetime.fromisoformat(stamp).astimezone().strftime("%m-%d %H:%M")
        self.assertIn(f'[2] {local} founder-2 failed "继续"\n---\n[3]', later)
        self.assertIn("message_id=first", self.cli("context", "1"))
        self.assertIn("thread_id=b position=0 message_id=third", self.cli("context", "3"))
        view = self.cli("context", "2", "--before", "1", "--after", "0")
        self.assertIn("founder-2/assistant failed", view)
        self.assertIn(">2 ", view)
        self.assertNotIn("fixture_private_marker", view)
        self.assertEqual(self.new("--compact"), later)
        self.ack(self.new())
        self.assertEqual(self.new("--compact"), "batch=null has_more=false count=0")
        self.assertNotIn(b"fixture_private_marker", self.state.read_bytes())

    def test_compact_refs_expire_and_do_not_cross_sources(self):
        self.turn("1", "first")
        self.new("--compact")
        other = self.root / "other.sqlite"
        other.write_bytes(self.source.read_bytes())
        with patch.object(self, "source", other):
            with self.assertRaisesRegex(Unavailable, "数据源"):
                self.cli("context", "1")
            self.assertIn("[2]", self.new("--compact"))
        with sqlite3.connect(self.state) as state:
            state.execute("UPDATE refs SET touched=0")
        state.close()
        with self.assertRaisesRegex(Unavailable, "已过期"):
            self.cli("context", "1")
        self.assertIn("[3]", self.new("--compact"))
        with self.assertRaises(Unavailable):
            self.cli("context", "1")

    def test_compact_ref_rejects_replacement_and_exposes_recovery(self):
        self.turn("old", "first")
        self.new("--compact")
        self.ack(self.new())
        self.sql("UPDATE @runs SET status='rolled_back'")
        with self.assertRaises(Unavailable):
            self.cli("context", "1")
        empty = self.new("--compact")
        self.assertIn('count=0\nrecovery={"a":"rescan"}', empty)
        self.assertNotIn("batch=null", empty)
        self.turn("new", "replacement")
        self.assertIn("[2]", self.new("--compact"))
        with self.assertRaisesRegex(Unavailable, "指定位置"):
            self.cli("context", "1")
        self.assertIn("message_id=new", self.cli("context", "2"))

    def test_pagination_long_text_restart(self):
        body = "合成🌱\n" * 30000 + "结束"
        for i in range(125):
            self.turn(str(i), body if i == 49 else "test")
        self.thread("b")
        self.turn("extra", "extra", "b")
        self.db.commit()

        def process(*args):
            cmd = [sys.executable, "-m", "tools.t3_sessions", "--db", str(self.source), *args]
            return json.loads(subprocess.check_output(cmd))

        first = process("new", "--observer", "one")
        self.assertTrue(first["has_more"])
        self.assertEqual(first["messages"][-1]["text"], body)
        self.assertEqual(process("new", "--observer", "one"), first)
        process("ack", first["batch"], "--observer", "one")
        second = self.new()
        self.assertTrue(second["has_more"])
        self.ack(second)
        third = self.new()
        self.assertFalse(third["has_more"])
        self.assertEqual(ids(first)+ids(second)+ids(third), [str(i) for i in range(125)]+["extra"])
        self.ack(third)
        one = self.cli("query", "a", "--limit", "50")
        two = self.cli("query", "a", "--after", str(one["next_after"]), "--limit", "100")
        self.assertEqual(ids(one)+ids(two), [str(i) for i in range(125)])
        self.assertIsNone(two["next_after"])
        self.assertIsNone(self.new()["batch"])

    def test_fork_context_and_frozen_identity(self):
        self.turn("1", "$rd-engineer", status="interrupted")
        self.sql("INSERT INTO @turn_items VALUES('tool','a','1',12,'command_execution','{}')")
        self.turn("2", "$founder-2")
        self.thread("b", "a", ["1"])
        self.turn("3", "branch", "b")
        self.thread("c", "b", ["3"])
        self.turn("4", "nested", "c")
        self.turn("5", "$growth-assistant", "b")
        self.thread("s", "a", ["1"], side=True)
        self.turn("6", "side", "s")
        self.ack(self.new("--thread", "a"))
        branch = self.new("--thread", "b")
        self.assertEqual(ids(branch), ["3", "5"])
        self.assertEqual([m["member"] for m in branch["messages"]],
                         ["rd-engineer", "growth-assistant"])
        self.assertEqual(branch["messages"][0]["previous_status"], "interrupted")
        self.assertEqual(branch["messages"][0]["position"], 3)
        self.ack(branch)
        view = self.cli("context", "c", "5", "--before", "2", "--after", "0")
        self.assertEqual(ids(view), ["1", "3", "4"])
        self.assertEqual([m["inherited"] for m in view["messages"]], [True, True, False])
        with self.assertRaises(Unavailable):
            self.cli("context", "c", "5", "--message-id", "3")
        pending = self.new()
        self.assertEqual(ids(pending), ["4", "6"])
        self.assertEqual([m["member"] for m in pending["messages"]], ["rd-engineer"]*2)
        self.assertEqual(pending["messages"][-1]["position"], 0)

    def test_relocated_then_temporary_missing(self):
        self.turn("1", "$rd-engineer")
        self.ack(self.new())
        self.sql("INSERT INTO @turn_items VALUES('tool','a','1',1,'file_change','{}')")
        self.turn("2", "next")
        moved = self.new()
        self.assertEqual(moved["recovery"], {"a": "relocated"})
        self.assertEqual(ids(moved), ["2"])
        self.assertEqual(moved["messages"][0]["member"], "rd-engineer")
        self.assertEqual(self.new(), moved)
        self.ack(moved)
        self.sql("UPDATE @turn_items SET type='error' WHERE turn_item_id='2'")
        with self.assertRaisesRegex(Unavailable, "回滚证据"):
            self.new()
        self.sql("UPDATE @turn_items SET type='user_message' WHERE turn_item_id='2'")
        self.assertIsNone(self.new()["batch"])

    def test_rollback_fork_and_same_position_replacement(self):
        self.turn("1", "$founder-2")
        self.thread("b", "a", ["1"])
        self.turn("2", "still here", "b")
        self.turn("3", "$rd-engineer", "b")
        self.ack(self.new())
        self.sql("UPDATE @runs SET status='rolled_back' WHERE run_id='3'")
        self.turn("4", "replacement", "b")
        retry = self.new()
        self.assertEqual(retry["recovery"], {"b": "rescan"})
        self.assertEqual(ids(retry), ["2", "4"])
        self.assertEqual(retry["messages"][-1]["member"], "founder-2")
        self.assertEqual(self.new(), retry)
        self.ack(retry)
        self.sql("UPDATE @runs SET status='rolled_back' WHERE thread_id='b'")
        empty = self.new()
        self.assertEqual(ids(empty), [])
        self.assertEqual(empty["recovery"], {"b": "rescan"})
        self.ack(empty)
        self.assertIsNone(self.new()["batch"])

    def test_stale_batch_atomicity_and_resume(self):
        self.thread("b")
        self.turn("1", "$growth-assistant")
        self.turn("2", "to be removed", "b")
        stale = self.new()
        self.sql("UPDATE @runs SET status='rolled_back' WHERE run_id='2'")
        with self.assertRaises(Unavailable):
            self.ack(stale)
        page = self.new()
        self.assertEqual(ids(page), ["1"])
        self.turn("3", "next")
        competing = self.new()
        self.ack(page)
        with self.assertRaises(Unavailable):
            self.ack(competing)
        self.assertEqual(ids(self.new()), ["3"])
        self.assertEqual(self.new()["messages"][0]["member"], "growth-assistant")
        with self.assertRaises(Unavailable):
            self.ack(page)

    def test_stale_streaming_does_not_hide_later_user_messages(self):
        self.turn("1", "question", status="running")
        self.item("1", "2", "partial", "assistant", streaming=True)
        self.item("1", "3", "steer")
        self.assertEqual(ids(self.new()), ["1", "3"])
        self.assertEqual(ids(self.new("--speaker", "all")), ["1"])
        self.sql("UPDATE @runs SET status='failed'")
        self.turn("4", "later")
        self.assertEqual(ids(self.new()), ["1", "3", "4"])
        self.assertEqual(ids(self.new("--speaker", "all")), ["1", "2", "3", "4"])

    def test_streaming_hidden_runs_and_failed_read(self):
        self.turn("1", "queued", status="queued")
        self.turn("2", "active", status="running")
        self.item("2", "3", "partial", "assistant", streaming=True)
        page = self.new("--speaker", "all")
        self.assertEqual(ids(page), ["2"])
        self.ack(page)
        self.sql("""UPDATE @turn_items SET payload_json=json_set(payload_json,
                 '$.streaming',0,'$.text','complete') WHERE turn_item_id='3'""")
        self.assertEqual(self.new("--speaker", "all")["messages"][0]["text"], "complete")
        self.sql("UPDATE @metadata SET schema_version=99")
        with self.assertRaises(Unavailable):
            self.new()
        self.sql("UPDATE @metadata SET schema_version=2")
        self.assertEqual(ids(self.new("--speaker", "all")), ["3"])

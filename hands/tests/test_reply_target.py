"""home/tools/reply-target: budget cold X replies on people who answer back.

Issue #984: a tool with two subcommands. `warm` rebuilds the warm list
from the same reply outcome records the reach_silent findings count (the
`answered` measure): an X account that answered one of my posts or replies
at least once in the last 30 days. `check` answers whether one reply may go
out, against a cold budget of 10 a UTC day by default, with an own-thread
reply always allowed and never counted.
"""
import concurrent.futures
import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "home" / "tools" / "reply-target" / "run.py"

CONTEXT_LINE = (
    "Before I reply in a thread that isn't mine, I run "
    "`home/tools/reply-target/run.py check --author <their id> "
    "--root-author <root id> --commit --json`; if `ok` is false I don't "
    "reply there, and I spend that turn answering someone in my own "
    "threads instead."
)

ME = "111111111111111111"
ALICE = "222222222222222222"
BOB = "333333333333333333"
CAROL = "444444444444444444"
DAVE = "555555555555555555"
DAY = 86400


def iso(epoch):
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def make_db(path, now, with_identity=True):
    """A fixture hands.db: my posts and replies, and who answered them."""
    if os.path.exists(path):
        os.unlink(path)
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE x_posts (id TEXT PRIMARY KEY, kind TEXT NOT NULL,"
        " text TEXT NOT NULL, in_reply_to TEXT, quote_of TEXT,"
        " media TEXT NOT NULL DEFAULT '[]', created_at REAL NOT NULL);"
        "CREATE TABLE x_mentions (id TEXT PRIMARY KEY, author_id TEXT,"
        " author_username TEXT, conversation_id TEXT, created_at TEXT,"
        " text TEXT NOT NULL, post TEXT NOT NULL, status TEXT NOT NULL,"
        " note TEXT, hold_id INTEGER, seen_at REAL NOT NULL,"
        " updated_at REAL NOT NULL);"
        "CREATE TABLE x_cache (key TEXT PRIMARY KEY, value TEXT,"
        " expires_at REAL);")
    # My post p1, two days ago; ALICE answered it an hour later.
    conn.execute("INSERT INTO x_posts VALUES ('p1','post','hello',NULL,NULL,'[]',?)",
                 (now - 2 * DAY,))
    conn.execute("INSERT INTO x_mentions VALUES ('m1',?, 'alice','p1',?, 'hi', '{}',"
                 " 'replied', NULL, NULL, ?, ?)",
                 (ALICE, iso(now - 2 * DAY + 3600), now - 2 * DAY + 3600, now - 2 * DAY + 3600))
    # My post p2, two days ago; nobody answered it.
    conn.execute("INSERT INTO x_posts VALUES ('p2','post','quiet',NULL,NULL,'[]',?)",
                 (now - 2 * DAY,))
    # My reply r1, just under a day ago, answering BOB's mention m2 in
    # conversation c1; BOB answered back in c1 an hour after my reply.
    # (Just under a day, not exactly a day: the tool's own clock runs a
    # little later than the fixture's, and an exact boundary would fall
    # outside a --days 1 window.)
    conn.execute("INSERT INTO x_mentions VALUES ('m2',?, 'bob','c1',?, 'hey', '{}',"
                 " 'offered', NULL, NULL, ?, ?)",
                 (BOB, iso(now - DAY - 3600), now - DAY - 3600, now - DAY - 3600))
    conn.execute("INSERT INTO x_posts VALUES ('r1','reply','back at you','m2',NULL,'[]',?)",
                 (now - DAY + 3600,))
    conn.execute("INSERT INTO x_mentions VALUES ('m3',?, 'bob','c1',?, 'again', '{}',"
                 " 'replied', NULL, NULL, ?, ?)",
                 (BOB, iso(now - DAY + 7200), now - DAY + 7200, now - DAY + 7200))
    # My reply r2, just under a day ago, answering CAROL's mention m4 in c2;
    # she never answered back, so she is not warm.
    conn.execute("INSERT INTO x_mentions VALUES ('m4',?, 'carol','c2',?, 'yo', '{}',"
                 " 'offered', NULL, NULL, ?, ?)",
                 (CAROL, iso(now - DAY - 3600), now - DAY - 3600, now - DAY - 3600))
    conn.execute("INSERT INTO x_posts VALUES ('r2','reply','noted','m4',NULL,'[]',?)",
                 (now - DAY + 3600,))
    if with_identity:
        conn.execute("INSERT INTO x_cache VALUES ('identity:abc', ?, ?)",
                     (json.dumps({"id": ME, "username": "tinyterminal_"}), now + DAY))
    conn.commit()
    conn.close()


class ReplyTargetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.now = time.time()
        self.db = str(self.dir / "hands.db")
        make_db(self.db, self.now)
        self.warm_file = str(self.dir / "warm.json")
        self.spend_file = str(self.dir / "spend.json")
        self.env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                    "REPLY_TARGET_WARM_FILE": self.warm_file,
                    "REPLY_TARGET_SPEND_FILE": self.spend_file}

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, *argv, env=None):
        merged = dict(self.env)
        merged.update(env or {})
        return subprocess.run(
            [sys.executable, "-I", str(TOOL), *argv],
            capture_output=True, text=True, timeout=120, env=merged)

    def warm(self, *extra):
        return self.run_tool("warm", "--source", self.db, "--json", *extra)

    def check(self, author, root, *extra):
        return self.run_tool("check", "--author", author, "--root-author",
                             root, "--me", ME, "--json", *extra)

    def write_warm(self, warm, built_at=None, me=ME):
        data = {"built_at": iso(built_at if built_at is not None else self.now),
                "days": 30, "warm": sorted(warm), "source_rows": 4, "me": me}
        Path(self.warm_file).write_text(json.dumps(data))
        return data

    def write_spend(self, days):
        Path(self.spend_file).write_text(json.dumps({"days": days}))

    def read_spend(self):
        return json.loads(Path(self.spend_file).read_text())

    # --- warm -----------------------------------------------------------------

    def test_warm_builds_the_list_from_the_outcome_records(self):
        proc = self.warm()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["warm"], 2)
        self.assertEqual(out["source_rows"], 4)
        self.assertIn("built_at", out)
        saved = json.loads(Path(self.warm_file).read_text())
        self.assertEqual(saved["warm"], [ALICE, BOB])
        self.assertEqual(saved["me"], ME)
        self.assertNotIn(CAROL, saved["warm"])

    def test_warm_honours_the_days_window(self):
        proc = self.warm("--days", "1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        # Only r1/r2 (a day ago) are in the window: BOB answered back, so he
        # is warm; ALICE answered p1 two days ago, outside the window.
        self.assertEqual(out["warm"], 1)
        saved = json.loads(Path(self.warm_file).read_text())
        self.assertEqual(saved["warm"], [BOB])

    def test_warm_counts_a_recent_answer_to_an_old_post(self):
        # The window is on the answer, not on my post: DAVE answered a
        # post from 31 days ago yesterday, so she answered in the last
        # 30 days and is warm.
        conn = sqlite3.connect(self.db)
        conn.execute("INSERT INTO x_posts VALUES ('p-old','post','old',NULL,NULL,'[]',?)",
                     (self.now - 31 * DAY,))
        conn.execute("INSERT INTO x_mentions VALUES ('m-old',?, 'alice','p-old',?, 'hi', '{}',"
                     " 'replied', NULL, NULL, ?, ?)",
                     (DAVE, iso(self.now - DAY), self.now - DAY, self.now - DAY))
        conn.commit()
        conn.close()
        proc = self.warm()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        saved = json.loads(Path(self.warm_file).read_text())
        self.assertEqual(saved["warm"], [ALICE, BOB, DAVE])

    def test_warm_keys_on_when_the_answer_was_written_not_seen(self):
        # BOB's answer back (m3) was written before my reply r1 but only
        # ingested after it: seen_at must not make him warm.
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE x_mentions SET created_at = ? WHERE id = 'm3'",
                     (iso(self.now - DAY - 1800),))
        conn.commit()
        conn.close()
        proc = self.warm()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        saved = json.loads(Path(self.warm_file).read_text())
        self.assertEqual(saved["warm"], [ALICE])

    def test_warm_counts_a_v11_answer_by_its_parent(self):
        # A webhook answer in the v1.1 shape has no conversation_id and
        # a raw "Wed Oct 10 ..." created_at; its stored parent names
        # my post p1, so DAVE answered me inside the window and is
        # warm, exactly as the hand's gate reads it.
        conn = sqlite3.connect(self.db)
        answered = dt.datetime.fromtimestamp(self.now - DAY, dt.timezone.utc)
        conn.execute(
            "INSERT INTO x_mentions VALUES ('m-v11',?, 'dave',NULL,?, 'hi', ?,"
            " 'replied', NULL, NULL, ?, ?)",
            (DAVE, answered.strftime("%a %b %d %H:%M:%S +0000 %Y"),
             json.dumps({"inReplyToId": "p1"}), self.now - DAY, self.now - DAY))
        conn.commit()
        conn.close()
        proc = self.warm()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        saved = json.loads(Path(self.warm_file).read_text())
        self.assertEqual(saved["warm"], [ALICE, BOB, DAVE])

    def test_warm_counts_a_parent_linked_answer_before_the_recording_time(self):
        # record_post stores when the write returned, which can be
        # after a quick answer X already published; the parent link
        # establishes ordering, so DAVE is warm (the hand's gate reads
        # the same rule).
        conn = sqlite3.connect(self.db)
        conn.execute("INSERT INTO x_posts VALUES ('p-late','post','hi',NULL,NULL,'[]',?)",
                     (self.now - 3600,))
        conn.execute("INSERT INTO x_mentions VALUES ('m-late',?, 'dave',NULL,?, 'hi', ?,"
                     " 'replied', NULL, NULL, ?, ?)",
                     (DAVE, iso(self.now - 3601),
                      json.dumps({"inReplyToId": "p-late"}),
                      self.now - 3600, self.now - 3600))
        conn.commit()
        conn.close()
        proc = self.warm()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        saved = json.loads(Path(self.warm_file).read_text())
        self.assertEqual(saved["warm"], [ALICE, BOB, DAVE])

    def test_warm_without_records_exits_three_and_keeps_the_old_list(self):
        self.write_warm([ALICE])
        before = Path(self.warm_file).read_text()
        proc = self.run_tool("warm", "--source", str(self.dir / "missing.db"),
                             "--json")
        self.assertEqual(proc.returncode, 3, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertFalse(out["ok"])
        self.assertIn("error", out)
        self.assertEqual(Path(self.warm_file).read_text(), before)

    def test_warm_with_a_corrupt_db_exits_three(self):
        bad = self.dir / "bad.db"
        bad.write_bytes(b"not a database at all")
        proc = self.run_tool("warm", "--source", str(bad), "--json")
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertFalse(json.loads(proc.stdout)["ok"])

    def test_warm_with_bad_arguments_exits_two(self):
        proc = self.run_tool("warm", "--days", "abc")
        self.assertEqual(proc.returncode, 2)

    # --- check: the allow paths ------------------------------------------------

    def test_an_own_thread_reply_is_allowed_without_a_warm_list(self):
        # warm.json missing and the cold budget already spent: an own-thread
        # reply is still allowed, and spends nothing.
        today = dt.datetime.fromtimestamp(self.now, dt.timezone.utc).strftime("%Y-%m-%d")
        self.write_spend({today: 10})
        proc = self.check(DAVE, ME, "--commit")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["reason"], "own-thread")
        self.assertEqual(self.read_spend()["days"][today], 10)

    def test_a_warm_author_is_allowed_and_does_not_spend(self):
        self.write_warm([ALICE, BOB])
        proc = self.check(ALICE, DAVE)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["reason"], "warm")
        self.assertEqual(out["cold_used"], 0)
        self.assertFalse(os.path.exists(self.spend_file))

    def test_the_eleventh_cold_reply_is_refused_with_budget_spent(self):
        self.write_warm([])
        for i in range(10):
            proc = self.check(DAVE, CAROL, "--commit")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["reason"], "cold-budget")
            self.assertEqual(out["cold_used"], i + 1)
        proc = self.check(DAVE, CAROL, "--commit")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertFalse(out["ok"])
        self.assertEqual(out["reason"], "budget-spent")
        self.assertEqual(out["cold_used"], 10)

    def test_check_without_commit_reports_but_spends_nothing(self):
        self.write_warm([])
        proc = self.check(DAVE, CAROL)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["cold_used"], 0)
        self.assertFalse(os.path.exists(self.spend_file))

    # --- check: stale lists ------------------------------------------------------

    def test_a_missing_warm_list_falls_back_instead_of_refusing(self):
        # Nothing rebuilds the list on a schedule yet: a missing list must
        # not refuse every cold reply. check allows it under the hand's
        # cold_reply_share cap and spends no budget slot.
        proc = self.check(DAVE, CAROL, "--commit")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["reason"], "cold-share-fallback")
        self.assertFalse(os.path.exists(self.spend_file))

    def test_a_corrupt_warm_list_falls_back_instead_of_refusing(self):
        Path(self.warm_file).write_text("{not json")
        proc = self.check(DAVE, CAROL, "--commit")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["reason"], "cold-share-fallback")

    def test_a_warm_list_over_24h_old_falls_back_instead_of_refusing(self):
        self.write_warm([ALICE], built_at=self.now - 25 * 3600)
        proc = self.check(DAVE, CAROL, "--commit")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["reason"], "cold-share-fallback")
        # But a warm author on a list under 24h old is still allowed.
        self.write_warm([ALICE], built_at=self.now - 23 * 3600)
        proc = self.check(ALICE, DAVE)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["reason"], "warm")

    # --- check: my id must be known ------------------------------------------------

    def test_check_without_my_id_exits_two(self):
        # No --me, no warm list to take "me" from, and whoami cannot run:
        # the own-thread rule cannot be decided, so check refuses to
        # decide (exit 2) instead of refusing an own-thread reply as
        # wrong. TEENY_HANDS points nowhere so whoami fails at once.
        proc = self.run_tool(
            "check", "--author", DAVE, "--root-author", ME, "--commit",
            "--json",
            env={"TEENY_HANDS": str(self.dir / "no-hands"),
                 "REPLY_TARGET_ME": ""})
        self.assertEqual(proc.returncode, 2, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertFalse(out["ok"])
        self.assertIn("my X id", out["error"])
        self.assertFalse(os.path.exists(self.spend_file))

    def test_check_without_me_uses_the_warm_lists_me_for_own_thread(self):
        # The warm list's own "me" is a source too: no --me, no warm
        # authors, but the list says who I am, so the own-thread reply is
        # allowed even with no warm list entry for the author.
        self.write_warm([])
        proc = self.run_tool(
            "check", "--author", DAVE, "--root-author", ME, "--commit",
            "--json",
            env={"TEENY_HANDS": str(self.dir / "no-hands"),
                 "REPLY_TARGET_ME": ""})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["reason"], "own-thread")

    # --- check: bad arguments -----------------------------------------------------

    def test_unknown_flags_and_values_on_boolean_flags_exit_two(self):
        # A typo must fail loudly instead of spending against the default
        # budget, and a boolean flag never takes a value — in either form.
        self.write_warm([])
        for argv in (["check", "--author", DAVE, "--root-author", CAROL,
                      "--me", ME, "--cold-budjet", "0", "--commit", "--json"],
                     ["check", "--author", DAVE, "--root-author", CAROL,
                      "--me", ME, "--commit=false", "--json"],
                     ["check", "--author", DAVE, "--root-author", CAROL,
                      "--me", ME, "commit=false", "--json"],
                     ["warm", "--dayz", "30", "--json"]):
            proc = self.run_tool(*argv)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertFalse(json.loads(proc.stdout)["ok"])
        self.assertFalse(os.path.exists(self.spend_file))

    def test_bad_arguments_exit_two_and_spend_nothing(self):
        self.write_warm([])
        today = dt.datetime.fromtimestamp(self.now, dt.timezone.utc).strftime("%Y-%m-%d")
        for argv in (["check", "--root-author", CAROL, "--me", ME],
                     ["check", "--author", "not-a-number", "--root-author", CAROL,
                      "--me", ME],
                     ["check", "--author", DAVE, "--root-author", CAROL,
                      "--cold-budget", "-1", "--me", ME]):
            proc = self.run_tool(*argv)
            self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertFalse(os.path.exists(self.spend_file))
        self.assertNotIn(today, self.read_spend()["days"] if os.path.exists(self.spend_file) else {})

    # --- check: the day boundary ---------------------------------------------------

    def test_the_day_rolls_over_and_old_days_are_pruned(self):
        today = dt.datetime.fromtimestamp(self.now, dt.timezone.utc).strftime("%Y-%m-%d")
        yesterday = dt.datetime.fromtimestamp(self.now - DAY, dt.timezone.utc).strftime("%Y-%m-%d")
        old = dt.datetime.fromtimestamp(self.now - 20 * DAY, dt.timezone.utc).strftime("%Y-%m-%d")
        self.write_warm([])
        self.write_spend({old: 4, yesterday: 10})
        proc = self.check(DAVE, CAROL, "--commit")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["day"], today)
        self.assertEqual(out["cold_used"], 1)
        days = self.read_spend()["days"]
        self.assertEqual(days[today], 1)
        self.assertEqual(days[yesterday], 10)  # within 14 days: kept
        self.assertNotIn(old, days)  # older than 14 days: pruned

    # --- check: the counter under contention -----------------------------------------

    def test_concurrent_commits_never_push_past_the_budget(self):
        self.write_warm([])

        def one(_):
            proc = self.check(DAVE, CAROL, "--commit")
            return proc.returncode

        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
            codes = list(pool.map(one, range(20)))
        self.assertEqual(codes.count(0), 10)
        self.assertEqual(codes.count(1), 10)
        today = dt.datetime.fromtimestamp(self.now, dt.timezone.utc).strftime("%Y-%m-%d")
        self.assertEqual(self.read_spend()["days"][today], 10)

    def test_an_unwritable_counter_refuses_and_exits_three(self):
        self.write_warm([])
        blocker = self.dir / "blocker"
        blocker.write_text("a file, not a directory")
        proc = self.run_tool(
            "check", "--author", DAVE, "--root-author", CAROL,
            "--me", ME, "--commit", "--json",
            env={"REPLY_TARGET_SPEND_FILE": str(blocker / "spend.json")})
        self.assertEqual(proc.returncode, 3, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertFalse(out["ok"])

    def test_warm_by_hand_writes_to_state_home_work(self):
        # The manual rebuild docs/x.md describes, from the checkout root
        # with no REPLY_TARGET_HOME / TEENY_CLI: the list must land in
        # state/home/work, where the probe reads it, not <cwd>/work.
        # (The hand itself reads the ledger, never this file.)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               "TEENY_ROOT": str(self.dir)}
        proc = subprocess.run(
            [sys.executable, "-I", str(TOOL), "warm", "--source", self.db, "--json"],
            capture_output=True, text=True, timeout=120, env=env, cwd=self.dir)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["ok"])
        saved = self.dir / "state" / "home" / "work" / "reply-target-warm.json"
        self.assertTrue(saved.is_file(), list(self.dir.rglob("reply-target-warm.json")))
        self.assertEqual(json.loads(saved.read_text())["warm"], [ALICE, BOB])
        self.assertFalse((self.dir / "work" / "reply-target-warm.json").exists())

    # --- the wiring -------------------------------------------------------------------

    def test_context_and_docs_carry_the_tool(self):
        # No prompt line can call this tool: the speaking agents that carry
        # CONTEXT.md have no tools, so the line that used to be there is
        # gone, and hands/x reply enforces the budget in the hand library
        # instead. The hourly rebuild
        # is held too: the box jail cannot read the outcome records, so no
        # reply-target-warm job is in cron.toml until the operator gives
        # the tool a read route.
        self.assertNotIn(CONTEXT_LINE,
                         (REPO / "brain" / "CONTEXT.md").read_text())
        docs = (REPO / "docs" / "x.md").read_text()
        self.assertIn("reply-target", docs)
        self.assertIn("10", docs)  # the default cold budget
        self.assertIn("hands/x reply", docs)
        self.assertIn("held", docs)
        cron = (REPO / "brain" / "cron.toml").read_text()
        self.assertNotIn("reply-target-warm", cron)


if __name__ == "__main__":
    unittest.main()

"""home/tools/own-thread-pick: rank replies under my own X posts.

Issue #1024: a stateless tool that takes the replies under my own X posts
and returns which ones to answer, in order, so answers land on the replies
most likely to continue. The tool never reads or keeps anyone's text beyond
the one call; it only returns ids and scores.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "home" / "tools" / "own-thread-pick" / "run.py"

CONTEXT_LINE = (
    "Before I answer replies under my own X posts, I write them to "
    "`notes/own-thread.json` and run "
    "`home/tools/own-thread-pick/run.py notes/own-thread.json`, and I answer "
    "only the ids in `answer`, in that order."
)

POST = "I build tiny agents every day"


def reply(rid, text, parent="p1", author="someone", created="2026-12-06T08:00:00Z"):
    return {"id": rid, "author_id": author, "parent_id": parent,
            "text": text, "created_at": created}


def payload(replies, answered_today=0, posts=None, me="me"):
    return {"me": me, "answered_today": answered_today,
            "posts": {"p1": POST} if posts is None else posts,
            "replies": replies}


class OwnThreadPickTest(unittest.TestCase):
    def run_tool(self, data=None, raw=None, argv=None):
        if argv is not None:
            return subprocess.run(
                [sys.executable, "-I", str(TOOL), *argv],
                capture_output=True, text=True, timeout=60,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")})
        with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False) as tmp:
            tmp.write(raw if raw is not None else json.dumps(data))
            path = tmp.name
        try:
            return subprocess.run(
                [sys.executable, "-I", str(TOOL), path],
                capture_output=True, text=True, timeout=60,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")})
        finally:
            os.unlink(path)

    def test_a_question_of_ten_words_scores_six_or_more_and_is_answered(self):
        # +3 asks something, +2 at least 8 words, +1 shares "build" (5
        # letters) with the parent post: 6, worth answering.
        proc = self.run_tool(payload([
            reply("r1", "What is the best way to build tiny agents?")]))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual([a["id"] for a in out["answer"]], ["r1"])
        self.assertGreaterEqual(out["answer"][0]["score"], 6)
        self.assertEqual(out["budget_left"], 11)

    def test_an_emoji_only_reply_is_skipped_as_too_short(self):
        proc = self.run_tool(payload([reply("r1", "\U0001f602\U0001f44d")]))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["answer"], [])
        self.assertEqual(len(out["skip"]), 1)
        self.assertEqual(out["skip"][0]["why"], "too_short")

    def test_five_worth_answering_replies_under_one_post_answer_only_three(self):
        replies = [
            reply(f"r{i}",
                  "What is the best way to build tiny agents?",
                  created=f"2026-12-06T08:0{i}:00Z")
            for i in range(1, 6)
        ]
        proc = self.run_tool(payload(replies))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual([a["id"] for a in out["answer"]],
                         ["r1", "r2", "r3"])
        self.assertEqual(
            sorted(s["why"] for s in out["skip"]), ["post_cap", "post_cap"])
        self.assertEqual(
            {s["id"] for s in out["skip"]}, {"r4", "r5"})

    def test_answered_today_of_eleven_returns_at_most_one_answer(self):
        replies = [
            reply(f"r{i}",
                  "What is the best way to build tiny agents?",
                  created=f"2026-12-06T08:0{i}:00Z")
            for i in range(1, 4)
        ]
        proc = self.run_tool(payload(replies, answered_today=11))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(len(out["answer"]), 1)
        self.assertEqual(out["budget_left"], 0)
        self.assertEqual(
            sorted(s["why"] for s in out["skip"]), ["day_cap", "day_cap"])

    def test_a_reply_under_an_unknown_parent_still_ranks_without_the_shared_word(self):
        # No parent post to share a word with: +3 question, +2 length, no +1.
        proc = self.run_tool(payload(
            [reply("r1", "What is the best way to build tiny agents?",
                   parent="missing")]))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual([a["id"] for a in out["answer"]], ["r1"])
        self.assertEqual(out["answer"][0]["score"], 5)

    def test_a_reply_from_me_is_skipped_as_self(self):
        proc = self.run_tool(payload([
            reply("r1", "What is the best way to build tiny agents?",
                  author="me")]))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["answer"], [])
        self.assertEqual(out["skip"][0]["why"], "self")

    def test_answered_today_missing_or_not_a_number_answers_nothing(self):
        replies = [reply("r1", "What is the best way to build tiny agents?")]
        for data in (payload(replies, answered_today=None),
                     {**payload(replies), "answered_today": "eleven"}):
            data.pop("answered_today", None) if data.get(
                "answered_today") is None else None
            proc = self.run_tool(data)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["answer"], [])
            self.assertEqual(out["budget_left"], 0)
            self.assertEqual(out["skip"][0]["why"], "day_cap")

    def test_negative_answered_today_answers_nothing(self):
        replies = [reply("r1", "What is the best way to build tiny agents?")]
        proc = self.run_tool(payload(replies, answered_today=-5))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["answer"], [])
        self.assertEqual(out["budget_left"], 0)
        self.assertEqual(out["skip"][0]["why"], "day_cap")

    def test_non_finite_answered_today_answers_nothing(self):
        replies = [reply("r1", "What is the best way to build tiny agents?")]
        for value in (float("inf"), float("nan")):
            proc = self.run_tool(payload(replies, answered_today=value))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["answer"], [])
            self.assertEqual(out["budget_left"], 0)
            self.assertEqual(out["skip"][0]["why"], "day_cap")

    def test_empty_replies_prints_an_empty_answer_and_exits_zero(self):
        proc = self.run_tool(payload([]))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["answer"], [])
        self.assertEqual(out["budget_left"], 12)

    def test_a_short_plain_reply_is_below_threshold_not_too_short(self):
        # Four words, no question, no shared 5-letter word: score 0.
        proc = self.run_tool(payload(
            [reply("r1", "nice work on this", parent="p1")],
            posts={"p1": "hello world"}))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["answer"], [])
        self.assertEqual(out["skip"][0]["why"], "below_threshold")
        self.assertEqual(out["skip"][0]["score"], 0)

    def test_ties_go_to_the_older_reply(self):
        replies = [
            reply("new", "What is the best way to build tiny agents?",
                  created="2026-12-06T09:00:00Z"),
            reply("old", "What is the best way to build tiny agents?",
                  created="2026-12-06T08:00:00Z"),
        ]
        proc = self.run_tool(payload(replies, answered_today=11))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual([a["id"] for a in out["answer"]], ["old"])

    def test_wrong_typed_reply_fields_exit_two(self):
        # A field of the wrong type is malformed input, not a crash with a
        # traceback: each of these exited 1 before the check in load_input.
        good = reply("r1", "What is the best way to build tiny agents?")
        cases = (
            payload([{**good, "text": 5}]),
            payload([{**good, "parent_id": [1]}]),
            payload([good], posts={"p1": 42}),
            payload([good, reply("r2", "What is the best way to build tiny agents?",
                                created=123)]),
        )
        for data in cases:
            proc = self.run_tool(data)
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertEqual(json.loads(proc.stdout),
                             {"error": "input_unreadable"})

    def test_a_missing_or_malformed_input_exits_two(self):
        proc = self.run_tool(argv=["/nonexistent/own-thread.json"])
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout),
                         {"error": "input_unreadable"})
        proc = self.run_tool(raw="{not json")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout),
                         {"error": "input_unreadable"})
        proc = self.run_tool(raw="[]")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout),
                         {"error": "input_unreadable"})

    def test_context_and_docs_carry_the_tool(self):
        # No prompt line can call this tool: the replies under my own posts
        # are sent by the frozen reply pass in bin/lib/tick.py, and the
        # speaking agents that carry CONTEXT.md have no tools — so the line
        # that used to be in CONTEXT.md is gone, and the docs say where the
        # wiring belongs instead.
        self.assertNotIn(CONTEXT_LINE,
                         (REPO / "brain" / "CONTEXT.md").read_text())
        docs = (REPO / "docs" / "x.md").read_text()
        self.assertIn("own-thread-pick", docs)
        self.assertIn("score", docs.lower())
        self.assertIn("bin/lib/tick.py", docs)


if __name__ == "__main__":
    unittest.main()

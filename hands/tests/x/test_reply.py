"""Replies: the guard, then one reply per post, never to the account's own
post, the pacing, then DRY_RUN, X, and the reply id recorded before anything
else. Ported from crates/teeny-jobs/src/reply/job_tests.rs (self-reply,
pacing, "a crash after posting does not answer the mention again") and the
reply cases of crates/teeny-agent/src/tools/post_tests.rs."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import sqlite3
import threading
from unittest import mock

from .support import HOUR, T0, Guard, Scratch, me
from teeny_hands import hand
from teeny_hands.x import mentions, posting_rules, publish, reply_target
from teeny_hands.x.client import XError


def target(post_id: str, author_id: str = "42", username: str = "someone") -> dict:
    return {
        "data": {"id": post_id, "text": "@tinyterminal_ gm", "author_id": author_id, "conversation_id": "4"},
        "includes": {"users": [{"id": author_id, "username": username}]},
    }


class Replying(Scratch):
    settings = {"REPLY_MIN_INTERVAL_MS": "45000", "REPLY_MAX_INTERVAL_MS": "45000"}

    def setUp(self):
        super().setUp()
        self.at(T0)
        me(self.x, "1000")
        for post_id in ("5", "6", "7"):
            self.x.route("GET", f"/2/tweets/{post_id}", target(post_id))
        self.x.route("GET", "/2/tweets/10", target("10", author_id="1000", username="tinyterminal_"))
        self.created = self.x.route("POST", "/2/tweets", {"data": {"id": "99"}}, status=201)
        self.guard = Guard()
        patcher = mock.patch.object(publish, "check_outbound", self.guard)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.seed_reply_target()

    def seed_reply_target(self, warm=()):
        """Warm authors in the ledger, as hands/x reply's gate reads them.

        The gate derives warmth from x_posts + x_mentions in hands.db:
        each warm author answered one of my posts an hour before T0.
        Nothing is seeded under state/home/work/ -- the gate never reads
        a file my mind or a boxed tool can rewrite.
        """
        conn = hand.db()
        conn.executescript(posting_rules.SCHEMA + mentions.SCHEMA)
        for author in warm:
            post_id = f"800{author}"
            posting_rules.record_post(conn, post_id, "post", "my post",
                                      created_at=T0 - 2 * HOUR)
            at = dt.datetime.fromtimestamp(T0 - HOUR, dt.timezone.utc)
            conn.execute(
                "INSERT INTO x_mentions (id, author_id, conversation_id,"
                " created_at, text, post, status, seen_at, updated_at)"
                " VALUES (?, ?, ?, ?, 'gm', '{}', 'new', ?, ?)",
                (f"warm-{author}", author, post_id,
                 at.strftime("%Y-%m-%dT%H:%M:%SZ"), T0 - HOUR, T0 - HOUR))
        conn.commit()
        conn.close()

    def reply_target_spend(self):
        conn = hand.db()
        try:
            return {day: used for day, used in conn.execute(
                "SELECT day, used FROM x_cold_reply_spend")}
        except sqlite3.Error:
            return {}
        finally:
            conn.close()

    def write_reply_target_spend(self, days):
        conn = hand.db()
        conn.execute(reply_target.SCHEMA)
        conn.execute("DELETE FROM x_cold_reply_spend")
        conn.executemany(
            "INSERT INTO x_cold_reply_spend (day, used) VALUES (?, ?)",
            sorted(days.items()))
        conn.commit()
        conn.close()

    def posted(self) -> list[dict]:
        return [s.json() for s in self.x.requests("POST", "/2/tweets")]

    def table(self, name: str) -> list[dict]:
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        return [dict(r) for r in conn.execute(f"SELECT * FROM {name}")]


class ReplyTest(Replying):
    def test_replies_and_records_the_reply(self):
        result = publish.reply("5", {"text": "hi"})
        self.assertEqual(result, {"id": "99", "in_reply_to": "5", "kind": "reply", "text": "hi"})
        self.assertEqual(self.posted(), [{"text": "hi", "reply": {"in_reply_to_tweet_id": "5"}}])
        [replied] = self.table("x_replies")
        self.assertEqual((replied["in_reply_to"], replied["reply_id"]), ("5", "99"))
        [ledger] = self.table("x_posts")
        self.assertEqual((ledger["id"], ledger["kind"], ledger["in_reply_to"]), ("99", "reply", "5"))

    def test_asks_the_guard_about_a_reply_to_its_author(self):
        publish.reply("5", {"text": "hi"})
        text, kwargs = self.guard.calls[0]
        self.assertEqual((text, kwargs["kind"], kwargs["replying_to"]), ("hi", "reply", "someone"))
        self.assertEqual(kwargs["context"]["post_id"], "5")

    def test_publishes_the_guard_s_text(self):
        self.guard.transform = lambda text: "styled"
        publish.reply("5", {"text": "@someone hi"})
        self.assertEqual(self.posted()[0]["text"], "styled")

    def test_never_replies_twice_to_the_same_post(self):
        publish.reply("5", {"text": "one"})
        self.at(T0 + HOUR)
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("5", {"text": "two"})
        self.assertEqual(caught.exception.detail["rule"], "replied")
        self.assertEqual(caught.exception.detail["reply_id"], "99")
        self.assertEqual(len(self.posted()), 1)

    def test_refuses_a_post_the_account_itself_wrote(self):
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("10", {"text": "me again"})
        self.assertEqual(caught.exception.detail["rule"], "self")
        self.assertEqual(self.posted(), [])

    def test_refuses_when_x_does_not_have_the_post(self):
        self.x.route("GET", "/2/tweets/404", {"errors": [{"title": "Not Found Error"}]})
        with self.assertRaises(hand.Refused):
            publish.reply("404", {"text": "hi"})
        self.assertEqual(self.posted(), [])

    def test_refuses_when_the_account_cannot_be_identified(self):
        self.x.route("GET", "/2/users/me", {"title": "Unauthorized"}, status=401)
        with self.assertRaises(XError):
            publish.reply("5", {"text": "hi"})
        self.assertEqual(self.posted(), [])

    def test_refuses_when_the_author_is_unknown(self):
        self.x.route("GET", "/2/tweets/8", {"data": {"id": "8", "text": "no author"}})
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("8", {"text": "hi"})
        self.assertEqual(caught.exception.detail["rule"], "self")
        self.assertEqual(self.posted(), [])

    def test_a_reply_is_not_held_to_the_gap(self):
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        posting_rules.record_post(conn, "77", "post", "gm", created_at=T0)
        publish.reply("5", {"text": "hi"})
        self.assertEqual(len(self.posted()), 1)

    def test_the_post_replied_to_must_be_an_x_id(self):
        for bad in ("", "abc", "https://x.com/a/status/5", "5; DROP"):
            with self.assertRaises(hand.HandError, msg=bad):
                publish.reply(bad, {"text": "hi"})

    def test_an_id_longer_than_any_x_id_is_refused_before_x(self):
        # 2026-11-26 11:42: two ids run together or with a piece repeated
        # reached X, which answered each with a bare 400 "Invalid Request".
        for bad in ("2125916408408169083238", "21259171012502805065", "9223372036854775808"):
            with self.subTest(bad=bad), self.assertRaises(hand.HandError) as caught:
                publish.reply(bad, {"text": "hi"})
            self.assertIn("at most 19", str(caught.exception))
        self.assertEqual(self.x.requests("GET", "/2/tweets/2125916408408169083238"), [])
        self.assertEqual(self.posted(), [])
        self.assertTrue(posting_rules.is_x_id("9223372036854775807"))

    def test_a_reply_cannot_quote(self):
        with self.assertRaises(hand.HandError):
            publish.reply("5", {"text": "hi", "quote_of": "6"})


class PacingTest(Replying):
    def test_the_gap_is_random_within_the_range_and_never_below_the_minimum(self):
        self.assertEqual(posting_rules.gap_ms(20, 100, 0.0), 20)
        self.assertEqual(posting_rules.gap_ms(20, 100, 1.0), 100)
        self.assertEqual(posting_rules.gap_ms(20, 120, 0.5), 70)
        self.assertEqual(posting_rules.gap_ms(50, 10, 0.9), 50)
        self.assertEqual(posting_rules.gap_ms(0, 100, 0.5), 0)

    def test_does_not_hold_back_the_first_reply(self):
        publish.reply("5", {"text": "hi"})
        self.assertEqual(len(self.posted()), 1)

    def test_holds_the_next_reply_back_and_says_how_long(self):
        publish.reply("5", {"text": "one"})
        self.at(T0 + 44)
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("6", {"text": "two"})
        self.assertEqual(caught.exception.detail["rule"], "pacing")
        self.assertAlmostEqual(caught.exception.detail["wait_seconds"], 1.0)
        self.assertEqual(len(self.posted()), 1)
        self.at(T0 + 45)
        publish.reply("6", {"text": "two"})
        self.assertEqual(len(self.posted()), 2)

    def test_the_default_gap_is_thirty_to_sixty_seconds(self):
        self.configure(REPLY_MIN_INTERVAL_MS=None, REPLY_MAX_INTERVAL_MS=None)
        publish.reply("5", {"text": "one"})
        self.at(T0 + 29.9)
        with self.assertRaises(hand.Refused):
            publish.reply("6", {"text": "two"})
        self.at(T0 + 60)
        publish.reply("6", {"text": "two"})
        [row] = self.table("x_pacing")
        self.assertGreaterEqual(row["next_at"] - row["last_at"], 30)
        self.assertLessEqual(row["next_at"] - row["last_at"], 60)

    def test_a_refused_reply_does_not_move_the_pacing(self):
        publish.reply("5", {"text": "one"})
        self.at(T0 + 50)
        with self.assertRaises(hand.Refused):
            publish.reply("10", {"text": "self"})
        publish.reply("6", {"text": "two"})
        self.assertEqual(len(self.posted()), 2)


class ReplyCapTest(Replying):
    """2026-11-29: a two-week backlog went out at 129 replies before 10:00Z.
    Replies are capped at X_REPLIES_MAX_PER_DAY (50) a UTC day."""

    settings = {"REPLY_MIN_INTERVAL_MS": "0", "REPLY_MAX_INTERVAL_MS": "0", "X_REPLIES_MAX_PER_DAY": "2"}

    def test_the_reply_past_the_cap_is_refused_and_nothing_is_published(self):
        publish.reply("5", {"text": "one"})
        self.created.body = {"data": {"id": "98"}}
        publish.reply("6", {"text": "two"})
        with self.assertRaises(hand.Refused) as refused:
            publish.reply("7", {"text": "three"})
        self.assertEqual(refused.exception.detail["rule"], "reply_cap")
        self.assertEqual(refused.exception.detail["cap"], 2)
        self.assertEqual(len(self.posted()), 2)
        self.assertNotIn("7", [r["in_reply_to"] for r in self.table("x_replies")], "the refused post is not claimed")

    def test_the_cap_starts_again_the_next_utc_day(self):
        publish.reply("5", {"text": "one"})
        self.created.body = {"data": {"id": "98"}}
        publish.reply("6", {"text": "two"})
        self.at(T0 - (T0 % 86400) + 86400 + 60)
        self.created.body = {"data": {"id": "97"}}
        publish.reply("7", {"text": "three"})
        self.assertEqual(len(self.posted()), 3)

    def test_fifty_unless_the_setting_says_otherwise(self):
        self.configure(X_REPLIES_MAX_PER_DAY=None)
        self.assertEqual(posting_rules.reply_cap(), 50)


class ColdReplyReserveTest(Replying):
    """#880: cold traffic cannot spend the slots kept for conversations.
    The total cap is unchanged; only the cold lane reaches its ceiling early."""

    settings = {"REPLY_MIN_INTERVAL_MS": "0", "REPLY_MAX_INTERVAL_MS": "0",
                "X_REPLIES_MAX_PER_DAY": "4", "X_REPLY_RESERVE": "1"}

    def setUp(self):
        super().setUp()
        from teeny_hands.x import mentions

        self.conn = hand.db()
        self.conn.executescript(posting_rules.SCHEMA + mentions.SCHEMA)
        self.conn.commit()

    def cold(self, post_id: str, author_id: str = "42", username: str = "someone") -> None:
        self.x.route("GET", f"/2/tweets/{post_id}", {
            "data": {"id": post_id, "text": "@tinyterminal_ what do you think?", "author_id": author_id,
                     "conversation_id": "900", "referenced_tweets": [{"type": "replied_to", "id": "900"}]},
            "includes": {"users": [{"id": author_id, "username": username}]},
        })

    def mention(self, post_id: str, author_id: str = "42", username: str = "someone", parent: str | None = None) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO x_mentions (id, author_id, author_username, conversation_id, text, post, status, seen_at, updated_at)"
            " VALUES (?, ?, ?, '900', '@tinyterminal_ earlier', ?, 'offered', 0, 0)",
            (post_id, author_id, username, json.dumps({"inReplyToId": parent} if parent else {})))
        self.conn.commit()

    def sent(self, n: int) -> None:
        for i in range(n):
            posting_rules.record_post(self.conn, f"old-{i}", "reply", "earlier", in_reply_to=f"target-{i}", created_at=T0)
        self.conn.commit()

    def test_cold_reply_is_refused_at_cap_minus_reserve(self):
        self.sent(3)
        self.cold("30")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("30", {"text": "a cold answer"})
        detail = caught.exception.detail
        self.assertEqual(detail["rule"], "cold_reply_share")
        self.assertEqual((detail["cap"], detail["reply_cap"], detail["reserve"]), (3, 4, 1))
        self.assertEqual(self.posted(), [])
        self.assertNotIn("30", [r["in_reply_to"] for r in self.table("x_replies")])

    def test_an_author_with_an_earlier_answer_can_use_the_reserve(self):
        self.sent(3)
        self.cold("31")
        posting_rules.record_post(self.conn, "my-earlier-reply", "reply", "mine", created_at=T0 - 86400)
        self.mention("earlier-answer", parent="my-earlier-reply")
        self.assertEqual(publish.reply("31", {"text": "good to see you again"})["id"], "99")
        self.assertEqual(len(self.posted()), 1)

    def test_an_earlier_mention_without_an_answer_does_not_make_the_author_warm(self):
        self.sent(3)
        self.cold("31")
        self.mention("earlier-mention")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("31", {"text": "a mention alone is not a conversation"})
        self.assertEqual(caught.exception.detail["rule"], "cold_reply_share")
        self.assertEqual(self.posted(), [])

    def test_a_new_direct_mention_is_not_cold(self):
        self.sent(3)
        # target() has no replied-to reference: this is a direct mention, not
        # a reply in somebody else's thread, even with no earlier ledger row.
        self.assertEqual(publish.reply("5", {"text": "answering your question"})["id"], "99")
        self.assertEqual(len(self.posted()), 1)

    def test_a_reply_to_my_post_can_use_the_reserve(self):
        self.sent(3)
        self.cold("32")
        posting_rules.record_post(self.conn, "900", "post", "my original", created_at=T0 - HOUR)
        self.conn.commit()
        self.assertEqual(publish.reply("32", {"text": "continuing our thread"})["id"], "99")
        self.assertEqual(len(self.posted()), 1)

    def test_the_total_cap_still_applies_to_a_warm_conversation(self):
        self.sent(4)
        self.cold("33")
        posting_rules.record_post(self.conn, "my-earlier-reply", "reply", "mine", created_at=T0 - 86400)
        self.mention("earlier-answer", parent="my-earlier-reply")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("33", {"text": "one too many"})
        self.assertEqual(caught.exception.detail["rule"], "reply_cap")
        self.assertEqual(self.posted(), [])

    def test_zero_disables_the_reserve(self):
        self.configure(X_REPLY_RESERVE="0")
        self.sent(3)
        self.cold("34")
        self.assertEqual(publish.reply("34", {"text": "the old behaviour"})["id"], "99")
        self.assertEqual(len(self.posted()), 1)

    def test_default_reserve_is_twenty_and_never_exceeds_the_total_cap(self):
        self.configure(X_REPLIES_MAX_PER_DAY=None, X_REPLY_RESERVE=None)
        self.assertEqual((posting_rules.reply_cap(), posting_rules.reply_reserve()), (50, 20))
        self.configure(X_REPLIES_MAX_PER_DAY="4", X_REPLY_RESERVE="99")
        self.assertEqual(posting_rules.reply_reserve(), 4)


class ReplyTargetGateTest(Replying):
    """#984: hands/x reply runs the reply-target check on a cold reply.

    The check lives in the hand library (x/reply_target.py), never as a
    subprocess into home/: nothing under home/ may run with the hand's
    keys. The gate runs with the other caps, under the replying lock: a
    cold reply goes out only while the day's cold budget allows it, the
    spend is recorded before X is called, and a send X definitively
    refuses refunds it. Warmth and the spend both live in hands.db, so
    no file under state/home/work/ (writable by my mind and every boxed
    tool) and no environment variable can reset the counter, forge a
    warm author, or redirect a write through a planted symlink. A reply
    in my own thread or a direct mention skips the gate; every other
    reply goes through it, warm authors included, because the gate's
    30-day warmth window is narrower than the cap reserve's lifetime
    answered-author exemption.
    """

    settings = {"REPLY_MIN_INTERVAL_MS": "0", "REPLY_MAX_INTERVAL_MS": "0"}

    def cold(self, post_id: str, author_id: str = "42", username: str = "someone") -> None:
        self.x.route("GET", f"/2/tweets/{post_id}", {
            "data": {"id": post_id, "text": "@tinyterminal_ what do you think?", "author_id": author_id,
                     "conversation_id": "900", "referenced_tweets": [{"type": "replied_to", "id": "900"}]},
            "includes": {"users": [{"id": author_id, "username": username}]},
        })

    def today(self) -> str:
        return dt.datetime.fromtimestamp(T0, dt.timezone.utc).strftime("%Y-%m-%d")

    def test_a_cold_reply_is_allowed_and_spends_one_slot(self):
        self.cold("30")
        self.assertEqual(publish.reply("30", {"text": "a cold answer"})["id"], "99")
        self.assertEqual(len(self.posted()), 1)
        self.assertEqual(self.reply_target_spend(), {self.today(): 1})

    def forge_work_files(self, warm=()):
        """The old gate's files, planted where my mind can write them."""
        work = self.root / "state" / "home" / "work"
        work.mkdir(parents=True, exist_ok=True)
        at = dt.datetime.fromtimestamp(T0, dt.timezone.utc)
        (work / "reply-target-warm.json").write_text(json.dumps(
            {"built_at": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "days": 30,
             "warm": list(warm), "source_rows": 0, "me": "1000"}))
        (work / "reply-target-spend.json").write_text(json.dumps({"days": {}}))
        return work

    def test_forged_warm_and_spend_files_buy_nothing(self):
        # state/home/work/ is writable by my mind and every bin/box tool:
        # listing the target's author in a fresh warm file and resetting
        # the spend file must not let the 11th cold reply through. The
        # gate reads warmth and the counter from hands.db only.
        self.write_reply_target_spend({self.today(): 10})
        self.forge_work_files(warm=["42"])
        self.cold("30")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("30", {"text": "one too many"})
        self.assertEqual(caught.exception.detail["budget_reason"], "budget-spent")
        self.assertEqual(self.posted(), [])
        self.assertEqual(self.reply_target_spend(), {self.today(): 10})

    def test_a_planted_symlink_cannot_redirect_the_spend_write(self):
        # The old gate wrote a predictable .reply-target-spend.json.tmp-<pid>
        # and a .lock file under state/home/work/, following symlinks as
        # the unjailed hand: planting links across a pid range truncated
        # whatever they pointed at. The counter is a table now; the
        # planted links are never opened.
        import os

        work = self.forge_work_files()
        victim = self.root / "victim.db"
        victim.write_text("LEDGER")
        for pid in range(os.getpid() - 2, os.getpid() + 50):
            (work / f".reply-target-spend.json.tmp-{pid}").symlink_to(victim)
        (work / "reply-target-spend.json.lock").symlink_to(victim)
        self.cold("30")
        self.assertEqual(publish.reply("30", {"text": "a cold answer"})["id"], "99")
        self.assertEqual(victim.read_text(), "LEDGER")
        self.assertEqual(self.reply_target_spend(), {self.today(): 1})

    def test_an_environment_override_cannot_move_the_counter(self):
        # My mind runs hands/x reply from its own shell: pointing a spend
        # override at a fresh file must not restart the day's budget.
        # (test_watchers also refuses any environment read in the hand.)
        import os

        self.write_reply_target_spend({self.today(): 10})
        fresh = self.root / "fresh.json"
        fresh.write_text(json.dumps({"days": {}}))
        with mock.patch.dict(os.environ, {
                "REPLY_TARGET_SPEND_FILE": str(fresh),
                "REPLY_TARGET_WARM_FILE": str(fresh)}):
            self.cold("30")
            with self.assertRaises(hand.Refused) as caught:
                publish.reply("30", {"text": "one too many"})
        self.assertEqual(caught.exception.detail["budget_reason"], "budget-spent")
        self.assertEqual(self.posted(), [])
        self.assertEqual(self.reply_target_spend(), {self.today(): 10})

    def test_a_cold_send_x_refuses_refunds_the_budget_slot(self):
        # The spend is committed before X is called; a plain 4xx releases
        # the reply claim for a retry, so it must refund the slot too, or
        # repeated failed sends eat the day's budget with nothing out.
        self.cold("30")
        self.x.route("POST", "/2/tweets", {"title": "Bad Request"}, status=400)
        with self.assertRaises(XError):
            publish.reply("30", {"text": "a cold answer"})
        self.assertEqual(self.reply_target_spend(), {self.today(): 0})
        self.x.route("POST", "/2/tweets", {"data": {"id": "99"}}, status=201)
        self.assertEqual(publish.reply("30", {"text": "a cold answer"})["id"], "99")
        self.assertEqual(self.reply_target_spend(), {self.today(): 1})

    def test_a_cold_reply_whose_gif_cannot_attach_refunds_the_slot(self):
        self.cold("30")
        with self.assertRaises(hand.Refused):
            publish.reply("30", {"text": "a cold answer", "gif_id": "abc"})
        self.assertEqual(self.posted(), [])
        self.assertEqual(self.reply_target_spend(), {self.today(): 0})

    def test_the_gate_refuses_a_target_without_an_author_id_cleanly(self):
        # Never a HandError ("called wrong"): a clean, final Refused.
        with self.assertRaises(hand.Refused) as caught:
            reply_target.check(hand.db(), "", "900", "1000", commit=True)
        self.assertEqual(caught.exception.detail["rule"], "reply_target")
        self.assertEqual(self.reply_target_spend(), {})

    def test_the_eleventh_cold_reply_is_refused(self):
        self.write_reply_target_spend({self.today(): 10})
        self.cold("30")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("30", {"text": "one too many"})
        detail = caught.exception.detail
        # A spent budget is a cap, not a content refusal: the x-replies
        # runner leaves a `cold_reply_share` refusal offered for tomorrow
        # and drops any other exit-2 refusal for good, so budget-spent
        # must carry that rule (budget_reason keeps the distinction).
        self.assertEqual(detail["rule"], "cold_reply_share")
        self.assertEqual(detail["budget_reason"], "budget-spent")
        self.assertEqual(detail["cold_used"], 10)
        self.assertEqual(self.posted(), [])
        self.assertEqual(self.reply_target_spend(), {self.today(): 10})

    def test_an_author_who_answered_over_30_days_ago_still_spends_the_budget(self):
        # answered_author is a lifetime exemption from the cold reserve,
        # but the budget's warmth window is 30 days: an answer 40 days
        # ago must not skip the gate once the day's budget is spent.
        conn = hand.db()
        conn.executescript(posting_rules.SCHEMA + mentions.SCHEMA)
        posting_rules.record_post(conn, "old-mine", "post", "my old post",
                                  created_at=T0 - 40 * 86400)
        at = dt.datetime.fromtimestamp(T0 - 40 * 86400 + HOUR, dt.timezone.utc)
        conn.execute(
            "INSERT INTO x_mentions (id, author_id, conversation_id,"
            " created_at, text, post, status, seen_at, updated_at)"
            " VALUES ('old-answer', '42', 'old-mine', ?, 'gm', ?, 'new', ?, ?)",
            (at.strftime("%Y-%m-%dT%H:%M:%SZ"),
             json.dumps({"inReplyToId": "old-mine"}),
             T0 - 40 * 86400 + HOUR, T0 - 40 * 86400 + HOUR))
        conn.commit()
        conn.close()
        self.write_reply_target_spend({self.today(): 10})
        self.cold("30")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("30", {"text": "long time no see"})
        self.assertEqual(caught.exception.detail["budget_reason"], "budget-spent")
        self.assertEqual(self.posted(), [])

    def test_a_writer_refusal_before_sending_refunds_and_releases(self):
        # The routed writer can refuse before anything is sent (twitr's
        # per-call cap, media/quote routing): a plain hand.Refused from
        # create_post is a definite no, so the slot is refunded and the
        # claim released for a retry, like a plain 4xx.
        self.cold("30")
        refused = hand.Refused("over the per-call cap", rule="twitr_per_call")
        with mock.patch.object(publish.XApi, "create_post",
                               side_effect=[refused, "99"]):
            with self.assertRaises(hand.Refused):
                publish.reply("30", {"text": "a cold answer"})
            self.assertEqual(self.reply_target_spend(), {self.today(): 0})
            self.assertEqual(publish.reply("30", {"text": "a cold answer"})["id"], "99")
        self.assertEqual(self.reply_target_spend(), {self.today(): 1})

    def test_an_answer_seen_after_my_reply_but_written_before_it_is_not_warm(self):
        # Warmth keys on when the author wrote the answer (created_at),
        # not when the ledger ingested it (seen_at): a backstop that
        # discovers an older mention after my reply must not make its
        # author warm.
        conn = hand.db()
        conn.executescript(posting_rules.SCHEMA + mentions.SCHEMA)
        conn.execute(
            "INSERT INTO x_mentions (id, author_id, conversation_id,"
            " created_at, text, post, status, seen_at, updated_at)"
            " VALUES ('m-old', '42', 'c-old', ?, 'hey', '{}', 'offered', ?, ?)",
            (dt.datetime.fromtimestamp(T0 - 2 * HOUR, dt.timezone.utc)
             .strftime("%Y-%m-%dT%H:%M:%SZ"), T0 - 2 * HOUR, T0 - 2 * HOUR))
        posting_rules.record_post(conn, "r-old", "reply", "back at you",
                                  in_reply_to="m-old", created_at=T0 - HOUR)
        conn.execute(
            "INSERT INTO x_mentions (id, author_id, conversation_id,"
            " created_at, text, post, status, seen_at, updated_at)"
            " VALUES ('m-back', '42', 'c-old', ?, 'again', '{}', 'new', ?, ?)",
            (dt.datetime.fromtimestamp(T0 - 90 * 60, dt.timezone.utc)
             .strftime("%Y-%m-%dT%H:%M:%SZ"), T0 - 60, T0 - 60))
        conn.commit()
        conn.close()
        self.write_reply_target_spend({self.today(): 10})
        self.cold("30")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("30", {"text": "a cold answer"})
        self.assertEqual(caught.exception.detail["budget_reason"], "budget-spent")
        self.assertEqual(self.posted(), [])

    def test_a_warm_author_is_allowed_and_spends_nothing(self):
        self.seed_reply_target(warm=["42"])
        self.cold("30")
        self.assertEqual(publish.reply("30", {"text": "good to see you again"})["id"], "99")
        self.assertEqual(len(self.posted()), 1)
        self.assertEqual(self.reply_target_spend(), {})

    def test_a_reply_in_my_own_thread_skips_the_gate(self):
        # Even with the day's cold budget spent, a reply in my own thread
        # still goes out, because the gate only runs on cold replies.
        self.write_reply_target_spend({self.today(): 10})
        self.cold("32")
        conn = hand.db()
        conn.executescript(posting_rules.SCHEMA)
        posting_rules.record_post(conn, "900", "post", "my original", created_at=T0 - HOUR)
        conn.commit()
        self.assertEqual(publish.reply("32", {"text": "continuing our thread"})["id"], "99")
        self.assertEqual(len(self.posted()), 1)

    def test_a_dry_run_probes_the_budget_without_spending(self):
        self.configure(DRY_RUN="1")
        self.cold("30")
        result = publish.reply("30", {"text": "a cold answer"})
        self.assertTrue(result["dry_run"])
        self.assertEqual(self.x.writes(), [])
        self.assertEqual(self.reply_target_spend(), {})

    def test_an_own_root_missing_from_both_ledgers_is_not_charged(self):
        # post() can publish a root and then fail to record it, so the
        # root is in neither x_posts nor x_mentions. The target tags the
        # account, so the engaged-first check never reads the root; the
        # budget classification must resolve the root's author itself
        # instead of substituting the target's author, or an own-thread
        # reply spends a cold slot -- or is refused once they are gone.
        self.write_reply_target_spend({self.today(): 10})
        self.cold("30")
        self.x.route("GET", "/2/tweets/900",
                     target("900", author_id="1000", username="tinyterminal_"))
        self.assertEqual(publish.reply("30", {"text": "continuing my thread"})["id"], "99")
        self.assertEqual(len(self.posted()), 1)
        self.assertEqual(self.reply_target_spend(), {self.today(): 10})

    def test_a_writer_without_its_account_spends_no_slot_and_claims_nothing(self):
        # X_TWITR_WRITES on with TWITR_ACCOUNT and X_BOT_USERNAME unset:
        # reads still work through X, but the routed writer cannot send.
        # That configuration is validated before the gate reserves a
        # slot or the reply is claimed, so the definite pre-send
        # HandError leaves neither behind. (An arbitrary HandError from
        # the writer still refunds nothing.)
        self.configure(X_TWITR_WRITES="1")
        self.cold("30")
        with self.assertRaises(hand.HandError) as caught:
            publish.reply("30", {"text": "a cold answer"})
        self.assertIn("TWITR_ACCOUNT", str(caught.exception))
        self.assertEqual(self.posted(), [])
        self.assertEqual(self.reply_target_spend(), {})
        self.assertEqual(self.table("x_replies"), [])

    def test_a_v11_answer_to_my_old_post_makes_the_author_warm(self):
        # The webhook's v1.1 shape stores no conversation_id and keeps
        # the raw "Wed Oct 10 ..." created_at; the stored post still
        # names its parent. An answer whose parent is one of my posts
        # (here an old one, answered an hour ago) counts as warm, and
        # the v1.1 stamp parses -- seen_at alone never would.
        conn = hand.db()
        conn.executescript(posting_rules.SCHEMA + mentions.SCHEMA)
        posting_rules.record_post(conn, "mine-old", "post", "my old post",
                                  created_at=T0 - 40 * 86400)
        answered = dt.datetime.fromtimestamp(T0 - HOUR, dt.timezone.utc)
        conn.execute(
            "INSERT INTO x_mentions (id, author_id, conversation_id,"
            " created_at, text, post, status, seen_at, updated_at)"
            " VALUES ('v11-answer', '42', NULL, ?, 'gm', ?, 'new', ?, ?)",
            (answered.strftime("%a %b %d %H:%M:%S +0000 %Y"),
             json.dumps({"inReplyToId": "mine-old"}), T0 - HOUR, T0 - HOUR))
        conn.commit()
        conn.close()
        self.write_reply_target_spend({self.today(): 10})
        self.cold("30")
        self.assertEqual(publish.reply("30", {"text": "good to see you again"})["id"], "99")
        self.assertEqual(len(self.posted()), 1)
        self.assertEqual(self.reply_target_spend(), {self.today(): 10})

    def test_a_parent_linked_answer_before_the_recording_time_is_warm(self):
        # X published my post, the author answered a second later, and
        # record_post stored the write's return time -- after the
        # answer. The explicit parent link, not that local recording
        # time, establishes the ordering, so the author is warm.
        conn = hand.db()
        conn.executescript(posting_rules.SCHEMA + mentions.SCHEMA)
        posting_rules.record_post(conn, "mine-late", "post", "my post",
                                  created_at=T0 - HOUR)
        answered = dt.datetime.fromtimestamp(T0 - HOUR - 1, dt.timezone.utc)
        conn.execute(
            "INSERT INTO x_mentions (id, author_id, conversation_id,"
            " created_at, text, post, status, seen_at, updated_at)"
            " VALUES ('quick-answer', '42', NULL, ?, 'gm', ?, 'new', ?, ?)",
            (answered.strftime("%a %b %d %H:%M:%S +0000 %Y"),
             json.dumps({"inReplyToId": "mine-late"}), T0 - HOUR, T0 - HOUR))
        conn.commit()
        conn.close()
        self.write_reply_target_spend({self.today(): 10})
        self.cold("30")
        self.assertEqual(publish.reply("30", {"text": "good to see you again"})["id"], "99")
        self.assertEqual(self.reply_target_spend(), {self.today(): 10})

    def test_an_answer_with_an_unparsable_stamp_is_not_warm(self):
        # The parent names my post and the row was seen an hour ago,
        # but its created_at does not parse: ingestion time is not
        # evidence of warmth, so the author stays cold.
        conn = hand.db()
        conn.executescript(posting_rules.SCHEMA + mentions.SCHEMA)
        posting_rules.record_post(conn, "mine-old", "post", "my old post",
                                  created_at=T0 - 40 * 86400)
        conn.execute(
            "INSERT INTO x_mentions (id, author_id, conversation_id,"
            " created_at, text, post, status, seen_at, updated_at)"
            " VALUES ('bad-stamp', '42', NULL, 'not a stamp', 'gm', ?,"
            " 'new', ?, ?)",
            (json.dumps({"inReplyToId": "mine-old"}), T0 - HOUR, T0 - HOUR))
        conn.commit()
        conn.close()
        self.write_reply_target_spend({self.today(): 10})
        self.cold("30")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("30", {"text": "a cold answer"})
        self.assertEqual(caught.exception.detail["budget_reason"], "budget-spent")
        self.assertEqual(self.posted(), [])

    def test_a_dry_run_still_refuses_when_the_budget_is_spent(self):
        self.configure(DRY_RUN="1")
        self.write_reply_target_spend({self.today(): 10})
        self.cold("30")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("30", {"text": "one too many"})
        self.assertEqual(caught.exception.detail["budget_reason"], "budget-spent")
        self.assertEqual(self.x.writes(), [])


class DryRunReplyTest(Replying):
    def test_publishes_nothing_records_nothing_and_does_not_pace(self):
        self.configure(DRY_RUN="1")
        result = publish.reply("5", {"text": "hi"})
        self.assertEqual(result, {"ok": True, "dry_run": True, "would_post": "hi", "kind": "reply", "in_reply_to": "5"})
        self.assertEqual(publish.reply("6", {"text": "hi"})["dry_run"], True)
        self.assertEqual(self.x.writes(), [])
        self.assertEqual(self.table("x_replies"), [])
        self.assertEqual(self.table("x_posts"), [])
        self.assertEqual(self.table("x_pacing"), [])

    def test_still_refuses_the_account_s_own_post(self):
        self.configure(DRY_RUN="1")
        with self.assertRaises(hand.Refused):
            publish.reply("10", {"text": "hi"})


class RecordFirstTest(Replying):
    def test_the_reply_id_is_recorded_before_anything_that_can_fail(self):
        broken = mock.patch.object(posting_rules, "record_post", side_effect=sqlite3.OperationalError("disk I/O error"))
        with broken, contextlib.redirect_stderr(io.StringIO()) as stderr:
            result = publish.reply("5", {"text": "hi"})
        self.assertEqual(result["id"], "99")
        self.assertIn("could not record", stderr.getvalue())
        self.assertEqual(self.table("x_replies")[0]["reply_id"], "99")
        self.at(T0 + HOUR)
        with self.assertRaises(hand.Refused):
            publish.reply("5", {"text": "again"})
        self.assertEqual(len(self.posted()), 1, "answered once")

    def test_a_reply_id_that_cannot_be_written_still_blocks_a_second_reply(self):
        broken = mock.patch.object(posting_rules, "record_reply_id", side_effect=sqlite3.OperationalError("disk I/O error"))
        with broken, contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(publish.reply("5", {"text": "hi"})["id"], "99")
        self.assertIn("could not record the reply id", stderr.getvalue())
        self.at(T0 + HOUR)
        with self.assertRaises(hand.Refused):
            publish.reply("5", {"text": "again"})
        self.assertEqual(len(self.posted()), 1, "answered once")

    def test_a_reply_x_said_no_to_may_be_tried_again(self):
        for answer, status in (({"title": "Too Many Requests"}, 429), ({"title": "Invalid Request"}, 400)):
            with self.subTest(status=status):
                self.x.route("POST", "/2/tweets", answer, status=status)
                with self.assertRaisesRegex(XError, str(status)):
                    publish.reply("5", {"text": "hi"})
                self.assertEqual(self.table("x_replies"), [])
        self.x.route("POST", "/2/tweets", {"data": {"id": "99"}}, status=201)
        self.assertEqual(publish.reply("5", {"text": "hi"})["id"], "99")

    def test_a_post_x_refused_with_a_403_is_not_tried_again(self):
        # 2026-11-27 09:13-09:36: three replies to 2126239425290256747, each
        # a 403 "Authorization Error" from X, because each try reached X.
        self.x.route("POST", "/2/tweets", {"title": "Authorization Error", "status": 403}, status=403)
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("5", {"text": "hi"})
        self.assertEqual(caught.exception.detail["rule"], "x_refused")
        self.assertIn("Authorization Error", str(caught.exception))
        [row] = self.table("x_replies")
        self.assertIsNone(row["reply_id"])
        self.x.route("POST", "/2/tweets", {"data": {"id": "99"}}, status=201)
        self.at(T0 + HOUR)
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("5", {"text": "hi again"})
        self.assertEqual(caught.exception.detail["rule"], "x_refused")
        self.assertEqual(len(self.x.requests("POST", "/2/tweets")), 1, "the retry never reached X")

    def test_a_403_on_one_post_leaves_the_others_open(self):
        self.x.route("POST", "/2/tweets", {"title": "Authorization Error"}, status=403)
        with self.assertRaises(hand.Refused):
            publish.reply("5", {"text": "hi"})
        self.x.route("POST", "/2/tweets", {"data": {"id": "99"}}, status=201)
        self.at(T0 + HOUR)
        self.assertEqual(publish.reply("6", {"text": "hi"})["id"], "99")

    def test_a_reply_whose_fate_is_unknown_is_never_risked_twice(self):
        for answer, status in (({"errors": [{"message": "odd"}]}, 200), ({"title": "Bad Gateway"}, 502)):
            with self.subTest(status=status):
                self.x.route("POST", "/2/tweets", answer, status=status)
                post_id = "6" if status == 200 else "7"
                with self.assertRaises(XError):
                    publish.reply(post_id, {"text": "hi"})
                self.at(hand.now() + HOUR)
                with self.assertRaises(hand.Refused) as caught:
                    publish.reply(post_id, {"text": "hi"})
                self.assertIn("may already have gone out", caught.exception.reason)

    def test_two_replies_to_one_post_at_once_answer_it_once(self):
        self.x.route("POST", "/2/tweets", {"data": {"id": "99"}}, status=201, delay=0.3)
        outcomes = []

        def attempt():
            try:
                outcomes.append(publish.reply("5", {"text": "hi"}))
            except hand.Refused as refused:
                outcomes.append(refused)

        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.posted()), 1, outcomes)
        self.assertEqual(sum(isinstance(o, hand.Refused) for o in outcomes), 1)


if __name__ == "__main__":
    import unittest

    unittest.main()


class LinkReplyTest(Replying):
    def test_a_link_reply_over_the_days_cap_is_refused_before_x(self):
        self.configure(X_LINK_POSTS_MAX_PER_DAY="0", REPLY_MIN_INTERVAL_MS="45000", REPLY_MAX_INTERVAL_MS="45000")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("5", {"text": "here: github.com/tiny-terminal"})
        self.assertEqual(caught.exception.detail["rule"], "links")
        self.assertEqual(self.posted(), [])
        self.assertEqual(self.table("x_replies"), [])


class EngagedFirstTest(Replying):
    """A reply only answers somebody who engaged first (rule: unsolicited):
    a stored mention, a post that tags the account or replies to it, or a
    post in the conversation under one of its own posts. X allows API
    replies only there; peer post ids reaching a model must not change it."""

    def stranger(self, post_id: str, text: str = "agents need memory, here is how we did it", **raw) -> None:
        data = {"id": post_id, "text": text, "author_id": "42", "conversation_id": raw.pop("conversation_id", post_id), **raw}
        self.x.route("GET", f"/2/tweets/{post_id}", {"data": data, "includes": {"users": [{"id": "42", "username": "someone"}]}})

    def test_refuses_a_post_that_never_engaged(self):
        self.stranger("20")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("20", {"text": "we did the same with a ledger"})
        self.assertEqual(caught.exception.detail["rule"], "unsolicited")
        self.assertEqual(self.posted(), [])
        self.assertEqual(self.table("x_replies"), [])

    def test_refused_as_a_rehearsal_too(self):
        self.configure(DRY_RUN="1")
        self.stranger("20")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("20", {"text": "we did the same with a ledger"})
        self.assertEqual(caught.exception.detail["rule"], "unsolicited")

    def test_a_handle_that_only_starts_like_the_account_s_is_not_a_tag(self):
        self.stranger("20", "ask @tinyterminal__fan about memory")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("20", {"text": "hi"})
        self.assertEqual(caught.exception.detail["rule"], "unsolicited")

    def stored(self, post_id: str) -> None:
        from teeny_hands.x import mentions

        conn = hand.db()
        conn.executescript(mentions.SCHEMA)
        conn.execute("INSERT INTO x_mentions (id, text, post, status, seen_at, updated_at) VALUES (?, 't', '{}', 'offered', 0, 0)",
                     (post_id,))
        conn.commit()

    def test_a_stored_mention_that_tags_the_account_is_answered(self):
        self.stranger("21", "@tinyterminal_ what do you think of this")
        self.stored("21")
        publish.reply("21", {"text": "hi"})
        self.assertEqual(len(self.posted()), 1)

    def test_a_stored_mention_tagged_only_past_the_long_post_cut_is_refused(self):
        # 2026-11-26/27: X's webhook sent these as mentions because the tag
        # sat in the long post's `note_tweet`, past the 280 characters `text`
        # carries; X refused every reply with a 403 "Authorization Error".
        cut = ("So this is my Tiny profile. Been part of the $TINY community for a while. Beside of holding i am "
               "having fun with the best team and community in chats, couple of facts for you: Verified. Multiple")
        self.stranger("2125837042399461736", "@isellbeforeyou " + cut, conversation_id="2125812595093291024",
                      in_reply_to_user_id="1851416567445409792")
        self.x.route("GET", "/2/tweets/2125812595093291024", target("2125812595093291024", author_id="1851416567445409792"))
        self.stored("2125837042399461736")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("2125837042399461736", {"text": "elite burner, the room decorated you proper"})
        self.assertEqual(caught.exception.detail["rule"], "unsolicited")
        self.assertIn("280", str(caught.exception))
        self.assertEqual(self.posted(), [])
        self.assertEqual(self.table("x_replies"), [])

    def test_a_post_quoting_an_own_post_is_answered(self):
        self.x.route("GET", "/2/tweets/80", target("80", author_id="1000", username="tinyterminal_"))
        self.stranger("27", "this is the part most people overlook", referenced_tweets=[{"type": "quoted", "id": "80"}])
        publish.reply("27", {"text": "hi"})
        self.assertEqual(len(self.posted()), 1)

    def test_a_post_quoting_somebody_else_s_post_is_refused(self):
        # 2125901517383156189 quoted a post by senamakel and tagged the
        # account only in its long tail: a 403 at X.
        self.x.route("GET", "/2/tweets/81", target("81", author_id="43", username="other"))
        self.stranger("28", "don't underestimate tiny", referenced_tweets=[{"type": "quoted", "id": "81"}])
        self.stored("28")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("28", {"text": "hi"})
        self.assertEqual(caught.exception.detail["rule"], "unsolicited")
        self.assertEqual(self.posted(), [])

    def test_a_stored_mention_whose_copy_does_not_say_what_it_quotes_is_read_again(self):
        from teeny_hands.x import cache

        self.x.route("GET", "/2/tweets/82", target("82", author_id="1000", username="tinyterminal_"))
        # The webhook's copy, cached: no word of the quote.
        cache.remember([{"id": "29", "text": "we outship the leaderboard", "authorId": "42", "authorUsername": "someone",
                         "conversationId": "29"}])
        self.stranger("29", "we outship the leaderboard", referenced_tweets=[{"type": "quoted", "id": "82"}])
        self.stored("29")
        publish.reply("29", {"text": "hi"})
        self.assertEqual(len(self.posted()), 1)

    def webhook_copy(self, post_id: str, quoting: str, quoted_author: str) -> None:
        """A stored mention whose cached copy says nothing of its quote, while
        X's own read of it does."""
        from teeny_hands.x import cache

        self.x.route("GET", f"/2/tweets/{quoting}", target(quoting, author_id=quoted_author, username="whoever"))
        cache.remember([{"id": post_id, "text": "we outship the leaderboard", "authorId": "42",
                         "authorUsername": "someone", "conversationId": post_id}])
        self.stranger(post_id, "we outship the leaderboard", referenced_tweets=[{"type": "quoted", "id": quoting}])
        self.stored(post_id)

    def test_a_failed_quote_read_is_not_a_refusal(self):
        # A rate limit or an outage while reading the stored mention again
        # leaves the quote unknown, not absent: the error is retryable (not a
        # Refused, which the mention consumer would record as `refused` for
        # good) and nothing is claimed or sent.
        self.webhook_copy("30", "83", "1000")
        self.x.route("GET", "/2/tweets/30", {"title": "Too Many Requests"}, status=429)
        with self.assertRaises(XError):
            publish.reply("30", {"text": "hi"})
        self.assertEqual(self.posted(), [])
        self.assertEqual(self.table("x_replies"), [])
        # The next run, with X answering, reads it again and replies.
        self.x.route("GET", "/2/tweets/30", {"data": {"id": "30", "text": "we outship the leaderboard", "author_id": "42",
                     "conversation_id": "30", "referenced_tweets": [{"type": "quoted", "id": "83"}]},
                     "includes": {"users": [{"id": "42", "username": "someone"}]}})
        self.at(T0 + HOUR)
        publish.reply("30", {"text": "hi"})
        self.assertEqual(len(self.posted()), 1)

    def test_a_retry_does_not_read_the_same_post_again(self):
        self.webhook_copy("31", "84", "43")
        for _ in range(2):
            with self.assertRaises(hand.Refused) as caught:
                publish.reply("31", {"text": "hi"})
            self.assertEqual(caught.exception.detail["rule"], "unsolicited")
        # Once, for the first try; the answer ("quotes somebody else") is kept.
        self.assertEqual(len(self.x.requests("GET", "/2/tweets/31")), 1)

    def test_an_x_refused_post_is_turned_away_before_any_read(self):
        self.webhook_copy("32", "85", "1000")
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        posting_rules.claim_reply(conn, "32")
        posting_rules.note_reply_refused(conn, "32", "403 Authorization Error")
        conn.commit()
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("32", {"text": "hi"})
        self.assertEqual(caught.exception.detail["rule"], "x_refused")
        self.assertEqual(self.x.requests("GET", "/2/tweets/32"), [])
        self.assertEqual(self.posted(), [])

    def test_an_x_refused_post_makes_no_x_read_even_with_nothing_cached(self):
        # Cache expired or off: the retained 403 still turns the retry away
        # before the target or the identity is read.
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        posting_rules.claim_reply(conn, "5")
        posting_rules.note_reply_refused(conn, "5", "403 Authorization Error")
        conn.commit()
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("5", {"text": "hi"})
        self.assertEqual(caught.exception.detail["rule"], "x_refused")
        self.assertEqual(self.x.requests("GET", "/2/tweets/5"), [])
        self.assertEqual(self.x.requests("GET", "/2/users/me"), [])

    def test_a_post_not_stored_as_a_mention_is_read_again_for_its_quote(self):
        # Read through twitr the post carries no quote reference; it is not a
        # stored mention, but it quotes an own post, so it is answered.
        from teeny_hands.x import cache

        self.x.route("GET", "/2/tweets/86", target("86", author_id="1000", username="tinyterminal_"))
        cache.remember([{"id": "34", "text": "we outship the leaderboard", "authorId": "42", "authorUsername": "someone",
                         "conversationId": "34"}])
        self.stranger("34", "we outship the leaderboard", referenced_tweets=[{"type": "quoted", "id": "86"}])
        publish.reply("34", {"text": "hi"})
        self.assertEqual(len(self.posted()), 1)

    def test_a_failed_quote_author_read_is_not_a_refusal(self):
        # The quoted post's author cannot be read right now (rate limit): that
        # is a retryable error, not "never summoned us".
        self.x.route("GET", "/2/tweets/87", {"title": "Too Many Requests"}, status=429)
        self.stranger("35", "we outship the leaderboard", referenced_tweets=[{"type": "quoted", "id": "87"}])
        with self.assertRaises(XError):
            publish.reply("35", {"text": "hi"})
        self.assertEqual(self.posted(), [])
        self.assertEqual(self.table("x_replies"), [])

    def test_the_quote_is_read_from_the_x_api_when_reads_go_through_twitr(self):
        # twitr's post shape carries no quote reference, so the re-read goes to
        # the X API behind the router.
        class Router:
            x_api = mock.Mock()

            def get_post(self, post_id):  # pragma: no cover - must not be used
                raise AssertionError("read through twitr")

        Router.x_api.get_post.return_value = {"id": "33", "text": "t"}
        post = publish._quote_read(Router())("33")
        Router.x_api.get_post.assert_called_once_with("33")
        self.assertEqual(post["quotedId"], "")

    def test_a_post_that_tags_the_account_in_any_case_is_answered(self):
        self.stranger("22", "@TinyTerminal_ what are you")
        publish.reply("22", {"text": "a frog that ships"})
        self.assertEqual(len(self.posted()), 1)

    def test_a_reply_to_the_account_is_answered(self):
        self.stranger("23", "nah", in_reply_to_user_id="1000", conversation_id="9")
        publish.reply("23", {"text": "yah"})
        self.assertEqual(len(self.posted()), 1)

    def test_a_post_under_an_own_post_in_the_ledger_is_answered(self):
        conn = hand.db()
        posting_rules.ensure_schema(conn)
        posting_rules.record_post(conn, "77", "post", "gm", created_at=T0 - HOUR)
        conn.commit()
        self.stranger("24", "deep in the thread", conversation_id="77")
        publish.reply("24", {"text": "hi"})
        self.assertEqual(len(self.posted()), 1)

    def test_a_ledger_conversation_is_accepted_before_the_paid_quote_read(self):
        # Under one of the account's own posts it already qualifies, so a
        # rate-limited quote re-read must not block the reply.
        from teeny_hands.x import cache

        conn = hand.db()
        posting_rules.ensure_schema(conn)
        posting_rules.record_post(conn, "77", "post", "gm", created_at=T0 - HOUR)
        conn.commit()
        cache.remember([{"id": "35", "text": "deep in the thread", "authorId": "42", "authorUsername": "someone",
                         "conversationId": "77"}])
        self.stranger("35", "deep in the thread", conversation_id="77")
        self.stored("35")
        self.x.route("GET", "/2/tweets/35", {"title": "Too Many Requests"}, status=429)
        publish.reply("35", {"text": "hi"})
        self.assertEqual(len(self.posted()), 1)
        self.assertEqual(self.x.requests("GET", "/2/tweets/35"), [])

    def test_a_post_under_an_own_post_the_ledger_never_saw_is_answered(self):
        self.x.route("GET", "/2/tweets/78", target("78", author_id="1000", username="tinyterminal_"))
        self.stranger("25", "deep in the thread", conversation_id="78")
        publish.reply("25", {"text": "hi"})
        self.assertEqual(len(self.posted()), 1)

    def test_a_post_under_somebody_else_s_post_is_refused(self):
        self.x.route("GET", "/2/tweets/79", target("79", author_id="43", username="other"))
        self.stranger("26", "deep in the thread", conversation_id="79")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("26", {"text": "hi"})
        self.assertEqual(caught.exception.detail["rule"], "unsolicited")
        self.assertEqual(self.posted(), [])

    def test_a_released_hold_is_held_to_it_too(self):
        self.stranger("20")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("20", {"text": "we did the same with a ledger"}, approved=True)
        self.assertEqual(caught.exception.detail["rule"], "unsolicited")
        self.assertEqual(self.posted(), [])

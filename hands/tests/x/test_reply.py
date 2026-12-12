"""Replies: the guard, then one reply per post, never to the account's own
post, the pacing, then DRY_RUN, X, and the reply id recorded before anything
else. Ported from crates/teeny-jobs/src/reply/job_tests.rs (self-reply,
pacing, "a crash after posting does not answer the mention again") and the
reply cases of crates/teeny-agent/src/tools/post_tests.rs."""

from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import threading
import unittest
from unittest import mock

from .support import HOUR, T0, Guard, Scratch, me
from teeny_hands import hand
from teeny_hands.x import posting_rules, publish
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

    def test_a_tag_only_past_280_characters_in_the_full_text_is_refused(self):
        # twitr.to_post prefers fullText, so a long post reaches the gate
        # with its tag past char 280 in `text`; X counts only the first 280
        # characters, so a reply would 403. The gate must refuse it before
        # anything is sent, like a tag that is absent from `text` entirely.
        self.stranger("21", "x" * 300 + " @tinyterminal_ what do you think")
        with self.assertRaises(hand.Refused) as caught:
            publish.reply("21", {"text": "hi"})
        self.assertEqual(caught.exception.detail["rule"], "unsolicited")
        self.assertIn("280", str(caught.exception))
        self.assertEqual(self.posted(), [])
        self.assertEqual(self.table("x_replies"), [])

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


class TagsAccountWindowTest(unittest.TestCase):
    """The 280-character window is a match on the full text, not a slice:
    slicing first let a handle cut short by the slice match as a shorter
    account (CodeRabbit on #1113)."""

    def test_a_handle_cut_short_by_the_window_is_not_a_tag(self):
        # "x"*265 + " @tinyterminal__fan": the old slice ended at
        # "@tinyterminal_" and the lookahead at end-of-string let it match
        # as if the post tagged @tinyterminal_, a different account.
        self.assertFalse(posting_rules.tags_account("x" * 265 + " @tinyterminal__fan", "tinyterminal_"))
        self.assertFalse(posting_rules.tags_account("x" * 265 + " @tinyterminal__fan", "tinyterminal__fan"))

    def test_a_tag_ending_exactly_at_280_still_counts(self):
        self.assertTrue(posting_rules.tags_account("x" * 265 + " @tinyterminal_", "tinyterminal_"))

    def test_a_tag_straddling_the_window_does_not_count(self):
        self.assertFalse(posting_rules.tags_account("x" * 270 + " @tinyterminal_ hi", "tinyterminal_"))

    def test_a_tag_that_is_one_of_the_leading_reply_mentions_counts(self):
        # Regression: tiny-terminal on #1113 — X does not count the
        # auto-filled reply @mentions at the start of a reply toward 280,
        # so in a busy thread the account's handle can sit past index 280
        # in Python characters and still be a tag X counts.
        prefix = " ".join(f"@user{i:02d}" for i in range(35))
        self.assertTrue(posting_rules.tags_account(prefix + " @tinyterminal_ great point", "tinyterminal_", is_reply=True))

    def test_a_tag_after_the_reply_mention_prefix_counts_within_280(self):
        # Same rule, the tag after the prefix: only the words past the
        # prefix count, so a tag past 280 raw characters still counts.
        prefix = " ".join(f"@user{i:02d}" for i in range(35))
        self.assertTrue(posting_rules.tags_account(prefix + " some words here @tinyterminal_", "tinyterminal_", is_reply=True))

    def test_leading_mentions_count_on_an_original_post(self):
        # Regression: CodeRabbit on #1113 — the leading-mention exclusion
        # is only for replies, where X auto-fills them. On an original post
        # a leading run of @mentions counts toward the 280, so the same
        # text that counts as a tag in a reply does not count here.
        prefix = " ".join(f"@user{i:02d}" for i in range(35))
        self.assertFalse(posting_rules.tags_account(prefix + " @tinyterminal_ great point", "tinyterminal_"))
        self.assertTrue(posting_rules.tags_account(prefix + " @tinyterminal_ great point", "tinyterminal_", is_reply=True))

    def test_a_guillemet_before_the_tag_counts_as_one(self):
        # Regression: CodeRabbit on #1113 — the emoji range U+00A9–U+00AE
        # swept in « (U+00AB), which is not an emoji and weighs 1, so a
        # post at exactly 280 lost its tag. Only © and ® weigh 2 there.
        self.assertTrue(posting_rules.tags_account("x" * 264 + "« @tinyterminal_", "tinyterminal_"))
        self.assertTrue(posting_rules.tags_account("x" * 264 + "ª @tinyterminal_", "tinyterminal_"))
        self.assertTrue(posting_rules.tags_account("x" * 263 + "© @tinyterminal_", "tinyterminal_"))
        self.assertFalse(posting_rules.tags_account("x" * 264 + "© @tinyterminal_", "tinyterminal_"))
        self.assertTrue(posting_rules.tags_account("x" * 263 + "® @tinyterminal_", "tinyterminal_"))

    def test_a_url_without_a_domain_counts_at_full_length(self):
        # Regression: CodeRabbit on #1113 — "https://" + 260 characters
        # with no dot is no URL, so X does not shorten it to 23; the gate
        # counted 38 and admitted a post X weighs at 283.
        self.assertFalse(posting_rules.tags_account("https://" + "x" * 260 + " @tinyterminal_", "tinyterminal_"))
        self.assertTrue(posting_rules.tags_account("https://example.com/" + "x" * 260 + " @tinyterminal_", "tinyterminal_"))

    def test_an_internationalized_domain_before_the_tag_counts_as_23(self):
        # Regression: CodeRabbit on #1113 — the dotted-domain check only
        # accepted ASCII labels, so a URL on an internationalized host
        # counted at full length and its tag was refused; X shortens it
        # to 23 like any other dotted-domain URL.
        self.assertTrue(posting_rules.tags_account("https://例え.jp/" + "x" * 260 + " @tinyterminal_", "tinyterminal_"))
        self.assertTrue(posting_rules.tags_account("https://example.日本/" + "x" * 260 + " @tinyterminal_", "tinyterminal_"))

    def test_a_punycode_tld_before_the_tag_counts_as_23(self):
        # Regression: CodeRabbit on #1113 — the TLD check required
        # isalpha(), so https://example.xn--p1ai/ counted at full length
        # while its Unicode equivalent example.рф counted 23.
        self.assertTrue(posting_rules.tags_account("https://example.xn--p1ai/" + "x" * 260 + " @tinyterminal_", "tinyterminal_"))

    def test_a_schemeless_url_before_the_tag_counts_as_23(self):
        # Regression: tiny-terminal / CodeRabbit on #1113 — X shortens a
        # scheme-less dotted-domain URL to 23 too; counting its path at
        # full length refused a tag X counts inside the window. A bare
        # run with no dotted domain still counts at full length.
        self.assertTrue(posting_rules.tags_account("example.com/" + "x" * 260 + " @tinyterminal_", "tinyterminal_"))
        self.assertFalse(posting_rules.tags_account("x" * 270 + " @tinyterminal_", "tinyterminal_"))

    def test_a_subdivision_flag_before_the_tag_counts_as_two(self):
        # Regression: tiny-terminal / CodeRabbit on #1113 — the England
        # flag is U+1F3F4 plus six tag characters; X weighs the whole
        # sequence as one emoji (2), the fallback weighed 14.
        england = "\U0001F3F4\U000E0067\U000E0062\U000E0065\U000E006E\U000E0067\U000E007F"
        self.assertTrue(posting_rules.tags_account("x" * 263 + england + " @tinyterminal_", "tinyterminal_"))
        self.assertFalse(posting_rules.tags_account("x" * 264 + england + " @tinyterminal_", "tinyterminal_"))

    def test_a_keycap_before_the_tag_counts_as_two(self):
        # Regression: CodeRabbit on #1113 — a keycap ("1" + VS16 + U+20E3)
        # is one emoji and weighs 2; the fallback counted its three code
        # points separately, so a post at exactly 280 lost its tag. A
        # plain digit still weighs 1.
        self.assertTrue(posting_rules.tags_account("x" * 263 + "1\uFE0F\u20E3 @tinyterminal_", "tinyterminal_"))
        self.assertTrue(posting_rules.tags_account("x" * 263 + "#\uFE0F\u20E3 @tinyterminal_", "tinyterminal_"))
        self.assertTrue(posting_rules.tags_account("x" * 264 + "1 @tinyterminal_", "tinyterminal_"))
        self.assertFalse(posting_rules.tags_account("x" * 265 + "1 @tinyterminal_", "tinyterminal_"))

    def test_cjk_before_the_tag_counts_as_two(self):
        # Regression: CodeRabbit on #1113 — X weighs every character
        # outside its one-weight ranges as 2, so CJK text weighs double
        # what the old count-one-each fallback said, and a tag past 280
        # in X's count must not qualify.
        self.assertFalse(posting_rules.tags_account("漢" * 134 + " @tinyterminal_", "tinyterminal_"))
        self.assertTrue(posting_rules.tags_account("漢" * 132 + " @tinyterminal_", "tinyterminal_"))

    def test_an_ampersand_entity_before_the_tag_counts_as_one_character(self):
        # Regression: tiny-terminal on #1113 — v2 `text` is HTML-escaped,
        # so `&` arrives as `&amp;`, five characters here and one for X.
        # Sixty of them push the tag past 280 raw characters; X counts 253.
        self.assertTrue(posting_rules.tags_account("a &amp; " * 60 + "@tinyterminal_", "tinyterminal_"))

    def test_a_zwj_emoji_before_the_tag_counts_as_two(self):
        # Regression: tiny-terminal on #1113 — a ZWJ emoji is several code
        # points, and X weighs the whole sequence as 2. A hundred family
        # emoji push the tag past 280 raw characters; X counts 214.
        family = "\U0001F468\u200D\U0001F469\u200D\U0001F467\u200D\U0001F466"
        self.assertTrue(posting_rules.tags_account(family * 100 + " @tinyterminal_", "tinyterminal_"))

    def test_a_long_url_before_the_tag_counts_as_23(self):
        # X wraps every URL as t.co and counts it as 23 characters, so a
        # long link before the tag must not push the tag out of the window.
        text = "https://example.com/" + "x" * 81 + "y" * 170 + " @tinyterminal_"
        self.assertTrue(posting_rules.tags_account(text, "tinyterminal_"))

    def test_a_rejected_scheme_run_stops_counting_past_the_window(self):
        # Regression: CodeRabbit on #1113 — a run of rejected schemes
        # ("https://" * 3000) made the count rescan the same token to the
        # next whitespace at every character, 36M scans for one post. The
        # count stops as soon as it passes the window: the only caller
        # asks whether the tag fits, so a longer count is never needed.
        self.assertEqual(posting_rules._x_length("x" * 300, posting_rules.TAG_WINDOW), 281)
        self.assertEqual(posting_rules._x_length("x" * 300), 300)
        self.assertFalse(posting_rules.tags_account(("https://" * 3000) + " @tinyterminal_", "tinyterminal_"))

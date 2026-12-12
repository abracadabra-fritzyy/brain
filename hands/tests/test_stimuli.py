"""teeny_hands.stimuli: the one inbox every surface writes to and bin/tick
drains into Teeny's mind thread. Idempotent on (surface, kind, ref), drained
in arrival order under caps, put back when a tick fails, and follow-ups that
come due arrive like anything else."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "lib"))

from teeny_hands import hand  # noqa: E402
from teeny_hands import stimuli  # noqa: E402

HAND = HERE.parent / "stimuli"
T0 = 1_789_369_200.0  # 2026-09-14T07:00:00Z


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "secrets").mkdir()
        self._env = dict(os.environ)
        os.environ["TEENY_ROOT"] = str(self.root)
        os.environ["TEENY_NOW"] = str(T0)
        os.environ.pop("DRY_RUN", None)
        hand._ENV_CACHE = None

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        hand._ENV_CACHE = None
        self.tmp.cleanup()

    def at(self, offset: float) -> None:
        os.environ["TEENY_NOW"] = str(T0 + offset)


class InboxTest(Scratch):
    def test_the_same_event_lands_once(self):
        self.assertTrue(stimuli.add("x", "mention", "111", "gm teeny", who="ana"))
        self.assertFalse(stimuli.add("x", "mention", "111", "gm teeny again", who="ana"))
        self.assertEqual(stimuli.counts()["pending"], 1)

    def test_whitespace_around_kind_or_ref_is_the_same_event(self):
        # The id is built from kind/ref while the columns are stored
        # stripped, so " 111 " and "111" must land once, and a row added
        # with a padded kind must still be visible to has().
        self.assertTrue(stimuli.add("x", "mention", " 111 ", "gm teeny", who="ana"))
        self.assertFalse(stimuli.add("x", "mention", "111", "gm teeny again", who="ana"))
        self.assertEqual(stimuli.counts()["pending"], 1)
        self.assertTrue(stimuli.add("x", " mention ", "222", "hi"))
        self.assertTrue(stimuli.has("x", "mention", "222"))
        self.assertEqual(stimuli.counts()["pending"], 2)

    def test_a_row_stored_under_a_padded_id_is_found_after_the_upgrade(self):
        # Before the strip, add() built the id from the raw kind/ref while
        # the columns were stored stripped, so a row stored under
        # "moltbook:comment: 42 " must still be found: has() sees it,
        # again() puts it back to pending, and re-adding the same event
        # must not insert a second row. The row is written straight into
        # the database (hand.open_db, no migration), as a pre-upgrade row.
        conn = hand.open_db(stimuli.SCHEMA)
        conn.execute(
            "INSERT INTO stimuli (id, surface, kind, ref, who, text, payload, at, status, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("moltbook:comment: 42 ", "moltbook", "comment", "42", None, "owed",
             "{}", T0, "done", T0),
        )
        conn.commit()
        conn.close()
        self.assertTrue(stimuli.has("moltbook", "comment", "42"))
        self.assertTrue(stimuli.again("moltbook", "comment", " 42 ", {"n": 1}))
        self.assertFalse(stimuli.add("moltbook", "comment", "42", "owed again"))
        self.assertEqual(stimuli.counts()["pending"], 1)

    def test_a_padded_id_whose_canonical_row_already_exists_is_left_alone(self):
        # The same event arrived twice before the upgrade, once padded and
        # once not: the migration must not rewrite the legacy id onto the
        # canonical one (a primary-key clash), so the legacy row stays and
        # the canonical row is the live one. Written straight into the
        # database (hand.open_db, no migration), as pre-upgrade rows, so
        # the next stimuli.db() is the one that runs _migrate on them.
        conn = hand.open_db(stimuli.SCHEMA)
        conn.executemany(
            "INSERT INTO stimuli (id, surface, kind, ref, who, text, payload, at, status, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [("moltbook:comment: 42 ", "moltbook", "comment", "42", None, "owed", "{}", T0, "done", T0),
             ("moltbook:comment:42", "moltbook", "comment", "42", None, "owed", "{}", T0, "done", T0)],
        )
        conn.commit()
        conn.close()
        self.assertTrue(stimuli.has("moltbook", "comment", "42"))
        self.assertTrue(stimuli.again("moltbook", "comment", "42", {"n": 1}))
        self.assertEqual(stimuli.counts()["pending"], 1)
        conn = stimuli.db()
        ids = [r[0] for r in conn.execute("SELECT id FROM stimuli ORDER BY id")]
        conn.close()
        self.assertEqual(ids, ["moltbook:comment: 42 ", "moltbook:comment:42"])

    def test_the_migration_runs_once_and_leaves_later_legacy_rows_alone(self):
        # The migration is recorded in a marker table stimuli owns, not
        # PRAGMA user_version: that is one number for the whole shared
        # hands.db, so another hand versioning its schema with it would
        # skip this migration silently (or be skipped by it). A second
        # db() call must not rescan or rewrite, so a legacy row written
        # after the first run stays as it is. Both rows are written
        # straight into the database (hand.open_db, no migration), as
        # pre-upgrade rows would be.
        conn = hand.open_db(stimuli.SCHEMA)
        conn.execute("PRAGMA user_version = 7")
        conn.execute(
            "INSERT INTO stimuli (id, surface, kind, ref, who, text, payload, at, status, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("moltbook:comment: 42 ", "moltbook", "comment", "42", None, "owed",
             "{}", T0, "done", T0),
        )
        conn.commit()
        conn.close()
        self.assertTrue(stimuli.has("moltbook", "comment", "42"),
                        "a user_version another hand set does not skip the migration")
        conn = stimuli.db()
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 7,
                         "the migration does not claim the shared user_version")
        self.assertEqual(
            conn.execute("SELECT name FROM stimuli_migrations").fetchall()[0][0],
            "strip-kind-ref",
        )
        conn.close()
        conn = hand.open_db(stimuli.SCHEMA)
        conn.execute(
            "INSERT INTO stimuli (id, surface, kind, ref, who, text, payload, at, status, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("moltbook:comment: 43 ", "moltbook", "comment", "43", None, "owed",
             "{}", T0, "done", T0),
        )
        conn.commit()
        conn.close()
        self.assertFalse(stimuli.has("moltbook", "comment", "43"))

    def test_a_padded_row_whose_canonical_row_exists_is_settled_not_offered_twice(self):
        # Both rows pending: the canonical row is the live one, so the
        # padded row is settled by the migration and take() hands the same
        # mention to the mind once, not twice. The rows are written
        # straight into the database (hand.open_db, no migration), as
        # pre-upgrade rows would be.
        conn = hand.open_db(stimuli.SCHEMA)
        conn.executemany(
            "INSERT INTO stimuli (id, surface, kind, ref, who, text, payload, at, status, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [("moltbook:comment: 42 ", "moltbook", "comment", "42", None, "owed", "{}", T0, "pending", T0),
             ("moltbook:comment:42", "moltbook", "comment", "42", None, "owed", "{}", T0, "pending", T0)],
        )
        conn.commit()
        conn.close()
        self.assertEqual(stimuli.counts()["pending"], 1)
        got = stimuli.take(max_items=50, max_chars=100_000)["stimuli"]
        self.assertEqual([s["ref"] for s in got], ["42"])
        conn = stimuli.db()
        rows = conn.execute("SELECT id, status FROM stimuli ORDER BY id").fetchall()
        conn.close()
        self.assertEqual([(r[0], r[1]) for r in rows],
                         [("moltbook:comment: 42 ", "done"), ("moltbook:comment:42", "taken")])

    def test_two_padded_variants_of_one_event_do_not_break_the_migration(self):
        # tiny-terminal on #1114: two legacy rows padded differently
        # ("x:mention: 111 " and "x:mention:111 ", both stored ref "111")
        # with no canonical row yet both passed NOT EXISTS, so the id
        # rewrite hit UNIQUE constraint failed: stimuli.id, rolled back,
        # and every later db() call raised the same way. One row becomes
        # canonical; the other is settled, not offered twice.
        conn = hand.open_db(stimuli.SCHEMA)
        conn.executemany(
            "INSERT INTO stimuli (id, surface, kind, ref, who, text, payload, at, status, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [("x:mention: 111 ", "x", "mention", "111", None, "gm", "{}", T0, "pending", T0),
             ("x:mention:111 ", "x", "mention", "111", None, "gm", "{}", T0, "pending", T0)],
        )
        conn.commit()
        conn.close()
        self.assertTrue(stimuli.has("x", "mention", "111"))
        self.assertEqual(stimuli.counts()["pending"], 1)
        got = stimuli.take(max_items=50, max_chars=100_000)["stimuli"]
        self.assertEqual([s["ref"] for s in got], ["111"], "the event is handed over once")
        conn = stimuli.db()
        rows = conn.execute("SELECT id, status FROM stimuli ORDER BY status").fetchall()
        conn.close()
        self.assertEqual([(r[0], r[1]) for r in rows],
                         [("x:mention:111 ", "done"), ("x:mention:111", "taken")])

    def test_a_taken_padded_duplicate_is_settled_not_released_back(self):
        # tiny-terminal on #1114: settling only pending duplicates left a
        # taken padded row beside the canonical pending one; when its
        # beat failed, release() put it back to pending and take() handed
        # the same ref to the mind twice.
        conn = hand.open_db(stimuli.SCHEMA)
        conn.executemany(
            "INSERT INTO stimuli (id, surface, kind, ref, who, text, payload, at, status, tick, taken_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [("moltbook:comment: 42 ", "moltbook", "comment", "42", None, "owed",
              "{}", T0, "taken", "tickT", T0, T0),
             ("moltbook:comment:42", "moltbook", "comment", "42", None, "owed",
              "{}", T0, "pending", None, None, T0)],
        )
        conn.commit()
        conn.close()
        self.assertEqual(stimuli.counts(), {"pending": 1, "taken": 0, "done": 1, "filed": 0})
        stimuli.release("tickT")
        self.assertEqual(stimuli.counts()["pending"], 1, "release does not resurrect the duplicate")
        got = stimuli.take(max_items=50, max_chars=100_000)["stimuli"]
        self.assertEqual([s["ref"] for s in got], ["42"])

    def test_a_live_padded_duplicate_beside_a_done_canonical_row_is_not_settled_away(self):
        # tiny-terminal on #1114: the old again() built the id from the raw
        # cid, so it could put the padded row back to pending while the
        # canonical row stayed done — the padded row was the only live
        # copy. Settling it beside a done canonical row lost the event
        # (an X mention in that state is never offered again). The live
        # status moves onto the canonical row instead, payload and tick
        # with it, and both rows are stamped.
        conn = hand.open_db(stimuli.SCHEMA)
        conn.executemany(
            "INSERT INTO stimuli (id, surface, kind, ref, who, text, payload, at, status, tick, taken_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [("moltbook:comment: 42 ", "moltbook", "comment", "42", None, "owed",
              '{"n": 2}', T0, "pending", None, None, T0),
             ("moltbook:comment:42", "moltbook", "comment", "42", None, "owed",
              "{}", T0, "done", None, None, T0),
             ("x:mention: 111 ", "x", "mention", "111", None, "gm",
              "{}", T0, "taken", "tickX", T0, T0),
             ("x:mention:111", "x", "mention", "111", None, "gm",
              "{}", T0, "done", None, None, T0)],
        )
        conn.commit()
        conn.close()
        self.at(60)
        self.assertEqual(stimuli.counts(), {"pending": 1, "taken": 1, "done": 2, "filed": 0})
        conn = stimuli.db()
        rows = {r[0]: r[1:] for r in conn.execute(
            "SELECT id, status, tick, payload, updated_at FROM stimuli")}
        conn.close()
        self.assertEqual(rows["moltbook:comment:42"], ("pending", None, '{"n": 2}', T0 + 60))
        self.assertEqual(rows["moltbook:comment: 42 "], ("done", None, '{"n": 2}', T0 + 60))
        self.assertEqual(rows["x:mention:111"], ("taken", "tickX", "{}", T0 + 60))
        self.assertEqual(rows["x:mention: 111 "], ("done", None, "{}", T0 + 60))
        self.assertFalse(stimuli.again("moltbook", "comment", "42", {"n": 3}),
                         "the revived canonical row is live, not settled")
        stimuli.release("tickX")
        got = stimuli.take(max_items=50, max_chars=100_000)["stimuli"]
        self.assertEqual(sorted(s["ref"] for s in got), ["111", "42"],
                         "each event is handed over once")

    def test_a_padded_kind_or_ref_is_the_same_event(self):
        self.assertTrue(stimuli.add("x", " mention ", " 111 ", "gm teeny", who="ana"))
        self.assertTrue(stimuli.has("x", "mention", "111"))
        self.assertFalse(stimuli.add("x", "mention", "111", "gm teeny again", who="ana"))
        self.assertEqual(stimuli.counts()["pending"], 1)
        self.assertEqual(stimuli.close("x", " 111 "), 1)
        self.assertTrue(stimuli.again("x", " mention ", "111", {}))

    def test_the_health_check_is_a_surface(self):
        self.assertTrue(stimuli.add("health", "alarm", "outage:1", "your model is not answering"))

    def test_the_operator_on_the_host_is_a_surface(self):
        self.assertTrue(stimuli.add("host", "instruction", "host-1-ab", "tweet that", who="operator"))

    def test_hacker_news_is_a_surface(self):
        self.assertTrue(stimuli.add("hn", "comment", "42", "nice work", who="pg"))
        self.assertEqual(stimuli.bare_ref("hn:42"), "42")

    def test_one_ref_on_two_surfaces_is_two_events(self):
        stimuli.add("x", "mention", "7", "a")
        stimuli.add("moltbook", "comment", "7", "b")
        self.assertEqual(stimuli.counts()["pending"], 2)

    def test_take_drains_in_arrival_order_and_marks_the_batch(self):
        stimuli.add("x", "mention", "1", "first")
        self.at(10)
        stimuli.add("moltbook", "comment", "c1", "second", who="crab")
        batch = stimuli.take(max_items=10, max_chars=10_000)
        self.assertEqual([s["text"] for s in batch["stimuli"]], ["first", "second"])
        self.assertEqual(batch["stimuli"][1]["who"], "crab")
        self.assertTrue(batch["tick"])
        self.assertEqual(stimuli.counts(), {"pending": 0, "taken": 2, "done": 0, "filed": 0})
        # A second tick while the first is still out sees nothing new.
        self.assertEqual(stimuli.take(max_items=10, max_chars=10_000)["stimuli"], [])

    def test_a_hand_outcome_is_taken_before_older_waiting_stimuli(self):
        # Live, 2026-11-19: comments owed since the day before, offered again
        # in their old place, filled every batch, and the outcomes of the beat
        # that answered them never reached the mind.
        for n in range(5):
            stimuli.add("moltbook", "comment", f"c{n}", f"old {n}")
        self.at(600)
        stimuli.add("hand", "outcome", "t:0", "your comment_moltbook: refused, not sent")
        batch = stimuli.take(max_items=3, max_chars=10_000)
        self.assertEqual([s["ref"] for s in batch["stimuli"]], ["t:0", "c0", "c1"])

    def test_take_leaves_what_it_is_told_to_pending_in_its_place(self):
        stimuli.add("moltbook", "comment", "c1", "owed an answer")
        self.at(10)
        stimuli.add("x", "mention", "1", "gm")
        batch = stimuli.take(max_items=10, max_chars=10_000, leave=[("moltbook", "comment")])
        self.assertEqual([s["ref"] for s in batch["stimuli"]], ["1"])
        self.assertEqual([s["ref"] for s in stimuli.pending()], ["c1"])
        self.assertEqual([s["ref"] for s in stimuli.take(max_items=10, max_chars=10_000)["stimuli"]], ["c1"])

    def test_take_stops_at_the_item_cap(self):
        for n in range(5):
            stimuli.add("x", "mention", str(n), f"m{n}")
        self.assertEqual(len(stimuli.take(max_items=3, max_chars=10_000)["stimuli"]), 3)
        self.assertEqual(stimuli.counts()["pending"], 2)

    def test_take_stops_at_the_character_cap_but_always_takes_one(self):
        stimuli.add("x", "mention", "big", "x" * 5000)
        stimuli.add("x", "mention", "next", "y" * 10)
        batch = stimuli.take(max_items=10, max_chars=100)
        self.assertEqual([s["ref"] for s in batch["stimuli"]], ["big"])
        self.assertLessEqual(len(batch["stimuli"][0]["text"]), stimuli.MAX_TEXT_CHARS + 20)

    def test_a_nudge_keeps_more_of_its_text_than_anything_else(self):
        # A habit's nudge carries its playbook's inputs (bin/act): cut at the
        # usual length, the mind would get half a JSON object.
        stimuli.add("nudge", "world-scan", "world-scan:1", "n" * 12_000)
        stimuli.add("nudge", "world-scan", "world-scan:2", "n" * 40_000)
        stimuli.add("x", "mention", "big", "x" * 12_000)
        by_ref = {s["ref"]: s["text"] for s in stimuli.take(max_items=10, max_chars=200_000)["stimuli"]}
        self.assertEqual(len(by_ref["world-scan:1"]), 12_000)
        self.assertLessEqual(len(by_ref["world-scan:2"]), stimuli.NUDGE_TEXT_CHARS + 20)
        self.assertLessEqual(len(by_ref["big"]), stimuli.MAX_TEXT_CHARS + 20)

    def test_recent_can_be_brief_enough_for_a_playbook_input(self):
        stimuli.add("nudge", "world-scan", "world-scan:1", "n" * 9000, payload={"playbook": "world-scan"})
        stimuli.add("x", "mention", "7", "gm teeny", who="ana")
        full = stimuli.recent(10)["stimuli"]
        self.assertEqual(len([s for s in full if s["ref"] == "world-scan:1"][0]["text"]), 9000)
        brief = {s["ref"]: s for s in stimuli.recent(10, chars=300)["stimuli"]}
        self.assertEqual(len(brief["world-scan:1"]["text"]), 300)
        self.assertNotIn("payload", brief["world-scan:1"])
        self.assertEqual((brief["7"]["text"], brief["7"]["who"], brief["7"]["status"]), ("gm teeny", "ana", "pending"))

    def test_a_failed_tick_puts_its_batch_back(self):
        stimuli.add("x", "mention", "1", "first")
        tick = stimuli.take(max_items=10, max_chars=10_000)["tick"]
        stimuli.release(tick)
        self.assertEqual([s["ref"] for s in stimuli.take(max_items=10, max_chars=10_000)["stimuli"]], ["1"])

    def test_a_settled_tick_is_done_for_good(self):
        stimuli.add("x", "mention", "1", "first")
        tick = stimuli.take(max_items=10, max_chars=10_000)["tick"]
        stimuli.settle(tick)
        self.assertEqual(stimuli.counts(), {"pending": 0, "taken": 0, "done": 1, "filed": 0})
        self.assertFalse(stimuli.add("x", "mention", "1", "first"))

    def test_a_tick_that_died_is_taken_back_after_an_hour(self):
        stimuli.add("x", "mention", "1", "first")
        stimuli.take(max_items=10, max_chars=10_000)
        self.at(30 * 60)
        self.assertEqual(stimuli.take(max_items=10, max_chars=10_000)["stimuli"], [])
        self.at(61 * 60)
        self.assertEqual(len(stimuli.take(max_items=10, max_chars=10_000)["stimuli"]), 1)

    def test_payload_round_trips(self):
        stimuli.add("gh", "comment", "tiny-terminal/x#4", "nice", payload={"repo": "tiny-terminal/x", "number": 4})
        got = stimuli.take(max_items=1, max_chars=1000)["stimuli"][0]
        self.assertEqual(got["payload"], {"repo": "tiny-terminal/x", "number": 4})

    def test_unknown_surfaces_are_refused(self):
        with self.assertRaises(hand.HandError):
            stimuli.add("myspace", "poke", "1", "hi")

    def test_an_unusable_arrival_stamp_files_the_event_at_now(self):
        stimuli.add("hn", "comment", "43", "a", at=float("nan"))
        stimuli.add("hn", "comment", "44", "b", at=10**400)
        stimuli.add("hn", "comment", "45", "c", at="soon")
        stimuli.add("hn", "comment", "46", "d", at=float("inf"))
        stimuli.add("hn", "comment", "47", "e", at=T0 - 60)
        batch = stimuli.take(max_items=10, max_chars=10_000)
        # The valid stamp is kept unchanged and taken first; the rest file at now.
        self.assertEqual([s["at"] for s in batch["stimuli"]], [T0 - 60, T0, T0, T0, T0])


class FollowUpTest(Scratch):
    def test_a_follow_up_arrives_when_it_comes_due(self):
        stimuli.follow_up(T0 + 3600, "check whether ana's cli shipped", ref="x:111")
        self.assertEqual(stimuli.raise_due(), 0)
        self.at(3601)
        self.assertEqual(stimuli.raise_due(), 1)
        batch = stimuli.take(max_items=10, max_chars=10_000)["stimuli"]
        self.assertEqual((batch[0]["surface"], batch[0]["kind"]), ("self", "follow_up"))
        self.assertIn("ana's cli", batch[0]["text"])
        # Raised once only.
        self.assertEqual(stimuli.raise_due(), 0)

    def test_a_follow_up_in_the_past_or_too_far_ahead_is_refused(self):
        with self.assertRaises(hand.HandError):
            stimuli.follow_up(T0 - 10, "yesterday")
        with self.assertRaises(hand.HandError):
            stimuli.follow_up(T0 + 400 * 86400, "next year")
        with self.assertRaises(hand.HandError):
            stimuli.follow_up(float("nan"), "never")
        with self.assertRaises(hand.HandError):
            stimuli.follow_up(-(10**400), "long ago")
        with self.assertRaises(hand.HandError):
            stimuli.follow_up(10**400, "far future")
        self.assertEqual(stimuli.follow_ups(), {"follow_ups": []})

    def test_open_follow_ups_are_listed_soonest_first(self):
        stimuli.follow_up(T0 + 7200, "later")
        stimuli.follow_up(T0 + 3600, "sooner")
        self.assertEqual([f["about"] for f in stimuli.follow_ups()["follow_ups"]], ["sooner", "later"])

    def test_a_dropped_follow_up_never_comes_due(self):
        dropped = stimuli.follow_up(T0 + 3600, "send the japanese reply", ref="111")
        kept = stimuli.follow_up(T0 + 3600, "did ana ship?")
        self.assertEqual(stimuli.drop_follow_up(id=dropped["id"]), [dropped["id"]])
        self.at(3601)
        self.assertEqual(stimuli.raise_due(), 1)
        [raised] = stimuli.take(max_items=10, max_chars=10_000)["stimuli"]
        self.assertEqual(raised["ref"], str(kept["id"]))

    def test_follow_ups_are_dropped_by_ref_with_or_without_the_surface(self):
        a = stimuli.follow_up(T0 + 3600, "answer ana", ref="x:111")
        b = stimuli.follow_up(T0 + 7200, "answer ana again", ref="111")
        stimuli.follow_up(T0 + 3600, "something else", ref="222")
        self.assertEqual(sorted(stimuli.drop_follow_up(ref="111")), sorted([a["id"], b["id"]]))
        self.assertEqual([f["ref"] for f in stimuli.follow_ups()["follow_ups"]], ["222"])

    def test_dropping_needs_an_id_or_a_ref_and_drops_only_what_waits(self):
        with self.assertRaises(hand.HandError):
            stimuli.drop_follow_up()
        f = stimuli.follow_up(T0 + 60, "soon")
        self.at(61)
        stimuli.raise_due()
        self.assertEqual(stimuli.drop_follow_up(id=f["id"]), [])  # already raised: nothing left to drop
        self.assertEqual(stimuli.drop_follow_up(id=999), [])

    def test_answering_the_thing_a_follow_up_is_about_resolves_it(self):
        parked = stimuli.follow_up(T0 + 3600, "send the japanese reply", ref="x:111")
        stimuli.follow_up(T0 + 3600, "did ana ship?", ref="x:222")
        stimuli.follow_up(T0 + 3600, "no ref at all")
        got = stimuli.resolve(["111"])
        self.assertEqual(got, [{"id": parked["id"], "about": "send the japanese reply", "ref": "x:111"}])
        self.at(3601)
        self.assertEqual(stimuli.raise_due(), 2)
        self.assertEqual(stimuli.follow_ups("resolved")["follow_ups"][0]["id"], parked["id"])

    def test_resolve_spares_the_follow_ups_it_is_told_to_keep(self):
        f = stimuli.follow_up(T0 + 3600, "see whether ana answers back", ref="111")
        self.assertEqual(stimuli.resolve(["111"], keep=[f["id"]]), [])
        self.assertEqual(len(stimuli.follow_ups()["follow_ups"]), 1)


class CliTest(Scratch):
    def hand(self, *args, body=None):
        out = subprocess.run([sys.executable, str(HAND), *args], input=json.dumps(body) if body is not None else "",
                             capture_output=True, text=True, env=os.environ)
        return out.returncode, json.loads(out.stdout) if out.stdout.strip() else None

    def test_add_take_settle_through_the_hand(self):
        code, got = self.hand("add", body={"surface": "x", "kind": "mention", "ref": "1", "text": "gm", "who": "ana"})
        self.assertEqual((code, got["added"]), (0, True))
        code, got = self.hand("take", "--max", "5")
        self.assertEqual(code, 0)
        self.assertEqual(got["stimuli"][0]["who"], "ana")
        code, _ = self.hand("settle", got["tick"])
        self.assertEqual(code, 0)
        self.assertEqual(self.hand("counts")[1]["done"], 1)

    def test_follow_up_through_the_hand(self):
        code, got = self.hand("follow-up", body={"in_hours": 2, "about": "check the pr"})
        self.assertEqual(code, 0)
        self.assertEqual(got["due_at"], T0 + 7200)

    def test_a_field_that_is_not_its_type_is_refused_not_stored_as_its_repr(self):
        # The body is a model's JSON: a list kind or an object ref used to be
        # stored under str(value), so the event landed under an id no later
        # has()/close() would ever name; a bool in_hours read as one hour, a
        # huge one crashed float() raw, and a list about was kept as its repr.
        for verb, body in (
            ("add", {"surface": "x", "kind": ["mention"], "ref": "1", "text": "gm"}),
            ("add", {"surface": "x", "kind": "mention", "ref": {"a": 1}, "text": "gm"}),
            ("add", {"surface": ["x"], "kind": "mention", "ref": "1", "text": "gm"}),
            ("follow-up", {"in_hours": True, "about": "check the pr"}),
            ("follow-up", {"in_hours": 10**400, "about": "check the pr"}),
            ("follow-up", {"in_hours": 2, "about": ["check", "the pr"]}),
        ):
            code, got = self.hand(verb, body=body)
            self.assertNotEqual(code, 0, (verb, body))
            self.assertFalse(got and got.get("ok"), (verb, body, got))
        self.assertEqual(stimuli.counts()["pending"], 0)
        self.assertEqual(stimuli.follow_ups()["follow_ups"], [])

    def test_drop_follow_up_through_the_hand(self):
        _, got = self.hand("follow-up", body={"in_hours": 2, "about": "check the pr", "ref": "tiny-terminal/brain#4"})
        code, dropped = self.hand("drop-follow-up", body={"id": got["id"]})
        self.assertEqual((code, dropped["dropped"]), (0, [got["id"]]))
        self.assertEqual(self.hand("follow-ups")[1]["follow_ups"], [])


if __name__ == "__main__":
    unittest.main()


class HeartbeatDrainTest(Scratch):
    def test_pending_and_take_leave_what_the_heartbeat_drains_and_close_finishes_one(self):
        stimuli.add("x", "mention", "111", "hi @teeny", who="a")
        stimuli.add("mail", "message", "m1", "hello", who="b")
        stimuli.add("gh", "star", "r:1", "starred")
        left = stimuli.DRAINED
        self.assertEqual([s["ref"] for s in stimuli.pending(leave=left)], ["r:1"])
        self.assertEqual(len(stimuli.pending()), 3)
        batch = stimuli.take(20, 30_000, leave=left)
        self.assertEqual([s["ref"] for s in batch["stimuli"]], ["r:1"])
        self.assertEqual(stimuli.close("x", "111"), 1)
        self.assertEqual(stimuli.close("x", "111"), 0, "closing twice changes nothing")
        self.assertEqual([s["ref"] for s in stimuli.pending()], ["m1"])

    def test_the_close_verb_is_a_hand_verb(self):
        stimuli.add("mail", "message", "m2", "hello")
        out = subprocess.run([str(HAND), "close"], input=json.dumps({"surface": "mail", "ref": "m2"}),
                             capture_output=True, text=True, env={**os.environ})
        self.assertEqual(json.loads(out.stdout)["closed"], 1, out.stderr)

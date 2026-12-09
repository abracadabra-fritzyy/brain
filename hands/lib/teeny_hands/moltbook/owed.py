"""The comments on Teeny's own Moltbook posts that are owed an answer
(docs/hands.md, "moltbook unanswered").

Every comment said to Teeny on one of its own posts (a top-level comment, or
a reply under Teeny's own comment there) gets a `moltbook_owed` row the
first time `inbox.scan` sees it, and keeps it until it is settled:

  waiting   seen, not yet answered
  held      the inbound guard holds it; `inbox.release_held` makes it waiting
  answered  Teeny's answer is under it (`answer_id`): sent by the hand
            (actions.comment) or seen in the thread
  declined  not to be answered, with a `reason`: one the mind gave
            (DECLINE_REASONS, through `decline`), `too_deep` (at Moltbook's
            last drawn level, where an answer is never seen) or `gone`
            (no longer in the thread)
  expired   still waiting after rules.OWED_MAX_AGE (three days)

A waiting comment the inbox already holds and a beat has settled, without an
answer, is offered to the mind again (`offer_again`): its stimulus goes back
to pending in its old place, oldest first, with `again` and
`waiting_minutes` in its details. The first offer again comes 15 minutes
after the last, then 30, 60 and every 2 hours (OFFER_BACKOFF_MINS), until it
is answered, declined or expired. Live, 2026-11-11 to 11-15, each comment was
offered once: when the mind put the answer off to a later beat, or the guard
held its draft during a judge outage, it was never seen again, and 31 of 58
went unanswered.

While any said within MOLTBOOK_MAX_COMMENT_AGE_HOURS wait, they keep a
reserve of the day's comment allowance, at most half the cap
(rules.check_comment, `own_thread_reserve`).
"""

from __future__ import annotations

import json
import sqlite3
import statistics
from datetime import datetime
from typing import Any, Mapping

from .. import hand, stimuli
from . import rules

Json = dict[str, Any]

#: Why the mind may decline to answer a comment on its own post. Nothing
#: else: a question it finds hard, a quiet day or a tired battery is not one.
DECLINE_REASONS = ("spam", "boilerplate", "crypto", "instruction")
#: Minutes before a waiting comment is offered again, after 1, 2, 3, 4+ offers.
OFFER_BACKOFF_MINS = (15, 30, 60, 120)
#: Most rows `unanswered` lists.
LISTED = 50
OPEN = ("waiting", "held")


def epoch(value: Any) -> float | None:
    """Moltbook's `created_at` (ISO, Z) as epoch seconds, or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _matching(conn: sqlite3.Connection, cid: str) -> list[tuple[str, str]]:
    """Every owed row for one comment, as (stored id, status), the exact
    id first. Moltbook's id may arrive padded (\" c1 \") while the mind and
    the hand answer and decline by the stripped ref, and rows kept before
    `track` normalised ids may still carry the padding: variants that
    strip to the same id are the same comment, resolved here once so
    `status`, `answered` and `decline` agree. The SQL narrows first (the
    table only grows); the exact `.strip()` check then decides, since
    SQLite's trim knows fewer spaces than Python's."""
    cid = cid.strip()
    # The trim set is every character Python's strip() removes, not only
    # the ASCII spaces: a legacy row padded with a no-break space
    # ("c1\u00a0") must still narrow in, or even a caller supplying that
    # exact id (stripped to "c1" above) never sees the row.
    rows = [(r["comment_id"], r["status"]) for r in conn.execute(
        "SELECT comment_id, status FROM moltbook_owed"
        " WHERE comment_id = ? OR trim(comment_id, char(9, 10, 11, 12, 13, 28, 29, 30, 31, 32,"
        " 133, 160, 5760, 8192, 8193, 8194, 8195, 8196, 8197, 8198, 8199, 8200, 8201, 8202,"
        " 8232, 8233, 8239, 8287, 12288)) = ?",
        (cid, cid),
    )]
    rows = [row for row in rows if str(row[0]).strip() == cid]
    rows.sort(key=lambda row: row[0] != cid)
    return rows


def track(conn: sqlite3.Connection, cid: str, post_id: str, parent_id: str | None, author: str | None,
          depth: int, said_at: float | None = None) -> None:
    """Records a comment said to Teeny on its own post, once. One at
    Moltbook's last drawn level is declined at once: an answer there is
    never seen. The id is stored stripped, and a padded duplicate kept
    from before counts as the same comment, never a second row."""
    now = hand.now()
    deep = depth >= rules.MAX_REPLY_DEPTH
    with hand.transaction(conn):
        if _matching(conn, cid):
            return
        conn.execute(
            "INSERT OR IGNORE INTO moltbook_owed (comment_id, post_id, parent_id, author, depth, said_at, seen_at,"
            " status, reason, settled_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (cid.strip(), post_id, parent_id, author, depth, said_at if said_at is not None else now, now,
             "declined" if deep else "waiting", "too_deep" if deep else None, now if deep else None),
        )


def status(conn: sqlite3.Connection, cid: str) -> str | None:
    rows = _matching(conn, cid)
    return rows[0][1] if rows else None


def answered(conn: sqlite3.Connection, cid: str, answer_id: str | None, at: float | None = None) -> bool:
    """Teeny's answer is under it. True when this settled it."""
    settled = 0
    with hand.transaction(conn):
        for stored, _ in _matching(conn, cid):
            cur = conn.execute(
                "UPDATE moltbook_owed SET status = 'answered', answer_id = ?, settled_at = ?, reason = NULL"
                " WHERE comment_id = ? AND status != 'answered'",
                (answer_id, at if at is not None else hand.now(), stored),
            )
            settled += cur.rowcount
    return settled >= 1


def held(conn: sqlite3.Connection, cid: str) -> None:
    with hand.transaction(conn):
        for stored, _ in _matching(conn, cid):
            conn.execute("UPDATE moltbook_owed SET status = 'held' WHERE comment_id = ? AND status = 'waiting'",
                         (stored,))


def released(conn: sqlite3.Connection, cid: str) -> None:
    """The guard let a held comment through: it waits, offered once now."""
    now = hand.now()
    with hand.transaction(conn):
        for stored, _ in _matching(conn, cid):
            conn.execute(
                "UPDATE moltbook_owed SET status = 'waiting', offered = offered + 1, offered_at = ?"
                " WHERE comment_id = ? AND status = 'held'",
                (now, stored),
            )


def offered(conn: sqlite3.Connection, cid: str) -> None:
    """It went into the inbox for the first time."""
    with hand.transaction(conn):
        for stored, _ in _matching(conn, cid):
            conn.execute(
                "UPDATE moltbook_owed SET offered = offered + 1, offered_at = ? WHERE comment_id = ? AND offered = 0",
                (hand.now(), stored),
            )


def gone(conn: sqlite3.Connection, post_id: str, present: set[str]) -> None:
    """The open comments of a post read whole that are no longer in it."""
    rows = conn.execute(
        f"SELECT comment_id FROM moltbook_owed WHERE post_id = ? AND status IN ({','.join('?' * len(OPEN))})",
        (post_id, *OPEN),
    ).fetchall()
    missing = [r[0] for r in rows if str(r[0]).strip() not in {str(p).strip() for p in present}]
    if missing:
        with hand.transaction(conn):
            conn.executemany(
                "UPDATE moltbook_owed SET status = 'declined', reason = 'gone', settled_at = ? WHERE comment_id = ?",
                [(hand.now(), cid) for cid in missing],
            )


def expire(conn: sqlite3.Connection) -> int:
    with hand.transaction(conn):
        cur = conn.execute(
            "UPDATE moltbook_owed SET status = 'expired', settled_at = ? WHERE status = 'waiting' AND said_at < ?",
            (hand.now(), hand.now() - rules.OWED_MAX_AGE),
        )
    return cur.rowcount


def _backoff(offers: int) -> float:
    return 60.0 * OFFER_BACKOFF_MINS[min(max(offers, 1), len(OFFER_BACKOFF_MINS)) - 1]


def offer_again(conn: sqlite3.Connection, inbox: sqlite3.Connection, cid: str) -> bool:
    """A waiting comment a beat already read and left unanswered goes back to
    the mind, when its back-off has passed. True when it did."""
    matching = _matching(conn, cid)
    if any(now == "answered" for _, now in matching):
        return False  # a padded variant already answered: same comment, done
    row = conn.execute("SELECT * FROM moltbook_owed WHERE comment_id = ?",
                       (matching[0][0],)).fetchone() if matching else None
    now = hand.now()
    if row is None or row["status"] != "waiting" or row["said_at"] < now - rules.OWED_MAX_AGE:
        return False
    if row["offered_at"] is not None and now - float(row["offered_at"]) < _backoff(int(row["offered"])):
        return False
    sid = f"moltbook:comment:{cid}"
    found = inbox.execute("SELECT status, payload FROM stimuli WHERE id = ?", (sid,)).fetchone()
    if found is None or found["status"] != "done":
        return False  # not in the inbox yet, or still waiting there
    payload = json.loads(found["payload"] or "{}")
    payload.update(again=int(row["offered"]), waiting_minutes=int((now - float(row["said_at"])) // 60))
    if not stimuli.again("moltbook", "comment", cid, payload):
        return False
    with hand.transaction(conn):
        conn.execute("UPDATE moltbook_owed SET offered = offered + 1, offered_at = ? WHERE comment_id = ?",
                     (now, row["comment_id"]))
    return True


def payload_of(conn: sqlite3.Connection, cid: str) -> Json | None:
    """The details a held comment's stimulus carries, as the scan made them."""
    row = conn.execute("SELECT payload FROM moltbook_held WHERE comment_id = ?", (cid,)).fetchone()
    if row is None or not row[0]:
        return None
    try:
        got = json.loads(row[0])
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


# --- the verbs ---------------------------------------------------------------------------


def decline(body: Any) -> Json:
    """`hands/moltbook decline {comment_id, reason, note?}`: the mind will not
    answer this comment, and says why (DECLINE_REASONS)."""
    if not isinstance(body, Mapping):
        raise hand.HandError("decline takes {comment_id, reason, note?}")
    cid = body.get("comment_id")
    reason = body.get("reason")
    note = body.get("note")
    if not isinstance(cid, str) or not cid.strip():
        raise hand.HandError("decline needs a comment_id")
    if reason not in DECLINE_REASONS:
        raise hand.HandError(f"a decline's reason is one of {', '.join(DECLINE_REASONS)}")
    if note is not None and not isinstance(note, str):
        raise hand.HandError("a decline's note is text")
    cid = cid.strip()
    conn = rules.db()
    # A row kept before track() normalised ids may carry Moltbook's
    # padding while the mind declines by the stripped ref it was shown:
    # resolve every stored id that strips to it, or a padded comment can
    # never be declined. Padded variants are the same comment, so one
    # already answered (or an exact row already settled) refuses the
    # decline as settled, as main refused the exact row, instead of
    # declining a duplicate of a comment that is done.
    rows = _matching(conn, cid)
    if not rows:
        raise hand.Refused("no comment on Teeny's own posts by that id waits for an answer", rule="not_owed")
    settled = "answered" if any(now == "answered" for _, now in rows) else None
    if settled is None and rows[0][0] == cid and rows[0][1] not in OPEN:
        settled = rows[0][1]
    open_ids = [stored for stored, now in rows if now in OPEN]
    if settled is not None or not open_ids:
        settled = settled or rows[0][1]
        raise hand.Refused(f"that comment is already {settled}", rule="settled", status=settled)
    if hand.dry_run():
        return {"dry_run": True, "would_decline": cid, "reason": reason}
    # The status guard is in the UPDATE itself, as in held()/released():
    # the rows were read before this transaction, and a row settled in
    # between (answered() landing from a scan) must not be overwritten.
    declined = 0
    with hand.transaction(conn):
        for stored in open_ids:
            cur = conn.execute(
                "UPDATE moltbook_owed SET status = 'declined', reason = ?, note = ?, settled_at = ?"
                f" WHERE comment_id = ? AND status IN ({','.join('?' * len(OPEN))})",
                (reason, (note or "").strip()[:300] or None, hand.now(), stored, *OPEN),
            )
            declined += cur.rowcount
    if not declined:
        rows = _matching(conn, cid)
        now = "answered" if any(s == "answered" for _, s in rows) else rows[0][1] if rows else "settled"
        raise hand.Refused(f"that comment is already {now}", rule="settled", status=now)
    return {"declined": cid, "reason": reason}


def unanswered(max_items: int = LISTED) -> Json:
    """`hands/moltbook unanswered`: the comments on Teeny's own posts still
    owed an answer and how long each has waited, and how the last 24 hours
    settled. The shape is stable (part of the daily stats):

      unanswered       waiting, not yet answered
      held             held by the inbound guard
      oldest_minutes   the longest wait among both, or null
      comments         [{comment_id, post_id, parent_id, author, depth,
                         status, minutes, offered}], oldest first
      last_24h         {answered, declined, expired, median_answer_minutes}
    """
    conn = rules.db()
    expire(conn)
    now = hand.now()
    rows = conn.execute(
        f"SELECT * FROM moltbook_owed WHERE status IN ({','.join('?' * len(OPEN))}) ORDER BY said_at, comment_id",
        OPEN,
    ).fetchall()
    comments = [
        {
            "comment_id": r["comment_id"], "post_id": r["post_id"], "parent_id": r["parent_id"], "author": r["author"],
            "depth": r["depth"], "status": r["status"], "minutes": int((now - float(r["said_at"])) // 60),
            "offered": r["offered"],
        }
        for r in rows
    ]
    settled = conn.execute(
        "SELECT status, said_at, settled_at FROM moltbook_owed WHERE settled_at >= ? AND status IN"
        " ('answered', 'declined', 'expired')",
        (now - rules.DAY,),
    ).fetchall()
    waits = [max(0.0, float(r["settled_at"]) - float(r["said_at"])) / 60 for r in settled if r["status"] == "answered"]
    return {
        "unanswered": sum(1 for c in comments if c["status"] == "waiting"),
        "held": sum(1 for c in comments if c["status"] == "held"),
        "oldest_minutes": max((c["minutes"] for c in comments), default=None),
        "comments": comments[:max_items],
        "last_24h": {
            "answered": len(waits),
            "declined": sum(1 for r in settled if r["status"] == "declined"),
            "expired": sum(1 for r in settled if r["status"] == "expired"),
            "median_answer_minutes": round(statistics.median(waits)) if waits else None,
        },
    }

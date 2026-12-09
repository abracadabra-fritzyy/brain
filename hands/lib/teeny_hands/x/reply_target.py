"""The cold-reply budget (#984), decided inside the hand.

The check that decides whether a cold reply may go out lives here, under
the same freeze as the hand that sends: nothing under home/ runs with
the hand's environment or file access, so a later home/-only edit can
never reach secrets/ or state/ through this gate (home/README.md's
promise). `home/tools/reply-target/run.py` remains the boxed/manual
probe of the same rules over exported files; the hand never reads those
files, and no environment variable moves where this gate looks: my mind
runs `hands/x reply` from its own shell, so an override there would let
every cold reply start from an empty counter.

Both inputs come from state/hands.db, which only code writes -- never
from state/home/work/, which my mind and every bin/box tool can write:

- who is warm is read from the outcome ledger the hand already queries
  (x_posts + x_mentions, the same tables bin/lib/evolve_reach.py counts
  the `answered` measure from): an author who answered one of my posts
  or replies in the last 30 days. A forged reply-target-warm.json
  listing the target's author therefore buys nothing, and no rebuild
  schedule is needed for the list to stay fresh.
- the day's cold spend is a row in x_cold_reply_spend, committed in a
  transaction under the replying lock publish.py already holds. There
  is no spend file, lock file or temp file for a planted symlink in
  state/home/work/ to redirect into the ledger, and rewriting a JSON
  counter cannot reset the day.

The rules:

- an own-thread reply (the thread root is mine) is always allowed and
  never counted -- publish.py only calls this on cold replies, so this
  is a second belt, not the classification;
- a warm author is allowed and does not count;
- a cold reply is allowed while the UTC day's cold spend is under the
  budget (10 by default); `commit` records the spend before X is
  called, so the budget is never exceeded;
- if the ledger cannot be read at all, the hand's `cold_reply_share`
  cap, which publish.py has already checked, governs and no slot is
  spent: a broken ledger is not evidence that this author is cold.

A spend committed here is refunded by publish.py when the send
definitively does not go out (media attach fails, or X answers a plain
4xx and the reply claim is released for a retry): repeated failed
sends must not eat the day's budget. An in-doubt send keeps its slot.

The clock is the hand's (`hand.now`), so the budget day is the same UTC
day the reply caps count.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import re
import sqlite3
from typing import Any, Mapping

from .. import hand

DEFAULT_COLD_BUDGET = 10
WARM_DAYS = 30
KEEP_DAYS = 14
_X_ID = re.compile(r"[0-9]+$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS x_cold_reply_spend (
    day  TEXT PRIMARY KEY,
    used INTEGER NOT NULL CHECK (used >= 0)
);
"""


def _epoch(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) / 1000 if value > 1e11 else float(value)
    if isinstance(value, str) and value:
        text = value.strip()
        try:
            when = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            # The webhook's v1.1 shape keeps X's raw stamp
            # ("Wed Oct 10 20:19:24 +0000 2018") on the stored row.
            try:
                when = dt.datetime.strptime(text, "%a %b %d %H:%M:%S %z %Y")
            except ValueError:
                return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.timezone.utc)
        return when.timestamp()
    return None


def _parent_id(post: Any) -> str:
    """The post a stored mention answers, from its kept post JSON: the
    v1.1 webhook shape carries no conversation_id, but it does carry
    `inReplyToId`, so the parent is how such an answer is placed."""
    if isinstance(post, str):
        try:
            post = json.loads(post)
        except ValueError:
            return ""
    if isinstance(post, Mapping):
        return str(post.get("inReplyToId") or "")
    return ""


def _is_warm(conn: sqlite3.Connection, author: str, now: float) -> bool | None:
    """Whether AUTHOR answered one of my posts or replies in the last
    WARM_DAYS, from the ledger; None when the ledger cannot be read.

    Mirrors home/tools/reply-target/run.py's read_warm_authors (and so
    bin/lib/evolve_reach.py), scoped to this one author: a post's warm
    authors are the accounts in its conversation's mentions after it
    went out; a reply's warm author is the account it answered, when
    that account answered again in the same conversation after my
    reply. A thread's first post counts as one of my posts. An answer
    whose stored parent (`inReplyToId`) is one of my posts or replies
    also counts, whenever it was stored: the webhook's v1.1 shape
    carries no conversation_id, so the parent is the only placement
    such a row has, and ingestion never repairs it.
    """
    since = now - WARM_DAYS * 86400.0
    try:
        mentions = conn.execute(
            "SELECT id, conversation_id, created_at, post FROM x_mentions"
            " WHERE author_id = ?", (author,)).fetchall()
        parents = {parent for parent in
                   (_parent_id(row[3]) for row in mentions) if parent}
        # The window is on the answer, not on my post: a recent answer
        # to an old post is warm, so my posts are not bounded below by
        # `since` -- only to the ones this author's mentions can answer
        # (their conversations, the mentions my replies answered, and
        # the parents their stored posts name), plus the recent ones.
        parent_clause = ""
        parent_args: tuple[str, ...] = ()
        if parents:
            parent_clause = (" OR id IN (%s)"
                             % ",".join("?" * len(parents)))
            parent_args = tuple(sorted(parents))
        mine = conn.execute(
            "SELECT id, kind, created_at, in_reply_to FROM x_posts"
            " WHERE created_at < ?"
            " AND kind IN ('post', 'quote', 'reply', 'thread')"
            " AND (created_at >= ?"
            "      OR id IN (SELECT conversation_id FROM x_mentions"
            "                WHERE author_id = ?)"
            "      OR in_reply_to IN (SELECT id FROM x_mentions"
            "                         WHERE author_id = ?)"
            + parent_clause + ")",
            (now, since, author, author) + parent_args).fetchall()
    except sqlite3.Error:
        return None
    by_id = {str(row[0]): row for row in mentions}
    # When the author wrote each answer (created_at, in either stamp
    # shape), never when the ledger ingested it (seen_at): a backstop
    # discovering an older mention after my reply is not an answer to
    # it, and an unparsable stamp is not evidence of warmth.
    answers = [(str(row[0]),
                str(row[1]) if row[1] is not None else None,
                _epoch(row[2]), _parent_id(row[3])) for row in mentions]
    for post_id, kind, created_at, in_reply_to in mine:
        at = float(created_at)
        # An answer naming this post or reply as its parent, inside
        # the window. The parent link itself establishes ordering:
        # created_at here is when record_post's write returned, which
        # can be after X published the post and a quick answer to it,
        # so comparing the answer with that local recording time
        # would reject a genuine answer. The stamp must still parse
        # and fall inside the window.
        if any(parent == str(post_id) and when is not None
               and since <= when < now
               for _id, _conv, when, parent in answers):
            return True
        if kind == "reply":
            if not in_reply_to:
                continue
            target = by_id.get(str(in_reply_to))
            if target is None or target[1] is None:
                continue  # my reply answered someone else, or unplaceable
            conv = str(target[1])
            if any(mention_id != str(in_reply_to)
                   and mention_conv == conv
                   and when is not None
                   and at < when and since <= when < now
                   for mention_id, mention_conv, when, _parent in answers):
                return True
        else:
            if any(mention_conv == str(post_id)
                   and when is not None
                   and at <= when and since <= when < now
                   for _id, mention_conv, when, _parent in answers):
                return True
    return False

def _used(conn: sqlite3.Connection, day: str) -> int:
    try:
        row = conn.execute(
            "SELECT used FROM x_cold_reply_spend WHERE day = ?",
            (day,)).fetchone()
    except sqlite3.Error:
        return 0  # no counter table yet: nothing has been spent
    return int(row[0]) if row else 0


def _today(now: float) -> str:
    return dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y-%m-%d")


def _refused(reason: str, used: int, budget: int) -> hand.Refused:
    # A spent budget is a cap, not a content refusal, and it must say so
    # in the one field the caller reads: bin/lib/x_replies.py leaves a
    # `cold_reply_share` refusal offered for tomorrow (and a later warm
    # mention may still go out), while any other exit-2 refusal is
    # marked skipped and the mention is dropped for good. budget_reason
    # keeps which cap it was. The other refusals (an unwritable counter)
    # stay `reply_target`: they are not the day's budget being spent.
    return hand.Refused(
        f"the cold-reply budget refuses this reply ({reason}); "
        "nothing was published",
        rule="cold_reply_share" if reason == "budget-spent" else "reply_target",
        budget_reason=reason,
        cold_used=used, cold_budget=budget,
    )


def budget_spent(conn: sqlite3.Connection,
                 budget: int = DEFAULT_COLD_BUDGET) -> bool:
    """Whether today's cold spend has reached the budget.

    For the x-replies runner's pre-filter (bin/lib/x_replies.py
    `waiting()`): once this is true, a mention the gate would refuse
    stays offered without spending a turn on it, exactly as a full cold
    share already does. The hand remains the deciding check at reply
    time; this only reads the same counter the gate commits.
    """
    return _used(conn, _today(hand.now())) >= budget


def is_warm(conn: sqlite3.Connection, author: str) -> bool | None:
    """Whether AUTHOR is warm (answered me in the last WARM_DAYS);
    None when the ledger cannot be read, so a caller pre-filtering on
    a spent budget fails open and lets the hand decide."""
    if not isinstance(author, str) or not _X_ID.fullmatch(author):
        return None
    return _is_warm(conn, author, hand.now())


def check(conn: sqlite3.Connection, author: str, root_author: str, me: str,
          *, commit: bool, budget: int = DEFAULT_COLD_BUDGET) -> dict[str, Any]:
    """Whether one cold reply may go out; raises Refused when it may not.

    Returns {reason, cold_used, cold_budget, day, spent}: `spent` says a
    budget slot was committed and may need refunding if the send then
    definitively fails. A target without an author id (or an unknown
    own id) is a clean, final Refused, never a "called wrong" error.
    """
    for label, value in (("author", author), ("root author", root_author),
                         ("my own id", me)):
        if not isinstance(value, str) or not _X_ID.fullmatch(value):
            raise hand.Refused(
                f"the cold-reply budget cannot tell the {label} of this "
                "reply, so nothing was published",
                rule="reply_target", budget_reason="unknown-author",
            )
    now = hand.now()
    day = _today(now)
    used = _used(conn, day)
    answer = {"cold_used": used, "cold_budget": budget, "day": day,
              "spent": False}
    if root_author == me:
        return {**answer, "reason": "own-thread"}
    warm = _is_warm(conn, author, now)
    if warm is None:
        # The ledger cannot be read: the cold_reply_share cap
        # publish.py already checked governs, and no slot is spent on
        # a warm/cold call that could not be made.
        return {**answer, "reason": "cold-share-fallback"}
    if warm:
        return {**answer, "reason": "warm"}
    if budget <= 0:
        raise _refused("budget-spent", used, budget)
    if not commit:
        if used >= budget:
            raise _refused("budget-spent", used, budget)
        return {**answer, "reason": "cold-budget"}
    try:
        conn.execute(SCHEMA)
        with (contextlib.nullcontext() if conn.in_transaction
              else hand.transaction(conn)):
            cursor = conn.execute(
                "INSERT INTO x_cold_reply_spend (day, used) VALUES (?, 1)"
                " ON CONFLICT(day) DO UPDATE SET used = used + 1"
                " WHERE used < ?", (day, budget))
            if cursor.rowcount == 0:
                raise _refused("budget-spent", _used(conn, day), budget)
            cutoff = (dt.datetime.strptime(day, "%Y-%m-%d").date()
                      - dt.timedelta(days=KEEP_DAYS)).isoformat()
            conn.execute(
                "DELETE FROM x_cold_reply_spend WHERE day < ?", (cutoff,))
            used = _used(conn, day)
    except sqlite3.Error:
        # A cold reply is never allowed when its spend could not be
        # recorded.
        raise _refused("spend-unwritable", used, budget) from None
    return {**answer, "reason": "cold-budget", "cold_used": used,
            "spent": True}


def refund(conn: sqlite3.Connection, day: str) -> None:
    """Give back one committed slot for `day`, in the counter table.

    Called when a send definitively did not go out. Best effort is the
    caller's call: this raises sqlite3.Error when the counter cannot be
    written, and publish.py logs rather than masking the send's error.
    """
    conn.execute(SCHEMA)
    with (contextlib.nullcontext() if conn.in_transaction
          else hand.transaction(conn)):
        conn.execute(
            "UPDATE x_cold_reply_spend SET used = used - 1"
            " WHERE day = ? AND used > 0", (day,))

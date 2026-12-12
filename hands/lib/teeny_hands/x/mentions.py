"""The mentions queue: what people said to the account, read once, screened,
and offered to the core as inbound events (docs/hands.md, "ingest").

X's webhook (x/webhook.py) queues each mention as it is written. `ingest`
screens and offers what is queued on every run, and once an hour
(`X_MENTIONS_POLL_HOURS`, 1) also reads the account's mentions timeline
(`/2/users/:id/mentions`) for anything the webhook lost: a read of X is
a call, and one every five minutes mostly found nothing. That read
starts from a cursor kept in `x_cursor`, so a mention is fetched, and billed,
once. Each new one becomes a row in `x_mentions`, unique on its post id:

  unscreened  queued by X's webhook (x/webhook.py), which runs where the
           core, and so the safety judge, is out of reach; the next ingest
           screens it (`screen_queued`) before anything is offered
  pending  stored, not yet offered (or the offer failed; the next run retries)
  held     the inbound guard held it, or the core's prompt-injection guard
           kept it out of the drafting turn; nothing answers it
  skipped  never offered: the account's own post, already answered, or one X
           would refuse a reply to ("not replyable: no tag in text")
  offered  handed on: to Teeny's mind (the stimuli inbox, bin/tick) or, with
           TEENY_INBOX=core, the core's queue (`openhuman.inbound_offer`,
           source x:mentions)
  drafted  a draft came back and went through `hands/x reply` under DRY_RUN
  replied  answered on X
  refused  `hands/x reply` refused the draft (a rule or the guard)

The core coalesces offered mentions into one turn of a tool-less agent and
keeps the draft for `bin/inbound-consume`, which answers through
`hands/x reply` and marks the rows (`mark`). Nothing here posts.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from typing import Any, Mapping

from .. import hand
from . import cache, open_db
from . import posting_rules as rules
from .client import XApi, XError, XPaused, number_setting
from .model import Json

#: The source the core is configured to coalesce (`[inbound.sources."x:mentions"]`).
SOURCE = "x:mentions"
#: Every mention lands in one conversation: one turn answers a batch.
KEY = "mentions"

STATUSES = ("unscreened", "pending", "held", "skipped", "offered", "drafted", "replied", "refused")
#: What `mark` may set: the outcomes after a draft.
MARKS = ("drafted", "replied", "refused", "skipped", "held")

SCHEMA = """
CREATE TABLE IF NOT EXISTS x_cursor (
    name     TEXT PRIMARY KEY,
    since_id TEXT NOT NULL,
    at       REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS x_mentions (
    id              TEXT PRIMARY KEY,
    author_id       TEXT,
    author_username TEXT,
    conversation_id TEXT,
    created_at      TEXT,
    text            TEXT NOT NULL,
    post            TEXT NOT NULL,
    status          TEXT NOT NULL,
    note            TEXT,
    hold_id         INTEGER,
    seen_at         REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS x_mentions_status ON x_mentions (status, seen_at);
"""

#: What X's webhook says about a mention's author, when the delivery carries
#: it (`includes.users`): kept so a giveaway's filters need no paid lookup.
#: Null on a row from the mentions timeline, which asks only for usernames.
AUTHOR_COLUMNS = {
    "author_created_at": "TEXT",
    "author_followers": "INTEGER",
    "author_verified": "INTEGER",
}


def _db() -> sqlite3.Connection:
    conn = open_db(SCHEMA)
    hand.add_columns(conn, "x_mentions", AUTHOR_COLUMNS)
    rules.ensure_schema(conn)
    return conn


def _screen(post: Json) -> Any:
    """The inbound guard's verdict on a mention. Imported by name, so a test
    can stand in for the other hand's gate."""
    from ..guard.gate import inbound

    return inbound(post["text"], surface="x", context={"post_id": post["id"], "author": post.get("authorUsername")})


#: The note on a mention X will not take a reply to.
NOT_REPLYABLE = "not replyable: no tag in text"


def _username() -> str:
    return hand.x_handle()


def _quote_unknown(post: Any, conversation_id: Any = None) -> bool:
    """Whether a stored copy says nothing about what the post quotes: no
    `quotedId`, and no conversation id either. Such a copy never went
    through the v2 shape (`model.to_posts`, which reads `referenced_tweets`
    and always carries `conversationId`), so its missing `quotedId` is the
    webhook v1.1 copy's silence, or a twitr read's — not X saying it quotes
    nothing. A v2 copy with a conversation id but no `quotedId` was asked
    about its references and has none, so that quote is known absent, not
    unknown. The reply gate (`posting_rules.check_engaged_first`) treats the
    same absence the same way and reads the post again before refusing it."""
    if isinstance(post, str):
        try:
            post = json.loads(post)
        except ValueError:
            post = None
    if not isinstance(post, Mapping):
        return conversation_id is None
    return post.get("quotedId") is None and post.get("conversationId", conversation_id) is None


def replyable(conn: sqlite3.Connection, text: Any, conversation_id: Any = None, post_id: Any = None, post: Any = None) -> bool:
    """Whether X will take an API reply to this mention: the author tagged the
    account in the post's text (`posting_rules.tags_account`, the rule the
    reply gate applies, which counts the tag the way X does), or the stored
    post answers or quotes one of the account's own posts, or sits in a
    conversation rooted at one (the gate's ledger steps, which look in
    `x_posts`). A mention that fails all of these can never be answered by
    reply. `post` is the stored post (a dict or its JSON); a reply's leading
    @mentions do not count toward its 280, an original post's do, so the
    post is read before the tag test (CodeRabbit on #1113)."""
    if isinstance(post, str):
        try:
            post = json.loads(post)
        except ValueError:
            post = None
    if rules.tags_account(text, _username(), is_reply=bool((post or {}).get("inReplyToId"))):
        return True
    mine = {str(i) for i in ((post or {}).get("inReplyToId"), (post or {}).get("quotedId")) if i}
    if conversation_id and str(conversation_id) != str(post_id or ""):
        mine.add(str(conversation_id))
    return any(conn.execute("SELECT 1 FROM x_posts WHERE id = ? AND kind IN ('post', 'quote', 'reply', 'thread')", (i,)).fetchone()
               for i in mine) if mine else False


def skip_unreplyable(conn: sqlite3.Connection | None = None) -> Mapping[str, Any]:
    """Marks `offered` mentions that can never be replied to `skipped` (note
    `NOT_REPLYABLE`) and closes their waiting stimuli, so the backlog shows
    what is answerable. A mention that tags the account is never touched.
    The stimulus is closed first, so a failure leaves the mention offered for
    the next run. Local only: no call to X, nothing posted. A copy that says
    nothing about what the post quotes is left offered: the reply gate reads
    it again before refusing it, so this skip must not decide for it."""
    from .. import stimuli

    conn = conn or _db()
    skipped = 0
    for row in conn.execute("SELECT id, text, conversation_id, post FROM x_mentions WHERE status = 'offered'").fetchall():
        if replyable(conn, row["text"], row["conversation_id"], row["id"], row["post"]):
            continue
        if _quote_unknown(row["post"], row["conversation_id"]):
            continue
        stimuli.close("x", row["id"])
        cur = conn.execute("UPDATE x_mentions SET status = 'skipped', note = ?, updated_at = ? WHERE id = ? AND status = 'offered'",
                           (NOT_REPLYABLE, hand.now(), row["id"]))
        skipped += cur.rowcount
    return {"skipped": skipped}


def _offer(post: Json) -> None:
    """One mention to whoever answers: Teeny's mind (the stimuli inbox, by
    default) or the core's queue (TEENY_INBOX=core). A duplicate is dropped
    either way."""
    from .. import stimuli

    if stimuli.to_mind():
        payload = {k: v for k, v in (("conversation_id", post.get("conversationId")),
                                     ("in_reply_to", post.get("inReplyToId")),
                                     ("created_at", post.get("createdAt"))) if v}
        stimuli.add("x", "mention", post["id"], post["text"], who=post.get("authorUsername"), payload=payload)
        return
    hand.core(
        "inbound_offer",
        {
            "source": SOURCE,
            "key": KEY,
            "event_id": post["id"],
            "text": post["text"],
            "payload": {
                "id": post["id"],
                "author": post.get("authorUsername"),
                "author_id": post.get("authorId"),
                "conversation_id": post.get("conversationId"),
                "created_at": post.get("createdAt"),
            },
        },
        timeout=30.0,
    )


#: The reference fields a later copy may add to a stored mention: what the
#: post quotes, answers or sits under. Only these move.
_REFERENCE_FIELDS = ("quotedId", "conversationId", "inReplyToId", "inReplyToUserId")


def _merge_reference_fields(stored: Mapping[str, Any], newer: Mapping[str, Any]) -> dict[str, Any]:
    """A stored mention copy enriched with what a later copy says about its
    references, and nothing else. The stored text stays: it is the one the
    guard screened, and the timeline's shorter copy must not replace a
    webhook copy's longer text — or the author fields only the webhook
    sets — with its truncated `text`."""
    merged = dict(stored)
    for field in _REFERENCE_FIELDS:
        if newer.get(field) is not None:
            merged[field] = newer[field]
    return merged


def _reference_missing(stored: Any, conversation_id: Any, newer: Mapping[str, Any]) -> bool:
    """Whether a later copy supplies a reference field the stored copy
    lacks without already knowing it: the `conversationId` the webhook
    never sets — a webhook copy that quotes something but carries no
    conversation id says nothing about which conversation it sits in —
    or a `quotedId` while the quote is still unknown. A v2 copy with a
    conversation id and no `quotedId` was asked about its references and
    has none, so that quote stays known absent (CodeRabbit on #1113)."""
    if isinstance(stored, str):
        try:
            stored = json.loads(stored)
        except ValueError:
            stored = None
    quote_unknown = _quote_unknown(stored, conversation_id)
    if newer.get("conversationId") is not None:
        stored_conversation = (stored.get("conversationId") if isinstance(stored, Mapping) else None) or conversation_id
        if stored_conversation is None:
            return True
    return quote_unknown and newer.get("quotedId") is not None


def _store(
    conn, me: Mapping[str, Any], post: Mapping[str, Any], counts: dict[str, int], now: float, screen: bool = True
) -> None:
    """One post into the queue, once: screened, or skipped when it is the
    account's own or already answered. With `screen` False (X's webhook,
    where the judge cannot be reached) a post that would be screened is
    queued `unscreened`, for `screen_queued` to screen in the spine. A later
    copy of a pending — or not yet screened — mention whose stored copy says
    nothing about what it quotes, or sits in no conversation it knows of,
    enriches that copy's reference fields when it carries the quote or the
    conversation: otherwise the row waits forever, because the offer
    pass leaves it pending and no later copy ever reaches it. Only the
    reference fields move — the stored text is the one that was screened, so
    it stays, and the row keeps its status."""
    existing = conn.execute("SELECT post, conversation_id, status FROM x_mentions WHERE id = ?", (post["id"],)).fetchone()
    if existing:
        for _attempt in range(3):
            if not (existing["status"] in ("pending", "unscreened")
                    and _reference_missing(existing["post"], existing["conversation_id"], post)):
                break
            # The timeline's v2 shape (or a webhook redelivery) says what
            # the stored copy did not: merge only its reference fields in,
            # so the offer pass in this same run can decide the row —
            # offered when it quotes or answers one of the account's posts,
            # skipped when the quote is now known absent. A copy that says
            # nothing new is still dropped, and a row already decided is
            # never rewritten. The stored text stays, so the row keeps the
            # screen verdict it already has and is not sent back to
            # `unscreened`: the new copy can carry a different (shorter)
            # text, and screening that would lose the stored one. The
            # update is guarded on the status the SELECT read: the webhook
            # takes no lock, so ingest may have decided the row in between,
            # and a decided row must not go back to `unscreened` to be
            # screened and offered a second time. It is also bound to the
            # post value the SELECT read: the timeline and the webhook run
            # in different processes and both merge from the same stored
            # copy, so without the binding the second writer's stale merge
            # would overwrite the first writer's enrichment — a webhook
            # copy without a conversation id clearing the timeline's. On
            # no rows the fresh copy is read again and merged from, so the
            # other writer's enrichment survives (CodeRabbit on #1113).
            try:
                stored_post = json.loads(existing["post"])
            except ValueError:
                stored_post = None
            if isinstance(stored_post, Mapping):
                merged = _merge_reference_fields(stored_post, post)
            else:
                # A stored copy that cannot be read has nothing to keep.
                merged = dict(post)
            cur = conn.execute(
                "UPDATE x_mentions SET post = ?, conversation_id = ?, updated_at = ? WHERE id = ? AND status IN ('pending', 'unscreened') AND post = ?",
                (json.dumps(merged, ensure_ascii=False), merged.get("conversationId"), now, post["id"], existing["post"]),
            )
            if cur.rowcount:
                break
            existing = conn.execute("SELECT post, conversation_id, status FROM x_mentions WHERE id = ?", (post["id"],)).fetchone()
            if not existing:
                break
        return
    status, note, hold_id = "pending", None, None
    if post.get("authorId") == me["id"]:
        status, note = "skipped", "own post"
    elif conn.execute("SELECT 1 FROM x_replies WHERE in_reply_to = ? AND reply_id IS NOT NULL", (post["id"],)).fetchone():
        status, note = "skipped", "already answered"
    elif not screen:
        status = "unscreened"
    else:
        verdict = _screen(post)
        if verdict.kind != "allow":
            status, note, hold_id = "held", verdict.reason, verdict.hold_id
    verified = post.get("authorVerified")
    conn.execute(
        "INSERT OR IGNORE INTO x_mentions (id, author_id, author_username, conversation_id, created_at,"
        " text, post, status, note, hold_id, seen_at, updated_at, author_created_at, author_followers,"
        " author_verified) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            post["id"],
            post.get("authorId"),
            post.get("authorUsername"),
            post.get("conversationId"),
            post.get("createdAt"),
            post["text"],
            json.dumps(post, ensure_ascii=False),
            status,
            note,
            hold_id,
            now,
            now,
            post.get("authorCreatedAt"),
            post.get("authorFollowers"),
            None if not isinstance(verified, bool) else int(verified),
        ),
    )
    counts[status] += 1


def screen_queued(conn, counts: dict[str, int]) -> None:
    """Screens each mention the webhook queued unscreened, oldest first: the
    inbound guard (the lexicon, then the judge) makes it `pending` or `held`,
    as `_store` would have. Runs in the spine, beside the core; a judge that
    cannot be reached holds (and the guard's re-screen asks again later). The
    update is bound to the payload that was screened, so a copy that replaced
    the row while the judge was deciding keeps it `unscreened` for the next
    run instead of taking the old verdict."""
    for row in conn.execute("SELECT post FROM x_mentions WHERE status = 'unscreened' ORDER BY CAST(id AS INTEGER)").fetchall():
        post = json.loads(row["post"])
        verdict = _screen(post)
        status, note, hold_id = ("pending", None, None) if verdict.kind == "allow" else ("held", verdict.reason, verdict.hold_id)
        changed = conn.execute(
            "UPDATE x_mentions SET status = ?, note = ?, hold_id = ?, updated_at = ? WHERE id = ? AND status = 'unscreened' AND post = ?",
            (status, note, hold_id, hand.now(), post["id"], row["post"]),
        ).rowcount
        if changed:
            counts[status] += 1


def _set_cursor(conn, name: str, since_id: str | None, now: float) -> None:
    conn.execute(
        "INSERT INTO x_cursor (name, since_id, at) VALUES (?, ?, ?)"
        " ON CONFLICT(name) DO UPDATE SET since_id = excluded.since_id, at = excluded.at",
        (name, since_id or "", now),
    )


def _page_state(conn) -> tuple[str | None, str | None]:
    """The (token, newest id) of a mentions read that stopped early, or
    (None, None) when no read is in progress."""
    token = newest = None
    row = conn.execute("SELECT since_id FROM x_cursor WHERE name = ?", (PAGE,)).fetchone()
    if row and row["since_id"]:
        token = row["since_id"]
    row = conn.execute("SELECT since_id FROM x_cursor WHERE name = ?", (WINDOW,)).fetchone()
    if row and row["since_id"]:
        newest = row["since_id"]
    return token, newest


def _set_page(conn, token: str | None, newest: str | None, now: float) -> None:
    """Keeps the pagination token of an unfinished mentions read, and the
    newest id of the read it belongs to, so the next poll resumes past the
    pages already read. With no token the read is finished, so both rows go."""
    if token is None:
        conn.execute("DELETE FROM x_cursor WHERE name IN (?, ?)", (PAGE, WINDOW))
        return
    _set_cursor(conn, PAGE, token, now)
    _set_cursor(conn, WINDOW, newest, now)


def _token_rejected(error: BaseException) -> bool:
    """Whether X refused the pagination token itself: a 400 from a call that
    carried one. X answers a stale or unknown token that way; a 429, a 5xx
    or a network error is transient, and the token is worth keeping."""
    return isinstance(error, XError) and error.status == 400


def _open_drop_posts(conn) -> set[str]:
    """The posts of the Tiny Drops still open (hands/giveaway): a reply in one
    of their threads is an entry, never a mention to answer. No table, no drops."""
    try:
        rows = conn.execute("SELECT post_id FROM giveaway_rounds WHERE status = 'open' AND post_id IS NOT NULL").fetchall()
    except sqlite3.OperationalError:
        return set()
    return {str(r["post_id"]) for r in rows}


#: The `x_cursor` row that keeps when X's mentions timeline was last read.
POLL = "mentions_poll"
#: The `x_cursor` row that keeps the pagination token of a mentions read that
#: stopped early — the page cap was hit, or a later page paused — so the next
#: poll resumes past the pages already read instead of re-reading them. The
#: token is a page pointer, not a mention id, so it sits in `since_id` beside
#: the cursor rather than in it.
PAGE = "mentions_page"
#: The `x_cursor` row that keeps the newest id of the read the token belongs
#: to: once the read finishes, the cursor moves to this, not to the newest of
#: the last page resumed, which is older than the pages already read.
WINDOW = "mentions_window"
#: Hours between two reads of the timeline, by default: X's webhook brings
#: each mention as it is written, so the timeline is only the backstop for a
#: delivery the webhook lost.
DEFAULT_POLL_HOURS = 1.0
#: Pages of the mentions timeline one poll reads at most: a runaway
#: `next_token` must not keep the poll reading forever. When the cap is hit
#: the cursor stays where it was, and the token of the next page is kept
#: (`mentions_page`), so the next poll resumes past the pages already read
#: instead of re-reading them — the unread tail is reached, not skipped.
MAX_MENTION_PAGES = 50


def _poll_due(conn, now: float) -> float | None:
    """None when X's mentions timeline is read this run, else when it next
    is. It is read when it never was, or `X_MENTIONS_POLL_HOURS` (1; 0 reads
    it every run) have passed since the last read that X answered."""
    every = number_setting("X_MENTIONS_POLL_HOURS", DEFAULT_POLL_HOURS, 0.0, 168.0) * 3600.0
    row = conn.execute("SELECT at FROM x_cursor WHERE name = ?", (POLL,)).fetchone()
    if row is None or now - row["at"] >= every:
        return None
    return row["at"] + every


def ingest(max_results: int | None = None, offer: bool = True, x: XApi | None = None, poll: bool = False) -> Mapping[str, Any]:
    """Screens what X's webhook queued and offers every pending mention; once
    an hour (`_poll_due`), or when `poll` forces it, it first reads X's mentions
    timeline for anything the webhook lost. The run in between makes no X
    call at all. Safe to run at any time and twice at once (a lock), and it
    never answers anyone."""
    with hand.lock("x-ingest", timeout=60):
        conn = _db()
        now = hand.now()
        next_poll = None if poll else _poll_due(conn, now)
        counts = {status: 0 for status in STATUSES}
        posts: list[Json] = []
        newest = None
        paused: XPaused | None = None
        read_failed: BaseException | None = None
        token_call = False
        row = conn.execute("SELECT since_id FROM x_cursor WHERE name = 'mentions'").fetchone()
        since_id = row["since_id"] if row else None
        if next_poll is None:
            x = x or XApi.from_settings()
            wanted = max_results if max_results is not None else int(number_setting("X_MENTIONS_MAX_RESULTS", 20, 5, 100))
            token, window_newest = _page_state(conn)
            me: Mapping[str, Any] = {}
            try:
                me = cache.reads(x).identity()
                if since_id is None:
                    # No cursor yet (a fresh hands.db, or the row is lost):
                    # read only the first page, as before — paging back
                    # through the whole timeline would flood the inbox with
                    # weeks-old mentions and spend the X credits in one go.
                    # A token an older read left behind goes with it: its
                    # window has no cursor to resume from, so following it
                    # would re-read the same old pages.
                    _set_page(conn, None, None, now)
                    token = None
                    window_newest = None
                pages = 0
                if token is not None:
                    # An unfinished window resumes from its token — but a
                    # mention the webhook dropped after the window started
                    # would wait until the backlog is read, so ask for the
                    # newest page above the window first. Above the window,
                    # not the cursor: asking from the cursor re-reads (and
                    # re-pays for) every post the window already stored.
                    # The fresh page's own next_token is followed down to
                    # the window top, counted against the page cap, and
                    # the window's newest moves up only once that chain is
                    # exhausted — otherwise the mentions between the old
                    # window top and the fresh page's oldest post would
                    # never be fetched, and the cursor would jump past
                    # them when the backlog finishes. The chain leaves
                    # one page of the budget for the backlog below: a
                    # fresh chain that spent the whole cap would starve
                    # the stored token on every poll (its own token is
                    # saved nowhere, so it would restart from the newest
                    # page and hit the cap again), and the cursor would
                    # never move.
                    fresh_since = window_newest or since_id
                    fresh = x.mentions_page(me["id"], since_id=fresh_since, max_results=wanted)
                    posts = list(fresh["posts"])
                    fresh_newest = fresh.get("newestId")
                    if fresh_newest is None and posts:
                        fresh_newest = max((p["id"] for p in posts), key=int)
                    fresh_token = fresh.get("nextToken")
                    pages = 1
                    while fresh_token and pages < MAX_MENTION_PAGES - 1:
                        fresh = x.mentions_page(
                            me["id"], since_id=fresh_since, max_results=wanted, pagination_token=fresh_token)
                        pages += 1
                        posts.extend(fresh["posts"])
                        fresh_token = fresh.get("nextToken")
                    if fresh_token:
                        # The cap stopped the fresh chain short: the gap
                        # above the window is still unread, so the window
                        # must not move up past it. Keeping the old top
                        # (or the cursor, when no top was stored) leaves
                        # the gap to be read again once the backlog below
                        # finishes and the cursor reaches that top; the
                        # posts already fetched stay stored.
                        window_newest = window_newest or since_id
                    elif fresh_newest is not None:
                        window_newest = fresh_newest
                if pages < MAX_MENTION_PAGES:
                    token_call = token is not None
                    page = x.mentions_page(me["id"], since_id=since_id, max_results=wanted, pagination_token=token)
                    posts.extend(page["posts"])
                    newest = page.get("newestId")
                    token = page.get("nextToken")
                    if window_newest is None:
                        # `newest_id` can be absent even when the page
                        # brought posts back: fall back to the newest id
                        # on the page, or the window is saved empty and
                        # the next poll re-reads posts it already has.
                        window_newest = newest or (max((p["id"] for p in posts), key=int) if posts else None)
                    if since_id is None:
                        # No cursor yet (see above): one page only — the
                        # tail stays unread, and the cursor moves to this
                        # page's newest below.
                        token = None
                    pages += 1
                    while token and pages < MAX_MENTION_PAGES:
                        token_call = True
                        page = x.mentions_page(me["id"], since_id=since_id, max_results=wanted, pagination_token=token)
                        pages += 1
                        posts.extend(page["posts"])
                        token = page.get("nextToken")
            except XPaused as why:
                # The cursor and the poll's clock stay put, so the timeline is
                # read from here later; what the webhook queued goes on. The
                # pages already read are kept and stored, and the token of the
                # next page is kept with them, so the next poll resumes past
                # them instead of re-reading them — only the unread tail is new.
                paused = why
            except Exception as exc:
                # A read X refused — a 429, a 5xx, a network error — must not
                # throw away the pages already read: they stay stored below,
                # and the token is kept so the next poll resumes past them.
                # Only a token X itself refuses (a 400 on a call that
                # carried it) is dropped, so a stale token cannot wedge the
                # poll on it. The failure is still loud: it is raised again
                # once the pages are stored, screened and offered below, so
                # a failed read does not hold back what the webhook queued.
                read_failed = exc
                if token_call and _token_rejected(exc):
                    _set_page(conn, None, None, now)
                    token = None
            cache.remember(posts)
            for post in sorted(posts, key=lambda p: int(p["id"])):
                _store(conn, me, post, counts, now)
            if read_failed is not None:
                # The read failed after storing what it brought back: the
                # token stays kept above (unless X rejected it), the cursor
                # and the poll's clock stay put, and the next poll retries
                # from where this one stopped. The error itself is raised
                # after the screen and offer steps below.
                if token:
                    _set_page(conn, token, window_newest, now)
                else:
                    _set_page(conn, None, None, now)
            # Every post the pages brought back is stored, so the cursor can
            # move: a failed offer is retried from the row, not by reading X
            # again. When a page is still unread, the cursor stays where it
            # was instead of jumping past the unread tail, and the token is
            # kept so the next poll resumes past the pages already read.
            elif token:
                _set_page(conn, token, window_newest, now)
                newest = None
            else:
                _set_page(conn, None, None, now)
                if newest is None:
                    newest = max((p["id"] for p in posts), key=int) if posts else None
                if window_newest:
                    newest = window_newest
                if newest:
                    _set_cursor(conn, "mentions", newest, now)
            # Only a read X answered counts: a failed one is tried again next run.
            if paused is None and read_failed is None:
                _set_cursor(conn, POLL, None, now)
        screened = {status: 0 for status in STATUSES}
        screen_queued(conn, screened)

        offered, failed = 0, None
        if offer:
            drops = _open_drop_posts(conn)
            for pending in conn.execute(
                    "SELECT post, conversation_id FROM x_mentions WHERE status = 'pending' ORDER BY id").fetchall():
                post = json.loads(pending["post"])
                if pending["conversation_id"] in drops:
                    # An entry to an open Tiny Drop: hands/giveaway reads it from
                    # this row; answering every entry would be reply spam.
                    # Guarded on still pending: a richer copy may have reset
                    # the row to `unscreened` while it was being judged, and
                    # that copy still needs its screen.
                    conn.execute("UPDATE x_mentions SET status = 'skipped', note = 'drop entry', updated_at = ? WHERE id = ? AND status = 'pending'",
                                 (hand.now(), post["id"]))
                    continue
                if not replyable(conn, post.get("text"), pending["conversation_id"], post.get("id"), post):
                    if _quote_unknown(post, pending["conversation_id"]):
                        # The copy says nothing about what it quotes: leave
                        # it pending for the next run instead of skipping it
                        # for good; the reply gate reads it again first.
                        continue
                    # Bound to the payload that was judged, not only to the
                    # status: a copy that enriched the row while it was
                    # being judged keeps it `pending` for the next run
                    # instead of taking the old verdict (CodeRabbit on
                    # #1113 — the widened enrichment loop can add an own
                    # conversation root to a copy this pass just refused).
                    conn.execute("UPDATE x_mentions SET status = 'skipped', note = ?, updated_at = ? WHERE id = ? AND status = 'pending' AND post = ?",
                                 (NOT_REPLYABLE, hand.now(), post["id"], pending["post"]))
                    continue
                try:
                    _offer(post)
                except hand.CoreError as exc:
                    # The rest would fail the same way; the next run retries.
                    failed = str(exc)
                    break
                # Guarded on still pending: a richer copy may have reset the
                # row to `unscreened` while the offer was going out. The
                # offer already went out for the old copy (a duplicate is
                # dropped either way), and the new copy is screened and
                # offered on its own terms; only count a row that moved.
                offered += conn.execute(
                    "UPDATE x_mentions SET status = 'offered', updated_at = ? WHERE id = ? AND status = 'pending'", (hand.now(), post["id"])
                ).rowcount
        new = {status: n for status, n in counts.items() if n}
        result: dict[str, Any] = {"read": len(posts), "new": new, "offered": offered, "cursor": newest or since_id}
        if any(screened.values()):
            result["screened"] = {status: n for status, n in screened.items() if n}
        if next_poll is not None:
            result["poll"] = {"skipped": True, "next_at": rules.iso(next_poll)}
        if paused is not None:
            result["poll"] = {"skipped": True, **paused.detail}
        if failed:
            _warn(f"offer failed, left pending: {failed}")
            result["offer_error"] = failed
        if read_failed is not None:
            raise read_failed
        return result


#: The mentions `requests` reads for asks to build: every row the guard let
#: through. A held mention is never a request, and a skipped one is the
#: account's own post or one already answered.
_REQUEST_STATUSES = ("pending", "offered", "drafted", "replied", "refused")


def note_requests(limit: int = 200) -> Mapping[str, Any]:
    """Reads the stored mentions (never X again: `ingest` already has them)
    for asks to build something and records each in `build_requests`, once
    per mention. Answers nobody."""
    from .. import requests as build_requests

    conn = open_db(SCHEMA + build_requests.SCHEMA)
    try:
        placeholders = ", ".join("?" for _ in _REQUEST_STATUSES)
        rows = conn.execute(
            f"SELECT id, author_username, text FROM x_mentions WHERE status IN ({placeholders})"
            " ORDER BY seen_at DESC, CAST(id AS INTEGER) DESC LIMIT ?",
            (*_REQUEST_STATUSES, limit),
        ).fetchall()
        noted = []
        for row in rows:
            if build_requests.looks_like_build_request(row["text"]):
                if build_requests.record(SOURCE, row["id"], row["author_username"], row["text"], conn):
                    noted.append(row["id"])
    finally:
        conn.close()
    return {"scanned": len(rows), "noted": len(noted), "ids": noted}


def mentions_list(status: str | None = None, limit: int = 50) -> Mapping[str, Any]:
    """The queue, newest first."""
    conn = _db()
    query = "SELECT id, author_username, text, status, note, hold_id FROM x_mentions"
    params: tuple[Any, ...] = ()
    if status:
        query += " WHERE status = ?"
        params = (status,)
    rows = conn.execute(query + " ORDER BY CAST(id AS INTEGER) DESC LIMIT ?", (*params, limit)).fetchall()
    return {"mentions": [{k: r[k] for k in r.keys() if r[k] is not None} for r in rows]}


def mark(post_id: str, status: str, note: str | None = None) -> Mapping[str, Any]:
    """Records what became of a mention after its draft."""
    if status not in MARKS:
        raise hand.HandError(f"status must be one of {', '.join(MARKS)}")
    conn = _db()
    changed = conn.execute(
        "UPDATE x_mentions SET status = ?, note = ?, updated_at = ? WHERE id = ?",
        (status, note, hand.now(), post_id),
    ).rowcount
    if not changed:
        raise hand.Refused("unknown mention", id=post_id)
    from .. import stimuli

    # Dealt with, so its waiting stimulus is too: the tick must never hand the mind a mention it marked skipped.
    stimuli.close("x", post_id)
    return {"id": post_id, "status": status}


def release_held(post_id: str, hold_id: int) -> bool:
    """Puts a mention the guard held back to `pending`, for the next ingest to
    offer, once the guard's re-screen found it clean. Only a row held by that
    very hold moves; False when there is none (answered, skipped, gone, or
    held for another reason)."""
    conn = _db()
    changed = conn.execute(
        "UPDATE x_mentions SET status = 'pending', note = ?, updated_at = ? WHERE id = ? AND status = 'held' AND hold_id = ?",
        ("released: the guard re-screened it clean", hand.now(), post_id, hold_id),
    ).rowcount
    return changed == 1


def _warn(message: str) -> None:
    print(f"hands/x: {message}", file=sys.stderr)

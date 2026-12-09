#!/usr/bin/env python3
"""reply-target: budget my cold X replies on people who answer back.

Issue #984. Two subcommands:

    run.py warm [--days N] [--json]
        Rebuild the warm list from the same reply outcome records the
        reach_silent findings count (the `answered` measure): an X account
        is warm when it answered one of my posts or replies at least once
        in the last N days (default 30). The records are state/hands.db
        (x_posts + x_mentions, read-only), the same tables bin/lib/
        evolve_reach.py counts from; --source points at another hands.db
        (tests, or a run by hand). Writes state/home/work/
        reply-target-warm.json and prints
        {"ok": true, "warm": N, "source_rows": M, "built_at": ISO}.
        When the records cannot be read, or the read times out, it exits 3,
        keeps the previous warm.json, and prints {"ok": false, "error": ...}.

    run.py check --author <id> --root-author <id> [--cold-budget N]
                 [--commit] [--json]
        Answer whether one reply may go out. --author is the account I
        would reply to, --root-author the author of the thread's root post.
        An own-thread reply (the root post is mine) is always allowed and
        never counts against the budget; a warm author is allowed and does
        not count either; a cold reply is allowed while the UTC day's cold
        spend is under --cold-budget (default 10), and --commit records the
        spend. Prints
        {"ok": bool, "reason": "own-thread|warm|cold-budget|budget-spent|
        cold-share-fallback", "cold_used": N, "cold_budget": N, "day": "YYYY-MM-DD"}.

        Exit codes: 0 allowed; 1 skip this reply; 2 bad arguments (usage on
        stderr, nothing spent), including when my X id cannot be
        determined from --me, REPLY_TARGET_ME, warm.json or whoami; 3 the
        counter could not be written (a cold reply is never allowed when
        its spend could not be recorded). A warm list that is missing,
        corrupt or over 24h old answers ok with reason
        "cold-share-fallback" and spends nothing: nothing rebuilds the
        list on a schedule yet, so the hand's cold_reply_share cap
        governs cold replies until a fresh list exists, instead of every
        cold reply being refused 24h after a manual rebuild.

        The spend lives in state/home/work/reply-target-spend.json: cold
        replies committed per UTC day, reset at the day boundary, days older
        than 14 pruned. Two `check --commit` calls at the budget edge are
        serialised under a file lock (fcntl), so the budget is never
        exceeded; the second caller gets budget-spent.

"Me" (my own X id, for the own-thread rule) comes from --me, from
REPLY_TARGET_ME, from the "me" in warm.json, or from `hands/x whoami`
(best effort: it needs the X key, so it fails quietly in the box). When
none of those resolves it, `check` exits 2 instead of deciding the
own-thread rule wrong: an own-thread reply must never be refused as
a stale list only because my id is unknown.
REPLY_TARGET_WARM_FILE and REPLY_TARGET_SPEND_FILE override the state
files (tests). The tool is stdlib only and runs with `python3 -I`.

`hands/x reply` enforces the same budget before a cold reply goes out,
but the deciding check lives in the hand library
(hands/lib/teeny_hands/x/reply_target.py): nothing under home/ may run
with the hand's environment or file access, so the hand never executes
this script. The hand reads warmth from the outcome ledger itself and
keeps the day's spend in a hands.db table -- never from the files
below, which live under state/home/work/, writable by my mind and
every boxed tool, so a forged warm list or a reset spend file there
cannot move the hand's budget, and no environment variable moves its
counter. This tool's `check` remains the boxed/manual probe of the
same rules over its own files; `warm` rebuilds the probe's list. A
`check --commit` here spends only the probe's counter, not the hand's.

One honest limit, see the PR body: the box jail cannot read
state/hands.db, so there is no hourly boxed `warm` in brain/cron.toml
yet — the job is held until the operator gives the tool a read route
(a broker lookup, or an unboxed export into state/home/work/). The
hand needs no rebuild: it reads the ledger at reply time. Until the
read route exists the probe's list is rebuilt by hand
(`warm --source <hands.db>`), and a missing or stale probe list
answers cold-share-fallback instead of refusing.
The cron line, when the read route exists, is
`bin/box reply-target warm days=30 json`: cron policy only runs
scripts under bin/, so the issue's literal `home/tools/...` command
cannot be a cron job as written, and a box argument cannot start with
a dash, so the flags take their word form (`days=30`, `json`).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DAY = 86400.0
DEFAULT_DAYS = 30
DEFAULT_COLD_BUDGET = 10
STALE_AFTER_SECS = 24 * 3600
KEEP_DAYS = 14
READ_TIMEOUT_SECS = 60
WHOAMI_TIMEOUT_SECS = 10
X_ID_RE = re.compile(r"[0-9]+$")
USAGE = ("usage: run.py warm [--days N] [--source PATH] [--json]\n"
         "       run.py check --author <x_user_id> --root-author <x_user_id>\n"
         "              [--cold-budget N] [--commit] [--me <x_user_id>] [--json]\n"
         "       (or the words days=N source=PATH author=... root-author=... "
         "cold-budget=N commit me=... json)")


class UsageError(Exception):
    pass


class RecordsError(Exception):
    pass


class StateError(Exception):
    pass


# --- paths -----------------------------------------------------------------------------------------------


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def work_dir() -> Path:
    """state/home/work: where a tool may write, shared with the mind.

    Boxed, TEENY_CLI is <state/home>/bin/teeny and work/ sits beside
    bin/. By hand (the manual rebuild docs/x.md describes, from the
    checkout root) neither that nor REPLY_TARGET_HOME is set, so the
    default is the checkout's state/home/work -- where the probe
    reads the list -- never <cwd>/work. TEENY_STATE names the state dir,
    TEENY_ROOT the checkout root.
    """
    override = os.environ.get("REPLY_TARGET_HOME")
    if override:
        return Path(override)
    cli = os.environ.get("TEENY_CLI")
    if cli:
        return Path(os.path.dirname(cli)).parent / "work"
    state = os.environ.get("TEENY_STATE")
    if state:
        return Path(state) / "home" / "work"
    root = os.environ.get("TEENY_ROOT")
    if root:
        return Path(root) / "state" / "home" / "work"
    return _repo_root() / "state" / "home" / "work"


def warm_path() -> Path:
    override = os.environ.get("REPLY_TARGET_WARM_FILE")
    return Path(override) if override else work_dir() / "reply-target-warm.json"


def spend_path() -> Path:
    override = os.environ.get("REPLY_TARGET_SPEND_FILE")
    return Path(override) if override else work_dir() / "reply-target-spend.json"


def hands_db_path(source: str | None) -> Path:
    """The outcome records: --source, TEENY_STATE, TEENY_ROOT, the checkout."""
    if source:
        return Path(source)
    state = os.environ.get("TEENY_STATE")
    if state:
        return Path(state) / "hands.db"
    root = os.environ.get("TEENY_ROOT")
    if root:
        return Path(root) / "state" / "hands.db"
    return _repo_root() / "state" / "hands.db"


# --- small helpers -----------------------------------------------------------------------------------------


def _now() -> float:
    return time.time()


def _iso(when: float) -> str:
    return dt.datetime.fromtimestamp(when, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today() -> str:
    return dt.datetime.fromtimestamp(_now(), dt.timezone.utc).strftime("%Y-%m-%d")


def _epoch(value) -> float | None:
    """An epoch (seconds, or ms), an ISO timestamp, or the webhook's
    v1.1 stamp ("Wed Oct 10 20:19:24 +0000 2018"), else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) / 1000 if value > 1e11 else float(value)
    if isinstance(value, str) and value:
        text = value.strip()
        try:
            when = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                when = dt.datetime.strptime(text, "%a %b %d %H:%M:%S %z %Y")
            except ValueError:
                return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.timezone.utc)
        return when.timestamp()
    return None


def _parent_id(post) -> str:
    """The post a stored mention answers, from its kept post JSON: the
    v1.1 webhook shape carries no conversation_id, but it does carry
    `inReplyToId`, so the parent is how such an answer is placed."""
    if isinstance(post, str):
        try:
            post = json.loads(post)
        except ValueError:
            return ""
    if isinstance(post, dict):
        return str(post.get("inReplyToId") or "")
    return ""


def _parse_args(argv: list[str], flags: set[str], values: set[str]) -> dict[str, str | bool]:
    """--flag value, --flag=value, and the box's plain-word forms (flag=value, flag).

    A name outside the known set for this subcommand is a usage error, and
    a boolean flag never takes a value: a typo like --cold-budjet, or
    --commit=false, fails loudly instead of spending against the default
    budget.
    """
    out: dict[str, str | bool] = {}
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg.startswith("--"):
            name, _, value = arg[2:].partition("=")
            if name in flags:
                if value:
                    raise UsageError(f"--{name} takes no value")
                out[name] = True
            elif name in values:
                if value:
                    out[name] = value
                elif i + 1 < len(argv):
                    out[name] = argv[i + 1]
                    i += 1
                else:
                    raise UsageError(f"--{name} needs a value")
            else:
                raise UsageError(f"unknown argument --{name}")
        elif "=" in arg:
            name, _, value = arg.partition("=")
            if name in flags:
                raise UsageError(f"{name} takes no value")
            if name not in values:
                raise UsageError(f"unknown argument {arg!r}")
            out[name] = value
        elif arg in flags:
            out[arg] = True
        else:
            raise UsageError(f"unknown argument {arg!r}")
        i += 1
    return out


def _int_arg(args: dict, name: str, default: int, low: int, high: int) -> int:
    raw = args.get(name)
    if raw is None:
        return default
    if isinstance(raw, bool):
        raise UsageError(f"--{name} needs a number")
    try:
        value = int(str(raw), 10)
    except ValueError:
        raise UsageError(f"--{name} needs a number, got {raw!r}") from None
    if isinstance(raw, str) and raw.strip() != str(value):
        raise UsageError(f"--{name} needs a number, got {raw!r}")
    if not low <= value <= high:
        raise UsageError(f"--{name} must be {low}..{high}, got {value}")
    return value


def _id_arg(args: dict, name: str) -> str:
    raw = args.get(name)
    if raw is None or isinstance(raw, bool) or not X_ID_RE.fullmatch(str(raw)):
        raise UsageError(f"--{name} needs an X user id (digits)")
    return str(raw)


def _atomic_write(path: Path, text: str) -> None:
    """Write via a temp file in the same directory, then rename.

    The temp file is created O_EXCL with an unpredictable name
    (tempfile.mkstemp): state/home/work/ is writable by my mind and
    every boxed tool, so a predictable name could be pre-planted as a
    symlink and this write would follow it.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


# --- the outcome records -------------------------------------------------------------------------------------


def _connect(db: Path) -> sqlite3.Connection:
    if not db.is_file():
        raise RecordsError(f"outcome records cannot be read: {db} is not a file")
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error as exc:
        raise RecordsError(f"outcome records cannot be read: {exc}") from None
    deadline = _now() + READ_TIMEOUT_SECS

    def _guard() -> int:
        if _now() > deadline:
            raise RecordsError("outcome records read timed out")
        return 0

    conn.set_progress_handler(_guard, 1000)
    return conn


def _tables(conn: sqlite3.Connection) -> set[str]:
    try:
        return {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.Error as exc:
        raise RecordsError(f"outcome records cannot be read: {exc}") from None


def read_warm_authors(db: Path, days: int, now: float) -> tuple[set[str], int, str | None]:
    """(warm author ids, my posts+replies examined, my X id or None).

    Mirrors bin/lib/evolve_reach.py: a post's warm authors are the accounts
    in its conversation's mentions after it went out; a reply's warm author
    is the account it answered, when that account answered again in the
    same conversation after my reply. A thread's first post counts as one
    of my posts, as the issue's "one of my posts" reads. An answer whose
    stored parent (`inReplyToId`) is one of my posts or replies also
    counts: the webhook's v1.1 shape carries no conversation_id, so the
    parent is the only placement such a row has. This is the same rule
    the hand's gate reads (x/reply_target.py).
    """
    since = now - days * DAY
    conn = _connect(db)
    try:
        tables = _tables(conn)
        for needed in ("x_posts", "x_mentions"):
            if needed not in tables:
                raise RecordsError(f"outcome records cannot be read: no {needed} table in {db}")
        try:
            # The window is on the answer, not on my post: a recent
            # answer to an old post is warm, so every post before `now`
            # is examined; source_rows still counts only the window's.
            rows = conn.execute(
                "SELECT id, kind, created_at, in_reply_to FROM x_posts"
                " WHERE created_at < ?"
                " AND kind IN ('post', 'quote', 'reply', 'thread') ORDER BY created_at",
                (now,)).fetchall()
        except sqlite3.Error as exc:
            raise RecordsError(f"outcome records cannot be read: {exc}") from None
        source_rows = sum(1 for row in rows if float(row[2]) >= since)
        try:
            stored = conn.execute(
                "SELECT author_id, created_at, post FROM x_mentions").fetchall()
        except sqlite3.Error as exc:
            raise RecordsError(f"outcome records cannot be read: {exc}") from None
        by_parent: dict[str, list[tuple[str, float | None]]] = {}
        for author_id, created, post in stored:
            parent = _parent_id(post)
            if parent and author_id:
                by_parent.setdefault(parent, []).append(
                    (str(author_id), _epoch(created)))
        warm: set[str] = set()
        for post_id, kind, created_at, in_reply_to in rows:
            at = float(created_at)
            # An answer naming this post or reply as its parent, inside
            # the window. The parent link itself establishes ordering:
            # my post's created_at is when record_post's write returned,
            # which can be after X published it and a quick answer to
            # it, so the answer is not compared with that local
            # recording time. When the author wrote it (created_at),
            # never seen_at; an unparsable stamp is not evidence.
            for author_id, when in by_parent.get(str(post_id), ()):
                if when is not None and since <= when < now:
                    warm.add(author_id)
            if kind == "reply":
                if not in_reply_to:
                    continue
                try:
                    got = conn.execute(
                        "SELECT author_id, conversation_id FROM x_mentions WHERE id = ?",
                        (str(in_reply_to),)).fetchone()
                except sqlite3.Error as exc:
                    raise RecordsError(f"outcome records cannot be read: {exc}") from None
                if not got or got[1] is None:
                    continue  # a reply to nothing the ledger knows: unplaceable
                target, conv = str(got[0] or ""), str(got[1])
                if not target:
                    continue
                try:
                    backs = conn.execute(
                        "SELECT created_at FROM x_mentions WHERE conversation_id = ?"
                        " AND author_id = ? AND id != ?",
                        (conv, target, str(in_reply_to))).fetchall()
                except sqlite3.Error as exc:
                    raise RecordsError(f"outcome records cannot be read: {exc}") from None
                # When the author wrote the answer (created_at), never
                # when the ledger ingested it (seen_at), and inside the
                # window: a backstop discovering an older mention after
                # my reply is not an answer to it.
                if any((when := _epoch(row[0])) is not None
                       and at < when and since <= when < now
                       for row in backs):
                    warm.add(target)
            else:
                try:
                    mentions = conn.execute(
                        "SELECT author_id, created_at FROM x_mentions"
                        " WHERE conversation_id = ?", (str(post_id),)).fetchall()
                except sqlite3.Error as exc:
                    raise RecordsError(f"outcome records cannot be read: {exc}") from None
                for author_id, created in mentions:
                    if not author_id:
                        continue
                    when = _epoch(created)
                    if when is not None and at <= when and since <= when < now:
                        warm.add(str(author_id))
        me = None
        if "x_cache" in tables:
            try:
                row = conn.execute(
                    "SELECT value FROM x_cache WHERE key LIKE 'identity:%' LIMIT 1").fetchone()
            except sqlite3.Error:
                row = None
            if row and isinstance(row[0], str):
                try:
                    ident = json.loads(row[0])
                except ValueError:
                    ident = None
                if isinstance(ident, dict) and X_ID_RE.fullmatch(str(ident.get("id") or "")):
                    me = str(ident["id"])
        return warm, source_rows, me
    finally:
        conn.close()


# --- the warm list --------------------------------------------------------------------------------------------


def load_warm_list(path: Path, now: float) -> tuple[set[str] | None, str | None]:
    """(warm ids, my id) when the list is present, well-formed and under 24h old; else (None, None)."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, None
    if not isinstance(data, dict):
        return None, None
    built_at = _epoch(data.get("built_at"))
    if built_at is None or now - built_at > STALE_AFTER_SECS or built_at > now + 60:
        return None, None
    warm = data.get("warm")
    if not isinstance(warm, list) or any(not isinstance(w, str) or not X_ID_RE.fullmatch(w) for w in warm):
        return None, None
    me = data.get("me")
    me = me if isinstance(me, str) and X_ID_RE.fullmatch(me) else None
    return set(warm), me


# --- the spend ---------------------------------------------------------------------------------------------------


def load_spend(path: Path) -> dict[str, int]:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    days = data.get("days") if isinstance(data, dict) else None
    if not isinstance(days, dict):
        return {}
    out = {}
    for day, count in days.items():
        if (isinstance(day, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day)
                and isinstance(count, int) and not isinstance(count, bool) and count >= 0):
            out[day] = count
    return out


def _prune(days: dict[str, int], today: str) -> dict[str, int]:
    cutoff = (dt.datetime.strptime(today, "%Y-%m-%d").date()
              - dt.timedelta(days=KEEP_DAYS)).isoformat()
    return {day: count for day, count in days.items() if day >= cutoff}


# --- me ----------------------------------------------------------------------------------------------------------------


def _whoami() -> str | None:
    """My X id from `hands/x whoami` (the read cache, no new X call when warm).

    Best effort only: it needs the X key, so in the box it fails quietly and
    the caller falls back to what it already knows.
    """
    hands = os.environ.get("TEENY_HANDS")
    cli = Path(hands) / "x" if hands else _repo_root() / "hands" / "x"
    try:
        proc = subprocess.run([str(cli), "whoami"], capture_output=True, text=True,
                              timeout=WHOAMI_TIMEOUT_SECS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    try:
        ident = json.loads(proc.stdout)
    except ValueError:
        return None
    if isinstance(ident, dict) and X_ID_RE.fullmatch(str(ident.get("id") or "")):
        return str(ident["id"])
    return None


def resolve_me(args: dict, warm_me: str | None) -> str | None:
    raw = args.get("me")
    if isinstance(raw, str) and X_ID_RE.fullmatch(raw):
        return raw
    env = os.environ.get("REPLY_TARGET_ME")
    if env and X_ID_RE.fullmatch(env):
        return env
    if warm_me:
        return warm_me
    return _whoami()


# --- subcommands ----------------------------------------------------------------------------------------------


def cmd_warm(argv: list[str]) -> int:
    args = _parse_args(argv, {"json"}, {"days", "source"})
    days = _int_arg(args, "days", DEFAULT_DAYS, 1, 365)
    source = args.get("source")
    if isinstance(source, bool):
        raise UsageError("--source needs a path")
    now = _now()
    try:
        warm, source_rows, me = read_warm_authors(hands_db_path(source), days, now)
    except RecordsError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 3
    built_at = _iso(now)
    try:
        _atomic_write(warm_path(), json.dumps(
            {"built_at": built_at, "days": days, "warm": sorted(warm),
             "source_rows": source_rows, "me": me}))
    except OSError as exc:
        print(json.dumps({"ok": False, "error": f"warm list cannot be written: {exc}"}))
        return 3
    print(json.dumps({"ok": True, "warm": len(warm), "source_rows": source_rows,
                      "built_at": built_at}))
    return 0


def _answer(ok: bool, reason: str, used: int, budget: int, day: str,
            error: str | None = None) -> dict:
    out: dict = {"ok": ok, "reason": reason, "cold_used": used,
                 "cold_budget": budget, "day": day}
    if error is not None:
        out["error"] = error
    return out


def cmd_check(argv: list[str]) -> int:
    args = _parse_args(argv, {"json", "commit"},
                       {"author", "root-author", "cold-budget", "me"})
    author = _id_arg(args, "author")
    root_author = _id_arg(args, "root-author")
    budget = _int_arg(args, "cold-budget", DEFAULT_COLD_BUDGET, 0, 1000)
    commit = bool(args.get("commit"))
    now = _now()
    day = _today()
    warm, warm_me = load_warm_list(warm_path(), now)
    me = resolve_me(args, warm_me)
    if me is None:
        # Without my own id the own-thread rule cannot be decided: a reply
        # in my own thread would be decided wrong when the list is
        # missing, though the issue says it is always allowed. Refuse to
        # decide instead of deciding wrong.
        raise UsageError("cannot tell my X id: pass --me <id> "
                         "(or set REPLY_TARGET_ME)")
    used = load_spend(spend_path()).get(day, 0)
    if me is not None and root_author == me:
        print(json.dumps(_answer(True, "own-thread", used, budget, day)))
        return 0
    if warm is None:
        # Nothing rebuilds the list on a schedule yet: fall back to the
        # hand's cold_reply_share cap and spend no slot, instead of
        # refusing every cold reply until a manual rebuild.
        print(json.dumps(_answer(True, "cold-share-fallback", used, budget, day,
                                 error="warm list is missing, corrupt or over 24h old")))
        return 0
    if author in warm:
        print(json.dumps(_answer(True, "warm", used, budget, day)))
        return 0
    if not commit:
        if used >= budget:
            print(json.dumps(_answer(False, "budget-spent", used, budget, day)))
            return 1
        print(json.dumps(_answer(True, "cold-budget", used, budget, day)))
        return 0
    path = spend_path()
    lock_path = path.with_name(path.name + ".lock")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_handle = open(lock_path, "a+")
    except OSError as exc:
        print(json.dumps(_answer(False, "spend-unwritable", used, budget, day,
                                 error=f"cold spend cannot be recorded: {exc}")))
        return 3
    try:
        fcntl.flock(lock_handle, fcntl.LOCK_EX)
        days = load_spend(path)
        used = days.get(day, 0)
        if used >= budget:
            print(json.dumps(_answer(False, "budget-spent", used, budget, day)))
            return 1
        days[day] = used + 1
        days = _prune(days, day)
        try:
            _atomic_write(path, json.dumps({"days": days}))
        except OSError as exc:
            print(json.dumps(_answer(False, "spend-unwritable", used, budget, day,
                                     error=f"cold spend cannot be recorded: {exc}")))
            return 3
        print(json.dumps(_answer(True, "cold-budget", used + 1, budget, day)))
        return 0
    finally:
        fcntl.flock(lock_handle, fcntl.LOCK_UN)
        lock_handle.close()


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("warm", "check"):
        print(json.dumps({"ok": False, "error": "usage: run.py warm|check ..."}))
        print(USAGE, file=sys.stderr)
        return 2
    try:
        if argv[0] == "warm":
            return cmd_warm(argv[1:])
        return cmd_check(argv[1:])
    except UsageError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        print(USAGE, file=sys.stderr)
        return 2
    except Exception as exc:  # never allow on an unexpected failure
        print(json.dumps({"ok": False, "error": f"internal: {type(exc).__name__}: {exc}"}))
        return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

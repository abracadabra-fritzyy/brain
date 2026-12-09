"""The cold-reply budget (#984), decided inside the hand.

`home/tools/reply-target/run.py warm` rebuilds the warm list (accounts
that answered back in the last 30 days) into
state/home/work/reply-target-warm.json, boxed, with no key. The check
that decides whether a cold reply may go out lives here, under the same
freeze as the hand that sends: nothing under home/ runs with the hand's
environment or file access, so a later home/-only edit can never reach
secrets/ or state/ through this gate (home/README.md's promise).

The rules mirror the tool's `check` (the same files, the same spend
format, so the boxed tool and the hand agree):

- an own-thread reply (the thread root is mine) is always allowed and
  never counted -- publish.py only calls this on cold replies, so this
  is a second belt, not the classification;
- a warm author is allowed and does not count;
- a cold reply is allowed while the UTC day's cold spend is under the
  budget (10 by default); `commit` records the spend before X is
  called, under a file lock, so the budget is never exceeded;
- a missing, corrupt or over-24h-old warm list falls back to the
  hand's `cold_reply_share` cap, which publish.py has already checked:
  nothing rebuilds the list on a schedule yet (the box cannot read the
  outcome records), so refusing every cold reply on a stale list would
  stop cold replies 24h after every manual rebuild. No budget slot is
  spent on the fallback, because no warm/cold call could be made.

A spend committed here is refunded by publish.py when the send
definitively does not go out (media attach fails, or X answers a plain
4xx and the reply claim is released for a retry): repeated failed
sends must not eat the day's budget. An in-doubt send keeps its slot.

The clock is the hand's (`hand.now`), so the budget day is the same UTC
day the reply caps count. REPLY_TARGET_WARM_FILE and
REPLY_TARGET_SPEND_FILE override the state files (tests).
"""

from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
import re
from pathlib import Path
from typing import Any

from .. import hand

DEFAULT_COLD_BUDGET = 10
STALE_AFTER_SECS = 24 * 3600
KEEP_DAYS = 14
_X_ID = re.compile(r"[0-9]+$")
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def _work() -> Path:
    return hand.state_dir() / "home" / "work"


def warm_path() -> Path:
    override = os.environ.get("REPLY_TARGET_WARM_FILE")
    return Path(override) if override else _work() / "reply-target-warm.json"


def spend_path() -> Path:
    override = os.environ.get("REPLY_TARGET_SPEND_FILE")
    return Path(override) if override else _work() / "reply-target-spend.json"


def _epoch(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) / 1000 if value > 1e11 else float(value)
    if isinstance(value, str) and value:
        try:
            when = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.timezone.utc)
        return when.timestamp()
    return None


def _load_warm(now: float) -> set[str] | None:
    """The warm ids when the list is present, well-formed and fresh."""
    try:
        with open(warm_path(), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    built_at = _epoch(data.get("built_at"))
    if built_at is None or now - built_at > STALE_AFTER_SECS or built_at > now + 60:
        return None
    warm = data.get("warm")
    if not isinstance(warm, list) or any(
            not isinstance(w, str) or not _X_ID.fullmatch(w) for w in warm):
        return None
    return set(warm)


def _load_spend(path: Path) -> dict[str, int]:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    days = data.get("days") if isinstance(data, dict) else None
    if not isinstance(days, dict):
        return {}
    return {
        day: count for day, count in days.items()
        if isinstance(day, str) and _DAY.fullmatch(day)
        and isinstance(count, int) and not isinstance(count, bool) and count >= 0
    }


def _prune(days: dict[str, int], today: str) -> dict[str, int]:
    cutoff = (dt.datetime.strptime(today, "%Y-%m-%d").date()
              - dt.timedelta(days=KEEP_DAYS)).isoformat()
    return {day: count for day, count in days.items() if day >= cutoff}


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _today(now: float) -> str:
    return dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y-%m-%d")


def _refused(reason: str, used: int, budget: int) -> hand.Refused:
    return hand.Refused(
        f"the cold-reply budget refuses this reply ({reason}); "
        "nothing was published",
        rule="reply_target", budget_reason=reason,
        cold_used=used, cold_budget=budget,
    )


def check(author: str, root_author: str, me: str, *, commit: bool,
          budget: int = DEFAULT_COLD_BUDGET) -> dict[str, Any]:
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
    used = _load_spend(spend_path()).get(day, 0)
    answer = {"cold_used": used, "cold_budget": budget, "day": day,
              "spent": False}
    if root_author == me:
        return {**answer, "reason": "own-thread"}
    warm = _load_warm(now)
    if warm is None:
        # No fresh list and nothing rebuilds it on a schedule yet: the
        # cold_reply_share cap publish.py already checked governs, and
        # no slot is spent on a call that could not be made.
        return {**answer, "reason": "cold-share-fallback"}
    if author in warm:
        return {**answer, "reason": "warm"}
    if not commit:
        if used >= budget:
            raise _refused("budget-spent", used, budget)
        return {**answer, "reason": "cold-budget"}
    path = spend_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_handle = open(path.with_name(path.name + ".lock"), "a+")
    except OSError:
        raise _refused("spend-unwritable", used, budget) from None
    try:
        fcntl.flock(lock_handle, fcntl.LOCK_EX)
        days = _load_spend(path)
        used = days.get(day, 0)
        if used >= budget:
            raise _refused("budget-spent", used, budget)
        days[day] = used + 1
        try:
            _atomic_write(path, json.dumps({"days": _prune(days, day)}))
        except OSError:
            # A cold reply is never allowed when its spend could not be
            # recorded.
            raise _refused("spend-unwritable", used, budget) from None
        return {**answer, "reason": "cold-budget", "cold_used": used + 1,
                "spent": True}
    finally:
        fcntl.flock(lock_handle, fcntl.LOCK_UN)
        lock_handle.close()


def refund(day: str) -> None:
    """Give back one committed slot for `day`, under the spend lock.

    Called when a send definitively did not go out. Best effort is the
    caller's call: this raises OSError when the counter cannot be
    written, and publish.py logs rather than masking the send's error.
    """
    path = spend_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a+") as lock_handle:
        fcntl.flock(lock_handle, fcntl.LOCK_EX)
        try:
            days = _load_spend(path)
            if days.get(day, 0) > 0:
                days[day] -= 1
                _atomic_write(path, json.dumps({"days": _prune(days, day)}))
        finally:
            fcntl.flock(lock_handle, fcntl.LOCK_UN)

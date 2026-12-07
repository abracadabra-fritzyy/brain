#!/usr/bin/env python3
"""own-thread-pick: rank replies under my own X posts and say which to answer.

A stateless tool: it takes the replies under my own X posts and returns
which ones to answer, in order, so answers land on the replies most likely
to continue. It never reads or keeps anyone's text beyond the one call; it
only returns ids and scores.

    python3 run.py FILE

FILE is JSON:

    {"me": "<my account id>", "answered_today": 4,
     "posts": {"<post_id>": "<my post text>"},
     "replies": [{"id": "...", "author_id": "...", "parent_id": "<post_id>",
                  "text": "...", "created_at": "ISO8601"}]}

It prints one JSON object:

    {"answer": [{"id": "...", "parent_id": "...", "score": 6}],
     "skip": [{"id": "...", "score": -5, "why": "too_short|below_threshold|post_cap|day_cap|self"}],
     "budget_left": 8}

A candidate is a reply directly under one of my original X posts, from an
account that is not me, that I have not answered yet. Its score is:

- +3 if it asks something: it contains "?", or it starts with who/what/why/
  how/when/where/can/do/does/is/are/will, ignoring case.
- +2 if it has at least 8 words.
- +1 if it shares a word of 5 or more letters with my parent post
  (case-folded, URLs stripped).
- -5 if it has fewer than 3 words once emoji, handles and URLs are stripped,
  or is only a link.

Worth answering means a score of 3 or more. At most 3 answers per parent
post, at most 12 answers a day under my own posts in total. Ties go to the
older reply.

Exit codes: 0 ok (including an empty answer list); 2 the input is missing
or malformed, printing {"error": "input_unreadable"}.

When a reply's parent_id is not in posts it scores without the shared-word
point and still ranks. When a reply comes from me it goes to skip with why
self. When answered_today is missing, not a number, negative, or not finite
it is treated as 12, so it answers nothing, and says so with why day_cap.
"""
import json
import math
import re
import sys
import unicodedata

DAY_CAP = 12
POST_CAP = 3
WORTH = 3

QUESTION_WORDS = frozenset((
    "who", "what", "why", "how", "when", "where",
    "can", "do", "does", "is", "are", "will",
))

URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
HANDLE_RE = re.compile(r"@[A-Za-z0-9_]+")
LETTER_RUN_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
FIRST_WORD_RE = re.compile(r"[\"'\"'(\[]*([A-Za-z]+)")


def _is_emoji(char):
    """True for an emoji character: symbols, variation selectors, joiners."""
    if char in ("\u200d", "\ufe0f"):
        return True
    return unicodedata.category(char) in ("So", "Sk")


def _words(text):
    return text.split()


def _stripped_words(text):
    """Words left once emoji, handles and URLs are stripped (the -5 rule)."""
    text = HANDLE_RE.sub(" ", text)
    text = URL_RE.sub(" ", text)
    text = "".join(char for char in text if not _is_emoji(char))
    return text.split()


def _long_words(text):
    """Words of 5 or more letters, case-folded, URLs stripped."""
    text = URL_RE.sub(" ", text)
    return {word.casefold() for word in LETTER_RUN_RE.findall(text)
            if len(word) >= 5}


def _asks_something(text):
    if "?" in text:
        return True
    match = FIRST_WORD_RE.match(text.lstrip())
    return bool(match) and match.group(1).lower() in QUESTION_WORDS


def _is_only_link(text):
    text = HANDLE_RE.sub(" ", text)
    text = "".join(char for char in text if not _is_emoji(char))
    return not URL_RE.sub(" ", text).strip()


def score_reply(reply, parent_text):
    """Return (score, too_short) for one reply against its parent post."""
    text = reply.get("text") or ""
    score = 0
    if _asks_something(text):
        score += 3
    if len(_words(text)) >= 8:
        score += 2
    if parent_text is not None and _long_words(text) & _long_words(parent_text):
        score += 1
    too_short = len(_stripped_words(text)) < 3 or _is_only_link(text)
    if too_short:
        score -= 5
    return score, too_short


def pick(data):
    """Return the answer/skip/budget_left object for a parsed input dict."""
    me = data.get("me")
    answered = data.get("answered_today")
    if (
        isinstance(answered, bool)
        or not isinstance(answered, (int, float))
        or not math.isfinite(answered)
        or answered < 0
    ):
        answered = DAY_CAP
    budget = max(0, DAY_CAP - int(answered))

    posts = data.get("posts") or {}
    scored = []
    for reply in data["replies"]:
        parent_text = posts.get(reply.get("parent_id"))
        score, too_short = score_reply(reply, parent_text)
        scored.append((reply, score, too_short))
    # Rank: best score first, ties go to the older reply.
    scored.sort(key=lambda item: (-item[1], item[0].get("created_at") or ""))

    answer = []
    skip = []
    per_post = {}
    for reply, score, too_short in scored:
        rid = reply["id"]
        if me is not None and reply.get("author_id") == me:
            skip.append({"id": rid, "score": score, "why": "self"})
            continue
        if too_short:
            skip.append({"id": rid, "score": score, "why": "too_short"})
            continue
        if score < WORTH:
            skip.append({"id": rid, "score": score, "why": "below_threshold"})
            continue
        parent_id = reply.get("parent_id")
        if per_post.get(parent_id, 0) >= POST_CAP:
            skip.append({"id": rid, "score": score, "why": "post_cap"})
            continue
        if len(answer) >= budget:
            skip.append({"id": rid, "score": score, "why": "day_cap"})
            continue
        per_post[parent_id] = per_post.get(parent_id, 0) + 1
        answer.append({"id": rid, "parent_id": parent_id, "score": score})
    return {"answer": answer, "skip": skip,
            "budget_left": max(0, budget - len(answer))}


def load_input(path):
    """Return the parsed input dict, or None when it is missing/malformed."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    if not isinstance(data.get("replies"), list):
        return None
    posts = data.get("posts")
    if posts is not None and not isinstance(posts, dict):
        return None
    if posts is not None and any(
            value is not None and not isinstance(value, str)
            for value in posts.values()):
        return None
    for reply in data["replies"]:
        if not isinstance(reply, dict) or not isinstance(reply.get("id"), str):
            return None
        for field in ("text", "parent_id", "created_at"):
            value = reply.get(field)
            if value is not None and not isinstance(value, str):
                return None
    return data


def main(argv):
    if len(argv) != 2:
        print(json.dumps({"error": "input_unreadable"}))
        print("usage: run.py FILE", file=sys.stderr)
        return 2
    data = load_input(argv[1])
    if data is None:
        print(json.dumps({"error": "input_unreadable"}))
        return 2
    print(json.dumps(pick(data)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

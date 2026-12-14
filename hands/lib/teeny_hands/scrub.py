"""One line of text, safe to keep and to publish: no URL (and so no query
string), no address, nothing that looks like a key, and not too long.
bin/health scrubs the errors it quotes with it; hands/moltbook material
scrubs Teeny's receipts."""

from __future__ import annotations

import itertools
import re

MAX_CHARS = 300

_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE)
_HOST = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")
#: An email is an address too; chan/reads already took these out locally,
#: but every other scrub consumer (moltbook material, bin/health) left
#: them standing.
_EMAIL = re.compile(r"\b[\w.%+-]+@[\w.-]+\.[^\W\d_]{2,}\b")
#: A Guinea-Bissau postal code is an address too: four digits,
#: written with its country prefix for mail from abroad (GW-1000). The
#: prefix and capitals name it, so a bare number or a
#: lowercase lookalike stands.
_GUINEA_BISSAU_POSTAL = re.compile(r"(?<![^\W_])GW[- \u00ad\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d]\d{4}(?![^\W_])")
#: Zero-width/format characters render as nothing, so a code split
#: by one (a zero-width space before the dash) reads as the plain
#: prefixed code, an email, a URL scheme or a key. They are handled
#: per token in scrub() (see _format_token): removing one can join
#: a split value back together, but it can also erase the boundary
#: after a complete value ("GW-1000<zwsp>X"), so both readings are
#: tried. U+00AD stays out: the postal dash class already takes it
#: as a separator spelling.
_ZERO_WIDTH = re.compile(r"[\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]+")
#: The same format characters minus the joiners ZWNJ/ZWJ, which are
#: meaningful in ordinary text and survive when nothing is redacted.
_FORMAT_NOT_JOINER = re.compile(r"[\u180e\u200b\u200e\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
#: An IPv6 literal: full form is eight hex groups; the compressed form
#: must hold "::" with hex on at least one side, so a clock time
#: (12:34:56) or a scope separator (std::vector) never matches.
_IPV6 = re.compile(r"\b(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}\b"
                   r"|\b(?:[0-9A-Fa-f]{1,4}:)*[0-9A-Fa-f]{1,4}::(?:[0-9A-Fa-f]{1,4}:)*[0-9A-Fa-f]{0,4}(?![0-9A-Za-z])"
                   r"|(?<![0-9A-Za-z_])::[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4})*\b")
#: An IPv6 literal that ends in a dotted quad (::ffff:192.0.2.1,
#: 2001:db8::192.0.2.1, or six groups then the quad). It goes first and
#: whole: left to _IPV6, the hex-looking first octet ("192") is taken as
#: the last group and the rest of the quad (".0.2.1") leaks.
_IPV6_QUAD = re.compile(r"(?<![0-9A-Za-z_:])(?:(?:[0-9A-Fa-f]{1,4}:){6}"
                        r"|(?:[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4})*)?::(?:[0-9A-Fa-f]{1,4}:)*)"
                        r"(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d)")
_KEYISH = re.compile(r"\b(?:sk|pk|ghp|gho|github_pat|xox[a-z]?|AKIA)[-_A-Za-z0-9]{6,}|[A-Za-z0-9_-]{32,}")


def _redact(line: str) -> str:
    line = _URL.sub("[url]", line)
    line = _EMAIL.sub("[address]", line)
    line = _IPV6_QUAD.sub("[host]", line)
    line = _IPV6.sub("[host]", line)
    line = _HOST.sub("[host]", line)
    line = _KEYISH.sub("[redacted]", line)
    line = _GUINEA_BISSAU_POSTAL.sub("[address]", line)
    return line


def _format_token(token: str) -> str:
    """One token carrying zero-width/format characters.

    Each run of them either joins the halves (a split value reads
    whole again) or separates them (a complete value keeps the
    boundary the format character gave it, instead of gluing onto
    the word character after it). Every reading is redacted and
    the one that takes out the most wins; if no reading needs
    redaction, the token stands with its joiners preserved and
    only the other format characters removed.
    """
    parts = _ZERO_WIDTH.split(token)
    if len(parts) == 1:
        return token
    if len(parts) > 7:
        readings = ["".join(parts)]
    else:
        readings = []
        for joins in itertools.product(("", " "), repeat=len(parts) - 1):
            reading = parts[0]
            for join, part in zip(joins, parts[1:]):
                reading += join + part
            readings.append(reading)
    best = None
    for reading in readings:
        redacted = _redact(reading)
        if redacted == reading:
            continue
        score = (redacted.count("["), -sum(c.isalnum() for c in redacted))
        if best is None or score > best[0]:
            best = (score, redacted)
    if best is not None:
        return best[1]
    return _FORMAT_NOT_JOINER.sub("", token)


def scrub(text: str, max_chars: int = MAX_CHARS) -> str:
    line = " ".join(str(text).split())
    line = " ".join(_format_token(token) for token in line.split(" "))
    line = _redact(line)
    return line if len(line) <= max_chars else line[:max_chars].rstrip() + "..."

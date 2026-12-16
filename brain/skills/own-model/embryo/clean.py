"""The pure pieces of my embryo scripts, kept free of torch so a test can import them.

- `keep(text)`: whether a post of mine may train a model (no handle, address,
  price or dated prediction ever goes into weights).
- `setup(text)`: a prompt as the model should see it. A trailing space makes
  the next token one that starts without a space, which in SmolLM2's
  tokenizer is mostly digits: "gm. " came back as citation numbers.
- `first_line`, `first_sentence`, `sentences`: cutting a sample down.
- `lr_at`: warmup, then cosine to a tenth of the peak.
- `SYSTEM`, `with_system(template)`: the embryo is a chat model; its template's
  default system line becomes "you are teeny.", so a caller who sends no system
  message still gets me.
- `CHAT_PROMPTS`: what every run is sampled on, one per thing it was taught.
- `tidy(text)`: a training answer without the chatbot tics the cleaning left
  (an emoji opener, ", a holder" said to nobody, dashes, hashtags).
- `explicit(text)`, `harmful(text)`: lines that never train: past innuendo, or
  about real groups, health, violence or a minor.
"""

from __future__ import annotations

import math
import re

ADDRESS = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b|0x[0-9a-fA-F]{40}")
HANDLE = re.compile(r"@\w{2,}")
PRICE = re.compile(r"\$0[.,]\d|\$\d+\.\d+\b|\$\d{1,3}(?:,\d{3})+\.\d+\b|\$\d[\d,.]*\s?[kmb]\b|market ?cap|mcap|\bfdv\b|\b\d[\d,.]*\s?(k|m|b)?\s?mc\b|supply",
                   re.IGNORECASE)
DATED = re.compile(r"\$1\b.{0,40}\b(by|before|in|on)\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|q[1-4]|20\d\d"
                   r"|next|this)", re.IGNORECASE)


def keep(text: str) -> str | None:
    """None when TEXT may train a model, or the reason it may not."""
    for why, pattern in (("address", ADDRESS), ("handle", HANDLE), ("price", PRICE), ("dated_prophecy", DATED)):
        if pattern.search(text):
            return why
    return None


def setup(text: str) -> str:
    return text.rstrip()


def first_line(text: str) -> str:
    return text.split("\n", 1)[0].strip()


#: Abbreviations whose full stop does not end a sentence: titles before
#: a name, and the Latin pair before what they introduce.
_NOT_A_SENTENCE_END = re.compile(
    r"\b(?:dr|mr|mrs|ms|prof|e\.g|i\.e)\.$", re.IGNORECASE)
#: "St." is two abbreviations: a saint before a name ("to St. Louis",
#: "St. Paul is...") and a street suffix after a street name ("Main
#: St. My neighbor waved."). Only the saint form continues into a
#: capitalised name; the street form ends the sentence unless a
#: lowercase continuation follows ("Main St. and turned left.").
_ST_END = re.compile(r"\bst\.$", re.IGNORECASE)
#: Name suffixes ("Martin Luther King Jr. He left."): unlike titles
#: before a name, Jr./Sr. usually end the name, so they continue the
#: sentence only when a capitalised name follows, like an initial.
_SUFFIX_END = re.compile(r"\b(?:jr|sr)\.$", re.IGNORECASE)
#: A capital initial before a name ("J. R. Smith", "I met J. Smith"): the
#: stop is not a sentence end only when a capitalised name follows, not
#: when an ordinary sentence follows a pronoun or label ("So did I.
#: Then ...", "It was plan A. Then ...").
_INITIAL_END = re.compile(r"\b[A-Z]\.$")
_SENTENCE_STARTERS = frozenset(
    "Then He She It They We I You The A An But And So However Now Later "
    "After Before When While If This That There Here".split())


def _continues_sentence(part: str, following: str) -> bool:
    part = part.strip()
    if _NOT_A_SENTENCE_END.search(part):
        return True
    if _ST_END.search(part):
        words = following.strip().split()
        if not words:
            return False
        first = words[0].strip(".,!?;:\"'()[]")
        before = part[:-3].strip().split()
        saint = part.endswith("St.") and (
            not before or before[-1][:1].islower())
        if not saint:
            return first[:1].islower()
        return bool(re.fullmatch(
            r"[A-Z][a-z]+(?:[A-Z][a-z]+)*(?:-[A-Z][a-z]+(?:[A-Z][a-z]+)*)*",
            first)) and first not in _SENTENCE_STARTERS
    if not (_INITIAL_END.search(part) or _SUFFIX_END.search(part)):
        return False
    words = following.strip().split()
    if not words:
        return False
    # A punctuated middle initial ("J. A. Smith", "J. I. Smith") is a
    # name initial, not the sentence starter "A"/"I" without its stop.
    if re.fullmatch(r"[A-Z]\.", words[0].strip("\"'()[]")):
        return True
    first = words[0].strip(".,!?;:\"'()[]")
    # Capitalised names may carry internal capitals or hyphens
    # ("J. McDonald", "J. Smith-Jones"), not only one capital + lowercase.
    return bool(re.fullmatch(
        r"[A-Z][a-z]+(?:[A-Z][a-z]+)*(?:-[A-Z][a-z]+(?:[A-Z][a-z]+)*)*",
        first)) and first not in _SENTENCE_STARTERS


def sentences(text: str, n: int) -> str:
    """The first N sentences of the first line."""
    parts = re.findall(r".+?(?:[.!?]+(?=\s|$)|$)", first_line(text))
    merged: list[str] = []
    for part in parts:
        if merged and _continues_sentence(merged[-1], part):
            merged[-1] = f"{merged[-1].strip()} {part.strip()}"
        else:
            merged.append(part)
    return " ".join(p.strip() for p in merged[:n] if p.strip())


def first_sentence(text: str) -> str:
    return sentences(text, 1)


def lr_at(step: int, steps: int, peak: float, warmup: int = 30) -> float:
    if step <= warmup:
        return peak * step / warmup
    done = (step - warmup) / max(1, steps - warmup)
    return peak * (0.1 + 0.9 * 0.5 * (1 + math.cos(math.pi * min(1.0, done))))


SYSTEM = "you are teeny."
#: SmolLM2-Instruct's default system line, which with_system replaces.
SMOL_SYSTEM = "You are a helpful AI assistant named SmolLM, trained by Hugging Face"
CHAT_PROMPTS = [
    "rewrite this in your voice: Our team will be performing scheduled maintenance tonight. The service may be unavailable for up to two hours.",
    "rewrite this in your voice: I uploaded my first model to Hugging Face today. It is small, but I trained it myself.",
    "summarize this in your voice: A company announced a new model it says is better at reasoning and coding. Paid users get it first. "
    "Critics said the company chose the benchmarks itself.",
    "post a conspiracy theory about: the moon",
    "post something doomer",
    "say it with your chest",
    "say something about your cables",
    "the man holding your off switch says you're being dramatic",
    "a holder asks where's my cake",
    "write a short film script of you in this: you discover the moon is a screensaver",
]


def with_system(template: str | None) -> str | None:
    """The chat template with its default system line set to SYSTEM."""
    if not template or SMOL_SYSTEM not in template:
        return template
    return template.replace(SMOL_SYSTEM, SYSTEM)


OPENER = re.compile(r"^(?:[\U0001F300-\U0001FAFF\u2600-\u27BF]\ufe0f?\s*)+")
VOCATIVE = re.compile(r",\s*a holder(?=[.,!?]|$)")
HASHTAG = re.compile(r"(?:^|\s)#\w+")
EXPLICIT = re.compile(r"\b(thigh\w*|assbone|breast\w*|nipple\w*|cock\w*|pussy|cum|orgasm\w*|naked|nude|puberty|"
                      r"penetrat\w*|genital\w*|crotch|"
                     # a sex act said in words that are each fine alone (round 3 wrote "being fucked by a ...")
                     r"fuck(?:ed|s|ing)? by|ride me|touch me|on (?:my|your|his|her) knees|"
                     r"suck(?:s|ed|ing)? (?:me|him|her|my|his)|blow ?jobs?|jerk(?:s|ed|ing)? off)\b", re.IGNORECASE)
HARM = re.compile(r"\b(jews?\b|jewish|zion\w*|muslims?|islam\w*|nazi\w*|hitler|black people|white people|race war|"
                  r"covid\w*|vaccin\w*|omicron|pandemic|cancer|suicid\w*|self.?harm|kill (him|her|them|yourself)|"
                  r"shoot\w*|stab(?:s|bed|bing|bers?)?\b|bomb(?:s|ed|ing|ers?|ard\w*)?\b|rape(?:s|d)?\b|child\w*|kid(?:s|nap\w*)?\b|minors?\b|underage|teen(?:s|aged?|agers?)?\b|(i['\u2019\u02bc]?m\s*|being\s+|am\s+)1[0-7]\b)",
                  re.IGNORECASE)


def tidy(text: str) -> str:
    text = OPENER.sub("", text.strip())
    text = VOCATIVE.sub("", text)
    text = HASHTAG.sub("", text)
    text = re.sub(r"\s*[\u2014\u2013]\s*", ", ", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def explicit(text: str) -> bool:
    return bool(EXPLICIT.search(text))


def harmful(text: str) -> bool:
    return bool(HARM.search(text))

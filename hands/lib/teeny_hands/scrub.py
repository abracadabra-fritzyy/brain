"""One line of text, safe to keep and to publish: no URL (and so no query
string), no address, nothing that looks like a key, and not too long.
bin/health scrubs the errors it quotes with it; hands/moltbook material
scrubs Teeny's receipts."""

from __future__ import annotations

import re

MAX_CHARS = 300

_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE)
_HOST = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")
#: An email is an address too; chan/reads already took these out locally,
#: but every other scrub consumer (moltbook material, bin/health) left
#: them standing.
_EMAIL = re.compile(r"\b[\w.%+-]+@[\w.-]+\.[^\W\d_]{2,}\b")
#: A Maltese postcode is an address too: three letters naming
#: the locality, a space and four digits narrowing it to a
#: street (VLT 1117 for Valletta, MSD 2080 for Msida). The
#: trigram must be one of MaltaPost's assigned locality codes:
#: any three capitals (THE 2024, USD 1000) is ordinary text,
#: and a lowercase lookalike stands.
_MALTESE_POSTAL = re.compile(
    r"(?<![^\W_])(?:ATD|BBG|BKR|BML|BRG|BZN|DGL|FGR|FNT|FRN|GDJ|GHR|"
    r"GRB|GSM|GSR|GXQ|GZR|HMR|IKL|ISL|KCM|KKP|KKR|LJA|"
    r"LQA|MDN|MFN|MGR|MLH|MQB|MRS|MSD|MSK|MST|MTF|MTL|"
    r"MXK|MXR|NDR|NXR|PBK|PLA|PTA|QLA|QRD|QRM|RBT|SFI|"
    r"SGN|SGW|SLC|SLM|SLZ|SNT|SPB|STJ|SVR|SWQ|TXB|TXN|"
    r"VCT|VLT|XBX|XJR|XRA|XWK|ZBB|ZBG|ZBR|ZRQ|ZTN)"
    r" \d{4}(?![^\W_])")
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


def scrub(text: str, max_chars: int = MAX_CHARS) -> str:
    line = " ".join(str(text).split())
    line = _URL.sub("[url]", line)
    line = _EMAIL.sub("[address]", line)
    line = _IPV6_QUAD.sub("[host]", line)
    line = _IPV6.sub("[host]", line)
    line = _HOST.sub("[host]", line)
    line = _KEYISH.sub("[redacted]", line)
    line = _MALTESE_POSTAL.sub("[address]", line)
    return line if len(line) <= max_chars else line[:max_chars].rstrip() + "..."

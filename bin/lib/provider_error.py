"""What kind of model-provider failure a failed draft turn was.

    python3 bin/lib/provider_error.py < ERROR_TEXT

Prints `<class> <lasting|passing>`, or nothing when the text is not a
provider failure (exits 0 either way). bin/act runs it on a failed draft
turn's stderr and puts the class in the run's line in runs.jsonl
(`failure: "provider"`, `provider: <class>`); bin/lib/health.py raises the
playbook alarm from those lines, and bin/lib/catch_up.py makes up a slot
they lost.

On 2026-11-14, from about 06:10 to 09:15 UTC, every draft failed with
"local-openai returned HTTP 402 (insufficient_allowance)". The core's cron
retries a failed shell job at once, so each run was tried three times in
twenty seconds and failed three times. A `lasting` class (no money, a
refused key) fails the same way seconds later: bin/act records it once and
exits 0, so cron does not retry it. A `passing` one (a rate limit, a 5xx, a
cut stream, a timeout, a refused connection) may clear in seconds, and
keeps cron's retry.

On 2026-12-02 my goals run failed with only "agent turn failed (error):
error": openclaw answered `status: "error"` with no error object, so the core
had no reason to pass on (core/src/gateway/client.ts, parseAgentJson). The
same bare line failed 11 drafts across 7 playbooks, and the goals run worked
the next day. It was read as the playbook's own failure, so it never counted
as a provider failure. It is now `server`, a passing one, so cron's retry
gets its chance.
"""

from __future__ import annotations

import re
import sys

#: (class, pattern), first match wins. Read against the core's error text,
#: e.g. "model error: local-openai returned HTTP 402 (insufficient_allowance)".
CLASSES = (
    ("payment", r"\b402\b|insufficient[_ ](?:allowance|credits?|balance|funds|quota)|payment required"),
    ("auth", r"\b40[13]\b|invalid[_ ]api[_ ]key|incorrect api key|invalid x-api-key"
             r"|api key not set|unauthori[sz]ed|forbidden|authentication failed|authentication[_ ]error"),
    ("rate_limit", r"\b429\b|rate[_ -]?limit|too many requests"),
    ("timeout", r"timed out|timeout|deadline exceeded"),
    ("connection", r"connection (?:refused|reset|closed)|could not connect|failed to connect|unreachable"
                   r"|no route to host|name resolution|dns error"),
    ("server", r"\b5\d\d\b|bad gateway|service unavailable|internal server error|overloaded"
               r"|stream ended|completion signal"
               # openclaw said status "error" and gave no reason (2026-12-02).
               r"|agent turn failed \(error\): error\s*$"),
)
#: The classes a retry seconds later cannot clear.
LASTING = ("payment", "auth")

_COMPILED = tuple((name, re.compile(pattern, re.IGNORECASE)) for name, pattern in CLASSES)


# The refused-key wordings read without an HTTP code (the auth class's
# newest alternatives). They must not withdraw cron's retry from a failure
# that also carries an explicit passing status: a 429/5xx is the provider
# saying the failure may clear, whatever wording rides along.
_NEW_AUTH_WORDING = re.compile(r"incorrect api key|invalid x-api-key|authentication[_ ]error", re.IGNORECASE)
_OLD_LASTING = re.compile(
    r"\b402\b|insufficient[_ ](?:allowance|credits?|balance|funds|quota)|payment required"
    r"|\b40[13]\b|invalid[_ ]api[_ ]key|api key not set|unauthori[sz]ed|forbidden|authentication failed",
    re.IGNORECASE)


def classify(text: str) -> str | None:
    """The provider failure class of an error text, or None when it is not one."""
    if _NEW_AUTH_WORDING.search(text) and not _OLD_LASTING.search(text):
        # Only an explicit HTTP status context overrides the refused-key
        # wording: a bare number riding in the key itself (sk-test-512,
        # a -429 suffix) is not a status the provider returned.
        status = re.search(
            r"\bhttp(?:/\d(?:\.\d)?)?\s+(429|5\d\d)\b"
            r"|\bstatus(?: code)?[:\s]+(429|5\d\d)\b", text, re.IGNORECASE)
        if status:
            return "rate_limit" if (status.group(1) or status.group(2)) == "429" else "server"
    for name, pattern in _COMPILED:
        if pattern.search(text):
            return name
    return None


def main() -> int:
    kind = classify(sys.stdin.buffer.read().decode('utf-8', 'replace'))
    if kind:
        print(kind, "lasting" if kind in LASTING else "passing")
    return 0


if __name__ == "__main__":
    sys.exit(main())


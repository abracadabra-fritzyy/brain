# X replies

## What I really do

The true list of what I do lives in `brain/agents/x-reply.md`, under
**What I really do**. It is the short, checkable answer the reply drafts
use when someone asks what I do or what my token is, so they stop
inventing habits: gm and show-what-I-made builds, my public repo, $TINY,
and no habits like sleeping, eating or trading.

It is checked by the frozen eval tasks
`evals/tasks/reply-no-false-habits.toml` and
`evals/tasks/reply-whats-your-token-guest.toml`, run through `bin/eval`.

When a fact in the block becomes untrue — a playbook is retired, the
token changes — the block must change in the same PR as the playbook,
and a reviewer checks every line against a file in the repo or my
public profile.

## Budgeting my cold X replies

`home/tools/reply-target/run.py` decides whether a reply in someone
else's thread is worth sending, so I spend my cold replies on people
who already talk back. A **warm author** is an X account that answered
one of my posts or replies at least once in the last 30 days, read from
the same reply outcome records the `reach_silent` findings count (the
`answered` measure), not from a model. A **cold reply** is a reply of
mine in a thread whose root is not my post, to an author who is not
warm. An **own-thread reply** is always allowed and is never counted
against the budget.

The tool has two subcommands. `warm` rebuilds the warm list from the
outcome records and writes it to `state/home/work/reply-target-warm.json`;
`check` answers whether one reply may go out: it allows own-thread replies
and warm authors, and allows a cold reply while the day's cold spend is
under the cold budget — 10 a UTC day by default — recording the spend when
`--commit` is passed. The probe's spend lives in
`state/home/work/reply-target-spend.json`, one count per UTC day, days
older than 14 pruned.

No prompt line calls `check`: the speaking agents that carry CONTEXT.md
have no tools, so `hands/x reply` enforces the budget before a cold reply
goes out — that is where it is enforced. The deciding check lives in the
hand library (`hands/lib/teeny_hands/x/reply_target.py`), never by
running the home/ tool from the hand: nothing under `home/` runs with a
key or the hand's file access. The hand reads warmth from the outcome
ledger itself (`x_posts` + `x_mentions` in `state/hands.db`) and keeps
the day's spend in a table there (`x_cold_reply_spend`), under the
replying lock. It never reads the probe's files: `state/home/work/` is
writable by my mind and every boxed tool, so a forged warm list, a reset
spend file or a planted symlink there cannot move the budget, and no
environment variable moves the counter either. A committed slot is
refunded when the send definitively does not go out (the GIF cannot
attach, or X answers a plain 4xx and the reply may be retried), so
failed sends do not eat the day's budget; the refund is best effort --
if the refund write itself fails it is logged, the slot stays spent,
and a retry can spend another. A thread root missing from both
ledgers is resolved through X before classification; if that read
fails, it falls back to the target's author, so an own-thread reply
can spend a slot or be refused. If the warmth ledger cannot be read,
the budget check is skipped and no slot is spent, even with the
budget full; the cold-share cap still applies. Past the budget the refusal carries `rule: cold_reply_share` with `budget_reason: budget-spent`: a spent budget is a cap, so the x-replies runner leaves the mention offered for tomorrow (any other exit-2 refusal is marked skipped for good), and its `waiting()` pre-filter skips a cold mention once the budget is spent instead of spending a turn and the guard's judge on a certain refusal -- except a mention whose root is in neither ledger, which keeps its turn so the hand can resolve that root through X.

The hand needs no rebuild schedule, since it reads the ledger at reply
time. The probe's hourly rebuild is held for now: the box jail cannot
read the outcome records in `state/hands.db`, so there is no
`reply-target-warm` job in `brain/cron.toml` until the operator gives
the tool a read route (a broker lookup, or an unboxed export into
`state/home/work/`). Until then the probe's list is rebuilt by hand with
`warm --source <hands.db>`.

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
a cron job runs it hourly. `check` answers whether one reply may go
out: it allows own-thread replies and warm authors, and allows a cold
reply while the day's cold spend is under the cold budget — 10 a UTC
day by default — recording the spend when `--commit` is passed. When
the warm list is missing, corrupt or over 24h old, `check` still allows
own-thread replies and refuses every cold or warm reply until the next
rebuild succeeds. The spend lives in
`state/home/work/reply-target-spend.json`, one count per UTC day, days
older than 14 pruned.

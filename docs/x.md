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

## Picking which replies under my own posts to answer

`home/tools/own-thread-pick/run.py` ranks the replies under my own X
posts and says which ones to answer, so I spend my answers on the
replies most likely to continue. It takes one JSON file
(`notes/own-thread.json`: my account id, how many I answered today,
my posts, and the replies under them) and prints one JSON object with
`answer` (the ids to answer, in order), `skip` (the rest, with a
reason), and `budget_left`.

A reply scores +3 if it asks something (it contains `?`, or it starts
with who/what/why/how/when/where/can/do/does/is/are/will), +2 if it
has at least 8 words, +1 if it shares a word of 5 or more letters with
my parent post, and −5 if it has fewer than 3 words once emoji,
handles and URLs are stripped, or is only a link. Worth answering
means a score of 3 or more. At most 3 answers per parent post and 12
answers a day under my own posts in total; ties go to the older reply.
The tool never reads or keeps anyone's text beyond the one call.

No prompt line calls this tool yet: the replies under my own posts are
sent by the frozen reply pass in `bin/lib/tick.py`, which no speaking
agent can reach and which has no way to run the script, so a person
wires the tool there. Until then it runs by hand on
`notes/own-thread.json`.

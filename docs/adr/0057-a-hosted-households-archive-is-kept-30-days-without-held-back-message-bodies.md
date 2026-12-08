---
status: accepted
---

# A Hosted Household's archive is kept 30 days, without Held-back Message bodies

For a Hosted Household the maintainers hold its archive on their server (ADR 0029), so they are the controller of it under GDPR and have to say how long they keep it and keep no more than they need (#1126, asked by an immigrant organisation in kinlace/growth#20). Until now the archive was never pruned, and each night's raw messages kept the full body of every Held-back Message, the messages that looked too sensitive to send to the AI.

So on the server, a Household's archive (its Briefs, raw messages, Weekend Picks and logs) is deleted 30 days after it was written, and a Held-back Message is kept only as what the Brief shows of it: its Source, sender, subject, time and link. Bodies already archived on the server are stripped once. The 30 days is a setting the maintainers can change.

A family's own computer keeps its archive as before: the data is the family's own, and the maintainers hold none of it.

## Considered Options

- **Keep everything, as before.** Rejected: an open-ended archive of children's school messages, sensitive ones included, is hard to justify to a family or a data protection reviewer.
- **The same for families' own computers.** Rejected: nothing there is ours to keep or delete, and the archive is the family's own record.
- **A longer period, such as 90 days or a school year.** Not chosen for now: 30 days covers what reads the archive (the Week Ahead, the Agent Connector) and is the easiest to explain. It can be raised later.

## Consequences

- The Agent Connector, once it runs for Hosted Households, answers only from the last 30 days.
- Deleted data still lives in the deploy snapshots and the weekly boot volume backups for up to 28 days more, and SECURITY.md has to say so.

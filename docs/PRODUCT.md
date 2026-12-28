# What Parent Recap promises

For agents deciding what a change should do. The terms are those of [CONTEXT.md](../CONTEXT.md); each link is the source of the line it stands in, and wins over it.

## Who it is for

- Parents whose Kids' news is spread over school systems, email, group chats and club calendars, in [Finland and the Netherlands](../README.md) first.
- Until 15 February 2027, [Finland comes before the Netherlands](https://github.com/kinlace/parent-recap/issues/1408): what Dutch families have is kept working, and new work for them waits.
- Parents who aren't technical: they don't [paste an install line again](adr/0047-a-familys-computer-installs-each-new-release-by-itself-after-the-evening-brief.md) or [type commands and read logs](adr/0048-a-familys-computer-sends-the-maintainers-a-run-report-after-each-evening-run.md).
- Parents who [don't share a language](adr/0004-one-brief-translated-per-recipient.md), with each other or with the school.

They get one short email an evening: what to know, what to do and by when, for each Kid.

## Promises

**What must be right**

- The model cites an input for every Notice, Action Item and calendar event, and [the program checks it](adr/0001-program-verifies-citations.md). A calendar event that cites none of the night's Messages is dropped.
- A due date is one the message gives. With none, [the Brief says so](../app/src/family_brief/summarize.py) rather than make one up.
- [A missed Action Item is worse than a long Brief](https://github.com/kinlace/parent-recap/issues/1408). When it isn't clear whether a message asks the parents to do something, the Brief has the Action Item. To make a Brief shorter, cut Notices and the Digest first.
- Every Recipient gets [the same content](adr/0004-one-brief-translated-per-recipient.md), and one whose translation fails gets the original, not nothing.
- News is told under the Kid it is about, and not as the Kid's when the messages show it is about [another child with the same first name](adr/0013-the-ai-gets-placeholders-for-third-parties-and-nothing-of-sensitive-messages.md).
- What the program couldn't do is said: a Source it couldn't read, on [the coverage line or, on quiet evenings, from the second in a row](troubleshooting.md), and a calendar event [it couldn't move or remove](adr/0064-in-google-mode-the-model-moves-or-cancels-an-event-parent-recap-added.md).

**How fresh**

- One Brief an evening, and none when there is [nothing to say](troubleshooting.md).
- A Brief that isn't out [an hour after its time](https://github.com/kinlace/parent-recap/issues/1408) is late, and a fault to look into. The hosted server's [nightly check](../ops/gateway/README.md) counts it so. A family's computer that was off or asleep then is no fault: the next line covers it.
- A missed evening is [caught up within 10 hours](adr/0021-on-windows-the-evening-run-needs-the-family-signed-in.md), or else covered by the next evening's Brief, [up to a week back](troubleshooting.md).

**What stays out**

- Out of the model's reach while the AI filter is on: the text of a [Held-back Message](adr/0013-the-ai-gets-placeholders-for-third-parties-and-nothing-of-sensitive-messages.md) and the Third Parties' names and contact details the program recognises. The Brief lists the message without its text.
- Out of the [Run Report](adr/0048-a-familys-computer-sends-the-maintainers-a-run-report-after-each-evening-run.md) the maintainers get: the Household's Messages, names and addresses.
- For a Household that [sends from its own Gmail](adr/0034-a-household-whose-ai-is-its-own-may-send-the-brief-from-its-own-gmail.md), nothing of its Messages or Briefs passes through our server, unless the family turns on the [Agent Relay](../SECURITY.md#the-agent-relay) or sends a [Problem Report](../SECURITY.md#the-problem-report). A default that sends us anything from there changes what they were promised, so [they are asked first](adr/0048-a-familys-computer-sends-the-maintainers-a-run-report-after-each-evening-run.md).

**What it leaves alone**

- It reads Sources and writes nothing in them. The known exceptions: [Wilma marks a message read](../README.md) when it is opened, and WhatsApp gets [a linked device's receipts](adr/0025-whatsapp-can-be-read-as-a-linked-device-built-on-baileys.md).
- In the family's calendar it changes only [events it added](adr/0064-in-google-mode-the-model-moves-or-cancels-an-event-parent-recap-added.md), and keeps a description a parent changed.

## Non-goals

- Acting for the parents. The Agent Connector is [read-only](../CONTEXT.md), and the Brief leaves replies, sign-ups and payments to them.
- Anonymity. The AI filter [reduces what the AI gets](adr/0013-the-ai-gets-placeholders-for-third-parties-and-nothing-of-sensitive-messages.md) and guarantees nothing; say "reduces" wherever a text describes it.
- Reading [another app's local database](adr/0044-a-local-files-source-reads-plain-files-the-family-puts-in-a-folder.md). Local Files covers what no Source reads.
- [WhatsApp for a Hosted Household](adr/0029-a-hosted-version-runs-invited-households-on-the-maintainers-linux-server-without-whatsapp.md).
- For now, [containers, Windows 10 and Windows on ARM](adr/0019-windows-is-a-native-install-not-a-container.md).

## Trade-offs already decided

Each looks like something to improve. Reopen one through its ADR, not inside another ticket.

- **No fallback to another AI** when the chosen one fails: its messages could go [a way the family never agreed to](adr/0017-a-household-uses-one-ai-and-never-falls-back-to-another.md).
- **One prompt for every model**: a rule tuned to one model [drifts when it is swapped](adr/0018-every-model-gets-the-same-prompt.md).
- **The program, not the model, writes the Week Ahead**: the model's list [could differ from earlier Briefs](adr/0053-sundays-brief-lists-the-week-ahead-from-what-the-program-already-has.md) and would send names again.
- **The program compares a Kid's school hours with the usual ones**, and writes the line when the model didn't: a [missed short day](adr/0054-a-kids-changed-school-hours-come-from-wilmas-timetable-and-a-message-beats-it.md) can't hang on the model noticing it.
- **A teacher's message beats the timetable and the calendar on a day's date or hours**, with no "the two disagree": that [leaves parents to pick](adr/0054-a-kids-changed-school-hours-come-from-wilmas-timetable-and-a-message-beats-it.md).
- **A message sent to everyone is never held back from the Brief**, whatever words it has: holding them back [lost sign-up deadlines](adr/0013-the-ai-gets-placeholders-for-third-parties-and-nothing-of-sensitive-messages.md).
- **An entry whose citation fails isn't flagged in the Brief**, only [counted in the archive](adr/0001-program-verifies-citations.md) for the pilot, to keep the Brief uncluttered. It shows no Source.
- **These are read from their lists only**, because opening an item marks it read or may: [Konnect](adr/0050-konnect-is-read-through-its-parent-portals-lists-with-a-stored-password.md), [Social Schools](adr/0049-social-schools-is-read-by-signing-in-as-its-ios-app-with-a-stored-password.md), and the older Wilma messages of [Recent Weeks](adr/0066-the-first-brief-adds-recent-weeks-once-from-school-news-and-message-titles-it-never-opens.md).
- **On the family's computer, an agent's refresh skips Wilma and eVaka**: a sign-in there [has costs the parent doesn't see](adr/0055-a-households-own-agent-reads-from-the-archive-and-refreshes-only-sources-without-side-effects.md).
- **The Agent Connector shows the Kids' names**, which the Brief's model gets as placeholders: [nothing of ours can put them back](adr/0056-the-agent-connector-shows-a-households-own-kids-by-name-and-third-parties-as-readable-placeholders.md) in an agent's answer.
- **Setup doesn't ask how to send the Brief**: [two paths confused parents](adr/0032-the-brief-is-always-sent-from-parent-recaps-own-address.md), so own-Gmail sending is [an advanced setting](adr/0034-a-household-whose-ai-is-its-own-may-send-the-brief-from-its-own-gmail.md).
- **Exams go into the calendar with no switch**: a family that doesn't want them [keeps a separate calendar](adr/0040-wilma-exams-go-into-the-calendar-by-themselves.md), until families ask for one.
- **The update waits until the Brief is out**: a release that fails [mustn't cost an evening's Brief](adr/0051-a-familys-computer-skips-a-release-that-changes-nothing-it-uses.md).

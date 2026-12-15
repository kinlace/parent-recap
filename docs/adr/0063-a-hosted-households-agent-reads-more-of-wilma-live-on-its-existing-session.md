---
status: accepted
---

# A Hosted Household's agent reads more of Wilma live, on its existing session

A Hosted Household's agent could answer about Wilma only from the evening run's archive and a `refresh` of new messages at most every 15 minutes (ADR 0060). It couldn't give a grade, an absence marked today, a whole message, or what an attachment or printout says. WilmAI, whose wilma CLI we already use, gives an agent about 20 Wilma tools that each read Wilma when asked, so on Wilma alone it answered more. Zhao decided on 2026-12-15 that the hosted connector matches it on Wilma's content while keeping its tools few (#1247).

So a Hosted Household's Agent Connector gets Live Reads: two more tools that read Wilma when the parent asks, through the wilma CLI, out through the Wilma egress (ADR 0046), and through the AI filter like every other answer (ADR 0056). The connector then has seven tools:

- **`school_record`**, for one Kid or all and a span of days: grades and the gradebook, lesson notes (absences, late arrivals, forgotten homework and the teachers' feedback), and the printouts Wilma lists, each printout with a `ref`.
- **`open`**, for one `ref` from `recent_messages`, `upcoming` or `school_record`: the whole Wilma message or news item, or one attachment or printout. It never marks anything read in Wilma: Wilma marks a message read whenever its text is fetched, even as JSON, and offers no way to read it unread, so `open` gives a message's text from the archive, where the evening run or `refresh` put it. A message that came after them is still unread in Wilma, and `open` says so and leaves it: only `refresh`, which reads new messages as the evening run does, opens it. News items, their attachments and printouts have no read state in Wilma, so `open` reads those from Wilma now.
- Homework joins `upcoming`, from the evening run's archive, which already reads it.

The existing five tools keep answering from the archive; only `refresh`, `school_record` and `open` reach Wilma, and only `refresh` changes anything there.

## The limits

ADR 0060's 15 minutes bounded sign-ins: each `refresh` signed in to Wilma from the server, and Wilma allows one session per account, so a sign-in can end the parent's own session in the Wilma app. A Live Read doesn't sign in when it doesn't have to: the wilma CLI continues the Household's last session and signs in again only when Wilma has ended it, as WilmAI does.

- **A sign-in, at most once every 15 minutes per Household**, as before. A Live Read that would need one sooner answers that Wilma can be read again at a given time.
- **Live Reads on a session, at most 20 per Household in any 15 minutes, one at a time.** That is what a parent clicking through Wilma does; it covers a long conversation with an agent, and a looping agent stops at it.
- **None while the evening run reads Wilma**, as `refresh` already waits (ADR 0060), so the Brief never loses Wilma to a second session.
- `refresh` keeps its own 15 minutes: it reads every new message and costs the most.

## Considered Options

- **One tool per Wilma page, as WilmAI does.** Rejected: an agent picks wrongly more often among twenty tools, and their descriptions fill its context. Ours are by what the parent asks, across Sources.
- **Keep ADR 0060 and add the content to the evening run only.** Rejected: a grade or an absence of today, or an attachment, is what parents ask during the day.
- **Put WilmAI's own MCP server behind the gateway.** Rejected: its answers wouldn't go through the AI filter, nor name Kids as the Brief does, and its tool set is the one we chose not to copy.
- **A sign-in per Live Read.** Rejected: each one could log the parent out of Wilma, and Wilma would see far more sign-ins from the egress's one address.

## Consequences

- `open` keeps the parent's unread badge in Wilma as it was, so the connector's read-only promise holds for it; a message newer than the last evening run or `refresh` can't be opened until one of them has read it (#1177).
- A lesson note that looks sensitive, such as about special support, is held back from the agent like a Held-back Message and only counted; grades are shown.
- Attachments and printouts pass through the server to the agent and aren't kept; the archive stays as ADR 0057 has it.
- More Wilma traffic leaves through the home Mac (ADR 0046); if Visma objects or the proxy struggles, the 20 shrinks or Live Reads go away, as ADR 0060 said of `refresh`.
- The wilma CLI may need a newer version for grades and printouts.
- The connector's tools change, so the ChatGPT and Muse listings are submitted again.
- The local Agent Connector doesn't get Live Reads yet: ADR 0055 stands for Wilma on a family's own computer.

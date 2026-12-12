---
status: accepted
---

# A Household's own agent reads from the archive, and refreshes only Sources without side effects

Amended for Hosted Households by ADR 0060: the server's refresh reads Wilma, at most every 15 minutes. On a family's own computer this ADR still holds.

The Agent Connector (#1086) lets a parent's own AI agent (Claude Code, Codex, Claude Desktop) answer questions such as "what does the younger one need tomorrow?" from the family's Sources. It answers from what the evening run already collected and archived on the family's computer, not by collecting again for every question: a full collect takes minutes, and signing in again on each question has costs the parent doesn't see.

A parent can ask for fresh data, but a refresh reads only the Sources where reading changes nothing: school Gmail (opened read-only), WhatsApp (the Linked Device's file on the computer), MyClub and Eepos calendars. Wilma and eVaka are answered from the archive only. A refresh never changes the state the evening Brief uses, so a message an agent saw still reaches that evening's Brief.

## Considered Options

- **Collect live on every question.** Rejected: slow, and each Wilma sign-in signs the parent out of Wilma in their own browser, eVaka refuses sign-ins for an hour after too many, and collecting Wilma marks messages as seen, so the evening Brief would miss them.
- **Refresh every Source on request.** Rejected for the same side effects.
- **No refresh at all.** Rejected: WhatsApp groups and email change during the day, and refreshing them is cheap and harmless.

## Consequences

- Answers about Wilma and eVaka are as of the last evening run, and the agent is told the time the data is from.
- The archive becomes something the Agent Connector depends on, not only a record: deleting it leaves the agent only what a refresh can read.

---
status: accepted
---

# A Hosted Household's agent can refresh Wilma, at most every 15 minutes

A Hosted Household's agent answered only from the last evening run (ADR 0058), so a parent asking "did the teacher write anything just now?" got yesterday's answer, and the agent went to open Wilma itself. Its hosted `refresh` now reads Wilma again on request, at most once every 15 minutes per Household, and like every refresh (ADR 0055) it never changes the state the evening run uses, so a message the agent saw still reaches that evening's Brief. eVaka, MyClub and Eepos stay archive-only on the server. Decided at the stand-up of 2026-12-11 (yes, simply, deal with volume later) and by Xi on 2026-12-12 (Wilma only, 15 minutes).

## Considered Options

- **No refresh on the server (ADR 0058).** Dropped: what parents ask an agent for during the day is the teacher's latest message, and ADR 0055's main reason to keep Wilma out, that reading it marks messages read, is now accepted for the evening run too (#1177).
- **Refresh MyClub and Eepos only, as on a family's own computer.** Rejected: they change too little during the day to be worth a sign-in from the server.
- **Refresh eVaka too.** Rejected: eVaka refuses sign-ins for an hour after too many, which would also break the evening run.

## Consequences

- Each refresh is a Wilma sign-in from the server's address through the home proxy (ADR 0046). The 15-minute limit bounds that per Household; if Visma objects or the proxy struggles, the limit grows or the refresh goes away.
- Wilma on a family's own computer is still not refreshed: ADR 0055 stays for it until a family asks.
- The hosted connector serves five tools instead of four, so the ChatGPT and Muse listings are submitted again.

---
status: accepted
---

# A Hosted Household's agent connects through OAuth with an email code, and reads the archive only

Superseded for `refresh` by ADR 0060: the hosted server serves it for Wilma only, at most every 15 minutes per Household.

A Hosted Household has no computer of its own running Parent Recap, so its parent's agent (ChatGPT first) reaches the Agent Connector on the maintainers' server over the internet, as a remote MCP server at the gateway's hostname (#1086, phase 2). The server answers with phase 1's tools and code (#1090): the remote service only speaks HTTP and OAuth, and for each tool call it runs `parent-recap agent-connector` as the Household's own Linux user through a sudoers rule that allows that one command, so the archive, the AI filter for agents (ADR 0056) and the answers are phase 1's. It serves `list_sources`, `recent_messages`, `upcoming` and `brief`, and no `refresh`: a Hosted Household has no Gmail or WhatsApp, its sign-up has no Konnect, Wilma and eVaka are never refreshed (ADR 0055), and what remains, MyClub and Eepos, changes too little during the day to justify signing in from the server on demand. The parent connects through OAuth 2.1 on our own authorization server: they type an address that is one of the Household's Recipients, and type the 6-digit code mailed to it on the same page. Decided by Xi on 2026-12-09.

## Considered Options

- **A confirmation link in the mail instead of a code.** Rejected: whoever starts the connection gets the grant, so an attacker could start one in their own ChatGPT with a parent's address and wait for the parent to click; a code has to be typed where the connection started. A link bound to the starting browser was rejected too: on a phone, ChatGPT's in-app browser and the mail app's browser don't share it.
- **A third-party identity provider.** Rejected: one more processor of families' addresses, for a sign-in that is one mailed code.
- **A long-lived secret URL or API key per Household.** Rejected: it never expires, and a leaked chat or config gives the Kids' messages to anyone.
- **`refresh` from the server.** Rejected for now, as above; revisited when a hosted Source changes enough during the day.
- **One service that reads every Household's archive itself.** Rejected: it would hold every family's data in one process; running `agent-connector` as the Household keeps the OS's separation for files.

## Consequences

- Isolation between Households now also rests on the service's mapping from a token to a Household: the sudoers rule lets it run `agent-connector` as any member of the Households' group, as the sign-up's does. SECURITY.md says so.
- Tokens are short-lived: an access token lasts an hour and is bound to the server's address; a refresh token rotates on each use and lasts at most 30 days from the code, after which the parent types a new code; a reused refresh token revokes the grant. Each new connection mails the confirming address, with a link that disconnects it, and `admin` lists and revokes connections; removing a Household or a Recipient revokes theirs.
- Sign-in codes share the confirmation mails' daily cap, so the Briefs keep their share of OCI Email Delivery's 100 a day.
- A personal ChatGPT plan reaches it only once it is listed in ChatGPT's app directory, whose reviewers can't use mailed codes; so one Demo Household, with made-up data and no Source, also takes a fixed password. No other Household can.
- The names switch of ADR 0056 has no way in on a Hosted Household, which has no `manage`: Third Parties are always placeholders there.
- What reaches the agent's AI company goes there under the parent's own agreement with it; the hosted privacy notice (#1126) says what is sent and how to disconnect.

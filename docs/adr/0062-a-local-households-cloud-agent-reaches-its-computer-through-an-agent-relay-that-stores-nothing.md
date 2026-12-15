---
status: accepted
---

# A local Household's cloud agent reaches its computer through an Agent Relay that stores nothing

The Agent Connector on a family's own computer reads everything the Household has: Wilma, school Gmail, WhatsApp groups, MyClub, Eepos and eVaka (ADR 0055). Only agents on that same computer can use it. The hosted Agent Connector is reachable by cloud agents such as ChatGPT and Muse (ADR 0058), but a Hosted Household has no Gmail or WhatsApp (ADR 0029, ADR 0031). A parent who lives in a cloud agent and runs Parent Recap on their own computer gets neither. Muse took a custom remote MCP connector in a test on 2026-12-15, so the cloud agents we target can connect one (#1181).

So the gateway gets an Agent Relay. A local Household can turn it on with `manage`. Its computer then keeps one outbound connection to the gateway, and a cloud agent connects to the gateway's existing remote MCP address and OAuth sign-in. Each tool call is passed over that connection to the computer, answered there by the local Agent Connector, and passed back. The gateway stores nothing from the answers. Decided by Zhao on 2026-12-15, after Xi's assessment of 2026-12-14.

- **One remote address for both kinds of Household.** The gateway's service already runs each tool call for a Household through one interface (`run_as`). The Agent Relay is a second way to run that call: it forwards the same JSON-RPC to the Household's computer, not to a Linux user on the server. OAuth, grants and token lifetimes are those of ADR 0058.
- **The computer authenticates with its Gateway Key.** Every Household that sends its Brief through the gateway has one (ADR 0032). A Household whose AI is its own and that sends from its own Gmail (ADR 0034) has none. Turning the Agent Relay on asks the gateway for a send-only key the way ADR 0033 does, so every Household that uses the relay has a key, and the maintainers can revoke it in one place. The key opens the computer's connection and nothing else on the relay.
- **The sign-in code goes to the key's confirmed Recipients.** The key is already bound to the addresses that confirmed by email (ADR 0033). Those are the addresses the sign-in mails a code to. The computer registers nothing more. An address must belong to exactly one Household, hosted or local, or it gets no code, as today.
- **When the computer can't be reached, the answer only says so.** It says the computer is offline, when it was last connected, and that it answers again once the computer is on. The gateway keeps no copy of the latest Brief or of any message. A laptop that is closed is offline. That is the price of keeping the gateway free of WhatsApp and Gmail content.
- **The filter stays on the computer.** The answer is made by the local Agent Connector, so the AI filter for agents (ADR 0056), the names switch in `manage` and the local `refresh` rules (ADR 0055) apply unchanged. The gateway sees the answer in plain text, because TLS ends there. It never writes a message body or an answer to a log or to disk.
- **Off by default.** Turning it on sends WhatsApp and Gmail content through the maintainers' server while an agent asks. That is new processing (GDPR Art. 4(2)), so the parent chooses it, and the privacy notice says what passes through and that nothing is kept.

## Considered Options

- **The gateway keeps the latest Brief for when the computer is off.** Rejected: it would make the gateway store local Households' data for the first time, including what came from WhatsApp and Gmail, for an answer that is a day old anyway.
- **The family runs its own tunnel (such as Cloudflare Tunnel) and its own OAuth.** Rejected: a setup most parents can't do, an inbound address per family, and one sign-in implementation per computer to keep secure.
- **Gmail for Hosted Households instead.** Not chosen as the answer: cheaper, but it doesn't cover WhatsApp, and it moves more data onto the server, not less. It stays open as its own step (ADR 0031).
- **End-to-end encryption between the computer and the agent.** Not possible: the agent talks only to our HTTPS address.

## Consequences

- The local version needs a resident process, started at login on Mac and Windows, that holds the connection, reconnects after sleep and network drops, and runs the Agent Connector for each call. Today it runs once a day and exits.
- The gateway gets a long-lived connection endpoint, rate limits per key, and a check that a token's grant belongs to the Household whose computer answers. SECURITY.md and the privacy notice (#1126) say what passes through.
- Answers depend on the computer being on, awake and online. `list_sources` and the offline answer tell the agent which it is, so it doesn't invent a cause.
- Removing a Household, revoking its key or turning the relay off in `manage` closes the connection and revokes its grants.

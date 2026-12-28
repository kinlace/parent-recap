# Threat model

For agents deciding whether a change needs a defence. [SECURITY.md](../SECURITY.md) has every data flow and secret in full, for families and auditors; this file says which threats count. To report a vulnerability, see [Reporting a security problem](../SECURITY.md#reporting-a-security-problem).

## What there is to protect

- **Children's messages**: school, care and club news about the Kids and Third Parties, sometimes about health or special support. With the Briefs made from them, they are in [the archive on the family's computer](../SECURITY.md#what-stays-on-the-mac), or for a Hosted Household [on the server](../SECURITY.md#what-the-maintainers-hold-and-for-how-long).
- **The family's sign-ins**: the passwords, tokens and personal calendar links in [Where each secret lives](../SECURITY.md#where-each-secret-lives).
- **The family's computer**, on which updates [run code with nobody watching](../SECURITY.md#how-parent-recap-updates-itself).

## Who we defend against

- **An AI company learning more than the Brief needs**: [the AI filter](../README.md#what-the-ai-sees), on by default, stands before the evening Brief's model calls and what an agent is given.
- **Whoever writes a message** and tries to steer the model. Message text is [untrusted data](../app/src/family_brief/summarize.py), the model has [no tools](../SECURITY.md#summarizing), and [the program limits](adr/0064-in-google-mode-the-model-moves-or-cancels-an-event-parent-recap-added.md) what its reply can change.
- **A tampered release or package**: an update is checked against [a signature](../SECURITY.md#what-is-verified-and-what-runs), what an install fetches against [pinned checksums](../SECURITY.md#what-the-install-puts-on-the-computer).
- **Other people on the same Mac**, such as a Kid's own account: files are [owner-only](../SECURITY.md#what-stays-on-the-mac).
- **A website open in the family's browser**, reaching for [the setup page](../SECURITY.md#the-setup-page).
- **Strangers on the internet**: a mailed code stands before [an agent's access](../SECURITY.md#who-can-read-it) and before [a hosted sign-in is replaced](../SECURITY.md#how-data-flows-when-hosted), a confirmed address before [a send-only key's mail](adr/0033-a-send-only-gateway-key-is-issued-on-request-and-bound-to-confirmed-recipients.md).
- **One Hosted Household reading another's data**, and **a copy of the server's disk** giving away [secrets](../SECURITY.md#secrets-at-rest).

## Trust boundaries

- The family's own account on its computer is trusted. A chat with an AI is outside it, so [secrets are typed elsewhere](adr/0005-secrets-go-into-a-macos-dialog.md).
- The AI company the family chose gets what the AI filter lets through, under [the family's own account](../SECURITY.md#summarizing) or, through the gateway, the maintainers'.
- The gateway is trusted with Briefs [in passing](../SECURITY.md#the-maintainers-gateway), which it doesn't keep. It forwards [Agent Relay traffic](../SECURITY.md#the-agent-relay) encrypted, but is trusted to sign the agents' access tokens. It isn't trusted to [start an update](../SECURITY.md#what-it-never-does).
- The maintainers are trusted with [what a Hosted Household gives them](../SECURITY.md#the-hosted-version), a bigger step the family takes knowingly.
- GitHub is trusted for [the first install](../SECURITY.md#the-install-line), which checks no signature.

## What must never happen

- A secret is printed, logged, returned to a page, put [on a command line](adr/0007-the-setup-page-takes-secrets-in-its-own-fields.md) or [committed](adr/0015-the-gateways-deployment-config-is-public.md).
- The text of a [Held-back Message](adr/0013-the-ai-gets-placeholders-for-third-parties-and-nothing-of-sensitive-messages.md) reaches a model or an agent while the AI filter is on.
- A Run Report holds free text (an error message, a log line, a path), or a Problem Report goes out [without a parent's yes](adr/0048-a-familys-computer-sends-the-maintainers-a-run-report-after-each-evening-run.md) to that one.
- An update runs a download [before its signature verified](adr/0047-a-familys-computer-installs-each-new-release-by-itself-after-the-evening-brief.md).
- This public repository says [who holds a Gateway Key](adr/0015-the-gateways-deployment-config-is-public.md) or quotes [a Problem Report](../SECURITY.md#the-problem-report).

## What is not a threat here

Known and accepted. A ticket needs no defence against these unless it asks for one.

- A program run as the family's own user [on Windows](../SECURITY.md#on-windows) reading the secrets.
- The archive on the family's computer [holding everything](adr/0057-a-hosted-households-archive-is-kept-30-days-without-held-back-message-bodies.md), with no end date and only [the disk's own encryption](../SECURITY.md#what-stays-on-the-mac): it is the family's record.
- Root [on the running server](../SECURITY.md#secrets-at-rest) reading a Hosted Household's data.
- The gateway's address and config [being known](adr/0015-the-gateways-deployment-config-is-public.md). Its safety rests on its keys and config, not on being hidden.
- A false `release.json` on `stable`, which isn't signed: it can make a computer [skip or download a release](adr/0051-a-familys-computer-skips-a-release-that-changes-nothing-it-uses.md), never run an unsigned one.
- A name [the AI filter can't recognise](adr/0013-the-ai-gets-placeholders-for-third-parties-and-nothing-of-sensitive-messages.md), or a school and class, reaching the AI.
- WhatsApp [restricting an account](adr/0025-whatsapp-can-be-read-as-a-linked-device-built-on-baileys.md) for using a Linked Device.

## What needs no extra ceremony

- Change the gateway's config and runbook [in public](adr/0015-the-gateways-deployment-config-is-public.md), without a secret in them.
- Show a feature on an invented family, as [the demo Brief](../SECURITY.md#the-demo-brief) does.
- Land a maintainer's PR [once CI is green](../CONTRIBUTING.md#reviews), without a review.

## What always needs a maintainer

- [Release tags](adr/0045-the-server-deploys-each-new-release-by-itself-the-next-morning.md), which move `stable`, and the signing keys with [`release_signers`](../CONTRIBUTING.md#releasing).
- A change made by hand [on the server](adr/0036-the-server-is-deployed-by-release-tag-and-can-be-switched-back-whole.md), and a Gateway Key that [writes the Brief](adr/0033-a-send-only-gateway-key-is-issued-on-request-and-bound-to-confirmed-recipients.md), which the maintainers pay for.
- A new field in the [Run Report](adr/0048-a-familys-computer-sends-the-maintainers-a-run-report-after-each-evening-run.md): the gateway refuses it until the server changes too, and the ADR with it.

---
status: accepted
---

# Hosted sign-up is open to anyone through one public Invite Link, up to 25 Households

The hosted Agent Connector is listed in ChatGPT's app directory, so parents now find Parent Recap there, but only invited Households could be hosted (ADR 0029) and an Invite Link signed up one Household (ADR 0031): a parent who found us couldn't get in. We open sign-up to anyone through one public Invite Link that many Households can use, shown on parentrecap.com and on the hosted sign-in page. It stops taking sign-ups once 25 real Households are hosted, the server's capacity by the maintainers' estimate (ADR 0029), and the maintainers get one mail when the 20th signs up, so they can decide in time whether to grow the server, throttle or pause. Decided at the stand-up of 2026-12-11 (open, with an alert) and by Xi on 2026-12-12 (a public link, alert at 20, stop at 25).

## Considered Options

- **A waitlist with weekly batches of single-use links (#1176 as first proposed).** Rejected at the stand-up: a parent who finds us in a directory would wait days for a link, and the batches land on the maintainers by hand.
- **A sign-up page with no link at all.** Rejected: the public link reuses the sign-up service as it is, and its seat count is the stop, where a linkless page would need a new stop and new code.
- **An alert only, at 100 Households (the stand-up's first number).** Rejected: the server holds about 25 to 30 Households and OCI Email Delivery's 100 mails a day run out at about 65, so an alert at 100 comes after the limits are already hit.

## Consequences

- An Invite Link can now have seats (#864): the public one has as many as the cap leaves, single-use links work as before, and both count toward the 25. A full or closed public link shows a plain page saying so; a bad single-use code still gets the 404 that doesn't say which codes exist.
- The maintainers become the processor of children's school messages for families they never met. SECURITY.md, the hosted privacy notice (#1126) and the directory listings stop saying "invited families only".
- Anyone can type any address as a Recipient, so a stranger could have the daily Brief mailed to someone who never asked for it. Every sign-up already mails the maintainers, the Brief's footer says how to stop it, and the cap bounds it; a Recipient confirmation step comes if it is abused.
- The Demo Household is not counted toward 20 or 25; the deploy check Household is, as the one real Household the maintainers keep.

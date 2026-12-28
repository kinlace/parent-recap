---
status: accepted
---

# A Hosted Household replaces a Source sign-in itself, on a page confirmed by an email code

When a hosted family changes its Wilma, Eepos or eVaka password, its Brief stops reading that Source, and nobody can put it right: a Hosted Household has no `manage`, and a password must never reach the maintainers by email or chat. So the sign-up service gets one page for all three Sources (#1360). A parent types an address that gets the Household's Brief, then the 6-digit code mailed to it, as when connecting an agent (ADR 0058), picks a Source the Household already has, and types its sign-in. The service signs in with it at once, as at sign-up, and only a sign-in that works replaces the old one, encrypted (ADR 0061). The Brief's line about a failed sign-in links to the page. Decided by Xi on 2026-12-28.

Any Recipient may do it, not only the parent whose sign-in it was, and with another username too, such as the other parent's. Two things guard that. The new sign-in must show the same Kids as the old one, or nothing is saved. And every Recipient is mailed that the Source's sign-in was replaced and from which address, so a replacement nobody in the family expected is noticed.

## Considered Options

- **Signing up again.** What a family had to do before. Rejected: it makes a second Household, loses the archive, and takes a seat of the public Invite Link.
- **The maintainers replace the password.** Rejected: it would pass through them, by mail or on a call.
- **A link in the Brief that opens the page signed in.** Rejected: Briefs are forwarded, and whoever had one could replace the family's sign-ins. The link only opens the page; the code is still asked.
- **Only the parent who signed up, or only the same username.** Rejected: the server doesn't know which Recipient a sign-in belongs to, and a family whose other parent takes over would be stuck again.
- **Adding or removing a Source, a Kid or a Recipient on the page.** Left out: a change form is a bigger step, and what this mends is a family stuck for good.

## Consequences

- Whoever can read one Recipient's mailbox can replace a sign-in, though only with one that shows the same Kids. They see no message and no stored password.
- The page answers the same whether or not an address gets a Brief, and its codes have ADR 0058's limits: 10 minutes, 5 tries, 3 codes an hour for an address, within the confirmation mails' daily cap. Sign-ins tried on the page are limited too, so it can't be used to guess passwords or get a family's account locked.
- The sign-up service's user may run one more command as a Household. Like the others, it gives back no secret.
- A family whose Kids changed at the Source since sign-up, such as a sibling who started school, can't use the page and writes to the maintainers.

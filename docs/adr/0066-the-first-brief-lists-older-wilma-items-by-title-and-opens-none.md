---
status: accepted
---

# The first Brief lists older Wilma items by title and opens none

A family that signs up in the middle of a school year has weeks of Wilma behind it, and the first Brief looks back 72 hours. What may still matter from before that goes into one section of the first Brief, Recent Weeks (#1362). It is made from the titles, dates and senders Wilma's lists already gave that run: opening a message marks it as read, in the parent's name, for messages they may not have seen. The program picks the entries by rules, and a model call of its own translates the titles, beside the Brief's call. Zhao decided on 2026-12-23 that it is a section of the first Brief and that older messages aren't opened.

- **Once, by what was delivered.** The section is in a Brief made with a lookback of its own (`--lookback-hours`, as each way of setting up runs it) while no Brief has reached anyone in the Household. A first Brief shown again or not sent has it again. An evening run never does.
- **Hosted and local alike.** Both start with the same gap and run the same code. On a local setup only the setup parent gets the first Brief, so only they get the section.
- **It can't stop the Brief.** An error leaves the section out. A translation that fails, adds a number the title doesn't have, or isn't there 60 seconds after its call started leaves the title as Wilma has it.

## Considered Options

- **Opening the older messages.** Rejected: it would mark up to 30 messages per Kid as read. The section says that only titles were read, so something may be missing.
- **Reading older news in full**, which marks nothing, as #1362 first had it. Left out for now: tried on one family's archive, days taken from news bodies caused most of the false entries, and each body is one more Wilma call before the first Brief. News is picked and listed by title like messages.
- **Letting the Brief's own model call pick and write the entries.** Rejected: it would change the prompt of every evening's Brief for something shown once, and could make up a deadline.
- **A separate email or page.** Rejected: one more thing to read on the first day.

## Consequences

- A matter whose title gives neither a day nor a sign-up word is missed.
- A message whose title names a Kid is only said to be there, with its date and link; its title goes neither to the AI nor into the Brief.
- With fewer than three different matters that have a day to come or a sign-up, there is no section.
- The first Brief takes at most a minute longer than its own model call would, and usually no longer.

---
status: accepted
---

# The first Brief adds Recent Weeks once, from school news and message titles it never opens

A family's first Brief covers the last 72 hours, so after a quiet few days it has little to show, while things from the weeks before may still matter: a class to apply to, a parents' evening, a trip (#1362). So the first Brief after sign-up gets one small section, Recent Weeks, with what a parent may need to apply for, sign up to or book, and then what has a date still to come. It comes once, inside that Brief, not as a mail or page of its own.

It looks at the four weeks before those 72 hours, in Wilma only:

- **School news** is read in full, at most the 15 newest. A news item has no read state in Wilma.
- **Older messages are only listed, never opened**, because opening one marks it read. The section has a title in the reader's language, the date and the link, and says that the messages weren't opened. The deadline of a sign-up known from a title alone is always given as not known, even when the title has a date, which may be the event's.
- **A message that may be about one Kid** is given only as one, with its date and link. Its title goes neither to the AI nor into the Brief.

Wilma's list doesn't say whom a message went to; only opening it does. So the program decides from the title, and in doubt decides for one Kid: a title counts as sent widely only when it has a word such a message has (a weekly letter, a parents' evening, a sign-up), and no Kid's name, reply prefix, sensitive word (ADR 0013) or word of a message about one pupil. A class alone isn't enough, as in "Huomautus 3B".

One model call of its own picks the entries, through the AI filter with the run's placeholders. The program checks that each cites an item it was given (ADR 0001), drops past dates and events without one, takes the Kid, the date sent and the link from the item, and leaves out the section when fewer than three entries remain. The section never says whether something was answered, since nobody knows.

"The first Brief" is the one the hosted sign-up sends (`run --first-brief`) and the one the setup page makes (`run --preview`), as long as no Brief has reached anyone. An evening run never has the section.

## Considered Options

- **A mail or page of its own.** Rejected in the issue: one more thing to open, and one more place to keep.
- **Look further back with the ordinary Brief (`--lookback-hours`).** Rejected: it opens every message, and tells weeks of old news as if it were tonight's.
- **Open the messages to see whom they went to.** Rejected: it marks them read, so a parent can no longer tell in Wilma what they have read.
- **Let the model judge whether a title is about one Kid.** Rejected: the title would already have gone to it.
- **Hide only the titles that look personal.** Rejected: a title such as "Leikkaus" or "Maanantai" gives nothing away to a rule, and showing it is the mistake that can't be taken back. A wide message taken for a personal one costs one tap.
- **Put the older items in the Brief's own model call.** Rejected: the Brief would mix them with tonight's, and a failure would take the Brief with it.

## Consequences

- The word list is a heuristic, in Finnish, Swedish and English. A message to many with a plain title shows as one that may be about one Kid, and its sign-up isn't counted. A personal message whose title has a wide word and none of the others would show its title and send it to the AI.
- It was tried on made-up titles only. A maker tries it on a real Household's ordinary term weeks before a release.
- A first Brief costs one more model call and a few more Wilma requests, held to short time limits, because setup and sign-up give the whole Brief 15 minutes: the section isn't started after 4 minutes, nor its model asked after 8. Whatever fails there leaves the Brief without the section, and once that Brief has reached someone it isn't tried again.
- On a Mac or PC the setup page sends its Brief to the setup parent only, so the other Recipients don't get the section. In the hosted version every Recipient does.
- It isn't archived, so later Briefs, the Week Ahead and the Agent Connector don't know of it, and an event in it may be told again when a message brings it up.
- Exams aren't repeated in it: the first Brief already has those of the next four weeks (ADR 0040).

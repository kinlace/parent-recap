---
status: accepted
---

# In google mode the model moves or cancels an event Parent Recap added

A teacher says on Monday that Friday's trip leaves at 8.30, and the Brief adds an event at 8:30. On Wednesday the teacher moves it to 9.00: the Brief says so and adds an event at 9:00, and the 8:30 one stays, so the calendar shows the trip twice (#1286). A cancelled event stays too. Every event the model finds is known by its Source, Message, start and Kid (`calendar.event_hash`), so a moved one is a new event, and the model had no way to say it replaces another. Only a Wilma exam, which keeps its id, is moved (ADR 0040).

In `google` mode the model already sees the calendar's next 7 days, and a conflict Notice cites an event by its id there. The snapshot now marks each event Parent Recap added (`added_by_parent_recap`), and on a night it has one, the prompt says how to change it: a `calendar_events` entry gets `"replaces": "<id>"` for an event it moves, and a top-level `cancelled_calendar_events: [{id, refs}]` lists those it cancels. The program keeps only an id of an event in tonight's snapshot that Parent Recap added (its `family_brief` property), each once, a move before a cancellation, and a cancellation only when it cites one of tonight's Messages (`citations.resolve`). It then patches that event to the new one (title, times, place, description and its properties, so its hash is the new one and a rerun doesn't write it again; attendees stay) instead of inserting, and deletes a cancelled one. An event it didn't add is never touched: a change to it stays a Notice, as before. A move that can't be made (the event is gone) is added as a new event; a removal that fails leaves the event.

A change is held to more (#1316). The snapshot gives each event Parent Recap added its Kid, and a move is kept only for the same Kid and to a day at most 14 days from the old one; a cancellation names its Kid too, which must be the event's, and is kept only for an event at most 14 days from the Message that cancels it, at most 3 a night. Any other is dropped and the old event left: a move is added as a new event. The description Parent Recap writes is kept as a hash among the event's properties, so a move writes the new description only over the one it wrote, and keeps one a parent changed (such as "bring 20 € cash"), and a cancellation leaves an event whose description a parent changed. An event written before the hash was kept counts as changed. A move empties the event's exam uid (ADR 0040), so the exam path never finds it again.

The Brief lists a moved event among the new calendar events, at its new time, as it lists a moved exam. A removal isn't listed: the model's Notice says the event is cancelled, and the prompt asks it not to say the calendar still has it.

## Considered Options

- **An Action Item to fix the calendar entry.** Rejected: it hands the parents a chore the program can do, and adds a to-do every time a time changes.
- **Matching the moved event by title and Kid, without the model.** Rejected: the model words a title differently from night to night, and two events on one day would be mixed up.
- **Never write a description on a move (time, title and place only).** Rejected: an old description such as "the bus leaves at 8.30" would stay on the event moved to 9.00. The hash lets the program tell the description it wrote from the parent's.
- **The `.ics` too.** Not now: in `ics` mode the model sees no calendar, and nothing tells which earlier attachment a parent imported, so it has no id to cite. The Brief still says what changed.

## Consequences

- A message can, through the model, move or remove an event Parent Recap added, never another one. A message that tries to steer the model is reported, as before (ADR 0013); at worst it moves or removes an event Parent Recap wrote, Google's help says a deleted event "stays in that calendar's trash for 30 days" ([Delete an event](https://support.google.com/calendar/answer/37113?hl=en&co=GENIE.Platform%3DDesktop)); it doesn't say whether that holds for an event deleted through the API, as here.
- Only events Parent Recap added in the next 28 days can be moved or cancelled; one further off is added again, as before. The snapshot has every event of the next `google_calendar.lookahead_days_context` days (7 by default) and, since #1285, after them the events Parent Recap added up to 28 days ahead (no other event), so one a later message announces again within four weeks is seen and not added twice. Skipping a repeat in `create_events` by Kid, day and a similar title was turned down for the reason above.
- On a night a change of an event Parent Recap added isn't made (a guard above drops it, a parent changed its description, Google fails and the events go out as `.ics`, a move or removal fails), the old event stays, and the Brief says, under its calendar notes, that it may still be in the calendar as it was, with its title and time. A change the program drops for any other reason (an id that isn't one of Parent Recap's) is told only by the model's Notice, as before.
- A change of an event more than two weeks off, or the fourth cancellation of a night, is left for the parents to make: one misleading message can remove at most three events, never all of four weeks'.
- A moved event already written at its new time (by a night before this, or one that didn't say it replaces the old one) is skipped as written, and the old one stays.
- The prompt of an `ics` night, and of a `google` night with no event Parent Recap added in the next days, is as it was.

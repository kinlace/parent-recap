# The hosted Agent Connector's tools

A reference for app directory reviewers (OpenAI's ChatGPT app directory, Meta's Muse connector directory). It says what each tool of the hosted Agent Connector takes and returns. For the architecture, see the "The hosted Agent Connector" section of [ops/gateway/README.md](../ops/gateway/README.md#the-hosted-agent-connector); for what is kept and who can read it, [SECURITY.md](../SECURITY.md). The design is in ADRs [0056](adr/0056-the-agent-connector-shows-a-households-own-kids-by-name-and-third-parties-as-readable-placeholders.md), [0057](adr/0057-a-hosted-households-archive-is-kept-30-days-without-held-back-message-bodies.md) and [0058](adr/0058-a-hosted-households-agent-connects-through-oauth-with-an-email-code-and-reads-the-archive-only.md).

## What it is

Parent Recap reads a family's school and club news (Wilma, school email, WhatsApp class groups, MyClub and others) and sends the parents an evening Brief. The hosted Agent Connector lets a parent ask their own AI agent about that news.

- **Server:** a remote MCP server at `https://gateway.parentrecap.com/mcp`. It takes a POST with one JSON-RPC message and answers with JSON. `GET /mcp` answers 405.
- **Read-only.** Every tool but `refresh` only reads the family's archive: the Briefs and messages of the last 30 days. `refresh` reads Wilma again, at most once every 15 minutes per family (ADR 0060). No tool calls a model or sends anything, and none writes anything but a count of calls per tool and day and, for `refresh`, when it last read. Each tool says so with the annotations `readOnlyHint: true`, `destructiveHint: false` and `openWorldHint: false`; `refresh`, which reaches Wilma itself, has `openWorldHint: true`.
- **Sign-in:** OAuth 2.1 (authorization code with PKCE S256, Dynamic Client Registration, or ChatGPT's Client ID Metadata Document). A parent types the address their Brief goes to, gets a 6-digit code by email, and approves a consent page. An agent only ever reads the archive of the one family it was connected for.
- **For reviewers:** the Demo Household, a made-up family with two Kids and no real data. Its sign-in asks for a password instead of an email code. The address and password are in the app's submission, never in this repo.

## The tools

A Hosted Household's server has five tools. Its `refresh` reads Wilma only; the local version of the Agent Connector, which runs on a family's own computer, has the same five tools, and its `refresh` reads school email, WhatsApp, MyClub and Eepos instead.

All tools return the result as JSON text in `content` and as `structuredContent`. Every result has `as_of` (when the data was collected: by the last evening run, or by `refresh` just now; or null) and `notes` (plain-English hints to the agent). Every date with a time of day in a result, `as_of` among them, is in the family's time zone with its offset, such as `+02:00` in Finland's winter.

| Tool              | Use it for                                                      | Arguments                                    |
| ----------------- | --------------------------------------------------------------- | -------------------------------------------- |
| `list_sources`    | What is read, and how fresh it is                               | none                                         |
| `recent_messages` | Messages of the last days                                       | `days` (1 to 30, default 3), `source`, `kid` |
| `brief`           | The evening Brief, the latest or one date                       | `date` (`YYYY-MM-DD`)                        |
| `refresh`         | Wilma's news since the last evening run, read now               | `source` (only `Wilma`)                      |
| `upcoming`        | Events, exams, homework, changed school hours and to-dos coming | `days` (1 to 31, default 7), `kid`           |

The examples below are trimmed and use made-up data in the style of the Demo Household's fixture.

### `list_sources`

The Sources Parent Recap reads for this family, when each was last read, and whether it can be read again now. On the hosted server `refreshable` is true for Wilma only, and a note says it can be read again at most every 15 minutes. Its description asks the agent to call it before telling a parent a Source is missing or needs connecting.

The hosted server reads Wilma, MyClub, Eepos and eVaka only. WhatsApp, calendar links and Gmail are read only by Parent Recap on a family's own computer (ADR 0029), so a note, and the server's instructions, tell the agent there is nothing to connect for them and not to suggest connecting them.

No arguments.

Result fields: `as_of`; `sources`, a list of `source` (id), `name` (label), `last_read` and `refreshable`, plus `not_read_because` when a Source is set up but isn't read; `notes`. Before the first evening run it also gives `no_data_yet: true` and `first_brief_at`.

```json
{ "name": "list_sources", "arguments": {} }
```

```json
{
  "as_of": "2026-12-09T21:00:00+02:00",
  "sources": [
    {
      "source": "wilma",
      "name": "Wilma",
      "last_read": "2026-12-09T21:00:00+02:00",
      "refreshable": true
    },
    {
      "source": "myclub",
      "name": "MyClub",
      "last_read": "2026-12-09T21:00:00+02:00",
      "refreshable": false
    }
  ],
  "notes": [
    "Wilma can be read again with refresh when the parent asks for fresh news, at most every 15 minutes; MyClub, Eepos and eVaka are only as new as their last_read time, from the last evening run.",
    "This hosted version reads Wilma, MyClub, Eepos and eVaka only; WhatsApp, Calendar links and Gmail are read only by Parent Recap on a family's own computer, so there is nothing to connect here: say so, and don't suggest connecting them."
  ]
}
```

### `recent_messages`

The archived messages of the last `days` days, newest first.

| Argument | Type    | Default | Limits                                                                                      |
| -------- | ------- | ------- | ------------------------------------------------------------------------------------------- |
| `days`   | integer | 3       | 1 to 30 (the archive keeps 30 days). Counts today.                                          |
| `source` | string  | all     | One Source by name, such as `Wilma`.                                                        |
| `kid`    | string  | all     | One Kid by name. Messages about no one Kid, such as a notice to the whole school, are kept. |

Result fields:

- `messages`: each has `ref` (a stable id such as `m-3f9a1c7d2b10`, the same in every result), `source`, `kid` (a name, or null), `date` (local time with its offset, to the minute), `sender`, `chat`, `subject` and `text`.
- `days`, `as_of`.
- `held_back`: Held-back Messages are only counted, per Source, with where the parent can read them. Their text is never in a result.
- `missing_days`: days inside the range for which the archive has no evening.

```json
{ "name": "recent_messages", "arguments": { "days": 5, "kid": "Leo" } }
```

```json
{
  "as_of": "2026-12-09T21:00:00+02:00",
  "days": 5,
  "messages": [
    {
      "ref": "m-3f9a1c7d2b10",
      "source": "Wilma",
      "kid": "Leo",
      "date": "2026-12-08T15:40+02:00",
      "sender": "teacher A",
      "chat": "Messages",
      "subject": "Spelling test next week",
      "text": "Hello 1C families, we have a short spelling test on Mon 14 Dec. The words are on page 32 of the workbook."
    }
  ],
  "held_back": [
    {
      "source": "Wilma",
      "count": 1,
      "where": "Read them in Wilma itself, or in the evening Brief, which lists them."
    }
  ],
  "missing_days": [],
  "notes": [
    "Some messages were held back because they look sensitive (health, special support, bullying, child welfare); they are counted in held_back with where to read them.",
    "Other people are shown as placeholders such as \"classmate A\" or \"teacher B\", the same person with the same placeholder throughout this result. Phone numbers, email addresses and links are shown as [phone 1], [email 1] and [link 1]."
  ]
}
```

### `brief`

The evening Brief as Parent Recap sent it to the parents, as text. The latest by default.

| Argument | Type                 | Default | Limits                                                      |
| -------- | -------------------- | ------- | ----------------------------------------------------------- |
| `date`   | string, `YYYY-MM-DD` | latest  | A day the archive has a Brief for, within the last 30 days. |

Result fields: `date`, `as_of`, `text` (the Brief), `held_back` (counted, as above) and `notes`. When there is no Brief yet, `date` and `text` are null and `notes` says the evening run hasn't run. For a date with no Brief the call fails and lists the dates that have one (see Errors).

```json
{ "name": "brief", "arguments": { "date": "2026-12-09" } }
```

```json
{
  "date": "2026-12-09",
  "as_of": "2026-12-09T21:00:00+02:00",
  "text": "Parent Recap, Wed 9 Dec\n\nLeo has a spelling test on Mon 14 Dec; the words are on page 32 of the workbook.\n\n...",
  "held_back": [],
  "notes": [
    "Other people are shown as placeholders such as \"classmate A\" or \"teacher B\", ..."
  ]
}
```

### `refresh`

Reads Wilma again now (ADR 0060) and gives what came since the last evening run: the new messages and notices, newest first, through the same privacy filter, and the coming exams Wilma gives now. MyClub, Eepos and eVaka are read only by the evening run; `not_refreshed` says so for each, with when it was last read. Naming one of them as `source` fails with that sentence.

It reads Wilma at most once every 15 minutes per family. A `refresh` sooner reads nothing, answers with empty `messages` and says in `not_refreshed` when Wilma was last read and when it can be read again. A read that fails (a refused sign-in, Wilma out of reach) says why in one line there, and counts toward the 15 minutes too. A message `refresh` saw is still new to that evening's run, so it still reaches the Brief. In the Demo Household, which reads no Source, `refresh` reads nothing and a note says so.

| Argument | Type   | Default | Limits                                    |
| -------- | ------ | ------- | ----------------------------------------- |
| `source` | string | Wilma   | Only `Wilma` is read again on the server. |

Result fields: `as_of` (now), `since` (the last evening run), `refreshed` (the Sources read now), `messages` (as in `recent_messages`), `events`, `held_back`, `not_refreshed` (a list of `source` and `why`), `next_refresh_at` (when Wilma can be read again, or null), `notes`.

```json
{ "name": "refresh", "arguments": {} }
```

```json
{
  "as_of": "2026-12-10T14:20:03+02:00",
  "since": "2026-12-09T21:00:00+02:00",
  "refreshed": ["Wilma"],
  "messages": [
    {
      "ref": "m-0c41e9b7a2d3",
      "source": "Wilma",
      "kid": "Emma",
      "date": "2026-12-10T13:55+02:00",
      "sender": "teacher A",
      "chat": "Messages",
      "subject": "Swimming tomorrow",
      "text": "Remember swimming gear tomorrow."
    }
  ],
  "events": [],
  "held_back": [],
  "not_refreshed": [
    {
      "source": "MyClub",
      "why": "MyClub can't be read again now: this hosted version reads only Wilma again on request, and MyClub only in the evening run. What it had is as of the last evening run that read it, 2026-12-09 21:00; recent_messages gives it."
    }
  ],
  "next_refresh_at": "2026-12-10T14:35:03+02:00",
  "notes": [
    "The messages are those that came since the last evening run (2026-12-09T21:00:00+02:00); recent_messages has the earlier ones. The events are the coming exams Wilma gives now, whether or not a Brief listed them."
  ]
}
```

### `upcoming`

What is coming up per Kid from today through the next `days` days, counting today: events, exams, homework, days with changed school hours and to-dos with a due date. It is gathered from the archive alone, as the Sunday Week Ahead gathers it (ADR 0053), on local and Hosted Households alike.

Homework is what the evening run read from Wilma. Wilma gives homework only the date of the lesson it was given in, so its `date` is the due date an evening Brief's to-do for it gave, or else the date ("15.10.") or Finnish weekday ("torstaiksi") its text names, or else the school day after that lesson. That to-do isn't listed beside it.

| Argument | Type    | Default | Limits                                                |
| -------- | ------- | ------- | ----------------------------------------------------- |
| `days`   | integer | 7       | 1 to 31. Counts today.                                |
| `kid`    | string  | all     | One Kid by name. Items for the whole family are kept. |

Result fields: `from`, `to`, `days`, `as_of`, `kids` (a list of `kid`, a name or null for the whole family, and `items`), `held_back`, `missing_days`, `notes`. Each item has `ref`, `kind` (`event`, `exam`, `homework`, `school_hours` or `due`), `date`, `time` (when it has one), `source`, `text` and sometimes `detail`; a homework item also has `subject` and `given`, the date of its lesson. Items are by date, and an item's `ref` matches the message it came from in `recent_messages`.

```json
{ "name": "upcoming", "arguments": { "days": 7 } }
```

```json
{
  "as_of": "2026-12-09T21:00:00+02:00",
  "days": 7,
  "from": "2026-12-10",
  "to": "2026-12-16",
  "kids": [
    {
      "kid": "Leo",
      "items": [
        {
          "ref": "m-81d0c4aa5e92",
          "kind": "exam",
          "date": "2026-12-14",
          "source": "Wilma",
          "text": "Exam: English – Spelling test",
          "detail": "Spelling, words of chapter 4"
        },
        {
          "ref": "m-3f9a61c0b274",
          "kind": "homework",
          "date": "2026-12-11",
          "given": "2026-12-10",
          "source": "Wilma",
          "subject": "Matematiikka",
          "text": "Tehtävät 5–7"
        },
        {
          "ref": "m-5be7720f09c3",
          "kind": "event",
          "date": "2026-12-11",
          "time": "17:30",
          "source": "MyClub",
          "text": "Football practice (U8)"
        }
      ]
    }
  ],
  "held_back": [],
  "missing_days": [],
  "notes": [
    "Each Kid's items are by date. An item with kid null is about the whole family or no one Kid. ..."
  ]
}
```

## The privacy filter

Every result passes through the AI filter for agents (ADR 0056) before it leaves the server.

- **The family's own Kids** appear by the names the Brief calls them, such as Emma and Leo, so the parent's questions make sense.
- **Third parties** (classmates, other parents, teachers, coaches) become role placeholders, such as `classmate A`, `parent B` or `teacher C`. The same person has the same placeholder within one result, and the letters start again with the next result.
- **Phone numbers, email addresses and links** become `[phone 1]`, `[email 1]` and `[link 1]`.
- **Held-back Messages**, the ones that look sensitive (health, special support, bullying, child welfare), are only counted per Source. A Hosted Household's archive keeps only their sender, subject, time and link, never their text (ADR 0057).

## Errors

A tool the agent can correct fails as a normal result with `isError: true` and a sentence in `content`. HTTP 200.

| What happened                                      | What the agent sees                                                                                                                                                                                                                     |
| -------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| No data yet (no evening run yet)                   | Not an error. `list_sources` gives `no_data_yet: true`, `first_brief_at` and a note. `brief` gives null `date` and `text` and a note. `recent_messages` and `upcoming` give empty lists and a note that the archive has no evening yet. |
| Bad `days`                                         | `days must be a whole number from 1 to 31.` For `recent_messages` on a hosted server past 30: `This family's archive keeps the last 30 days only, so days can be at most 30. It has evenings from 2026-11-11 to 2026-12-10.`            |
| Unknown `kid` or `source`                          | `No Kid is called 'Max'. The Kids are: Emma, Leo.` and `No Source is called 'X'. The Sources are: ...`                                                                                                                                  |
| Bad or unknown `date`                              | `date must be a day as YYYY-MM-DD, such as 2026-12-09, the latest Brief's.` or `There is no Brief for 2026-10-01: ... The archive has Briefs for 2026-12-09, 2026-12-08, ...`                                                           |
| Unknown tool                                       | `No tool is called 'x'.`                                                                                                                                                                                                                |
| Unexpected failure                                 | `Parent Recap couldn't answer this; try again later.`                                                                                                                                                                                   |
| Call ran past its time                             | The call is stopped and the agent told: `Parent Recap didn't answer within 30 seconds; try again, or ask for less, such as fewer days.` A call may run 30 seconds, a `refresh` 90.                                                      |
| Not signed in, or the grant expired or was revoked | HTTP 401 with `WWW-Authenticate: Bearer resource_metadata="https://gateway.parentrecap.com/.well-known/oauth-protected-resource"`. The agent connects again with a new code.                                                            |
| Over a limit                                       | HTTP 429 with a `Retry-After` header and a JSON-RPC error (code -32000) with a short reason, such as `This connection has asked 60 times this hour, the most it may; try again later.`                                                  |
| Malformed JSON-RPC                                 | HTTP 400 with a JSON-RPC error. An unknown method is a JSON-RPC error -32601.                                                                                                                                                           |

## Limits

- Per connection: 60 calls an hour and 500 in 24 hours, then 429.
- One call at a time per Household: another waits up to 5 seconds, then gets 429.
- At most 4 calls at once on the whole server: a fifth waits up to 5 seconds, then gets 429.
- 30 seconds a call, 90 for `refresh`, then it is stopped.
- `refresh` reads Wilma at most once every 15 minutes per family; one sooner reads nothing.
- Per IP address an hour: 30 requests to the sign-in pages, 1000 to the token endpoint and 10 client registrations. The addresses are counted in memory under a hash that changes at each start, so none is stored.

An access token lasts an hour. A refresh token is rotated on each use and lasts at most 30 days from the sign-in, so a connection ends after at most 30 days.

## What is kept

- **The archive** a tool reads is kept 30 days, then deleted (ADR 0057). Held-back Messages are kept only as sender, subject, time and link.
- **A connection** (a grant) is kept with the Household's label, the agent's name, the confirming address and its times. Tokens are kept as hashes only. The parent can disconnect it with the link in the connection mail, and the maintainers can revoke it.
- **Requests:** the service logs only a call that failed or ran out of time, with the Household's label, and each connection made or ended. Never a token, an address, a tool's arguments or an answer, so nothing a parent asked or was told is logged. Parent Recap counts only how often each tool was called per day, never what was asked.

The full list, with backups and the people who can read each part, is in [SECURITY.md](../SECURITY.md).

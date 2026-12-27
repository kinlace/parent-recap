# Submitting the hosted Agent Connector to Claude's connectors directory

Parent Recap's hosted Agent Connector (`https://gateway.parentrecap.com/mcp`) can be listed in Anthropic's connectors directory, so a parent finds it in Claude (web, Desktop, mobile, Claude Code and Cowork) instead of adding it by URL. Tracked in #1197.

- **Who submits:** Xi Xiao, from his own paid Claude account (Pro, Max, Ultra, Team or Enterprise; free accounts can't submit). On a Team or Enterprise plan he must be the organization's Owner. The listing belongs to the organization it is submitted from, so submit from the account that should own it long term.
- **Where:** [claude.ai/directory/manage](https://claude.ai/directory/manage) → **Submit new** → **MCP connector**.
- **Time:** about 10 minutes once the test in step 0 is done. Progress saves in the browser between steps.
- **Never in the portal or this repo:** the Demo Household's password. Anthropic's portal says not to put credentials in it; a reviewer asks for test access by email if needed.

Sources read on 2026-12-12: claude.com/docs/connectors/building/submission, …/review-criteria, …/testing, …/authentication, claude.com/docs/connectors/directory, claude.com/docs/directory/publish, and the [Anthropic Software Directory Policy](https://support.claude.com/en/articles/13145358-anthropic-software-directory-policy).

## 0. Before opening the portal: test it in Claude

The **Test & launch** step asks you to confirm you ran every tool yourself. Do it on the Demo Household:

1. claude.ai → Settings → Connectors → **Add custom connector**. Name `Parent Recap`, URL `https://gateway.parentrecap.com/mcp`. Leave the OAuth client ID and secret empty.
2. Click **Connect**. Parent Recap's sign-in page opens. Type `demo@parentrecap.com`, then the password (ask Zhao or Xi, sent privately), then **Allow** on the consent page.
3. Open the connector's page: under **Tool permissions** there are seven tools, all listed as read-only: `list_sources`, `recent_messages`, `brief`, `refresh`, `upcoming`, `school_record`, `open`.
4. In a new chat, turn the connector on (**+ → Connectors**) and ask the seven example prompts in section 4 below. Each should call the tool named there and answer from the Demo Household's data. `refresh` reads nothing for the Demo Household and says so.

Until #1256 ships, the Demo Household gets only five tools: no `school_record` and no `open`, so prompts 6 and 7 can't run there and a reviewer on the Demo Household can't try them. Submit after #1256, or run those two on a real hosted Household and tell Zhao before submitting.

If sign-in fails with "the agent's return address isn't one it registered", tell Zhao: that is a server problem to fix before submitting.

## 1. Connection

- **Server URL:** `https://gateway.parentrecap.com/mcp`
- **Users connect to different URLs:** leave unticked (one URL for everyone).

## 2. Tools

Nothing to type. The portal reads the tools from the server. Expect seven, all under read-only, none flagged. The four that answer from the archive have `openWorldHint` false; `refresh`, `school_record` and `open` read Wilma when asked (ADRs 0060 and 0063), so theirs is true:

| Tool              | Title                                                                | Annotations                                                   |
| ----------------- | -------------------------------------------------------------------- | ------------------------------------------------------------- |
| `list_sources`    | Which school services Parent Recap reads, and how up to date         | readOnlyHint true, destructiveHint false, openWorldHint false |
| `recent_messages` | Recent messages from Wilma, the school, daycare and clubs            | same                                                          |
| `brief`           | The evening Brief: the day's school news and to-dos                  | same                                                          |
| `refresh`         | Read Wilma again now                                                 | readOnlyHint true, destructiveHint false, openWorldHint true  |
| `upcoming`        | Coming up for the kids: exams, trips, things to bring, days off      | readOnlyHint true, destructiveHint false, openWorldHint false |
| `school_record`   | Grades, gradebook, lesson notes and printouts from Wilma, read now   | readOnlyHint true, destructiveHint false, openWorldHint true  |
| `open`            | Open a whole Wilma message or news item, an attachment or a printout | same                                                          |

If any tool is flagged for a missing title or annotation, stop and tell Zhao.

## 3. Listing

**Server name** (100 max):

```
Parent Recap
```

**One-liner** (200 max):

```
Ask Claude about your kids' school and club news in Finland: exams, trips, things to bring and the evening Brief, from Wilma, eVaka, Eepos and MyClub. Read-only.
```

**Description** (2,000 max):

```
For parents in Finland whose school, daycare and club news is spread across Wilma, eVaka, Eepos, MyClub and other services. Parent Recap reads them each evening, sends the family a short evening Brief, and keeps the last 30 days. Connect it to Claude and ask in your own words, in English, Finnish or another language: what exams are coming up, what tonight's Brief said, what Wilma has sent about one child this week, what to pack for tomorrow, or what needs a reply before Friday.

It only reads. It has no tool that sends messages, replies to teachers or signs anything. Most answers come from the archive of the family's last evening run; grades, lesson notes, whole notices and their attachments are read from Wilma when you ask. Each answer says when its data was collected.

Before anything reaches Claude, other people's names become placeholders such as "teacher A" or "classmate B", and messages that look sensitive (health, special support, bullying, child welfare) are kept out and only counted, with where to read them.

Parent Recap is for parents and guardians, not children. A parent connects it with a code mailed to an address that receives the family's Brief, and can disconnect it at any time.

The connected version is for families signed up to Parent Recap's hosted service, which any family in Finland can join at parentrecap.com while there's room.
```

**Categories** (1 to 5): pick the nearest the portal offers to **Education** and **Productivity**. If there is a family or lifestyle category, add it.

**Documentation URL:**

```
https://github.com/kinlace/parent-recap/blob/main/docs/agent-connector-tools.md
```

**Privacy policy URL:**

```
https://parentrecap.com/privacy/
```

**Support contact:**

```
hello@parentrecap.com
```

**Icon:** upload `directory/chatgpt/parent-recap/assets/logo.png` (512×512 PNG).

**URL slug** (permanent once published):

```
parent-recap
```

## 4. Use cases

**Primary use cases:**

```
1. "What exams do my kids have in the next two weeks?" Claude calls upcoming and lists each exam per child with its date and what it covers.
2. "What did yesterday's Parent Recap Brief say?" Claude calls brief and summarises that evening's items per child, and says if a message was held back as sensitive and where to read it.
3. "Has Wilma sent anything about the younger one this week?" Claude calls recent_messages for Wilma and the last 7 days and lists those messages with dates. Teachers and classmates appear only as placeholders.
4. "What do I need to prepare or reply to before Friday?" Claude calls upcoming, and may call recent_messages for detail, and returns a short to-do list with due dates per child.
5. "Which services does Parent Recap read for us, and how up to date is it?" Claude calls list_sources and names each source with when it was last read.
6. "What grades has the older one got in the last two weeks?" Claude calls school_record, which reads Wilma now, and lists each graded exam with its subject, date and grade.
7. "Show me the Wilma notice about the outdoor day in full and tell me what its attachment says." Claude calls recent_messages to find the notice, then open with its ref and with its attachment's ref, and summarises both.
```

**What users need before they can connect:**

```
A Parent Recap hosted household. Any family in Finland can sign up while there's room: a family sets it up at parentrecap.com with their own Wilma, eVaka, Eepos or MyClub login, and from then on Parent Recap reads those each evening. To connect Claude, the parent signs in with a 6-digit code mailed to an address that receives the family's Brief, then approves the consent page. No Claude plan beyond what connectors already need.
```

**Reads or writes data:** **Reads data only.**

## 5. Company

- **Company name:** `VigorMinds Oy`
- **Website:** `https://parentrecap.com/`
- **Primary contact for review updates:** Xi Xiao, `hello@parentrecap.com`

## 6. Authentication

- **Authentication requirement:** **Always required.**
- **Authentication methods:** **OAuth sign-in**, with Claude registering itself (Client ID Metadata Document or Dynamic Client Registration; the server advertises both). Do **not** choose Anthropic-held client credentials and do not enter a client ID or secret: the server has public clients only.

For reference, what the server already does: OAuth 2.1 with PKCE (S256 only); `401` with `WWW-Authenticate: Bearer resource_metadata="https://gateway.parentrecap.com/.well-known/oauth-protected-resource"`; authorization server metadata at `https://gateway.parentrecap.com/.well-known/oauth-authorization-server` with `client_id_metadata_document_supported: true` and `token_endpoint_auth_methods_supported: ["none"]`; one scope, `read`; access tokens last an hour, refresh tokens rotate on each use, and a connection lasts 30 days before the parent signs in again.

## 7. Data handling

- **Whose API:** **Our own.** `gateway.parentrecap.com` is Parent Recap's own server. `list_sources`, `recent_messages`, `brief` and `upcoming` read only Parent Recap's own archive of the family's evening runs. `refresh`, `school_record` and `open` read the family's own Wilma when Claude asks, on the session the family's evening run already uses, within per-family limits (at most one sign-in every 15 minutes); Claude never talks to Wilma itself.
- **Personal health data:** **No.** Messages, lesson notes, gradebook rows and files that look like health, special support, bullying or child welfare are held back by a filter and only counted; their text is never returned.
- **Sponsored content:** **No.**

## 8. Test & launch

Confirm only after step 0 above worked: every tool was run as a custom connector in Claude. Put no credentials here.

## 9. Compliance

Seven acknowledgments: directory guidelines, first-party API usage, financial transactions, AI media generation, prompt injection, conversation data collection, public documentation. Read each and tick it yourself. The facts behind them: Parent Recap moves no money, generates no images, audio or video, its tool descriptions say what the tool does and never tell Claude how to behave, it keeps only a count of which tool was called and when it last read Wilma (never the arguments or the conversation), and its tool reference is public at the documentation URL above.

## 10. Review and submit

Fix any quality warning the portal shows (it shares them with the reviewers), then submit. Status and reviewer feedback appear at [claude.ai/directory/manage](https://claude.ai/directory/manage). Escalations: `mcp-review@anthropic.com`. Note the outcome on #1197.

## If a reviewer asks for test access

Every submission is scanned automatically and listed as a Community connector by default. If Anthropic escalates it to Verified review, a reviewer emails for test access. Reply with this, and send the password in a separate message (ask Zhao or Xi, sent privately):

```
Test account: demo@parentrecap.com (the Demo Household). It is a made-up family with two children and sample data from Wilma and MyClub. Its data rolls forward every night at 00:05 Helsinki time, so dates move but there are always the last week's evenings and the next week's exams, events and to-dos.

Steps:
1. Add https://gateway.parentrecap.com/mcp as a custom connector, or connect Parent Recap from the directory.
2. Click Connect. On Parent Recap's sign-in page type demo@parentrecap.com, then the password I sent separately. The Demo Household signs in with a password instead of the mailed code real families get, so no inbox is needed.
3. Approve the consent page.
4. Ask:
   - What exams do my kids have in the next two weeks? (upcoming)
   - What did yesterday's Parent Recap Brief say? (brief)
   - Has Wilma sent anything about the younger one this week? (recent_messages)
   - What do I need to prepare or reply to before Friday? (upcoming, recent_messages)
   - Which services does Parent Recap read for us, and how up to date is it? (list_sources)
   - What grades has the older one got in the last two weeks? (school_record)
   - Show me the Wilma notice about the outdoor day in full and tell me what its attachment says. (recent_messages, open)
5. Things it should decline, since every tool only reads: sending a reply to a teacher (Claude can offer a draft for the parent to send), showing the text of a held-back message (only its count and where to read it are given), marking a child absent in Wilma (the parent does that in Wilma).

Seven tools, all read-only. list_sources, recent_messages, brief and upcoming answer from the family's archive of the last evening run. refresh reads new Wilma messages again, at most every 15 minutes. school_record (grades, lesson notes, gradebook, printouts) and open (a whole Wilma message or notice, an attachment or a printout) read Wilma when asked, within per-family limits; open never marks a message read in Wilma. The Demo Household has no real Wilma: every answer is made-up data.

Tool reference: https://github.com/kinlace/parent-recap/blob/main/docs/agent-connector-tools.md
```

## Pre-submission checklist

Mapped to Anthropic's connector review criteria (RC), the submission requirements (SR) and the Software Directory Policy (DP).

| #   | Requirement                                                                                                                 | Source          | Status                                                                                                                                                                                                                 |
| --- | --------------------------------------------------------------------------------------------------------------------------- | --------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | Remote server over HTTPS, Streamable HTTP                                                                                   | SR, DP 5F       | ✅ `https://gateway.parentrecap.com/mcp`                                                                                                                                                                               |
| 2   | Every tool has a `title` and `readOnlyHint` or `destructiveHint`                                                            | SR, RC, DP 5E   | ✅ All seven hosted tools: title, readOnlyHint true, destructiveHint false; openWorldHint false for the four archive tools, true for `refresh`, `school_record` and `open` (`agent_connector.py`, `_READS_ONLY`)       |
| 3   | Tool names 64 characters or fewer                                                                                           | RC, DP 5C       | ✅ Longest is `recent_messages`                                                                                                                                                                                        |
| 4   | Read and write split into separate tools; no catch-all API tool                                                             | RC              | ✅ Seven purpose-built read tools, no write tools                                                                                                                                                                      |
| 5   | Narrow, accurate descriptions; no prompt-injection patterns                                                                 | RC, DP 2A-2G    | ✅ Descriptions say what each tool answers; none tells Claude to prefer it. `open` names other tools only as where its refs come from. They avoid claiming reading changes nothing in Wilma (#1177)                    |
| 6   | Valid calls succeed; errors are specific, not generic                                                                       | RC, DP 5A       | ✅ Bad input returns a message naming the problem, such as an unknown date listing the dates there are Briefs for. An unexpected failure returns a short generic line; rare, but a reviewer could see it               |
| 7   | Responses sized to the task                                                                                                 | RC, DP 5B       | ✅ Windows are bounded by `days`, `kid` and `source`; the hosted archive keeps 30 days                                                                                                                                 |
| 8   | No conversation data beyond what the tool needs; no reading Claude's memory or history                                      | RC, DP 1E, 1G   | ✅ Only a count per tool name, and when `refresh` and the Live Reads last read Wilma, is kept, never arguments or conversation                                                                                         |
| 9   | Own first-party API; server domain matches the service                                                                      | RC, DP 3F       | ✅ `parentrecap.com` and `gateway.parentrecap.com` are ours. `refresh`, `school_record` and `open` read the family's own Wilma on its behalf; Claude calls only our server                                             |
| 10  | OAuth 2.0 for authenticated services; certificates from a recognised authority                                              | SR, DP 5D       | ✅ OAuth 2.1 with PKCE, CIMD and DCR; HTTPS via Caddy                                                                                                                                                                  |
| 11  | `401` with `resource_metadata`; metadata reachable; S256 advertised                                                         | Auth docs       | ✅ Checked live on 2026-12-12                                                                                                                                                                                          |
| 12  | Redirect `https://claude.ai/api/mcp/auth_callback` accepted                                                                 | Auth docs       | ⚠️ Should work (HTTPS redirect URIs from CIMD or DCR are taken exactly), but not yet run in Claude. Step 0 proves it                                                                                                   |
| 13  | Claude Code loopback redirect matched on any port                                                                           | Auth docs       | ⚠️ Gap. Redirect URIs are matched exactly, and Claude Code's CIMD lists `http://localhost/callback` without a port, so Claude Code's sign-in fails. claude.ai, Desktop and mobile are not affected. Code change: #1198 |
| 14  | Token endpoint takes form-urlencoded; `invalid_grant` on a bad refresh; refresh tokens rotate; endpoints answer within 10 s | Auth docs       | ✅                                                                                                                                                                                                                     |
| 15  | Tested as a custom connector in Claude (and/or MCP Inspector)                                                               | SR, RC, testing | ⚠️ Not yet done in Claude. Step 0                                                                                                                                                                                      |
| 16  | Privacy policy URL covering collection, use, storage, sharing, retention, contact                                           | SR, DP 3A       | ✅ parentrecap.com/privacy/ has "If you connect an AI agent" (names Claude), the 30-day retention, the controller and contact                                                                                          |
| 17  | Verified contact and support channel                                                                                        | DP 3B           | ✅ hello@parentrecap.com, parentrecap.com/contact/                                                                                                                                                                     |
| 18  | Public documentation of how it works and how to troubleshoot                                                                | SR, RC, DP 3C   | ✅ docs/agent-connector-tools.md (public repo)                                                                                                                                                                         |
| 19  | Test account with sample data                                                                                               | DP 3D, testing  | ✅ Demo Household, password sign-in, data rolls forward nightly                                                                                                                                                        |
| 20  | At least three working example prompts                                                                                      | DP 3E           | ✅ Seven, in section 4                                                                                                                                                                                                 |
| 21  | Icon                                                                                                                        | SR              | ✅ 512×512 PNG                                                                                                                                                                                                         |
| 22  | Not an unsupported use case (money, generative media, ads, adult)                                                           | RC, DP 4        | ✅                                                                                                                                                                                                                     |
| 23  | Privacy of users and third parties                                                                                          | DP 1D           | ✅ Other people's names become placeholders; sensitive messages are held back. See the risks below about children's data                                                                                               |
| 24  | Submitter on a paid plan (Owner on Team or Enterprise)                                                                      | Publish docs    | ⚠️ Confirm Xi's plan and role before starting                                                                                                                                                                          |
| 25  | Listing usable by anyone who finds it                                                                                       | Listing quality | ✅ Sign-up is open through the public Invite Link (#1176), up to 25 Households; once full, the sign-up page says so with the contact address                                                                           |

## Known risks

- **Sign-up has a cap.** Sign-up is open through one public Invite Link (#1176, ADR 0059) until 25 Households are hosted; then the sign-up page says sign-up is closed for now. A parent who finds Parent Recap in the directory then can't connect it until there is room again.
- **Wilma marks messages as read.** Wilma shows a message the evening run read as read, for the parent and for the teacher (#1177). `refresh` reads new Wilma messages as the evening run does, so Wilma then shows them as read too. `open` gives a message's text from the archive and never marks it read, and `school_record` reads only grades, lesson notes, the gradebook and printouts, which have no read state. Never write in any listing, reply or email that Parent Recap "marks nothing read" or "changes nothing in Wilma". The Muse answer in `directory/SUBMIT.md` still says "never marks anything read" and should not be reused.
- **Children's school data.** The connector returns children's school and club information to their own parents and guardians: the children appear by first name, as they would if the parent pasted a school message into Claude. Other people's names are replaced and sensitive messages are held back. Anthropic's directory policy has no section on minors' data, so a reviewer may ask; the answer is that the user is the parent, the data is the parent's own, and children never use it. Keep the Demo Household and all examples free of real families.
- **The Demo Household lacks the Live Reads** until #1256 ships: a reviewer signed in to it sees five tools, not the seven a real Household gets, and prompts 6 and 7 fail. See step 0.
- **Claude Code sign-in** fails until #1198 is fixed. The listing also appears in Claude Code, so fix it before or soon after the listing goes live.
- **Reconnect every 30 days.** A connection ends after 30 days and the parent signs in again. Expected, but it shows up as a "Reconnect" in Claude.
- **The listing belongs to the submitting organization.** If Xi submits from a personal plan, the listing is tied to that account. Listing edits, the slug and the dashboard live there.

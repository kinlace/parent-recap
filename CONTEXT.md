# Parent Recap

A tool that reads a household's school, club and parent-group messages each evening and sends the parents one summary of what needs attention. Terms are canonical in English; the Chinese (zh) and Finnish (fi) names in parentheses are the ones to use in a Brief in that language or when talking to a user in it.

Families know the product as Parent Recap, made by Kinlace: the plugin is `parent-recap`, and the email subject and the top of each Brief say "Parent Recap". The command is `parent-recap`, and `family-brief` still works. The Python package `family_brief`, the Keychain service `family-brief`, the Google Calendar properties, the `.ics` UID suffix and PRODID, the `~/.family` folder and the terms below keep their names (ADR 0010).

## Output

**Brief** (zh 日报, fi kooste):
The daily message sent to a Household, containing any Personal Notes first, the Digest, Notices, Action Items, new calendar events and any Group Digests, a Kid's Changed School Hours, on a Sunday the Week Ahead, in a Household's first Brief the Recent Weeks, and last any Don't Forget block. There is one Brief per night; each Recipient receives it in their own language, with the same content.
_Avoid_: report, newsletter, daily digest, 家庭简报

**Digest** (zh 摘要, fi yhteenveto):
The short prose summary at the top of a Brief, grouped by Kid.
_Avoid_: summary, message digest, 总结

**Group Digest** (zh 群聊摘要, fi ryhmän yhteenveto):
A few lines in the Brief, under a WhatsApp group's name, on what that group talked about beyond the Kids' items, for a group the parents marked for one. It sums the talk up instead of translating each message, and names no Third Party.
_Avoid_: group translation, chat summary, 群聊翻译

**Notice** (zh 注意事项, fi tiedoksi):
Something a parent should know, with no action required.
_Avoid_: alert, info, 通知

**Action Item** (zh 待办, fi hoidettava asia):
Something a parent must do, with an absolute due date when the message gives one and an optional assignee. The Brief links it to its message where the Source has a link. An event or schedule change is not an Action Item by itself, since getting the Kid there is implied; only something beyond showing up is (bring, pay, sign, reply, or arrange something unusual).
_Avoid_: task, todo, 家长要做的事

**Don't Forget** (zh 还记得, fi muista):
The short block at the end of the Brief with the re-reminded Action Items: earlier ones due tomorrow, or with `re_reminders: daily` every one not yet due, one line each (weekday, or the date when a week or more away, Kid, what to do). The program works out which are due, the model says for each whether it is still open or a Message of tonight settled it (done, cancelled or changed), and the program adds any the model left out. A Message can also settle one that isn't due for a reminder yet. A settled one never comes again. A re-reminder starts with a prefix, by which the program lists it here instead of among tonight's new Action Items, so repeats look different from news.
_Avoid_: reminders section

**Week Ahead** (zh 下周安排, fi ensi viikolla):
The section of Sunday's Brief that lists, day by day, the Action Items due and the calendar events known for the coming Monday to Friday. The program makes it from the archive, tonight's Brief and tonight's Source events, without the model, and lists each thing once (ADR 0053).
_Avoid_: weekly digest, week view, 周报

**Recent Weeks** (zh 近几周回顾, fi viime viikoilta):
The one-time section of a Household's first Brief with what still matters from the weeks before the days that Brief covers: what a parent may need to sign up for, then what has a date still to come. It comes from Wilma's school news and older messages, picked by their titles; the messages are never opened; a message that may be about one Kid is only said to exist, with its date and link (ADR 0066).
_Avoid_: catch-up (that is a run after a missed evening), history, 补课

**Changed School Hours** (zh 上学时间变动, fi poikkeava koulupäivä):
A line in the Brief when a Kid's next school day starts or ends at another time than usual on that weekday, with both: the day's hours and the usual ones. The program works out the usual hours from four weeks of Wilma's timetable and writes the line itself; when the model already gave them, perhaps from a message, which beats the timetable, the line is left out (ADR 0054). An earlier Brief's Notice about the day beats the timetable too, and a teacher's hours are given as the day's, with the timetable named only as the reason, never as a second option.
_Avoid_: schedule change, short day alert, 课表变化

**Weekend Picks** (zh 周末活动推荐, fi viikonlopun vinkit):
The separate Friday message recommending local family events for the weekend; not part of the Brief.
_Avoid_: weekend events, weekend brief

**Personal Note** (zh 老师单独发给你们的消息, fi henkilökohtainen viesti):
A message to this Household about one of its Kids, not to a whole class or group, in its own section at the very top of the Brief, each Kid's together: who wrote it, a summary of 3 to 4 sentences and the link to read it at its Source. The program, not the model, decides which messages are personal, from who their Source says they went to: a Wilma message (not news) or an eVaka one (not the city's) with fewer addressees than counts as sent to everyone (ADR 0013). A Source that gives no addressees, such as email or WhatsApp, has none. One the model leaves out gets a line the program writes itself, and one held back from the AI is listed here as sensitive instead of among the Held-back Messages (#1226).
_Avoid_: private message, direct message, 私信

**Held-back Message** (zh 未交给 AI 的消息, fi tekoälyltä piilotettu viesti):
A message that looked sensitive, such as health, special support or bullying, and was not sent to the AI. Announcements and other messages sent to everyone are never held back. A message its Source gives only as a stub, such as a sensitive eVaka message, is always held back, even with the AI filter off. The Brief lists it first, by Source, sender and subject, so the Recipient reads it where it came from (ADR 0013).
_Avoid_: filtered message, hidden message, 敏感消息

**Run Report** (zh 运行报告, fi ajoraportti):
What a Household's computer sends the maintainers after each evening run: how the run ended, in fixed words and numbers, with nothing of the Household's Messages, names or addresses (ADR 0048).
_Avoid_: telemetry, log upload, diagnostics, 日志

**Problem Report** (zh 问题报告, fi vikailmoitus):
What a parent sends the maintainers from Parent Recap Check when something is wrong: the check's results, the version and system, the last lines the program itself wrote in its logs and one line of their own, shown to them first and sent only when they answer yes to the one question the window asks (ADR 0048, #925).
_Avoid_: bug report, feedback, log upload

## Inputs

**Source** (zh 信息源, fi lähde):
A place messages or events are read from for a Household, such as Gmail, Wilma, WhatsApp, MyClub, Eepos, eVaka, Social Schools, Konnect or Local Files.
_Avoid_: collector, channel, feed, 采集器, 来源

**Linked Device** (zh 已关联设备, fi linkitetty laite):
How the WhatsApp Source is read: Parent Recap is paired with a parent's WhatsApp account through a QR code, as WhatsApp Web is paired, and keeps the picked groups' messages. The only way on macOS and Windows alike (ADR 0025, ADR 0027).
_Avoid_: headless source, wacli or Baileys (in user-facing text)

**Local Files** (zh 本地文件, fi paikalliset tiedostot):
The Source that reads messages from plain `.json`, `.txt` and `.md` files the family puts in a folder it picks (`~/ParentRecap/inbox` by default), for news from any place Parent Recap doesn't read itself. Parent Recap only reads the folder, never another app's data, and never changes a file in it. Turned on with `manage`; a Hosted Household never has it (ADR 0044).
_Avoid_: inbox, import, drop folder, export (in user-facing text)

**AI filter** (zh AI 过滤, fi tekoälysuodatin):
The step on the Mac that every AI call of the evening Brief goes through: Third Parties' names (also a child's name written before a family word, as in "Eetun äiti" or "小明妈妈"), phone numbers, email addresses, bank accounts (IBANs) and links become placeholders, which the program turns back into the real values before the Brief goes out, and Held-back Messages are left out altogether (ADR 0013). It is on by default, and a parent can turn it off with `manage`. What the Agent Connector hands the Household's own agent goes through it too, with nothing turned back: the Kids by name, Third Parties as placeholders that say who they are ("classmate A", "teacher C"), unless the parent lets the agent see their names (ADR 0056).
_Avoid_: anonymizer, redaction, masking (in user-facing text), 脱敏

**Agent Connector** (zh AI 助手连接器, fi tekoälyavustajan liitin):
The read-only way a parent's own AI agent asks Parent Recap about their Household's Sources and Briefs, as an MCP server on the family's computer, or, for a Hosted Household, on the maintainers' server, which the parent's agent connects to with a code mailed to one of the Household's Recipients (ADR 0058). It answers from the archive, and refreshes on the family's computer only Sources without side effects (ADR 0055) and on the server only Wilma, at most every 15 minutes (ADR 0060); on the server it also reads more of Wilma by Live Reads (ADR 0063), and shows the Household's Kids by name and Third Parties as readable placeholders (ADR 0056). A cloud agent reaches a local Household's through the Agent Relay (ADR 0062). It never sends anything on the parent's behalf.
_Avoid_: API, plugin (for this part), integration

**Agent Relay** (zh 助手中转, fi avustajan välitys):
The gateway's pass-through that lets a cloud agent, such as ChatGPT or Muse, reach a local Household's Agent Connector at the Household's own address: the family's Mac keeps one outbound connection to the gateway, authenticated with its Gateway Key, holds the address's certificate itself, and answers each question there, so the gateway forwards encrypted bytes it can't read. The agent signs in on the gateway as to the hosted Agent Connector. The gateway stores nothing from it; when the computer is off, the agent can't connect (ADR 0062). Off by default; the parent turns it on with `manage`.
_Avoid_: tunnel, proxy, Brief relay (that one sends the Brief's mail), 云端同步

**Gateway Key** (zh 网关密钥, fi gateway-avain):
The key with which the maintainers' gateway does things for a Household: writes its Briefs instead of the Household's own Claude or ChatGPT subscription (ADR 0014), and sends them from Parent Recap's own address (ADR 0028, ADR 0032). Every Household that sends through the gateway needs one; one whose AI is its own may send from its own Gmail instead and need none (ADR 0034). A key that writes the Brief comes from the maintainers with an invitation; a Household whose AI is its own gets a send-only one from the gateway on request, which sends only to the Recipients who confirmed their address by email (ADR 0033).
_Avoid_: API key, virtual key, token

## People

**Household** (zh 家庭, fi perhe):
The unit that receives a Brief: its Kids, its Recipients and their configured Sources.
_Avoid_: family, user, account

**Hosted Household** (zh 托管家庭, fi ylläpidetty perhe):
A Household whose program the maintainers run for it on their own server, instead of on the Household's computer (ADR 0029); it signs up through an Invite Link (ADR 0059). It reads Wilma and MyClub, and Eepos and eVaka when the family gives them at sign-up or the maintainers add them (ADR 0038, ADR 0039), never WhatsApp, and Gmail not yet, since its sign-up has no Gmail step (ADR 0031); its Brief is written through the gateway and sent from Parent Recap's own address, and its footer says it comes from the hosted version; and the maintainers hold its Gateway Key, its Wilma login and its config.
_Avoid_: cloud user, hosted user, SaaS customer, 云端用户

**Demo Household** (zh 演示家庭, fi esittelyperhe):
A Hosted Household with made-up Kids, messages and school records and no real Source, kept for showing and reviewing the hosted Agent Connector, such as by ChatGPT's app reviewers. It is the only Household whose agent can sign in with a password, through either of its two reviewer addresses (ADR 0058), and it is left out of every count and check of real Households.
_Avoid_: test account, fake family, check Household (that is the deploy check's real one)

**Invite Link** (zh 邀请链接, fi kutsulinkki):
The link that opens the hosted sign-up page and stands for the Household, so the family pastes no key (ADR 0031). It has a number of seats, one Household each: the maintainers send a one-seat link to a family they invite, and the public one on parentrecap.com takes sign-ups until 25 Households are hosted (ADR 0059).
_Avoid_: invite code, sign-up token, registration link

**Recipient** (zh 收件人, fi vastaanottaja):
A person who receives the Brief or Weekend Picks for a Household. Each Recipient has their own language, used for everything Parent Recap sends or says to them.
_Avoid_: reader, subscriber, user, 用户

**Kid** (zh 孩子, fi lapsi):
A child in the Household whom messages are attributed to. A Brief calls each Kid by one everyday name everywhere, even where a Source uses their full name.
_Avoid_: child, student

**Third Party** (zh 第三方, fi ulkopuolinen henkilö):
Anyone named in a Household's messages who is not one of its Kids or Recipients, such as teachers, other pupils and other parents. The AI sees Third Parties only as placeholders (ADR 0013).
_Avoid_: others, outsiders, 别人

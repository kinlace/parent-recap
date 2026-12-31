# Changelog

What changes for families in each release, collected from the `What changes for families:` line of every PR merged since the previous release (see [Reviews](CONTRIBUTING.md#reviews)).

## 0.34.0 · 2026-12-31

### Changed

- When Parent Recap reads Wilma, it now tells Wilma that it is Parent Recap, with its version and hello@parentrecap.com, instead of looking like an ordinary browser. Nothing about the family is in it.

## 0.33.0 · 2026-12-30

### Changed

- When it isn't clear whether a message asks you to do something, such as "your own skates are nicer" or "some library books are still out", the Brief now lists it as a to-do. The same goes for messages from the municipality and the parents' association, such as "helpers are always welcome at the autumn market".

### Fixed

- For a family that chose to be reminded of its to-dos every evening, a Brief written by ChatGPT is now much less likely to leave one out.

## 0.32.0 · 2026-12-29

### Added

- A family that signs up for the hosted version can pick the hour its Brief comes, from 16:00 to 21:00. Without a choice it comes at 21:00. A Brief that comes in the afternoon says "today", not "tonight".
- On the hosted version, a family that changed its Wilma, Eepos or eVaka password can give Parent Recap the new one itself, on a page its Brief links to.
- The first sign-up page of the hosted version now says that eVaka, Eepos and MyClub come on the next page.

### Changed

- A Brief written by ChatGPT now also tells another child with your child's first name apart, when the messages show it, and says so when it can't tell which child is meant. Now and then it can still mix them up.
- Fewer names reach the AI: the surname of a classmate who shares your child's first name is hidden more often, and so is your own child's surname beside the first name.
- On a Mac, your own Codex instructions and skills no longer reach the ChatGPT that writes the Brief.
- Parent Recap has a new logo, a big mitten and a small one in blue and white.

### Fixed

- When two Briefs came on the same day, as can happen on the day you sign up, the to-dos of the first one were never reminded again. Later Briefs now remind you of the to-dos from both, and your own AI assistant sees both too.
- When the computer can't save its copy of an evening's Brief, for example because the disk is full, the next evening's Brief tells that evening's news again, so a reminder isn't lost.
- When Parent Recap is stopped while saving a WhatsApp message, WhatsApp no longer stays "not read" in every Brief after that, and a message with an unusual line break in it is no longer left out.
- When Social Schools' sign-in page doesn't answer, the Brief says so, instead of saying that the login failed.
- A repeating event from a calendar link or MyClub in the hour skipped when the clocks go forward no longer shows after it was cancelled, and no longer shows an hour early when the calendar defines its own timezone.

## 0.31.0 · 2026-12-25

### Added

- The first Brief after sign-up also tells, once, what still matters from the four weeks before it: what to sign up for and what is coming. It picks school news by what its title says and names every child a matter is for.
- Each to-do in the Brief now links to the message it came from where the Source has a link (such as Wilma or Gmail), and a to-do whose message gave no date says so instead of showing a made-up one.

### Changed

- The AI filter now also hides a teacher's name in Wilma's exam list, the name of someone a class asks parents to pay to and their bank account number, and the archive folder on the family's computer, both from the AI that writes the Brief and from a parent's own AI agent.
- When a message, its subject or its sender's name says "Eetun äiti", "Eetu's mum", "Eetus mamma" or "小明妈妈", as in "Minttu (Iidan äiti)", the child's name is now hidden from the AI too, everywhere that night's messages name the child. A child named without such a phrase still gets through.
- On the hosted version, when the Brief says that a Source couldn't be read, it now says what you can do yourself or to write to hello@parentrecap.com, and every email's footer gives that address for questions and mistakes.
- When an AI assistant can't reach the family's computer, it is told to say the computer is probably off, asleep or offline, or the relay turned off, instead of guessing that the server is busy.

### Fixed

- When a class chat shows that another child has the same first name as yours, a Brief written by Claude no longer tells that child's plans as your child's, and says so when it can't tell which child is meant. A Brief written by ChatGPT can still mix them up.
- When the hosted version can't write tonight's Digest, or it is cut off, the Brief says to read the messages where they came from, and to write to us if it happens again. It no longer names a folder the family doesn't have.

## 0.30.1 · 2026-12-22

### Fixed

- When Parent Recap can't read one of your Sources (such as Wilma after a password change) for a second evening in a row and there is nothing else to tell, you now get a short email that names it, since when, and what to do, instead of silence.
- A weekly training or other repeating event in a calendar link or MyClub now shows up every time it takes place, not only the first time, and a session that was moved or cancelled is shown at its new time or left out.
- An all-day event from a calendar link or MyClub now shows as all-day on the right days until its last day is over, and an event whose time has no timezone shows at the family's local time instead of hours off.

## 0.30.0 · 2026-12-21

### Added

- The hosted sign-up page now comes in the language a parent picked on the website: Arabic, Somali, Russian, Ukrainian, Estonian, Turkish, Persian, Kurdish (Sorani and Kurmanji), Vietnamese, Albanian, Swedish and Spanish as well as Finnish, English and Chinese. In those 13 languages the page says it was translated by AI and not yet checked by a native speaker, and the Brief comes in the page's language unless the parent picks another. Arabic, Persian and Sorani pages read right to left.

## 0.29.0 · 2026-12-21

### Added

- With Google Calendar connected, when a message moves an event Parent Recap added to another time, date or place, the event is moved instead of a second one being added, and when a message cancels it, it is removed. Parent Recap only does this for the same Kid within two weeks, keeps any notes a parent wrote in the event, never touches events it didn't add, and the Brief says when an old event may still be in the calendar.
- On the hosted version, a parent's own AI agent can read the file attached to a Wilma news item and the printouts Wilma offers, such as a report card, read live: a PDF or text file comes back as its text, another file as it is up to 5 MB. Nothing is kept and nothing is marked read. A file of a news item Parent Recap held back as sensitive can't be opened; it is only counted, as the item is.

### Changed

- When a teacher's message gives a day's hours and Wilma's timetable or the calendar still shows the old ones, the Brief gives the teacher's hours instead of saying the two disagree.
- When a parent's own AI agent asks Parent Recap, every answer gives the time of its data the same way, with the time zone.
- The hosted sign-up form's first email field is labelled "Email address", with an optional second one under it. Before, the only field read "Another address (optional)", and a parent who put their partner's address there never got the Brief themselves.

### Fixed

- In a city where one Wilma serves every school, a notice from the city (a strike, a day off) shows up for each Kid it was sent to, not only the first.
- News from one Kid's school no longer ends up under a brother or sister at another school, even when it mentions their grade.
- When a school letter repeats an event up to four weeks ahead that Parent Recap already put in Google Calendar, the calendar no longer gets a second copy.
- The weekday the Brief writes next to a date is always that date's own (no more "December 18, Thursday" for a Friday), also for a summer date in a winter Brief.
- A school holiday from Eepos, such as a music school's Christmas break, is no longer told as ending a day later each evening; a one-day event on the last day Eepos is read is told as that day, and two Wilma exams with the same title on consecutive days stay two exams.
- Uninstalling also removes the Agent Relay's Let's Encrypt account key, so nothing of the relay stays on the Mac.

## 0.28.0 · 2026-12-16

### Added

- A Wilma or eVaka message a teacher sent to your family alone about your child (not to the whole class) now gets its own section at the very top of the Brief: who wrote it, a summary of 3 to 4 sentences and the link to read it. It is never left out, and one that looked sensitive is listed there too, with its link, instead of among the held-back messages.
- The Brief now lists each Kid's new Wilma homework as a to-do, and Monday's Brief no longer misses an absence or homework from Friday that the teacher entered on Monday.
- When a music or art school on Eepos cancels a lesson, the evening Brief now says so under the right Kid (or for the Household when the lesson is for several Kids or none), once, instead of the lesson only going missing from the calendar.
- When WhatsApp hasn't connected for a day or more, the Brief now says since when, that class group messages may be missing, and what to do, instead of just showing 0 WhatsApp messages.
- Asking your own AI agent what's coming up now also lists each Kid's Wilma homework, with its subject and due date.
- On the hosted version, a parent's own AI agent can ask Wilma for each Kid's exam grades, whole gradebook (course, term and report-card grades), lesson notes of the last days (absences, late arrivals, forgotten homework, teachers' feedback) and the list of printouts Wilma offers, such as a report card. It reads them live when asked; sensitive notes and printouts are held back and only counted.
- On the hosted version, a parent's own AI agent can also open a whole Wilma message, as the evening run saved it, or a whole Wilma news item read now. Opening one never marks anything read in Wilma.
- On a Mac, a parent can ask their agent in manage to turn on the Agent Relay, so ChatGPT or Muse on their phone can ask Parent Recap on that Mac while it is on, awake and online. It stays off until they turn it on. Turning it on first shows what our server sees (it can't read or keep what is asked or answered) and that it accepts Let's Encrypt's terms for the family. While it is on, `parent-recap doctor` says whether the Mac is connected, when its certificate expires and how many agents are connected.

### Changed

- The Brief reads the class teacher's weekly letter and the school's monthly newsletter in full, so a changed start time, a thing to bring or a cancelled lesson in the middle of one is told under the right Kid.
- On the hosted version, a family's passwords for Wilma and the other Sources and its Gateway Key are kept on our server only in encrypted form, so a backup or snapshot of the server holds none of them.
- When a Wilma check in `parent-recap doctor` fails, it now shows the reason Wilma gives, instead of only a general sign-in line.

### Fixed

- When the school announced special hours for a day weeks in advance, the evening Brief before that day now gives those hours instead of calling the day usual from Wilma's timetable.
- A hosted family's Brief now ends with "WhatsApp, Calendar links and Gmail aren't read in the hosted version", not "WhatsApp and Calendar links and Gmail".

## 0.27.1 · 2026-12-13

### Fixed

- When the computer has just woken and its Wi-Fi takes a few minutes to reconnect, the evening Brief now waits for it (up to 5 minutes) instead of going out without school, club and calendar items.

## 0.27.0 · 2026-12-13

### Added

- A parent in a Hosted Household can connect their own AI, such as ChatGPT or Claude, to Parent Recap: they type an address that gets their Brief, enter the 6-digit code mailed to it, and get a mail with a link to disconnect it. The maintainers can also disconnect it on request, and removing a Household or a Recipient disconnects the AIs it connected.
- When one Recipient hasn't pressed the link in Parent Recap's confirmation email, the Brief the others get says so at the top, names that address and says what to do. Before, that Recipient silently got nothing.
- One Invite Link can now sign up several families, each with its own Household; once it is full or expired it shows a page saying sign-up through it is closed and to write to hello@parentrecap.com.
- Any family in Finland can now sign up for the hosted version through one public link, while there is room: it takes up to 25 families, and after that the link shows a page saying sign-up is closed for now.
- A parent's own AI connected to the hosted version can ask for the latest Wilma messages without waiting for the evening Brief, at most once every 15 minutes. If the evening run is reading Wilma at that moment, it says so instead of reading it twice.

### Changed

- Messages held back from the AI as sensitive are now listed at the very top of the Brief, right under its warnings, instead of after the kids' sections.
- A parent's own AI (ChatGPT, Muse, Claude) is told in parents' own words what Parent Recap can answer, such as what to bring tomorrow, homework, permission slips and exams (koe, läksyt, Wilma-viesti, tiedote), so it is more likely to ask Parent Recap.
- The README now says that Wilma messages Parent Recap reads show as read in Wilma the next morning, and that this can't be undone.
- On the hosted version, a parent's own AI no longer suggests connecting WhatsApp or Gmail there; it says those are only on the version that runs on the family's own computer.

### Fixed

- In a Finnish Brief, a compound surname whose last part has front vowels takes the right ending (Ahomäkillä, not Ahomäkilla), and a name the message already had in a case comes back exactly as written.
- Claude Code can sign in to the hosted Agent Connector: its sign-in comes back on a different port each time, which was refused.

## 0.26.0 · 2026-12-10

### Added

- A parent can add the calendar link of a team or club app, such as Nimenhuuto, laget.se, Holdsport, SpielerPlus, TeamSnap or Vklass, on a new Calendar links step of the setup page or with Claude or Codex, and its upcoming events come in the Brief's calendar. Each link has a name and, if it is about one Kid, that Kid.
- Parent Recap now has an Agent Connector: a parent's own AI agent (Claude Code, Codex or Claude Desktop) on the family's computer can ask it which Sources it reads and how fresh they are, read the last few days of school and club messages, read the evening Brief of any date, see what is coming up for each kid in the next days (events, exams, changed school hours and to-dos), and ask for the latest school email, WhatsApp group messages and MyClub and Eepos events without waiting for the evening Brief. The kids appear by name and other people as "classmate A", "teacher C" and the like; sensitive messages are only counted, with where to read them. It only reads, and that evening's Brief still gets every message.
- Installing or updating Parent Recap adds the Agent Connector to Codex, Claude Desktop and Claude Code on the family's Mac or PC without changing their other settings, and uninstalling removes only what was added.
- `parent-recap doctor` says how often the family's own AI agent used Parent Recap in the last 7 days, and the README says plainly what that agent's AI company sees.

### Changed

- On the hosted version, Briefs, messages, Weekend Picks and log lines older than 30 days are now deleted from our server after each evening run, and the server no longer keeps the text of a message held back from the AI, only what the Brief lists of it. A family's own computer keeps its archive as before.

## 0.25.0 · 2026-12-08

### Added

- Every line of the Digest now ends with where it came from, as to-dos already do, for example "Maths test next Monday · Wilma", so a parent who wants to check a point knows where to look.

### Changed

- When a school message changes a day's hours, such as a later start for a celebration, the Brief gives those times in a Notice even days ahead, and on the evening before it no longer calls that day usual because the timetable shows the normal lessons.
- When a notice forbids two things (say outdoor shoes, and socks alone), the Brief says each one plainly as not allowed, on the first night and when the to-do is reminded again, so it can't be read as allowing one of them.
- The README's credit for the wilma CLI says it is a separate project, as its maintainer asked.

### Fixed

- A Finnish Brief no longer writes a teacher's or a Kid's name with the wrong vowel in its ending, such as "Kysy Maijaltä" instead of "Kysy Maijalta".
- One slow answer from the City of Helsinki's event service no longer means no Weekend Picks that week: the Friday run tries again, and later that afternoon if the service is down, and the log says plainly when it still can't read it.
- Trying the demo Brief before setup no longer leaves a ~/.family folder behind.

## 0.24.1 · 2026-12-08

### Fixed

- Linking WhatsApp on the setup page shows the QR code again, on Mac and Windows, instead of waiting until the code expires: WhatsApp had stopped accepting the WhatsApp Web version Parent Recap connected with.

## 0.24.0 · 2026-12-03

### Added

- On the hosted sign-up page, each person who gets the Brief can now pick Arabic, Somali, Russian, Ukrainian, Estonian, Turkish, Persian, Kurdish (Sorani or Kurmanji), Vietnamese, Albanian, Swedish or Spanish as well as Finnish, English or Chinese, and the page says that only the last three are checked.
- Families in the Netherlands see on the setup page how to add Social Schools and Konnect after setup.

### Changed

- An Invite Link now works for 30 days unless the maintainers give another number, so a family who gets to it a few weeks later can still sign up.
- A parent without 2-Step Verification can turn it on from the setup page's Gmail step before Google's App Passwords page turns them away.
- The plugin description and the README intros say in one sentence what Parent Recap does and which school systems it reads, and no longer say WhatsApp works only on a Mac.

### Fixed

- On a Mac, a parent who just installed Claude Code can sign in from the same Terminal window, because the setup page gives the full path to type (like `~/.local/bin/claude`) instead of a bare `claude` the shell can't find yet.

## 0.23.0 · 2026-11-27

### Added

- You can ask your Claude or Codex to repeat an open to-do in the Brief every evening until it is due, instead of only on the evening before.
- On the sign-up page, "Show the Wilma sites" lists every Wilma of your town, the one all city schools use first and marked so, each with its web address. Typing just your town, such as Tampere, picks your town's own school Wilma. The setup page shows each Wilma's address too.
- A Chinese Brief from the family's own computer now ends with a link, after "Change settings", to a short video showing how to change Parent Recap just by asking your own AI.

### Changed

- An earlier to-do that the Brief reminds you of again on the evening before it is due no longer looks like tonight's new to-dos: it comes as one short line in a "Don't forget" (还记得, Muista) block at the end of the Brief.
- On the setup page's last step, the Run Report switch now reads "Tell the Parent Recap team each day whether the Brief went out" (每天告诉 Parent Recap 团队日报发出去没有), and the line above it starts with what is never in it: nothing from your messages, and no names, addresses or file paths. The Finnish sentence reads naturally.
- The setup page's last step now says that Claude or Codex can also change what the Brief says, for example by adding a few lines on what a WhatsApp group talks about.
- On a Mac with the Claude app but without Claude Code, the setup page's first step now says the app isn't Claude Code, a separate program that runs in Terminal with the same Claude account, and still shows the line that installs it.

### Fixed

- The weekend Briefs no longer repeat Monday's school hours and the same to-do every night; each comes once more, on the evening before it.

## 0.22.0 · 2026-11-23

### Added

- Sunday's evening Brief now ends with "Next week" (下周安排, Ensi viikolla), listing day by day what is due and what is on from Monday to Friday. It comes even on a quiet Sunday when the week ahead has something.
- When a child's next school day starts or ends at another time than usual, the evening Brief says so with both times, for example "🕒 Mia, Mon 28 Sep: 8:15–12:00 (normally 8:15–14:00)". It reads this from the Wilma timetable; a message from the school about the change wins over the timetable.
- Anyone can see a real Brief before connecting an account: `parent-recap demo --to <address> --language <code>` runs once on a made-up family's week and emails the Brief, marked as a demo, in the chosen language.

### Changed

- In Gmail, a Brief with events now shows a card for each event at the top, each with its own "Add to Calendar" button, instead of a grey "Unable to load event" box. Each event comes as its own .ics file named by its day and title.
- SECURITY.md and the README now say exactly what a Problem Report holds, what an update's checks send and what else leaves the computer. The program itself doesn't change.

### Fixed

- A Chinese Brief made after the computer slept now says 电脑进入了休眠, the word parents use, and the Chinese README says the same.
- When the setup page's Wilma step lists a Wilma you're already signed in to, it now has a Continue button, so you can go on to Check without signing in to Wilma again.

## 0.21.0 · 2026-11-17

### Added

- On a Windows PC, Parent Recap now updates itself as it does on a Mac, so you no longer paste the install line into PowerShell to get a new release. After the evening Brief it installs each new release that changes something your family uses, a day after it first saw that release at the earliest, checks that everything still works and goes back to the version before if it doesn't. The next Brief says at its top which version it now runs, or that the update didn't work. It opens no window and runs no PowerShell script. To turn this off, open Parent Recap Settings from the Start menu and turn off the switch on its last step, or type `parent-recap update off` in PowerShell; `parent-recap update on` turns it on again, and `parent-recap update` or **Update now** installs the newest release whenever you choose. If a new version turns out bad, `parent-recap switch-back` runs the version before again. If something on the PC stops an update, such as a company's policy, the version you have keeps running, and `parent-recap doctor` and the Problem Report from Parent Recap Check say which step was stopped and why. If your Parent Recap is from before this release, paste the install line into PowerShell once to get it. [On Windows](docs/windows.md#updating) says how it works there, and [SECURITY.md](SECURITY.md#on-windows) what it downloads and how each download is checked.
- After each evening run, your computer now sends the Parent Recap team a short Run Report, so that when a Brief is late or missing they can see why without asking you for logs or screenshots. It says only how the run ended, in fixed words and numbers: the version, how long it took, what each school system read or why it failed, whether the Brief went out, and how Parent Recap's last update went. It never holds your messages, names, addresses or file paths, and what is sent is exactly the file `~/.family/last-run.json` the run wrote. It goes to the same address the Brief goes to, and is kept there for 30 days. A run without a network sends its report with the next run's, and sending it never holds up the Brief. It is on if Parent Recap sends your Brief, and off if you send the Brief from your own Gmail. The setup page's Finish has a switch for it under "Later, if you need it", with a link to what it holds, and when you turn on sending from your own Gmail it asks whether to send the Run Report too, sending nothing until you say yes. You can also ask in the chat, or put `run_report.enabled: false` in the config to turn it off and `true` to turn it on. `parent-recap doctor` says whether it is on and when the last report was sent. [SECURITY.md](SECURITY.md#the-run-report) says what it holds and where it goes.
- When Parent Recap isn't working, you can send the Parent Recap team a Problem Report without typing a command or copying from a log. Open Parent Recap Check: after its checks it shows the whole report (the checks, the version and the last lines Parent Recap wrote in its own logs) and asks, in your language, whether to send it. Only a yes sends it, and you can add one line on what went wrong. It works even after an install that didn't finish.

### Changed

- On a Mac, while Parent Recap installs or updates, Terminal now shows which of four steps it is on instead of staying still for minutes.

## 0.20.2 · 2026-11-15

### Changed

- Nothing a family notices. The program that checks a release's signature can now also do it on a Windows PC, which the Windows update will build on; a Mac checks it as before.

## 0.20.1 · 2026-11-15

### Fixed

- For a family that connected a Konnect parent portal, Parent Recap Check and `parent-recap doctor` now say "1 planned time" when a Kid has one booked time in the next two weeks, not "1 planned times".

## 0.20.0 · 2026-11-15

### Added

- On a Mac, Parent Recap now updates itself. After the evening Brief it installs each new release, a day after it first saw that release at the earliest, checks that everything still works and goes back to the version before if it doesn't, or if the install or that check didn't finish. The next Brief says at its top which version it now runs, or that the update didn't work. To turn this off, open Parent Recap Settings and turn off the switch on its last step, or type `parent-recap update off` in Terminal; it then only tells you in the Brief that a newer release is out. **Update now** in Parent Recap Settings, or `parent-recap update`, installs the newest release whenever you choose; while a Brief is being made or another update is running, it says Parent Recap is busy and changes nothing, so try again in a few minutes. A release that needs you at the computer, such as one that asks for the Mac password, waits for you to start it. If your Parent Recap is from before this release, paste the install line into Terminal once to get it. Windows still updates by pasting the install line again. [Updating](docs/install.md#updating) says how it works, and [SECURITY.md](SECURITY.md#how-parent-recap-updates-itself) what it downloads and how each download is checked.
- A Mac no longer installs a release that changes nothing your family uses, such as a fix for a school system you haven't connected. It stays on its version, downloads nothing, and the Brief doesn't mention that release; **Update now** and `parent-recap update` say that a newer release is out and changes nothing your family uses. The next release that changes the program itself or something you have connected is installed as before.
- When you add a school system or club that changed in a release your Mac skipped, Parent Recap now updates itself first and then goes on adding it, so you never sign in with an old copy of it. On the setup page, MyClub, Eepos and eVaka say that Parent Recap is updating itself, which can take a few minutes, and are then added by themselves with what you typed; `setup myclub`, `setup eepos`, `setup evaka`, `setup socialschools` and `setup konnect` in Terminal do the same. If the update can't be done, such as without a network, it says so and adds nothing; try again once the Mac is online.

### Changed

- For a family that connected Wilma, the wilma program that signs in to Wilma is now installed with every package it needs checked against a list of checksums the release ships, and none of those packages may run a script of its own while installing. Before, only the wilma program's own version was fixed, and the packages it needs were whatever was newest that day. A wilma program already on the computer stays as it is; the checked one takes its place the next time Parent Recap moves to a newer wilma program. [SECURITY.md](SECURITY.md#what-the-install-puts-on-the-computer) says what an install puts on the computer.

### Removed

- Pilot feedback is gone: no Brief has the ⭐ / ❌ links under its Action Items or the "Something wrong in this summary? Tell us" link under the Digest any more, and setup no longer asks whether you're a pilot family. A config that still turns it on keeps working as it is; nothing needs changing.

## 0.19.0 · 2026-11-12

### Added

- A family whose school uses Social Schools (the Netherlands) can have the school's announcements and its calendar for the next four weeks in the Brief and its calendar attachment, for the right Kid. For now it is added from a terminal on the family's own computer (`parent-recap setup socialschools`), with an email and password account.
- A family whose daycare or after-school care (BSO) uses a Konnect parent portal (`<provider>.ouderportaal.nl`) can have it set up from a terminal (`parent-recap setup konnect`), and its messages, news, newsletters and the times a Kid is booked there come into the evening Brief.

### Changed

- On a Mac, installing a new version no longer replaces the running one until the new one has finished installing, and `parent-recap switch-back` goes back to the version before if the new one turns out bad.

## 0.18.0 · 2026-11-12

### Changed

- A Brief missed because the computer was off, asleep or signed out at Brief time is now sent when the computer is back on only within 10 hours of the Brief time (until 07:00 for a 21:00 Brief), and it says at the top that it was sent late and covers everything since the last Brief. Later than that it isn't sent: the next evening's Brief covers the missed evening, so a family no longer gets a catch-up Brief half an hour before the regular one. A Brief you start yourself always runs.

## 0.17.1 · 2026-11-11

### Fixed

- A laptop that goes to sleep during the evening run, such as a MacBook closed on battery, now finishes a real Brief, dated for that evening, soon after it's opened, instead of sending the raw message list as an AI failure. The Brief starts with a line saying the computer slept. While the laptop stays closed overnight it makes no new AI requests, so a family on the maintainers' gateway doesn't use up its daily credit before the morning. The README's FAQ says why a closed laptop's Brief can come the next morning.

## 0.17.0 · 2026-11-11

### Added

- A family running Parent Recap on its own computer can ask Claude or Codex to turn on Local Files: the messages in the `.json`, `.txt` and `.md` files they put in a folder (`~/ParentRecap/inbox` by default) go into the Brief each evening, through the AI filter like every other Source. Parent Recap only reads the folder and never changes or deletes a file.
- A hosted family whose Kids use the Helsinki or Vantaa Wilma can sign up and have Wilma read each evening, and on a night Wilma can't be reached its Brief says so plainly instead of naming a failed login.

### Changed

- Hosted families get each new release the morning after it comes out, the same as families on their own computers, without waiting for a maintainer to update the server.

## 0.16.0 · 2026-11-09

### Changed

- Parent Recap now uses version 2.5.0 of the wilma program it reads Wilma with, which keeps your Wilma password in your computer's own password store itself: the Keychain on a Mac, Credential Manager on Windows. The update moves your saved Wilma sign-in there without you signing in again. `parent-recap doctor` (Parent Recap Check) now says where your Wilma password is, and what to do if it isn't in the password store yet. A hosted family's password stays in a file on the maintainers' server that only the family's own user there can read, as before. If you also use WilmAI Home or the WilmAI extension for Claude Desktop with the same Wilma login, update them too (Home 0.4.0, the extension 2.5.0), since older versions can't read a password from the password store.
- The product is called just Parent Recap, made by Kinlace, in the README and in the plugin's name in Claude Code and Codex.

### Added

- Every Brief, from your own computer or the hosted version, ends with a "Recommend to other parents" link in the Brief's language. It opens WhatsApp, on a phone or a computer, with a short ready-made message saying what Parent Recap does and linking to parentrecap.com, for you to send to a person or a group and change first if you like. The message carries nothing from your Brief: no names, school, class or schedule.

## 0.15.0 · 2026-11-08

### Added

- A WhatsApp group can get its own short digest in the evening Brief: a few lines, in the Brief's language, on what the group talked about beyond your Kids' items, such as where the class is heading or what all the kids will do next week. It sums the talk up instead of translating each message, doesn't repeat your Kids' items, names no other parent or child, and is left out on an evening the group had no messages. It's off for every group: tick it under the group on the setup page's Check step, or ask Claude Code or Codex to turn it on or off. The messages go through the AI filter as before.

### Fixed

- Installing no longer depends on one download site for Parent Recap's own Python. When GitHub stopped serving it, a new install on a Mac, Windows PC or server stopped with "Parent Recap couldn't download its Python". The install now gets it from Astral's download site, which uv uses too, or from GitHub when that one is down, and checks it against the same checksum as before.

## 0.14.0 · 2026-11-07

### Added

- A Brief from your own computer ends with a "Change settings" link to the README's new FAQ, in the Brief's language, which says how to change who gets the Brief, its time, the WhatsApp groups or the Sources later: paste the install line again, or ask Claude Code or Codex. A hosted family's Brief has no such link.
- The install adds Parent Recap Settings, which opens the setup page, and Parent Recap Check, which runs `parent-recap doctor` in a window that stays open for a screenshot, where your computer lists programs: on a Mac Spotlight (Command-Space) finds them, on Windows they're in the Start menu. Opening them asks for no permission. Pasting the install line again brings them to an existing install. Uninstall removes them, and `parent-recap doctor` warns when one is missing. The README's FAQ on changing settings starts with Parent Recap Settings. A hosted family gets none.
- The setup page answers four common questions where they come up, each folded until you open it, in English, Finnish and Chinese: on the Welcome step, whether it matters which browser or Google account opened the page, and what your partner's address is for; on the WhatsApp step, whether Parent Recap reads all your groups, and whether WhatsApp already on this computer matters.

### Changed

- A Mac now wakes for the evening Brief at the Brief's own time instead of 5 minutes before, and the evening job asks macOS to keep it awake while the Brief is made, so that a MacBook with its lid closed sends the Brief on time instead of once it's opened (still to be confirmed on a MacBook on battery). Updating moves the wake of an existing install: macOS asks for the Mac password once, and if that window is closed the Mac keeps waking as before, and `parent-recap doctor` says how to move it.
- The setup page's WhatsApp step says where Linked devices is on an iPhone, under the You tab (Android: Settings), and says to scan the code with the scanner that Link a device opens, not the camera in a chat, in English, Chinese and Finnish. Turning WhatsApp off and uninstall name the You tab too, where they tell you to remove Parent Recap from Linked devices.
- The Eepos school field, on the setup page and the hosted sign-up page, asks for the address in the browser on the school's Eepos sign-in page, such as espoo.eepos.fi, not the school's own website. A school's website typed there, such as www.espoonkuvis.fi, is said to be one, with where to copy the Eepos address from instead, in English, Finnish and Chinese.

## 0.13.1 · 2026-11-06

### Added

- The hosted sign-up page first asks what to call you: a short name of your choosing, such as "the Virtanens" or "Mia's mum", that only the maintainers see, so they know who signed up.

## 0.13.0 · 2026-11-06

### Added

- A family without Wilma can add its Kids on the setup page's Eepos and eVaka steps: next to a student or child who matches none of your Kids, "Add as a Kid" adds them under the name you call them, and their lessons or daycare events come under that Kid from the next Brief. Opened again later, the steps have a field to add a Kid by name.
- A Kid in more than one MyClub club gets every club's practices and games in the Brief: on the hosted sign-up, "Add another club" under a Kid takes another calendar link, and on the setup page's MyClub step a Kid with a link can add another club's link or remove one. An event that comes in two of a Kid's calendars shows once.

### Changed

- When the setup page's Gmail step gets a password that isn't an App Password, such as your own Google password, the fold "Google says App Passwords aren't available" opens by itself with its Open 2-Step Verification button, and the message says to turn 2-Step Verification on first if Google's App passwords page said your account can't use this setting, or to skip Gmail for now.
- In a pilot family's Brief, the feedback links read as a question instead of an error: a small grey "Feedback: ⭐ useful · ❌ wrong" line under each Action Item, and "Something wrong in this summary? Tell us" under the Digest, in English, Chinese and Finnish.
- Once you click Connect Gmail on the setup page, "Skip Gmail for now" sits beside Save, right under any message about the password, instead of above the steps.

## 0.12.0 · 2026-11-05

### Added

- A family without Wilma, such as at a private school, can sign up for the hosted version: leave the Wilma fields empty, write the children's names under "We don't have Wilma", and add at least one MyClub calendar link.
- Lessons, concerts and holidays from a music or art school on Eepos come in the Brief and its calendar attachment, for the right Kid, with one sign-in per school.
- A family signing up for the hosted version can add their music or art school's Eepos sign-in on the MyClub page. Without Wilma, a MyClub link or an Eepos sign-in is enough.
- A public daycare's events on eVaka, such as an excursion or a photo day, the days the daycare is closed and when the next week's reservations close come in the Brief and its calendar attachment, for the right Kid, with one sign-in per city.
- Each exam in Wilma's exam list comes in the Brief's calendar attachment as soon as the teacher adds it, up to four weeks ahead, for the right Kid and with what to study. A moved exam replaces itself in your calendar instead of showing twice. A family that doesn't want the Kids' exams among its own events can import the attachment into a calendar just for the Kids.
- The Brief tells what the daycare's messages and bulletins on eVaka say, once, under the right Kid. A message eVaka marks sensitive is only named, with a link to read it in eVaka, and no AI sees it. Nothing is marked read in eVaka.
- A family signing up for the hosted version can add their daycare's eVaka on the MyClub page: pick the city and give the email and password they use in eVaka. A wrong password is said at once. Without Wilma, an eVaka sign-in is enough.
- The setup page has optional Eepos and eVaka steps after MyClub, on Mac and Windows: sign in with your Eepos username or eVaka email and password, and the page checks it at once, keeps the password in the Keychain or Credential Manager, and shows which of your Kids each student or child is. A wrong password is said to be wrong and doesn't replace one that works. Opened again, the step lists the schools and cities added, and each can be removed.

### Changed

- The Brief tells a Wilma exam the first evening it's in Wilma's exam list, up to four weeks ahead rather than only a week, and again the evening before it.
- The Brief tells under each Kid the coming days a parent must plan for from MyClub, Eepos and eVaka, not only tomorrow's: a day the daycare or school is closed, a trip with its departure time or what to bring, an event parents attend or book, and a reservation deadline, saying in the Brief's language what a Finnish title means. Routine group activities stay out. The new calendar events are listed in date order.
- The hosted sign-up's MyClub page ends with Done, and says a family that doesn't use MyClub leaves its links empty and presses it.
- The setup page turns on the evening Brief by itself once your first Brief is sent, so closing the page after it no longer leaves the evening Brief off. On a Mac the page says why macOS then asks for your Mac password (so the Mac can wake up for the Brief). The last step says the evening Brief is on and at what time, and if the password window was closed, offers "Set the wake-up" to try again.
- The setup page's time field says "Every day at" instead of "Every evening at", since the Brief can come at any time you pick.
- `parent-recap doctor` reports an evening Brief that isn't on as a failure, not a warning, once a Brief has been sent.

### Fixed

- On an evening with nothing new from Wilma, Gmail or WhatsApp, an event from MyClub or another Source happening tomorrow is still told in the Brief, with its time and place.
- In the hosted version, the Brief's last line says neither WhatsApp nor Gmail is read there, not only WhatsApp, so a missing Gmail isn't taken for a quiet inbox.
- An evening Brief that was sent isn't sent a second time the next day when a later step of that evening's run failed, and catching up a missed evening at sign-in on Windows goes by your settings' time zone, so it no longer sends the Brief early on a computer set to another zone. `parent-recap doctor` and the setup page's last step say when the computer's time zone isn't the one in your settings.

## 0.11.1 · 2026-11-03

### Added

- The setup page shows each person's email confirmation as it happens, under "The Brief goes to …", without holding up Next. It reminds you to confirm your own address before "Send it to me", and Finish names anyone who won't get tonight's Brief yet, with "Send it again".

### Changed

- On the setup page, who gets the Brief is its own first step, before the Sources, and says nothing about Gmail. Gmail comes last on the list, with "Connect Gmail" and "Skip Gmail" side by side: its App Password steps show only after Connect, and Google's requirements fold under one line. Gmail can be skipped like any other Source.

## 0.11.0 · 2026-11-03

### Added

- The Brief tells each Wilma exam in the coming week, with its date, time when the school gives one, subject and what to study, and reminds you again the evening before.
- The Brief tells the lesson notes teachers record in Wilma: unexplained absences and remarks such as forgotten books or homework, with a short line for explained absences. Praise is left out, and a note recorded the day after the lesson still reaches the next Brief.
- The setup page's list of who gets the Brief takes up to six addresses, each with its own language, with "Add another" and "Remove", and Finish lets you add or remove someone later, for example after picking "Only me". Each new address gets its link to confirm.

### Changed

- The Brief always says when tomorrow's school day starts and ends, from Wilma's timetable.
- Events from MyClub and other Sources are told in the Brief's text on the evening before they happen, even when an earlier Brief already told them; events further ahead are only in the calendar.
- Each new calendar event listed in the Brief shows its place and the first line of its details under it, such as a MyClub training's hall.
- In the Wilma step's town search, a town's own Wilma comes first and says that all the town's schools sign in through it, so nobody takes the list for a list of schools.
- The Wilma password is kept in your computer's own password store (the Keychain on a Mac, Credential Manager on Windows), like the other passwords, and no longer in the wilma CLI's file, where it was only lightly encoded. An existing install moves it there on its next run, without signing in again.
- If ChatGPT's sign-in page fails or gets closed during setup, the AI step has a "Sign in to ChatGPT again" button that opens a new one, so you no longer have to close the browser and run the install line again.
- A family whose ChatGPT sign-in can't finish can pick Claude or a Gateway Key on the same step instead, without going back to Welcome.
- While the setup page installs Codex or Claude Code, it shows a moving bar and how long the install has run, and says the connection may be slow when it takes longer than usual, instead of one still line for minutes.
- On a Mac whose Codex isn't signed in yet, Welcome lets you go on with ChatGPT and says you'll sign in at the AI step, instead of sending you to a Codex app you may not have.

## 0.10.4 · 2026-11-02

### Added

- A family whose AI is its own Claude or ChatGPT and who connected Gmail can choose to send the Brief from their own Gmail, so nothing goes through Parent Recap's server.

## 0.10.3 · 2026-11-02

### Changed

- The MyClub step's "Open MyClub" button opens MyClub's New calendar subscription form directly, and the steps say what to fill in there: any name, only this Kid, Indication "All", Create, then Copy link, with a picture of the form and a tip that MyClub can be switched to English. A new illustrated guide, docs/myclub.md, shows the same steps in English and Chinese.
- Every Brief's footer says which version sent it: the hosted version on the parentrecap.com server, or Parent Recap on your own computer.
- Hosted Households run one shared copy of the program, so each new release reaches them from their next evening run.

### Added

- The README can be read in Finnish and Chinese, each with its own demo video.

## 0.10.2 · 2026-11-02

### Added

- A family whose Kids go to school in two towns, or who use two Wilma logins, can add both Wilmas on the setup page. The Brief reads both and says which one couldn't be read.

### Changed

- The README is now a short page with the 1-minute demo, the install line for Mac and Windows, and the privacy points; the install details moved to docs/install.md.

## 0.10.1 · 2026-11-01

### Fixed

- When the first Brief can't be sent from the setup page, the page says why and what to do: press Confirm in the email from `brief@parentrecap.com` (with a button to send that email again), today's Briefs are used up so try again tomorrow, or the Gateway Key was refused. Only a gateway that's busy or out of reach still asks to check the internet connection.
- The MyClub step explains the "Kalenteritilaukset" page MyClub sometimes opens, and where to make the calendar link there.
- The Gmail step says an App Password's name can be anything and its 16 letters must be copied right away because Google shows them only once, and a rejected password comes with the two usual reasons and what to do.

### Added

- A parent who answered "Only me" on Welcome can still add their partner's email on the setup page's Gmail step, which also says where to go for more than two people.
- A bug in the hosted version's sign-up page can no longer read a Hosted Household's Wilma password, MyClub links or Gateway Key.

## 0.10.0 · 2026-10-30

Every Brief now comes from `brief@parentrecap.com` through the Parent Recap gateway, and Gmail is only connected if the family wants the school's mail read (ADR 0032). A family whose AI is its own Claude or ChatGPT no longer asks the team for a Gateway Key: Parent Recap gets a send-only one by itself, and each person who gets the Brief confirms their address once (ADR 0033).

### Upgrading

- After updating (paste the install line again), Parent Recap asks the gateway for a send-only Gateway Key on its own, and each Recipient gets an email from `brief@parentrecap.com` with a link to confirm. The Brief goes only to addresses that pressed it, so press it once (look in Junk too). `parent-recap setup confirm --resend` sends the link again, and `doctor` says who hasn't confirmed.
- A family that sent the Brief from its own Gmail: it now comes from `brief@parentrecap.com` instead. The App Password stays only for reading Gmail, and only if the family reads it.

### Changed

- The setup page no longer asks how the Brief is sent, and the recipient fields ask which language each person's Brief is in.
- MyClub's "Where to find the link" shows MyClub's real Tapahtumat page with the three places to click numbered, and steps that match those numbers.
- The README's "What you need" says a family without a computer that stays on can ask the maintainers to host Parent Recap, and SECURITY.md says what the hosted version holds, where, for how long and who can read it.

### Added

- The hosted version, for invited families only, run by the maintainers on a Linux server: a family opens its Invite Link on a phone, signs up with its Wilma login and Recipients, watches each step tick off, and gets its first Brief right away. Its Brief says WhatsApp isn't read there. Nothing changes on a Mac or Windows PC.

### Fixed

- On Windows, the Brief no longer tries to go out as an iMessage, which always failed there.

## 0.9.3 · 2026-10-30

### Fixed

- If the Terminal or PowerShell window is closed during setup, the setup page says so within a few seconds on any step, instead of looking alive and getting stuck.
- The setup page says why it reads the Gmail senders: only who sent each email, so the family can tick the school, teachers and clubs, after which Parent Recap reads only mail from them. The Gmail step no longer says Gmail sends the Brief.

## 0.9.2 · 2026-10-30

### Fixed

- Gmail set to a language other than English (Chinese, Finnish and others) is read again, on the setup page's sender scan and in the evening run, where it used to stop with "command SEARCH illegal in state AUTH". An install from 0.9.0 or 0.9.1 gets this by pasting the install line again.

## 0.9.1 · 2026-10-30

### Fixed

- On a Windows PC whose company manages Windows Security, the setup page opens after install and `parent-recap` runs, where Windows used to block it with "Your administrator has blocked this action". An install from 0.9.0 gets this by pasting the install line again.

## 0.9.0 · 2026-10-30

Parent Recap can send the Brief itself, from `brief@parentrecap.com`, so a family can set up without Gmail and an App Password, and `parent-recap` runs in a new Terminal or PowerShell window without its full path.

### Added

- A Household with a Gateway Key can set `email.sender: gateway`, and its Brief, its first Brief from setup and its Weekend Picks then come from `brief@parentrecap.com` through the maintainers' gateway, so any mailbox can receive them. A Household that reads no mail (Wilma, MyClub or WhatsApp only) then needs no Gmail and no App Password. Gmail stays the default.
- A family using Parent Recap's AI can pick "Parent Recap sends the Brief" on the setup page and skip the Gmail step, with no App Password. A family whose AI is its own Claude Code or ChatGPT can do the same by pasting the Gateway Key the team sent them.
- A Brief sent this way says at the bottom that nobody reads its address and who to write to instead; the first one to a Hotmail or Outlook.com address says to mark it "Not junk" once.
- After WhatsApp is linked again, and on Finish at any later visit, the setup page names the WhatsApp groups Parent Recap reads and lets the family change them, and `doctor` names them too.
- After install, `parent-recap doctor` and `parent-recap uninstall` work in a new Terminal or PowerShell window, without the full path. Uninstall takes it away again.

### Changed

- On a Mac older than macOS 13.5 the install line stops before downloading anything and says, in English, Finnish and Chinese, to update macOS or use another computer.

## 0.8.1 · 2026-10-28

### Fixed

- The setup page's MyClub step opens MyClub's sign-in page instead of its club search page.

## 0.8.0 · 2026-10-28

WhatsApp is read as a Linked Device on a Mac and on Windows: the setup page shows a QR code, one scan on the phone pairs it, and the parent picks the groups to read (ADR 0027). WhatsApp for Mac and Full Disk Access are no longer needed.

### Upgrading

- A family already reading WhatsApp for Mac: after updating, open the setup page (paste the install line again, or `parent-recap setup page`) and scan the QR code once. The picked groups stay picked. Full Disk Access can be turned off for Python afterwards.
- Every install now puts in place the WhatsApp library the Linked Device runs on, and `doctor` says whether it is there.

### Added

- On macOS and Windows the setup page links WhatsApp by scanning a QR code with the phone, then lets the parent pick which groups to read. WhatsApp group messages are in the Brief once the Linked Device is paired; a background job keeps reading them whenever the family is signed in, and `doctor` says whether it is connected.
- When WhatsApp's link ends, or after updating from the WhatsApp for Mac version, the Brief and `doctor` say WhatsApp needs a new pairing and since when, and opening the setup page shows a QR code that pairs it again in one scan, keeping the picked groups.
- WhatsApp can be turned off on the setup page's Finish, and uninstall removes the pairing and says to remove the device on the phone.
- Before going to Google, the setup page's Gmail step tells parents to use a Gmail they've had for a while, not to make the App Password on the day of a password reset or account recovery, and to turn on 2-Step Verification first; if Google says App Passwords aren't available, it names the two likely causes in order.

### Changed

- The evening Brief no longer reads WhatsApp for Mac, and nothing asks for Full Disk Access any more; the setup page goes from the AI sign-in to WhatsApp's QR code. The docs and the setup and manage assistants say so.

### Fixed

- On a Windows PC, pairing WhatsApp no longer fails with "The pairing ended with exit code 1" when WhatsApp sends several credential updates at once.

## 0.7.4 · 2026-10-26

Setup gets stuck less: Google's App Passwords page opens in the family's own Gmail, a family without Wilma just skips it, and a failed check on the last steps says why and lets an optional Source be skipped.

### Changed

- Google's App Passwords page now opens in the family's own Gmail, not whichever Google account the browser uses by default. The setup page asks for the Gmail address before the Open button, and says what to do if Google shows another account.
- A family whose school doesn't use Wilma just skips Wilma: the page no longer saves or asks for a town without it.
- When a check on the Check or Finish step fails, the page says what went wrong with a Copy button, and on Check a family can skip WhatsApp, MyClub or Wilma for now so setup carries on.
- Finnish parents see the setup page in natural Finnish, with Google's and macOS's own names for things.

## 0.7.3 · 2026-10-26

The setup page is calmer: each step shows only what to do, background folds away, every Source a family can do without has a Skip link, and when a step fails, the reason shows right under it with a Copy button.

### Changed

- Each setup step shows only what to do, with background folded away, a Skip link on every Source a family can do without, and any failure shown right under what failed. A family whose Wilma program can't be installed can skip Wilma and carry on.
- When a setup step fails, the page shows why under its message, with a Copy button that adds the version, the computer, the step and the time, ready to send us.
- The setup page no longer asks pilot families for a household name. The label behind their feedback pseudonym is made at random, so it no longer comes from their email address.
- A saved Gateway Key, a saved MyClub link and a check where everything works now show in green, like the other steps that succeed.
- On Windows, the setup page registers the evening tasks and `doctor` reads them in milliseconds instead of seconds per task.
- A Windows family reading the plugin's listing or the setup skill's description is no longer told it's for Macs only.

## 0.7.2 · 2026-10-25

When the Wilma program doesn't install, the setup page says why, so a photo of the screen tells us what went wrong.

### Changed

- When the Wilma program doesn't install, the setup page shows why under the usual message: npm's error, a timeout, or what was missing afterwards. Try again clears it.

## 0.7.1 · 2026-10-23

On a Mac, the setup page installs Codex itself when it's missing, as it already did on Windows.

### Changed

- A family that picks ChatGPT on a Mac without Codex presses Install Codex on the setup page, and the page installs it and goes on to the ChatGPT sign-in, instead of being sent to download the ChatGPT app and waiting.

## 0.7.0 · 2026-10-22

Setup is harder to get wrong: the WhatsApp step waits for the chats to sync, the last step asks for one thing, Windows refuses an administrator install, and the Mac Keychain warning shows only when it's real. Under the hood, the Sources, the AI backends and the setup page were reorganised (ADRs 0022–0024) with no change to what families see.

### Changed

- On the last setup step, the page asks for one thing, Turn it on, and no longer shows a ✗ or a warning for what Turn it on hasn't done yet; once it has worked, it says plainly that setup is complete.
- A family without a paid ChatGPT plan reads that ChatGPT works on any plan, Free included; only Claude still needs a paid plan.
- Uninstall's closing notes list the untouched accounts as "Gmail, MyClub, Wilma, WhatsApp and Google" and put the Google Calendar note after the Source notes.

### Fixed

- A family who signs in to WhatsApp for Mac during setup now waits for its chats to sync, so its groups show up on the Check page instead of an empty list.
- On Windows, installing or setting up from a PowerShell window opened with "Run as administrator" stops at once and says to open PowerShell the normal way, instead of finishing a setup that can never send a Brief.
- Setup started inside tmux or over SSH warns that passwords can't be saved in the Keychain only when macOS really refuses them there, not on every step of a Mac where saving works.
- The setup page no longer logs a red error in the browser console on every load.

## 0.6.3 · 2026-10-22

No more header-only emails on quiet evenings, a skipped Source can be added later from the setup page, and on Windows a Brief missed while signed out comes at the next sign-in.

### Changed

- On an evening with nothing worth telling, such as one with only an ordinary timetable for the next school day, the family gets no email instead of one that's empty apart from the header.
- A family whose school and club news comes through Wilma, MyClub or WhatsApp can leave Gmail to only send the Brief, with no sender ticked, and gets no failed check or failed Source for it.

### Added

- A family who skipped a Source such as Wilma or MyClub can add it from the setup page's Check or Finish step, or later by opening the page again, without asking the Parent Recap team.

### Fixed

- On Windows, if nobody is signed in at Brief time, that evening's Brief now comes when someone next signs in, often the next morning, and the setup page and docs say so.

## 0.6.2 · 2026-10-19

The setup page reads more clearly on Windows, and a notice from a parent group both Kids share goes under the Kid it's about.

### Fixed

- A notice from a parent group shared by both Kids, such as "Chinese class is cancelled", goes under the Kid who takes that activity, not under both.
- A Windows family who picks ChatGPT or Claude before it's installed or signed in no longer sees a Check again button that suggests they should fix something first.
- On the Wilma step, the greyed-out town box now says right under it that Wilma is being got ready, or why that failed, so nobody thinks they must fill in the username first.
- A family who says their school doesn't use Wilma reads that the setup page is getting the list of towns ready, not Wilma.
- When Claude or Codex uninstalls Parent Recap on Windows, it lists what it would remove instead of crashing, and with --confirm removes everything instead of stopping after the first item.
- Uninstall no longer tells you to remove a Claude Code plugin you don't have.

## 0.6.1 · 2026-10-17

On Windows, the install line pasted into PowerShell works again, and choosing Claude on the setup page signs in.

### Fixed

- The install line pasted into a Windows PowerShell window installs Parent Recap instead of stopping with "'OSArchitecture' cannot be found".
- On Windows, the setup page's Claude sign-in window runs `claude setup-token` instead of stopping with a Python SyntaxError.
- On a night when the AI writes only things to know and no Digest, the Brief lists them by Kid instead of arriving empty.
- When the first Brief on the setup page looks wrong, the log now shows how many messages each Source read and how much the Brief held, so we can look into it afterwards.

## 0.6.0 · 2026-10-17

Parent Recap runs on a Windows 11 PC too: one PowerShell line installs it, and the setup page connects Gmail, Wilma and MyClub with the gateway, ChatGPT or Claude (ADR 0019). On a Mac and on Windows, the Kids now reach the AI as Kid A and Kid B, and the Brief reads tighter.

### Added

- Windows 11 (x64): paste one line into PowerShell to install, then finish setup in the browser page with the gateway, ChatGPT (the page installs and signs in Codex) or Claude (the page installs Claude Code and takes its token). The evening Brief runs from Task Scheduler and wakes the PC, as long as you stay signed in to Windows (ADR 0021). `doctor` checks it, and `parent-recap uninstall` removes it, with the same choice about the archive of past Briefs as on a Mac. Not on Windows yet: WhatsApp, Google Calendar mode, and changing settings in a chat. See `docs/windows.md`.
- When the AI that writes your Brief stops working, the setup page's Finish step can switch to Claude, ChatGPT or the gateway, or take a new Gateway Key, without a chat or Terminal.
- The setup page's first step has a folded list of what to have ready: the Wilma login, a MyClub link per Kid, Gmail's 2-Step Verification and your phone.

### Changed

- With the AI filter on, the Kids reach the AI as Kid A and Kid B by default. The Brief still shows their names. Ask Claude or Codex to send their names as they are.
- An English or Chinese Brief translates everyday Finnish words (eväät, vaatetus, kota), keeping the Finnish only in brackets after a form's or event's name, such as 家长会（vanhempainilta）.
- The Brief skips sections and lines that only say there is nothing new, lists each to-do once under its heading, and says a paper to sign is in the kid's home folder or bag instead of sending you to Wilma.
- Finnish texts read more naturally after a native review: held-back messages, the gateway's daily credit, a WhatsApp permission problem, changing the AI, a cut-off reply and a Source that couldn't be read. A translated Finnish Brief no longer repeats a Finnish word in brackets.
- The Full Disk Access step names the exact Python file Finder selects, such as python3.13.
- The README and troubleshooting say the evening job runs only while someone is logged in to the Mac, and what to do after a restart. `doctor` says "installed but not loaded for this login" instead of "not installed yet" then.

### Fixed

- Uninstall no longer misses something setup installed when two setup steps finished at the same moment.
- On a Windows PC whose language isn't set to UTF-8, setup no longer says it couldn't read Gmail when a sender's name has characters such as Chinese or č.
- The setup page's last step says the evening time you chose on the Check step, not 21:00.

## 0.5.8 · 2026-10-12

A Household without a Claude or ChatGPT subscription can be invited to get its Brief through the maintainers' gateway, and setup says why the WhatsApp check failed.

### Added

- An invited Household can pick "Provided by Parent Recap" on the setup page and paste its Gateway Key there. The Brief is then written through the maintainers' gateway, without Claude Code or Codex installed. What passes through the gateway, what it keeps and where it runs is in `SECURITY.md`.
- Each Gateway Key has a credit for the day. When it's used up, the Brief says so at once, instead of waiting as if the model were busy, and the credit comes back in time for the next evening's Brief.
- `manage` switches between Claude, ChatGPT and the gateway, and can replace a Gateway Key.
- parentrecap.com has a homepage in Finnish, English and Chinese.

### Changed

- When the WhatsApp check fails during setup, the page says why and offers the step that fixes it: turning on Full Disk Access yourself, ticking a group again, or waiting for WhatsApp for Mac to show your chats.
- The setup page says your messages are filtered before they reach the gateway only when the AI filter is on.

## 0.5.7 · 2026-10-10

Much less of your messages reaches the AI: other people's names, phone numbers, email addresses and links go as placeholders, and messages about a child's health, support, bullying or welfare stay on your Mac (ADR 0013).

### Upgrading

- Updating installs the new Wilma program (wilma CLI 2.1.2) into `~/ParentRecap/wilma`. If the download fails, the old one keeps working and the next update tries again. The evening Brief now signs in to Wilma once, not once for every message, so Wilma signs you out in your browser less often.

### Added

- The AI filter, on by default. Ask Claude or Codex to turn it off if you want the AI to get your messages as they are.
  - Phone numbers, email addresses and links reach the AI only as placeholders. The Brief still shows them.
  - The names of the teachers, other pupils and other parents who send the evening's messages reach the AI only as placeholders. The Brief shows each name as the message wrote it.
  - Messages about health, special support, bullying or child welfare are not sent to Claude or ChatGPT. The Brief lists them with a link, so you read them yourself. Announcements and other messages sent to everyone are never held back, nor a Wilma message that Wilma lists 15 or more addressees for.
  - With Google Calendar, the AI sees only events about the Kids. Your own appointments reach it only as busy time.
  - The AI that picks weekend events no longer sees the Kids' names.
- `parent-recap ai-filter-report` shows, as counts only, what the AI filter catches in your own archive of past evenings. With `--held-back` it opens the list of held-back messages in TextEdit and never prints it, so Claude or Codex can run it for you without the messages reaching the chat.

### Changed

- The setup page's AI sign-in step says that Claude and ChatGPT may train on your chats by default, and where to turn that off. The README explains what reaches the AI and what doesn't.
- In a pilot family's Brief, the ⭐ / ❌ feedback links send the team the item as the AI saw it, the Kids as Kid A and Kid B, and a code made from your family's name instead of the name.
- The MyClub step says to tick only one Kid in MyClub's calendar subscription and make one link per Kid. It shows the link you pasted, starts empty for each Kid, shows the result where you pressed Check and save, and won't save the same link for two Kids.

### Fixed

- With only the ChatGPT app installed, setup and the evening Brief now find its Codex. When Codex is missing, the page says where to get it and offers a download button.
- A Household whose model is billed per use and runs out of API credit gets its fallback Brief at the usual time, not 30 minutes late.

## 0.5.6 · 2026-10-08

The Wilma step of setup asks for your town, not your school.

### Changed

- The setup page's Wilma search asks for your town, and says that all of a town's schools sign in through the town's Wilma, so the school's name isn't needed. Before, it said "town or school", and a school's name never matched, because Wilma's list has one entry for each town's schools. The few independent schools with their own Wilma can still be found by name.

## 0.5.5 · 2026-10-07

Parent Recap replaces FamilyBrief in text, folders and jobs (ADR 0010), brings its own Python and Node, and reads WhatsApp with Full Disk Access.

### Upgrading

- Parent Recap now installs its own Python into `~/ParentRecap/runtime` and no longer needs Homebrew's, so a `brew upgrade` can't stop the evening Brief any more (ADR 0011). The install rebuilds the program's Python packages on it. Since the Python is new, macOS no longer lets Parent Recap read WhatsApp: if it reads your WhatsApp groups, add the Python path the install prints to System Settings → Privacy & Security → Full Disk Access.
- Parent Recap also installs its own Node, and setup installs the Wilma program into `~/ParentRecap/wilma` and runs it on that Node, so Wilma works on a Mac without Node and you don't need Homebrew any more (ADR 0011). Setup installs the Wilma program again the first time you connect Wilma; a Node or Wilma program the Mac already has isn't used or touched. The install downloads about 230 MB.
- This version does not move an earlier install. If `~/FamilyBrief` holds a program, or the jobs `com.family.brief` or `com.family.weekend-events` are loaded, `get.sh` and `install.sh` stop and say so: run `~/FamilyBrief/app/.venv/bin/family-brief uninstall` first, then install again. An archive you kept in `~/FamilyBrief` doesn't block the install.

### Changed

- The program lives in `~/ParentRecap`, the jobs are `com.parentrecap.daily` and `com.parentrecap.weekend-events`, and the variables are `PARENT_RECAP_HOME` and `PARENT_RECAP_BG`.
- The command is `parent-recap`; `family-brief` still works. The Brief's own text, hints, logs and docs say Parent Recap and `~/ParentRecap`.
- Unchanged: the Keychain service, the Google Calendar event properties, the `.ics` UID and `~/.family`.
- `parent-recap schedule run-now` starts the evening job right away, with the job's own Python and settings, so the real scheduled run can be tested without waiting for its hour. `--weekend` starts the Weekend Picks job.
- When WhatsApp can't be read, the Brief says Parent Recap's Python may have changed, and `doctor` says when the Python given Full Disk Access is no longer the evening job's and prints the path to add.
- WhatsApp's permission is Full Disk Access on Parent Recap's own Python, not App Management (ADR 0012): on macOS 26, Allow on "python3.x would like to access data from other apps" lasted one read, so the evening Brief went out without WhatsApp. Setup, the setup page and `doctor` check for Full Disk Access first, without macOS asking anything, and only then read WhatsApp, so an Allow click can no longer make them pass. `parent-recap full-disk-access` (formerly `app-management`, which still works) opens it.

## 0.5.4 · 2026-10-06

The pilot feedback Form ships with the program.

### Setup

- Setup asks whether you're a pilot family. If you say yes, the evening Brief has ⭐ / ❌ links that open the pilot feedback Form already filled in, so you only press Submit.

## 0.5.3 · 2026-10-05

Fixes from setting up on Xiao xi's Mac mini.

### The evening Brief

- The evening Brief reads the Claude token and the Gmail App Password without a hidden Keychain popup. If doctor says macOS asks for the Keychain password, storing the token or App Password again once fixes it.
- Setup and the evening Brief find Claude Code, Codex, Node and the Wilma CLI even when macOS's own Terminal doesn't have them on its PATH, as with fish, nix or a custom npm folder.

### Setup

- The setup page finishes with "All done" when only warnings are left, and stops you if the evening Brief can't sign in to Claude.
- A "Check again" button on the last step runs the checks again after you fix something, without turning anything on again.
- Run inside tmux or over SSH, setup warns at the start that passwords can't be saved there, and if saving fails it says to run it again in a plain Terminal window, instead of asking you to click Allow on a prompt that never comes.
- Saying yes to pilot feedback will set it up fully, with nothing to paste, once the pilot Form ships with the program. Until then setup doesn't ask.

## 0.5.2 · 2026-10-05

Setup page fixes from the first web setup on an Intel Mac.

### Setup

- The setup page's last step says which check failed and what to do, and always ends: with "All done", or with "Finish for now" and how to come back later. The Terminal window then says it can be closed.
- After each Source is connected, the page says which Source comes next and moves to it.
- The page explains that a sleeping Mac wakes for the evening Brief, but a Mac that's shut down makes no Brief, so leave it asleep or locked in the evening.

## 0.5.1 · 2026-10-05

Install and uninstall fixes from the first tries on an Intel Mac and a Mac mini, and retries when the AI is busy.

### Install and uninstall

- The install line installs only ready-made packages, at the versions we tested, so it works on Intel Macs again and never tries to compile anything on your Mac. Apple Silicon Macs are recommended, and Intel Macs work for now on a best-effort basis.
- If the install can't set up its Python packages, you see a short message saying where its log is and what to do next, instead of pages of build output. Every install keeps a dated log in `~/FamilyBrief/logs`.
- The install leaves out Google's packages, which only Google Calendar uses. They're installed when you turn Google Calendar on, and on every update while you use it.
- Uninstall also removes the wilma CLI, the Wilma sign-in with its password, and the Claude Code plugin when setup installed them, and leaves the ones you had before setup.

### The Brief

- When Claude or ChatGPT is too busy in the evening, Parent Recap tries again a few minutes later instead of sending a Brief without its Digest.

## 0.5.0 · 2026-10-04

Setup moves into a page in your browser (#84).

### Install and setup

- Every family installs with the same line in Terminal. It opens a setup page in your browser, in Suomi, English or 中文, and you click through it instead of chatting. Setup in Claude Code or Codex is still there if you prefer it.
- Welcome asks a few choices with defaults: Claude or ChatGPT, whether your partner gets the Brief too, and pilot feedback. It checks that Claude Code or Codex is installed and signed in.
- You connect your Sources from one list and can skip the ones you don't need:
  - Wilma: find your town in a search box and sign in on the page, where your password manager can fill in the login. A Terminal window is offered only if that doesn't work.
  - Gmail: paste the App Password into the page.
  - Claude: click Authorize in your browser, with nothing to copy. ChatGPT: sign in to Codex from a button.
  - WhatsApp: pictures show what to switch on in System Settings, and the step ticks itself once it works.
  - MyClub: paste each Kid's calendar link.
- One page to confirm what was found: your Kids and the name the Brief calls each of them, the WhatsApp groups and Gmail senders to read (public mail services are never offered), each Recipient's language and the evening time.
- You see your first Brief in the page as it will look in your email, and send it to yourself only. Pilot families can tell us right there when something's wrong.
- One button turns on the evening Brief and the Mac's wake-up, with your Mac password typed only into macOS's own window. A checklist then shows what's set up, and the page closes itself.
- If you get stuck on a step, "Continue in the chat" opens Claude, or tells you what to type in Codex, and setup carries on from the same step.
- Setup in the chat checks your answers before saving them and remembers how far you got.

Passwords typed into the page go only to Parent Recap on your Mac. The page can be opened only from your own Mac, and it stops when setup is done or after 30 minutes without use.

## 0.4.3 · 2026-10-03

Fixes from the first setup rehearsal on a fresh Mac (#56).

### Install and setup

- Setup asks one thing at a time, mostly as choices you tap, and no longer asks for your Kids' school or class.
- The Wilma sign-in window explains in your language what to type, and closes Wilma by itself once you're signed in, so you no longer see the student picker or an error.
- Setup no longer asks about Google Calendar, so new events always come as an attachment on the Brief. The assistant never searches your folders or opens your files.
- If Claude Code isn't installed, setup gives Claude Code's own installer, which keeps it up to date by itself, and explains the "Auto-update failed" notice if you see it.
- If you installed from the zip, pasting the Claude Code line now moves you to the latest release instead of keeping the old version.

## 0.4.2 · 2026-10-02

A new setup: fewer questions, one list of things to connect, and no Terminal windows for passwords (#43).

### Install and setup

- Install by pasting one line into Terminal, one for Claude Code and one for Codex. Pasting it again later updates Parent Recap.
- Setup asks fewer questions. You check a card of defaults, connect each Source from one list (WhatsApp and MyClub can be skipped and added later), confirm one page of what was found, and see a preview of your first Brief before it's sent.
- Passwords and links go into macOS dialogs with a lock icon, never the chat: the Gmail App Password, the Claude token and each Kid's MyClub calendar link. Setup checks each one before saving it.
- Claude's sign-in opens in Terminal for you, so you only copy the token into the dialog, without typing commands.
- Setup signs you in to Wilma, reads your Kids from it and takes your city from the Wilma address.
- Setup sets the Mac's nightly wake-up itself, with your Mac password entered in macOS's own dialog.
- Setup ends with one check that the program is installed, the health check is all OK, the first Brief reached everyone, the nightly job is on and the Mac wakes for it.
- Weekend Picks are no longer asked in setup. Turn them on any time by asking.

### Uninstall

- Remove Parent Recap by telling Claude or Codex "uninstall Parent Recap". It lists everything first, asks whether to keep your past Briefs, and leaves your accounts as they are.

## 0.4.1 · 2026-10-02

Fixes from the first fresh-install rehearsal (#2).

### The Brief

- The emailed Brief shows each Kid's name as a heading with their points as a bulleted list, instead of raw `##`, `**` and `-` marks.
- Dates in the Digest, Notices and Action Items are written the way your language writes them, never as 2026-10-07.
- Each Kid is called by the same everyday name throughout the Brief. A household set up before 0.4.1 can ask the assistant to add each Kid's everyday name.
- The mail preview lists the Action Items instead of only counting them.
- The problem lines in the Brief, the notes on calendar events and Weekend Picks, and the calendar attachment's name say Parent Recap instead of FamilyBrief.

### Calendar

- An exam, outdoor day, shortened school day or other school event that a message gives a date for but no start time now arrives in the calendar as an all-day event.
- The calendar no longer gets an entry for an Action Item's due date, or for a regular training that just carries on, such as after a holiday.

### Setup

- Setup asks your city, where school mail arrives and about WhatsApp groups first, and fills in your Kids from Wilma instead of asking.
- Weekend Picks are offered only where they have events nearby: Helsinki, Espoo, Vantaa and Kauniainen.
- The Gmail sender scan shows its progress, the WhatsApp permission step is a single drag from Finder, and the wake-up command warns before it replaces a wake schedule the Mac already has.
- The setup guides say Parent Recap instead of FamilyBrief.

### Reliability

- When Gmail, Wilma or MyClub is slow to answer, Parent Recap tries once more instead of sending the Brief without it.

## 0.4.0 · 2026-10-01

The first public release, now called **Kinlace Parent Recap**.

### Install and setup

- The product is now called Kinlace Parent Recap. Install it with `/plugin install parent-recap@kinlace` from the public `kinlace/parent-recap` repository, or from the latest release zip, with no GitHub account. Start it with `/parent-recap:setup`. Families who installed an earlier version in Claude Code remove the old `family-brief` marketplace first (see the README).
- The README, setup docs, example config and installer messages are in English. Setup and manage reply in the language the parent writes in, and `doctor` and the setup scripts speak English.
- Setup asks each parent's language, and a parent can change theirs or add a Recipient later just by asking.
- Pilot families are told what the ⭐/❌ feedback links send and are asked for consent during setup. They can turn the links on or off later.
- A new household that picks Google Calendar mode is asked for a Google client file (the one we hand out, or their own) before authorizing. The default `.ics` attachments need nothing.
- The README and install zip say how data flows, where each password lives, and that Parent Recap isn't affiliated with the services it reads (SECURITY.md, MIT licence).

### Languages

- Each family chooses the Brief's language, and the whole Brief follows it, the program's own lines included. A config without `summary_language` now gets an English Brief. Configs copied from the old example already say `zh` and stay Chinese.
- Each parent can get the Brief in their own language, with the same content. The Brief is written once and translated, so a second language costs one extra model call a night.
- A parent never gets a translated Brief that quietly dropped an item or changed its date or Kid. On a night the translation goes wrong, they get the original with a short note at the top.
- A parent can pick any language, such as Swedish, and the whole Brief comes in it, headings and hints included. English, Chinese and Finnish are the reviewed languages. Others are best effort.
- Weekend Picks and the archive in `~/FamilyBrief` follow each Recipient's language too.
- Dates and times read the way people write them in each language ("Thu 1 Oct 09:00", "10月1日 周四 09:00", "to 1.10. klo 9.00").

### A more reliable nightly Brief

- If a night's Brief fails to send, the next night's Brief includes everything from the failed night.
- A hiccup while reading Gmail, Wilma or WhatsApp no longer makes messages disappear. They show up in the next Brief.
- On a night when no Source could be read, the parents get a short Brief that says which Sources failed and how to fix each one.
- An odd-shaped or cut-off reply from the AI no longer crashes the night or quietly drops items. A Brief that may be incomplete says so.
- MyClub match and training times show Helsinki time. A night that wasn't delivered no longer creates duplicate Google Calendar events.
- Events already written to Google Calendar before a failure partway through the night are still listed in the Brief.
- The Brief no longer adds "drop off / pick up" to-dos for events and schedule changes it already lists.
- One odd pick from the AI no longer stops the Friday Weekend Picks email or mixes up next week's kept and deleted picks.
- A setup preview that gets cut off no longer leaves a hidden job running, and two runs can't happen at once.

### Safety and privacy

- A message in a parent group or an email can no longer get Parent Recap to add a made-up event or link to the family calendar. Calendar events must cite a real message, and the model is told that message text is data, not instructions.
- The AI call can't run commands or read other files on the parents' Mac. The prompt goes over stdin, Claude sessions aren't saved, and the Claude token stays off the command line.
- Other accounts on the family Mac can't read the archive or logs: `~/FamilyBrief` and everything Parent Recap writes is owner-only. The MyClub calendar link stays out of logs and chat, and parents add it in their own Terminal.

### For operators

- The pilot feedback form is in English for every Household. Re-run `ops/feedback-form/create_feedback_form.gs` and hand out the new `feedback` section, since links from this version pre-fill the English options.
- Releases are tagged builds: pushing `vX.Y.Z` runs the tests on macOS, publishes the zip as a GitHub Release and moves `stable`.

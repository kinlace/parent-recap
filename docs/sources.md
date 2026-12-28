# Setting up the Sources

Each section but the last is written for the agent (Claude or Codex) guiding the user; [Adding a Source](#adding-a-source) is for developers. The agent runs the `$FB setup` commands itself: each asks for a secret in a macOS dialog with hidden input, or opens what the user signs in to, checks the result and prints one line of JSON, so a secret never reaches the chat. Every command marked **Terminal** must be run by the user in their own Terminal app.

`FB=~/ParentRecap/app/.venv/bin/parent-recap`, `PY=~/ParentRecap/app/.venv/bin/python`

## Gmail

Gmail only **receives**: it reads the mail of the senders ticked, for news no other Source brings (a school's or the city's own mail, a club that emails). It doesn't send the Brief, which comes from Parent Recap's own address (below), unless a Household whose AI is Claude or ChatGPT later turns on sending from its own Gmail, with the same App Password (ADR 0034; `email.from_gmail` in `config.md`). It uses an App Password; no Google Cloud project is needed. A Household whose school mail doesn't come to Gmail skips it.

1. Tell the user they never give Parent Recap their Google password. An App Password is a separate 16-letter password that only Parent Recap uses, and they can delete it in their Google account. Google may ask them to sign in on its own page first. Before they go to Google, tell them to use a Gmail they've had for a while (a new one needs a phone number and a few days before Google lets it make an App Password), don't do it on the day of a password reset or account recovery (Google blocks security changes then), and turn on 2-Step Verification first
2. `$FB setup gmail --address you@gmail.com` opens https://myaccount.google.com/apppasswords?authuser=you%40gmail.com, Google's App Passwords page in that Gmail rather than the browser's default Google account (it falls back to the default one if that Gmail isn't signed in on the browser: then the user switches account or adds it there), and a dialog. The user enters `Parent Recap` as the app name (only a label, for finding it later), clicks "Create", and right away (Google shows them only once) pastes the 16 letters into the dialog. The command tests the sign-in and, if it works, saves the password in the Keychain. If the page isn't available, the user clicks that choice in the dialog, and the command links to 2-Step Verification (https://myaccount.google.com/signinoptions/two-step-verification)
3. `$FB discover gmail-senders` lists the sender domains of the past 60 days (senders only, no message bodies); pick the school, class, club and music school domains together with the user. Leave out `myclub.fi` when MyClub is connected and `inschool.fi` when Wilma is: that mail is the news the Source already brings, so the Brief would have it twice

Notes:

- If Google says App Passwords aren't available, check the two likely causes in order: the page opened in another Google account (the address at the top of Google's page isn't their Gmail: they use Switch account, or add their Gmail there, and open the page again), or 2-Step Verification is off (https://myaccount.google.com/signinoptions/two-step-verification). Google Workspace accounts managed by an employer or school may have App Passwords disabled by the admin; use a personal Gmail instead
- **Never put public domains in the allowlist** (gmail.com, outlook.com, icloud.com). For teachers or coaches using a personal address, put the full address in `allowlist_senders`
- The program already skips mail the user sent to themselves, drafts, Sent, Promotions and Social
- With no sender ticked, Gmail isn't read at all, and neither the evening run nor the health check signs in to it
- **Every Brief is sent from Parent Recap's own address** (ADR 0028, ADR 0032). The Brief, Weekend Picks and the first Brief from setup go from `brief@parentrecap.com` through the maintainers' gateway, with the Household's Gateway Key, whatever its AI. Any mailbox can receive it, Hotmail included. Nobody reads that address, and the Brief says so and names the first Recipient's address to write to instead. A Household that reads no mail (Wilma, MyClub or WhatsApp only) needs no Gmail and no App Password at all. `doctor`'s "Brief sending" check asks the gateway, without sending anything, whether it answers and takes the key. A Household whose AI is its own Claude Code or Codex gets a send-only Gateway Key from the gateway itself (ADR 0033): the setup page asks for it once the Recipients are saved, on its step for who gets the Brief, and `$FB setup confirm` does from the chat. The key is bound to the Recipients, and the gateway emails each of them, from `brief@parentrecap.com` in their language, a link to confirm; it sends the Brief only to those who confirmed. `$FB setup confirm --resend` and the page's "Send it again" send the email again. A changed Recipient is bound by the setup page or by `doctor`, which `manage` runs after a change, and gets a link of their own. `doctor`'s "Brief sending" check is ❌ while nobody has confirmed and ⚠️ while someone hasn't, naming them. A key from the maintainers can still be stored with `$FB setup gateway`, or pasted in the fold of the setup page's step for who gets the Brief (below); it isn't bound to addresses. What passes through the gateway is in [SECURITY.md](../SECURITY.md#delivering). Configs written before ADR 0032 may still say `email.sender: gmail` and `email.from_addr`; both are ignored, so such a Household sends through the gateway. Without a key, `doctor`, the setup page's Check and Finish, and the evening run get one the same way, and say to confirm the email; the night's Brief goes out the next evening once someone has
- **The setup page's first Connect step** asks who gets the Brief, before any Source and naming none (#708): each Recipient's address and language, the setup parent first. Unless the gateway is the AI and its key is the AI step's, saving them gets a send-only Gateway Key, and the page says whom the confirmation email went to, with "Send it again"; a key from the team can be pasted in a fold instead, which it tests by sending nothing and stores. Gmail is the last Source on the list: Connect Gmail, only to read the school's mail, or Skip, side by side; the App Password's steps show only after Connect. Hotmail and Outlook.com may put the first Brief in Junk while Parent Recap's address is new: mark it "Not junk" once. The page says so beside such an address, and so does the first Brief from setup when it goes to one. A skipped Gmail can be connected later from Connect's list, through Check's or Finish's link back; the Brief goes on to the same Recipients

### School mail at another address

The program reads the one Gmail account above, and can't read a second account. If the school, the teachers or the clubs write to another address (a work address, Outlook, iCloud, another Gmail), the Briefs come out empty until that mail reaches the Gmail account. Either:

- **Forward it automatically** from the other address to the Gmail account. Use the mail service's automatic forwarding setting (in Gmail: Settings → See all settings → Forwarding and POP/IMAP → Add a forwarding address; in Outlook.com: Settings → Mail → Forwarding). Forwarding by hand doesn't work: a forwarded message comes from the parent, not the school, so the allowlist doesn't match it. If the service can forward only some mail, a filter on the school's domains is enough
- **Give the school the Gmail address**: update the contact details in Wilma, if the school lets parents do that there, and tell the teachers and clubs

## AI login (required, pick one)

`llm.backend` in the config decides which AI writes the Brief each night.

### ChatGPT (`llm.backend: codex`)

1. Sign in to Codex with a ChatGPT account. The setup page does this: if no `codex` is found on the Mac, its Install Codex button runs OpenAI's own installer, which puts the Codex CLI in `~/.local/bin` without administrator rights, then opens the ChatGPT sign-in in the browser. A Mac with the Codex or ChatGPT desktop app already has a Codex: open the app and log in to Codex there instead. Any ChatGPT plan works, Free and Go included: OpenAI includes Codex, its command line too, in every plan ([Using Codex with your ChatGPT plan](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)). Free and Go have lower usage limits; one Brief a night fits in them
2. No extra token is needed. The scheduled job uses the codex it finds, the app's first, and its saved login (`~/.codex`)
3. `$FB doctor` makes a test call; once the Codex line shows ✅ you're done

Notes:

- The program prefers the codex bundled in `Codex.app` or `ChatGPT.app` (in `/Applications` or `~/Applications`; the ChatGPT app keeps it in `Contents/Resources/codex-cli/bin/codex`), because it updates with the app. A `codex` the setup page installed (`~/.local/bin/codex`), or one installed with npm or brew, is only used when no app is found. To point to another path, set `llm.codex_path`
- Every call is isolated: an empty temporary folder, a read-only sandbox, no saved session, and none of the user's own Codex configuration, MCP tools, `AGENTS.md` or skills. To leave `AGENTS.md` out, the call gets a temporary `CODEX_HOME` whose `auth.json` is a link to the user's own, so a sign-in Codex renews is saved where their own Codex reads it. Their own `.env` there, which may name a proxy, is linked too. Their own `CODEX_HOME` is used, with its `AGENTS.md`, when the sign-in is in the system's own store, or on Windows without the right to make links (an administrator, or developer mode)

### Claude (`llm.backend: claude`)

The scheduled job runs in the background and can't use Claude Code's login.

1. `$FB setup claude` opens `claude setup-token` in a Terminal window and Claude's sign-in page. The user clicks Authorize, and the window shows a token starting with `sk-ant-oat01-` (valid for one year)
2. The user pastes the token into the dialog the command shows, then presses Enter in the Terminal window to clear it. The command makes one test call and saves the token in the Keychain (service `family-brief`, account `claude-oauth-token`)

Notes:

- `setup-token` needs a Claude Pro or Max subscription
- If the user's `~/.zshrc` exports `ANTHROPIC_API_KEY`, it clashes with subscription login. The program prefers the Keychain token, but it's best to have the user remove that line
- Without a subscription, an API key works too: in **Terminal** run `security add-generic-password -U -s family-brief -a anthropic-api-key -T /usr/bin/security -w`, press Enter and paste the key (`-T /usr/bin/security` lets the evening job read it without a Keychain prompt). It's billed per use, a few cents a day

### Parent Recap's gateway (`llm.backend: gateway`)

For Households without a Claude or ChatGPT subscription whom the maintainers give a key (ADR 0014). The maintainers send the Household a Gateway Key, starting with `sk-`, over a private channel. Neither Claude Code nor Codex is needed.

1. Before the Household picks it, tell them what [The maintainers' gateway](../SECURITY.md#the-maintainers-gateway) in SECURITY.md says: after the AI filter when it's on, their messages go through a server the maintainers run in the EU, which keeps token counts and cost but not the text
2. `$FB setup gateway` asks for the key in a macOS dialog, makes one small test call through the gateway and saves it in the Keychain (service `family-brief`, account `gateway-key`). On the setup page, the key goes into the AI step's own field instead
3. `$FB doctor` checks that the gateway answers and the key works

Notes:

- Each key is capped at $0.10 a day. A key past its cap is ⚠️ in doctor until the next day, and that night's Brief comes without its Digest
- A key the gateway doesn't know, or that the maintainers turned off, is ❌ in doctor: ask the maintainers for a new one and run `$FB setup gateway` again
- `llm.gateway_url` says where the gateway is, `https://gateway.parentrecap.com` by default

## Wilma (optional)

This uses the community open-source wilma CLI (not affiliated with Visma).

1. The wilma CLI 2.5.0, the version setup is tested with. The setup page and `setup wilma` install it themselves into `~/ParentRecap/wilma`, with Parent Recap's own Node, which the install downloads, so the Mac needs no Node or Homebrew; the CLI always runs on that Node (ADR 0011). Each update of Parent Recap moves a wilma CLI installed there to the version that release pins. One that couldn't be updated, as on a Mac offline, keeps working, and the next update tries again. The setup page then signs in without a Terminal window: the family picks their town from Wilma's list and types the Wilma username and password into the page, which writes the CLI's saved sign-in the way the CLI does and checks it by listing the Kids (ADR 0008). A wrong password is said to be just that; any other failure offers the Terminal window below
2. `$FB setup wilma --language <code>` opens the wilma sign-in screen in a Terminal window, under a short guide in that language (English, Chinese or Finnish; English for any other): the user types the town in Finnish and picks the city or school (Espoo / Helsinki / Vantaa / Kauniainen / Helsinki private and state schools, or for another city, its Wilma address as in "Cities without a preset" in `config.md`), then logs in with the **parent account**, the same username and password as on the Wilma website or app. If the account has two-step verification, use `--totp-secret` as the CLI prompts. Once the CLI has saved the sign-in, the window ends it, so the user doesn't see its student picker or menu: setup reads every Kid anyway
3. The command waits for the sign-in, then reports the students and the city from the Wilma address (it works before the config exists, so setup can prefill the Kids from it)
4. Each Kid's `name` in the config should match Wilma exactly; put the name the family calls the Kid by in `everyday_name` (the Brief uses it everywhere) and any other names in `aliases`
5. Set `wilma.enabled: true`

Note: Wilma only publishes the timetable for about two weeks ahead, so later dates being empty is normal.

Each exam in Wilma's exam list in the next four weeks goes into the Brief's calendar (the `.ics` attachment, or Google Calendar in google mode) the first evening it is seen, all day, or at its start time when Wilma gives one, for the right Kid, with what to study (ADR 0040). The program does this itself, not the model, and every Household gets it: a family that doesn't want the Kids' exams among its own events imports the `.ics` into a calendar of its own for the Kids. An exam the teacher moves to another day replaces itself in the calendar, since it keeps its UID. The Brief tells each exam under its Kid twice: the first evening it is seen, and again the evening before the school day it falls on.

The Brief also has the teachers' lesson notes (merkinnät) and the homework they entered for lessons since the previous school day (at least two days back, so a lesson recorded the next day isn't missed), each once, under its Kid (#5). It tells an unexplained absence and a remark on behaviour or missing materials, confirms an explained absence in a few words, groups an absence over several lessons into one line, and leaves praise out. Homework is an action item with what to do. Each counts in the Brief's "Read tonight" line under Wilma.

A Household's first Brief, the one the setup page makes or the hosted sign-up sends, also has a section from the four weeks before the three days it covers (ADR 0066): what the parents may need to sign up for, then what has a date still to come. It reads the school news of those weeks, at most the 15 newest, and only lists the older messages, since opening one marks it read in Wilma: it gives their title, date and link, and says a deadline isn't known. A message whose title doesn't show that it went to many may be about one Kid, so the section says only that there is one, with its date and link. With fewer than three things to tell the section is left out.

The wilma CLI signs in with every sign-in saved in `~/.config/wilmai/config.json`, also one made with a wilma CLI of the family's own, and Parent Recap reads the Kids of each. When a sign-in for none of the Kids stops working, the Brief doesn't say so: `$FB doctor` names it, with the command that removes it.

A Household whose Kids go to school in two towns, or use two guardian logins, signs in to each Wilma (#647). Once one is signed in, the setup page's Wilma step, opened again from the Source list, lists each Wilma with the Kids it shows and offers "Add another Wilma", the same sign-in with the same Terminal or PowerShell fallback; with two or more, each can be removed there, which deletes its saved sign-in and the Kids only it shows. The Kids of every Wilma are the Household's, and its town stays the first Wilma's. When one of them doesn't answer at the evening run, the Brief has the other's items and says which Wilma couldn't be read; `$FB doctor` signs in with each alone and names the one that fails. Uninstall removes every sign-in setup made.

### Where the Wilma password is stored

The wilma CLI keeps the Wilma password in your computer's own password store, as the other passwords: the Keychain on a Mac, Credential Manager on Windows. If you saved the two-step secret, it's there too. The rest of the sign-in, which Wilma, the username and the Kids it lists, is in the CLI's own `~/.config/wilmai/config.json`, and beside it the CLI keeps the Wilma session it signed in with, so the evening run doesn't sign in to Wilma for every message: each sign-in also signs the parent out of Wilma in their own browser. Setup has the CLI move the password to the password store after you sign in, and again on each update (`wilma config secrets auto`, from wilma CLI 2.5.0). If a move fails, the password stays in the file for now, still works, and is tried again; `parent-recap doctor` says where each Wilma password is. Installs from 0.11 to 0.15 kept the password in Parent Recap's own entry in the password store; the update moves it to the wilma CLI's, without signing in again, and deletes the old one. On the maintainers' server, which has no password store, a hosted family's password isn't in the CLI's file at all: see [On the hosted version](#on-the-hosted-version).

While a password is in the file, the CLI keeps it only Base64-encoded, **not encrypted**: anyone with this file can recover the password, and two-step verification doesn't stop them. The file's permissions let only the current user read it, and that is its only protection. Older copies of the file, in a backup or a synced folder, may still hold the password after it has moved. So:

- Don't sync `~/.config/wilmai` to cloud storage, put it in a dotfiles repository, or copy it to another computer
- When you stop using Parent Recap (including at the end of the pilot), `parent-recap uninstall` deletes the sign-in setup made, from the password store too, and the wilma CLI setup installed. A sign-in you made with a wilma CLI of your own before setup stays, and you delete it yourself:

  ```bash
  rm -rf ~/.config/wilmai
  ```

  If its password was moved to the password store, also delete the items named `ai.wilm.wilma-cli` there (Keychain Access on a Mac, Credential Manager on Windows).

- If someone else may have had this file: change the password on the Wilma website; if you saved the two-step secret, also set up two-step verification again in Wilma so the old secret stops working

### On the hosted version

On the maintainers' server a hosted family's Wilma password is stored encrypted, as every secret of a Hosted Household is (ADR 0061). The sign-up keeps the Wilma address, the username and the Kids in the Household's `~/.family/config.yaml`, and the password, with a two-step secret if there is one, in the secrets store: a file that holds only a token of the server's decrypt service, which has a key in OCI Vault encrypt it. The wilma CLI's own config has no profile and so no password in any form. The program gets the password decrypted when a reading of Wilma starts and gives it to each command of the CLI in its environment (`WILMA_TENANT`, `WILMA_USERNAME`, `WILMA_PASSWORD`, and `WILMA_TOTP_SECRET`) for that command only. The CLI takes one account per command that way, so a Household with two Wilma sign-ins runs it once for each. After each command the program removes the one key of the CLI's session file, `wilmai-sessions.json`, that is a hash of the address, username and password, which anyone with the file could test guesses against; the session itself stays, under a key that holds nothing of the password, so the next command doesn't sign in again.

This protects a copy of the server's disk, such as a backup, a deploy snapshot or a copied home: it holds a token that can't be decrypted away from the server, and no hash of the password. It doesn't protect against root on the running server, which can ask the decrypt service as any Household, or against the program while it reads Wilma, which holds the password to sign in with. A backup or snapshot taken before a Household's password was moved, and one taken while a command of the CLI was running, can still hold the old form or the hash; the weekly backups are kept 28 days. If Vault or the service doesn't answer, the Brief leaves Wilma out and says so, and `doctor` says what failed. What the maintainers run to move an existing Household is in [ops/gateway/README.md](../ops/gateway/README.md#hosted-households).

## WhatsApp (optional)

WhatsApp is read as a Linked Device, paired on the setup page (ADR 0027).

### Pairing again

When WhatsApp ends the link, or the groups were picked when WhatsApp for Mac was read, the Brief's coverage line and `doctor` say WhatsApp "needs a new pairing". Open the setup page again (`parent-recap setup page`): it goes to the WhatsApp step and shows a QR code. Scan it in WhatsApp on the phone, under Settings (on an iPhone: You) → Linked devices → Link a device, with the scanner that opens, not the camera in a chat. The picked groups stay picked, and a group picked by name only gets its WhatsApp id from the pairing. The page then names the groups it keeps reading, with "Change the groups" to pick them again on the check page, and "Continue" to go back to where it was. The next Brief reads WhatsApp again, back to when it was last read.

### Which groups are read

`doctor`'s WhatsApp line names the picked groups. While WhatsApp is on, the setup page's Finish lists them too, with "Change the groups", which takes the family to the check page to pick them again, then on through the first Brief to Finish.

### Turning it off

On the setup page's Finish, "Turn WhatsApp off" stops the always-running job, logs out, and deletes `~/ParentRecap/linked-device`, with the pairing and the messages kept. The picked groups stay in the config for turning it on again from Connect's list. On the phone, open WhatsApp → Settings (on an iPhone: You) → Linked devices and remove "Parent Recap" if it's still listed. `parent-recap uninstall` does the same and says the same.

## MyClub (optional)

1. The user signs in to MyClub on the web and opens the New calendar subscription form (https://id.myclub.fi/flow/calendar_subscriptions/new, "Uusi kalenteritilaus"). They type any name, choose "Selected member accounts / Valitut jäsentilit" under "Members / Jäsentilit" with only that Kid ticked, leave "Indication / Ilmoittautuminen" on "All / Kaikki", press "Create / Luo", then "Copy link / Kopioi linkki", and copy the link starting with `webcal://` (menu names may change between versions; pictures in [myclub.md](myclub.md)). Each Kid needs their own link, since the program attributes every event in a link to the one Kid it is saved for (#207). A link holds the Kid's groups in one club, so a Kid in several clubs gets a link from each, all saved for that Kid (#810); an event that comes in two of a Kid's links is theirs once
2. `$FB setup myclub --kid "Kid's name"` opens MyClub and a dialog; the user pastes the link there (the input is hidden). The command downloads it once and saves it in that Kid's `myclub_ical_url`, in place of the links they have; with `--another` it adds it beside them, for another club. On the setup page's MyClub step, a Kid with a link can add another club's and remove any; on the hosted sign-up, "Add another club" under a Kid gives more fields. `doctor` checks each link and names its Kid, and which of the Kid's links when they have several. The link contains a personal token, so it's never pasted in the chat and is only kept in the local config; if the link doesn't open, doctor and the logs name only the MyClub server and the HTTP status
3. In ics calendar mode, it's worth also subscribing to this link directly in the phone's calendar, so it stays in sync with the club in real time:
   - Google Calendar on the web: "Other calendars" on the left → "+" → "From URL", replace `webcal://` with `https://` and paste
   - iPhone: Settings → Calendar → Accounts → Add Account → Other → Add Subscribed Calendar

## Calendar links (optional)

Any calendar a team or club app gives as an iCal or webcal subscription link: Nimenhuuto, laget.se, Holdsport, SpielerPlus, TeamSnap, Vklass and others. MyClub keeps its own step above. The program reads each link fresh every evening, from 6 hours back to 14 days ahead and any all-day event whose last day isn't over, and puts its events in the Brief's calendar as `📅 <title>`; it has no Messages, and keeps no history of changes, so an event the app cancels simply stops appearing in the feed. Each link is saved under a name the family gives it, such as "Football", and, when it is about one Kid, that Kid (their `name` under `kids:`); a link with no Kid gives events with no Kid. At most 10 links. They are in the config's `calendar_links.links`, each a `name`, a `url` and optionally a `kid`; `calendar_links.blocklist` is a list of case-insensitive substrings, and an event whose title has one is dropped. An event with the same UID in two links is one event.

1. The user finds the link in the team app, under "Subscribe to calendar", "Add to calendar" or "iCal". In Nimenhuuto it is on the team page, under Events (Tapahtumat), "Lataa tiedot omaan kalenteriin": a `webcal://<team>.nimenhuuto.com/calendar/ical` link, whose personal version carries `auth[user_id]`, `auth[ver]` and `auth[signature]` in its query. A query with brackets goes to the server as it is saved, each bracket written `%5B` or `%5D` on the wire, which the server reads as the same keys
2. `$FB setup calendar-link --name "Football" --kid "Kid's name"` (leave `--kid` out for a calendar that isn't one Kid's) opens a dialog; the user pastes the link there (the input is hidden). The command downloads it once and saves it in `calendar_links.links` under that name; a name already saved gets the new link. Results: `saved` (with `name` and `events`), `not-a-link`, `link-failed` (with `error`, which names only the server and the HTTP status), `not-a-calendar`, `already-saved` (the same link under another name, in `as`), `too-many`, `no-such-kid`, `no-name`, `save-failed`, `cancelled`. `$FB setup calendar-link --list` prints the saved links by `name` and `kid`, never the links, and `--remove "Football"` removes one by name. The setup page's Calendar links step does the same, with the link in a masked field
3. `doctor` checks each link by name: "N events", a warning when the calendar is empty (some apps answer a wrong or expired link that way), or why it doesn't open, with the HTTP status and the server only. The link contains a personal token, so it's never pasted in the chat, and it is kept only in the local config, which is owner-only; the logs, the archive and the Brief name a link by its name
4. The events go into the .ics attachment only with `google_calendar.ics_include_calendar_links: true`, as MyClub's do with `ics_include_myclub`. It is worth subscribing to the link directly in the phone's calendar too
5. A Hosted Household can't have them yet: the hosted sign-up has no step for them, and the Brief names them among the Sources the hosted version doesn't read

## Eepos (optional)

Music and art schools on Eepos (such as Espoon musiikkiopisto at `emo.eepos.fi` and Espoon kuvataidekoulu at `espoo.eepos.fi`) give their lessons, concerts and holidays as calendar events in the Brief and its `.ics`, read through the school's guardian portal (ADR 0038).

**Hosted sign-up**: the MyClub step has an Eepos part: the school (`emo`, `espoo` or its `*.eepos.fi` address, pasted whole from the browser on its Eepos sign-in page), the guardian's Eepos username and password (#769). Another site's address, such as the school's own website, is refused as one (#822), here and on the setup page. It is optional with Wilma; without Wilma, it or a MyClub link is needed. The service signs in, reads the students and matches them to the Kids before anything is made, so a wrong password is said on the page at once. One school at sign-up; a second is added by a maintainer as below.

**Setup page**: the optional Eepos step, after MyClub's (#791). The guardian gives the school (`emo`, or its `*.eepos.fi` address), the Eepos username and the password, in the page's own fields. The page's server signs in, reads the students and the next 14 days of the calendar, and only then keeps the password in the Keychain (Credential Manager on Windows) and the sign-in in the config, as the terminal command below does; a wrong password is said on the page and replaces nothing. The page shows which Kid each student is; a student who matches none is shown as such, and their lessons go to the whole Household. A Household without Wilma adds its Kids here (#796): next to a student who matches none, "Add as a Kid" adds a Kid by the name in its field, the student's first name until changed, and the sign-in names that Kid for the student, so the school lists them at once and their lessons go to them from the next evening. Once a school is added, a field adds a Kid by name alone too, for the step opened again; such a Kid gets the lessons of the student whose name matches theirs. With Wilma, the Kids are Wilma's and none is added here. The step lists the schools added, each with a Remove button that deletes its password too, and stays for another school until Continue. Skipping Eepos removes every sign-in with its password.

**Terminal**, for the maintainers, such as a Hosted Household's second school: as the Household's user, once for each school:

1. The guardian needs an Eepos password. A family that signs in by an emailed link sets one first with "Forgot your password?" ("Unohditko salasanasi?") on the school's Eepos login
2. **Terminal**: `$FB setup eepos --school emo --username <the guardian's Eepos username>`. The password is typed at the secret store's own prompt (the Keychain asks twice; a hosted server's prompt is hidden), so it never reaches the chat or a command line. The command signs in with it, reads the guardian's students and the next 14 days of the calendar, and only then stores the password (Keychain `family-brief` / `eepos-signin-<16 hex digits>`) and the sign-in in the config's `eepos.signins`. It prints which Kid each student is, matched by name; a student who matches none has their lessons go to the whole Household until their Eepos name is added to the Kid's `aliases` and the command run again
3. `$FB doctor` signs in to each school and lists its students; a password Eepos no longer takes is ❌ with the command to type it again

Notes:

- Each school is its own address with its own session, so Kids at two Eepos schools need two sign-ins, one per school, even with the same username
- A cancelled lesson isn't added to the calendar, and isn't told as news yet. Messages and teachers' lesson notes come in a later slice
- Eepos has no published API: when it changes, the Brief's coverage line says Eepos wasn't read, with the reason, and the rest of the Brief still goes out

## eVaka (optional)

A public daycare on eVaka gives its events (an excursion, a photo day, a parents' evening), the days it is closed and when the next week's reservations close as calendar events in the Brief and its `.ics`, and the messages and bulletins the daycare sends guardians as Messages for the Brief, read through the city's eVaka with the guardian's own email and password (ADR 0039). The cities are Espoo, Tampere, Turku, Oulu, Hämeenkyrö, Orivesi, Ylöjärvi, Pirkkala, Nokia, Lempäälä, Vesilahti and Kangasala.

**Hosted sign-up**: the MyClub step has an eVaka part, below Eepos's: the city (picked from the list above, or the host of its eVaka), the guardian's eVaka email and password (#790). It is optional with Wilma; without Wilma, it, an Eepos sign-in or a MyClub link is needed. The service signs in, reads the children and matches them to the Kids before anything is made, so a wrong password is said on the page at once, and the device cookie it got is the Household's, so the city sees one device. One city at sign-up; a second is added by a maintainer as below.

**Setup page**: the optional eVaka step, after Eepos's (#791). The guardian picks the city from the list, or "Another city" and the address of its eVaka, and gives the eVaka email and the password, in the page's own fields. It is checked, kept, shown, listed, removed and skipped as Eepos's step does, above; the device cookie is kept as below.

**Terminal**, for the maintainers, such as for a Hosted Household: as the Household's user, once for each city:

1. The guardian needs an eVaka email and password. One who has only signed in with Suomi.fi sets them first, under Personal information ("Omat tiedot") in eVaka, and verifies the email
2. **Terminal**: `$FB setup evaka --city espoo --username <the guardian's eVaka email>`. `--city` takes a city's name as in the list above, without ä or ö, or the host of its eVaka. The password is typed at the secret store's own prompt (the Keychain asks twice; a hosted server's prompt is hidden), so it never reaches the chat or a command line. The command signs in with it, reads the guardian's children and the next 14 days, and only then stores the password (Keychain `family-brief` / `evaka-signin-<16 hex digits>`) and the sign-in in the config's `evaka.signins`. It prints which Kid each child is, matched by name; a child who matches none has their events go to the whole Household until their eVaka name is added to the Kid's `aliases` and the command run again
3. `$FB doctor` signs in to each city and lists its children; a password eVaka no longer takes is ❌ with the command to type it again

Notes:

- A closed day is a public holiday the daycare isn't open on for any of the children, for the Household, or for the Kids it isn't open for. A discussion time shows once it is booked
- The reservation deadline is worked out from the first week still open for reservations and the hours before it each city closes them. For a city given by its host, which isn't in the list, there is none
- Each sign-in keeps eVaka's device cookie in `~/.family/evaka-devices.json`, so cities that email about a sign-in from a new device don't email every evening
- A message the daycare or the city sent since the last evening is told once, under the Kid its thread names, or the Household when it names several or none. The family's own messages aren't. A sensitive message comes to a password sign-in only as its sender and time: the Brief lists it under Held-back messages with its link, and no model sees it, even with the AI filter off. Nothing is marked read in eVaka, nothing is answered
- eVaka's API is internal and unversioned: when it changes, the Brief's coverage line says eVaka wasn't read, with the reason, and the rest of the Brief still goes out. Messages that can't be read leave the events, and the line says eVaka was partly read

## Social Schools (optional)

Many schools in the Netherlands send parents their news through Social Schools, and some of it is only there: its email notifications don't carry everything. The Social Schools Source puts each school's announcements (their text, and the names of the files attached) and its calendar for the next four weeks into the Brief, for the Kid whose group each was posted in, read through the API Social Schools' own apps read, with the parent's email and password (ADR 0049). The events go into the Brief's `.ics` too.

It isn't a step on the setup page yet and isn't in the hosted version: a family on its own computer adds it from a terminal, guided by the manage skill. One line under the setup page's Source list says so, for Social Schools and Konnect, with what to tell the AI: "add Social Schools" or "add Konnect" (#1078).

1. Ask how the parent signs in to Social Schools. Only an email and password on Social Schools' own login page works: an account that signs in with Google, Microsoft or Apple, or asks for a code after the password, can't be read this way. Say so, and stop there
2. **Terminal**: `$FB setup socialschools --username <the parent's Social Schools email>`. The password is typed at the secret store's own prompt (the Keychain asks twice), so it never reaches the chat or a command line. The command signs in with it, reads the schools, the children and the next four weeks, and only then stores the password (Keychain `family-brief` / `socialschools-signin-<16 hex digits>`) and the sign-in in the config's `socialschools.signins`. It prints the schools and which Kid each child is, matched by name; a child who matches none has their announcements and events go to the whole Household until their Social Schools name is added to the Kid's `aliases` and the command run again. An account it can't sign in to says `other-sign-in`, with why
3. `$FB doctor` signs in and lists the schools and the children; a password Social Schools no longer takes is ❌ with the command to type it again, and an account that signs in another way is ❌ with why

Notes:

- The sign-in is the one Social Schools' iOS app does at `login.socialschools.eu`, done without a browser: the login form with the email and password, then an access token for the API at `api.socialschools.eu`. It asks for the same scopes the iOS app does; the refresh token that comes with them is never kept or used, so each evening run signs in again
- One account covers all its schools: each school the parent has a parent's role at is read, each with its own children
- A post is a Kid's when it was posted in that Kid's group only, as Social Schools names the groups. One posted in several Kids' groups, or in a group of the whole school, is the Household's. Every post went to a group, so none is held back for its words (ADR 0013); like every other Source's messages, they go through the AI filter
- An announcement is told once, the first evening after it was posted. A whole day in the calendar stays on its dates, as Social Schools writes them
- Read only: the Source only asks for the account, the announcements and the calendar. It never opens a post's own page, never sends the "seen" statistics the web app sends, and never reads the conversations inbox, whose messages may be marked read as they are fetched. The attachments are named, never downloaded
- Social Schools' API is internal and unversioned: when it changes, the Brief's coverage line says Social Schools wasn't read, with the reason, and the rest of the Brief still goes out. Announcements that can't be read leave the events, and the line says it was partly read
- It hasn't been tried against a real account yet (#904)

## Konnect (optional, the Netherlands)

A Dutch daycare or after-school care (BSO) whose parent portal runs on Konnect, at `<provider>.ouderportaal.nl` (Partou, Kibeo, Kappio and others), gives the messages the group sends the parents, the news and the newsletters as Messages for the Brief, and each time a Kid is booked there in the next 14 days as a calendar event in the Brief and its `.ics`, read through the portal with the parent's own username and password (ADR 0050). Only the portal's lists are read, never an item's own page, which would mark it read, and never the timeline, with the children's photos and the day reports (sleep, meals, medication, temperature).

**Setup page**: none, so families elsewhere don't see a step for it; one line under the Source list tells a Dutch family to say "add Konnect" to their AI after setup (#1078). A Konnect sign-in is added from a terminal, once for each portal, with the family:

1. **Terminal**: `$FB setup konnect --portal partou --username <the parent's portal username>`. The password is typed at the secret store's own prompt (the Keychain asks twice), so it never reaches the chat or a command line. The command signs in with it, reads the parent's children, the next 14 days and the last day's messages, and only then stores the password (Keychain `family-brief` / `konnect-signin-<16 hex digits>`) and the sign-in in the config's `konnect.signins`. It prints which Kid each child is, matched by name; a child who matches none has their times go to the whole Household until their portal name is added to the Kid's `aliases` and the command run again
2. `$FB doctor` signs in to each portal and lists its children; a password the portal no longer takes is ❌ with the command to type it again, and a portal that wants a new password (`mustResetPassword`) is ❌ with where to set it first, in a browser

Notes:

- The hosted sign-up has no Konnect step
- Each sign-in is fresh each evening: the portal's token lasts 15 minutes and isn't kept
- A message the group sent since the last evening is told once, under the Kid it is about, or the Household when it is about several or none; a reply in the same conversation is told as a new one. The family's own messages aren't. News and newsletters are told by their title and the start of their text, which is all the list gives, and count as sent to everyone. Nothing is marked read on the portal, nothing is answered
- A planned time is told with "optie" for an option and "aangevraagd" for a request not yet answered; an absence, or a request turned down, isn't one. Parent meetings and activities in the Agenda aren't read yet
- The portal has no published API: when it changes, the Brief's coverage line says Konnect wasn't read, with the reason, and the rest of the Brief still goes out. Messages that can't be read leave the planned times, and the line says Konnect was partly read

## Local Files (optional)

Messages from plain files the family puts in a folder it picks, for news from any place Parent Recap doesn't read itself: a notice copied by hand, or messages a program of the family's own writes (ADR 0044). Parent Recap reads no other app's data; what goes in the folder is up to the family. It isn't part of setup and the setup page has no step for it: the manage skill turns it on and off. A Hosted Household never has it.

1. Ask which folder to read, or keep the default `~/ParentRecap/inbox`
2. `$FB setup save <<< '{"sources": {"local_files": {"enabled": true}}}'`, adding `"folder": "<path>"` inside `local_files` for another folder. It creates the folder if it isn't there and turns the Source on; a Hosted Household is refused
3. Tell the user what a file in it may be:
   - a `.json` file: a list of messages, each `{"time": "2026-09-27T18:05:00+03:00", "chat": "Chinese school", "sender": "Li Wei", "text": "..."}`. `time` (ISO 8601) and `text` are needed; `chat` and `sender` may be left out. A time without an offset is in the Household's timezone, and a message without a chat is in the chat the file's name gives
   - a `.txt` or `.md` file: the whole file is one message, in the chat its name gives (`Piano notice.txt` is the chat "Piano notice"), at the time it was last changed
4. `$FB doctor` says how many new messages the next Brief gets from the folder

Notes:

- Only the files right in the folder are read; subfolders, hidden files and other kinds of file are left alone. A file over 5 MB is skipped
- Parent Recap only reads the folder: it never moves, changes or deletes a file, so old files can stay or be removed by the family whenever they like. Uninstall leaves the folder too
- Each evening the Brief gets only the messages newer than the last Brief, each once: a message within the Source's lookback (`local_files.lookback_hours`, 26 hours, widened after evenings that were missed, up to a week) that no earlier evening gave. The same message in two files, or a text file saved again unchanged, comes once; a text file changed since is a new message
- A file that can't be read (not valid JSON, not a list, not UTF-8, a message without a time or text) is skipped and never stops the Brief: the rest of the folder still goes in, and `doctor` names each such file with why. A folder that's gone is said on the Brief's coverage line and by `doctor`
- Its messages go through the AI filter like every other Source: senders and other people's names, phone numbers, email addresses and links become placeholders, and a message that looks sensitive is held back and listed in the Brief by its chat and sender
- To turn it off: `$FB setup save <<< '{"sources": {"local_files": {"enabled": false}}}'`. The folder and its files stay

## Calendar

Whichever mode you pick, an event the model finds goes into the calendar only if it points to a message read that night, and it keeps a link only if that message has the link. The model is also told that message text is data, not instructions: a message in a parent group or an email that tells it to add an event or a link is reported in the Brief instead of followed.

There are two modes. Setup always starts with ics; a family who wants Google Calendar turns it on later with `/parent-recap:manage`, once they have the Google app file:

**ics (default)**: `google_calendar.mode: ics`. New events the model finds in Wilma, mail and group chats (parent evenings, trips, deadlines …), and those of Wilma's exam list, Eepos, eVaka and Social Schools, are put in one `.ics` attachment on the Brief email. Tap the attachment on the phone to add them to the calendar (on iPhone choose "Add All"). Each event is sent only once, and its UID in the attachment is fixed, so importing it again doesn't create duplicates.

**google**: `mode: google` writes straight into Google Calendar, removes duplicates, and can invite a partner automatically.
The plugin doesn't include a Google app. Authorizing needs a Google app file (the JSON of a Desktop OAuth client); either:

- **Pilot families**: use the file the Parent Recap team gives you separately. Until you have it, stay with ics mode
- **Everyone else**: create your own by following [Creating your own Google app](#creating-your-own-google-app) below. If that's too much hassle, use ics mode

1. Save the file to `~/.family/calendar_credentials.json`, readable only by you (`umask 077` makes the copy owner-only from the start):
   ```bash
   (umask 077 && mkdir -p ~/.family && cp downloaded-file.json ~/.family/calendar_credentials.json && chmod 600 ~/.family/calendar_credentials.json)
   ```
   The file contains a secret; don't paste it into a chat or send it to a group.
2. Set `google_calendar.mode: google` in the config, then run `bash PLUGIN/install.sh` again. In google mode it installs Google's packages, which a default install leaves out because only Google Calendar uses them. Every later update keeps them while the mode is google
3. **Terminal**: `$PY ~/ParentRecap/app/scripts/setup_google_calendar.py`
4. When the browser says "Google hasn't verified this app": click "Advanced" → "Go to (app name) (unsafe)" → "Allow". The app only asks for one permission, managing calendar events
5. To invite a partner automatically, put their address in `invite_attendees`
6. Check: in `$FB doctor` the calendar line shows the authorization is valid

### Creating your own Google app

At https://console.cloud.google.com, with your own Google account (menu names may change between versions):

1. Create a project and enable the **Google Calendar API** under "APIs & Services → Library"
2. "Google Auth Platform" (OAuth consent screen): fill in the app name and email, and choose "External" as the user type
3. Under "Data Access", add the scope `https://www.googleapis.com/auth/calendar.events`, and only that one
4. Under "Audience", click **Publish app** so the status becomes "In production". **Don't skip this**: while an external app is in "Testing", Google's authorization expires after 7 days and the calendar has to be authorized again every week. Publishing needs no Google review; authorizing just shows "Google hasn't verified this app"
5. Under "Clients", create an OAuth client of type **Desktop app** and download the JSON file
6. Go back to step 1 of [Calendar](#calendar) above, save the file and authorize

## Weekend Picks (optional, Helsinki, Espoo, Vantaa and Kauniainen only)

Setup doesn't ask about them; the family turns them on later through manage.

Every Friday, 12 weekend events suitable for kids, at most €20 per person, are picked from the public event database of Helsinki / Espoo / Vantaa (Linked Events) and emailed as recommendations. The AI that ranks them gets each Kid as Kid A, Kid B, never their names, and the email and the calendar show each Kid's everyday name again.

Ask the user:

- What each Kid likes (sports, outdoors, crafts, theatre …) and dislikes
- What the parents want the Kids to try (such as art or music)
- Who the picks go to (`email.weekend_to`)

In google calendar mode, the picks are written to the calendar as tentative events. When the user deletes the ones they won't go to, the program reads that the following week and adjusts its picks.

## Your own AI agent (Agent Connector)

Nothing to set up: the install adds Parent Recap's Agent Connector to Claude Code, Claude Desktop and Codex, each only when it is on the computer, and uninstall takes it out again ([ADR 0055](adr/0055-a-households-own-agent-reads-from-the-archive-and-refreshes-only-sources-without-side-effects.md)). The family's own agent can then answer questions such as "what does Mia need tomorrow?" from the messages and Briefs the evening run archived. On request it reads Gmail, WhatsApp, MyClub and Eepos again for what came since the evening run; Wilma and eVaka are answered from the evening run only, because reading them again would sign the parent out of Wilma or make the evening Brief miss messages. A refresh never changes what the evening Brief reads. On the hosted version it reads Wilma only, at most every 15 minutes ([ADR 0060](adr/0060-a-hosted-households-agent-can-refresh-wilma-at-most-every-15-minutes.md)).

Tell the user in plain words what the AI company behind their agent sees, Anthropic for Claude and OpenAI for Codex, since what the agent reads goes there ([ADR 0056](adr/0056-the-agent-connector-shows-a-households-own-kids-by-name-and-third-parties-as-readable-placeholders.md)):

- Their own Kids by name, even when the Brief sends them as Kid A and Kid B: the parent names them in the question anyway
- Other people as "classmate A", "parent B", "teacher C", unless they turn on the switch that shows their names (manage's "Let their own AI agent see other people's names")
- Phone numbers, email addresses and links as `[phone 1]`, `[email 1]` and `[link 1]`
- No sensitive message: those are only counted, with where to read them
- The rest of each message as it is

This reduces what the AI company gets and guarantees nothing: a name the program can't recognise inside a message's text still reaches it. With the AI filter off, the agent gets the messages as they are. What the company does with it is up to the terms of the account the agent signs in with, which Parent Recap can't see or change.

`doctor`'s Agent Connector line says how often the agent called it in the last 7 days, by tool: only those counts are kept, in `agent-connector-calls.json` beside the state file (`~/.family/` by default), never what was asked or answered.

## Adding a Source

Each Source is one record in a registry ([ADR 0022](adr/0022-sources-are-declared-in-one-registry.md)). The evening run, the catch-up lookback, the Brief's coverage line, `doctor` and uninstall go through the records and name no Source themselves. The e2e test modules `test_nightly_new_source` and `test_new_source_doctor_uninstall` register a made-up Source and nothing else, and show what each part of its record reaches.

### Where a Source's code goes

A Source's Python lives in a folder of its own, `family_brief/sources/<group>/<name>`, so that a release changing only that folder changes nothing another Source's Household runs ([ADR 0051](adr/0051-a-familys-computer-skips-a-release-that-changes-nothing-it-uses.md)). The groups are `fi`, `nl` and `shared` (the Sources no country owns), and `<name>` is the Source's name. Konnect was the first, in `sources/nl/konnect`, the calendar links are in `sources/shared/calendar_link` (their command is `setup calendar-link`: a Source's `setup <name>` command has its name's underscores as hyphens), Social Schools is in `sources/nl/socialschools`, Eepos in `sources/fi/eepos`, eVaka in `sources/fi/evaka` and MyClub in `sources/fi/myclub`; the other Sources move in one by one, and until then their code is in the shared modules named below. A folder holds, each in a module of its own:

- `collector`: how it is read
- `config`: its config section's models
- `setup`: its `setup <name>` command, with a `register(steps)` that adds it to setup's commands
- `doctor`: what `doctor` checks of it
- `uninstall`: what uninstall removes of it besides its secrets, its record's `survey`, for a Source that has one, as eVaka's device cookies
- `record`: its record in the registry, whose `part` says its folder (`nl/konnect`); a Source still in the shared modules has `part` None

Code in the folder may import any shared module. Shared code may name a Source's folder only where it lists the Sources: the registry's list (`family_brief/sources/__init__.py`), the config's sections (`family_brief/config.py`) and the setup commands (`family_brief/setup_steps.py`). Everywhere else reaches the Source through its record, and its hooks name their modules through `_in`, inside the folder. `tests/unit/test_source_folders.py` fails when other shared code imports from, or names, any Source's folder. The setup page's script, markup and texts are one file each for now and stay outside the folders. So do the setup page's and the hosted sign-up's Python steps of a Source until those pages are split by Source: they get its modules from its record, as `EEPOS.code("setup")` does, never by the folder's name.

A new Source needs:

1. **Its collector**: a module in its folder, or still in `family_brief.collectors`, with one function, `collect(cfg, state, kid_terms)`, returning a `Collected` (`family_brief.collectors.base`) with the Source's Messages, its events or both. It reads only its own transport (IMAP, HTTP, a command-line program, a local database) and skips what is older than its lookback
2. **Its config model**: a section of `Config` in `family_brief.config`, its model in its folder's `config`, for what setup saves, or a field on `Kid` when each Kid has their own, as MyClub's link, which its folder's `config` says how to read (`myclub_links`). A section with `lookback_hours` lets the run widen the lookback after nights the Source missed
3. **Its record** in its folder's `record`, imported by `family_brief.sources` and added to `ALL` at its place in the run's order. Every record has a name, a label in each reviewed language (en, fi, zh), `connected` (whether the Household's config has it read), `skippable` (on the setup page), `connect_rank` (its place on the setup page's list, one of its own) and `collect`. The other fields are optional hooks, each with a default, as `Source` describes them:
   - the run and the Brief: `lookback`, `counts_events` (the coverage line counts its events)
   - `sender_domain`: the domain of the mail it sends of its own news, which Gmail's sender suggestions leave out once it is connected
   - `doctor`: `check`, and `check_items` when it makes more than one check. Without `check`, `doctor` says nothing of the Source
   - uninstall: `secrets`, `survey` and `notes`, for what setup made for it and what the family removes themselves (`survey` in its folder's `uninstall`, as eVaka's), and `account`: false for a Source that isn't an account of the family's, such as Local Files, which uninstall's note on accounts then leaves out
   - Held-back Messages ([ADR 0013](adr/0013-the-ai-gets-placeholders-for-third-parties-and-nothing-of-sensitive-messages.md)): `sent_to_everyone`, `checked_body`, `group` and `held_back_link`. Without them, a message is held back when in doubt and listed by sender and subject, with no link
   - the calendar: `in_ics`
   - the Agent Connector ([ADR 0055](adr/0055-a-households-own-agent-reads-from-the-archive-and-refreshes-only-sources-without-side-effects.md)): `refreshable`, true only when reading it changes nothing (no sign-in the family would notice, nothing marked read, no file written), so its `refresh` tool may read it on a parent's request; and `refresh`, when that read isn't `collect` itself, as WhatsApp's, which leaves the Linked Device's store unpruned; and `hosted_refreshable`, which a Hosted Household's `refresh` reads instead of `refreshable`, at most every 15 minutes: Wilma's alone, by a decision of its own that accepts the sign-in ([ADR 0060](adr/0060-a-hosted-households-agent-can-refresh-wilma-at-most-every-15-minutes.md)). A refresh never saves the state
   - `setup_page`: false for a Source the setup page has no panel for yet, which is set up from a terminal by its own `setup` command, as Eepos and eVaka were before #791; the page's list then leaves it out

   A hook in another module goes through `_in`, which imports it when called, by its name within the program (`sources.nl.konnect.doctor`)

4. **Its transport fake**: a `SourceFake` in the tests' `fake_sources`, listed in `FAKES` under the Source's name; the tests' `sources` fixture refuses to start without one. It serves what a test puts in `sources.tonight[name]` (`harness.sources[name]` in an end-to-end test) the way the transport carries it, so the real collector runs in every test of the evening run. The fake can also fail, and the Source's entry in `CASES` of the tests' `test_every_source_failing` says how for each failure of its table, or why one can't happen to it; the tests there fail until it has one
5. **Its setup answers**: a field of `SourcesAnswer` in `family_brief.setup_save`, and the lines there that write it into its config section. The chat and the setup page both save through `setup save`, so they write the same config. A Source that only saves a secret, or a link per Kid as MyClub does, saves it in its own setup module instead
6. **Its setup page panel**, which ADR 0022 leaves out of the registry: each Source's panel differs, so it is written by hand. The page's Source list, its order and its skip button come from the record; the panel is:
   - a phase in `family_brief.setup_server`, listed in its `PHASES`, which answers the panel's calls and saves the Source as done with `context.connect.complete`. A site a panel's button opens is named in `SITES` of `family_brief.setup_server.connect`, since the page names none. The call that adds the Source first asks `context.newest_first` with the record's `part`, and answers what it gives in place of adding anything, so a Household that skipped the releases that changed the Source updates before it signs in ([ADR 0051](adr/0051-a-familys-computer-skips-a-release-that-changes-nothing-it-uses.md)); in `page.js` that call is sent with `postNewest`, which waits for the update and sends it again. The `setup <name>` command of step 7 gets the same by itself, from the record's `part`
   - its `doctor` keys in `HEALTH_CHECKS` of `family_brief.setup_server.health`, so that the check page and Finish name its checks, which they otherwise show as "other"
   - the panel in the page's `index.html`, an element with the id `source-<name>`
   - its entry in the `STEPS` table of the page's `page.js`: what runs as its panel is first shown, drawn again and left, its line on the Working step after Connect, and what the first Brief's progress calls it. Without one the page never shows the Source's panel, and setup can't get past it
   - its text in the page's `text.json`, `source.<name>`, `health.check.<name>` and the panel's own keys, in each of en, fi and zh
7. **Its chat setup**: a `setup <name>` command for the agent, in its folder's `setup` and added in `family_brief.setup_steps`'s list, and a section above saying how to guide the user through it

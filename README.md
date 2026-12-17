<img src="docs/brand/parent-recap-mark.svg" width="72" height="72" alt="" />

# Parent Recap

<sub>by Kinlace</sub>

**English** · [Suomi](README.fi.md) · [简体中文](README.zh-CN.md)

**Website and setup: [parentrecap.com](https://parentrecap.com/?lang=en)** · In the news: [Yle News, 17 December 2026](https://yle.fi/a/74-20262731)

One short email every evening for parents in Finland and the Netherlands: Parent Recap sums up Wilma, school email, class WhatsApp groups, MyClub, eVaka, Eepos and Social Schools into what to know, what to do, and by when, for each child, in each parent's language.

[![At nine, one short email: a Parent Recap Brief on a phone](docs/images/demo.jpg)](https://parentrecap.com/?lang=en#demo)

▶ [Watch the 1-minute demo](https://parentrecap.com/?lang=en#demo) on [parentrecap.com](https://parentrecap.com/?lang=en)

Every evening Parent Recap reads the places your kids' news comes from, has your own Claude or ChatGPT write a short Brief, and emails it to you and your partner, each in your own language:

- **Wilma**: school messages, announcements, upcoming exams, homework, teachers' lesson notes such as an unexplained absence, and the next school day's timetable, with its usual hours when that day starts or ends at another time. Wilma marks a message read when Parent Recap opens it, and it can't be marked unread again, so new messages show as read in Wilma the next morning
- **WhatsApp**: the parent, team and hobby groups you pick, and for a group you choose, a few lines on what else it talked about
- **MyClub**: the club's training and match calendar
- **Calendar links**: the calendar of a team or club app, such as Nimenhuuto, laget.se, Holdsport, SpielerPlus, TeamSnap or Vklass, from the iCal link it gives you
- **Gmail**: mail from the schools, teachers and clubs you pick

The Brief is grouped by Kid, with Action Items and their due dates. New events come as a calendar attachment you add with one tap.

- Free and open source
- Runs on your own Mac or Windows PC, with your Claude subscription or any ChatGPT plan, Free included
- Setup takes about 10 minutes, and your first Brief arrives during setup

## Install

On a Mac, open Terminal (press ⌘Space, type Terminal and press Enter), paste this line and press Enter:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/kinlace/parent-recap/stable/get.sh)"
```

On a Windows 11 PC, open PowerShell (press the Windows key, type PowerShell and press Enter) and paste this line instead:

```powershell
irm https://raw.githubusercontent.com/kinlace/parent-recap/stable/install.ps1 | iex
```

A setup page opens in your browser and walks you through the rest in Finnish, English or Chinese. Keep the Terminal or PowerShell window open until setup is done.

The computer needs to be on or asleep around 9 pm, with you logged in. No computer like that? The maintainers host Parent Recap for families in Finland, reading Wilma and MyClub only: anyone in Finland can sign up through the public Invite Link, while there's room.

On a Mac and on a Windows PC, Parent Recap updates itself: after the evening Brief it reads `release.json` on the `stable` branch and installs a new release, a day after it first saw that release at the earliest. A release that changes nothing your family uses, such as a fix for a school system you haven't connected, isn't installed. To turn updating off, turn off the switch on the last step of Parent Recap Settings, or type `parent-recap update off` in Terminal or PowerShell; `parent-recap update on` turns it on again. If a new version turns out bad, `parent-recap switch-back` runs the version before again. [Updating](docs/install.md#updating) says how it works, and [SECURITY.md](SECURITY.md#how-parent-recap-updates-itself) what it downloads and how each download is checked.

More in [Installing Parent Recap](docs/install.md): what you need, the hosted version, other ways to install, updating and uninstalling. [On Windows](docs/windows.md) says what differs there.

## Privacy

- Parent Recap runs on your own computer. Its only server is the maintainers' gateway, which sends the Brief from `brief@parentrecap.com` and keeps no copy. If Claude or ChatGPT writes your Brief and you connected Gmail, you can send it from your own Gmail instead, and then no server of ours is used unless you turn the Run Report on or send a Problem Report
- After each evening run your computer sends the gateway a Run Report: how the run ended, in fixed words and numbers (the version, how long it took, what each Source read or why it failed, whether the Brief went out, how the last update went), never your messages, names, addresses or paths. What is sent is exactly what the run wrote to `~/.family/last-run.json`, and the gateway keeps it 30 days. It's on when the gateway sends your Brief, and the switch on the setup page's Finish, or `run_report.enabled: false` in the config, turns it off. When you send from your own Gmail it's off, and nothing goes to our server unless you turn it on there or with `run_report.enabled: true`, or send a Problem Report; your computer still reaches your AI, Gmail, the Sources, and the other hosts [SECURITY.md](SECURITY.md#delivering) lists, such as GitHub for updates
- Passwords, Wilma's included, stay in your computer's own password store: the Keychain on a Mac, Credential Manager on Windows
- Gmail is read only for mail from the senders you pick, and sends the Brief only if you choose that; WhatsApp only keeps the groups you pick
- Every Brief and the messages it came from are archived on your computer, in `~/ParentRecap/`
- On a Mac you can turn on the Agent Relay, so that a cloud agent such as ChatGPT or Muse can ask Parent Recap on your Mac. It's off until you turn it on. Your agent's questions and your Mac's answers pass through the maintainers' gateway encrypted end to end, with the key only on your Mac: the gateway sees only that an agent connected, when, and how much data passed, can't read them and keeps none of them. Your agent reads through the same filter as an agent on your Mac ([What the AI sees](#what-the-ai-sees)), and what it reads goes to the company that runs it. Turning the relay off disconnects every agent at once, and uninstalling removes everything the relay kept on your Mac. More in [SECURITY.md](SECURITY.md#the-agent-relay)

Where all data goes and where each password lives: [SECURITY.md](SECURITY.md).

## What the AI sees

Your own Claude or ChatGPT writes the Brief. Before anything leaves your computer:

- Other people's names, phone numbers, email addresses and links become placeholders, and your Kids go as Kid A and Kid B. Your computer puts the real ones back, so your Brief looks the same
- Messages that look sensitive, such as ones about a diagnosis, special support, bullying or child welfare, don't reach the AI at all. The Brief says where to read them

This cuts down what the AI gets and guarantees nothing: the rest of each message still reaches it. Claude and ChatGPT process it in the US, and by default may use it to train their models. Turn that off under "Help improve Claude" in Claude's Settings > Privacy, or "Improve the model for everyone" in ChatGPT's Settings > Data controls. The details are in [What the AI sees](docs/config.md#what-the-ai-sees).

If you use Claude Code, Claude Desktop or Codex, the install adds Parent Recap to them, so you can ask your agent things like "what does Mia need tomorrow?". It reads the messages and Briefs on your computer through the same filter, with one difference: your Kids appear by their names, because nothing of Parent Recap's sits between the agent's answer and you. Other people appear as "classmate A" or "teacher C" unless you let your agent see their names, phone numbers, email addresses and links stay placeholders, and sensitive messages stay out. What your agent reads goes to its AI company, Anthropic or OpenAI, under the terms of the account your agent signs in with. This reduces what that company gets and guarantees nothing. `parent-recap doctor` shows how often your agent asked.

## FAQ

<a id="change-settings"></a>

### How do I change a setting later?

Open Parent Recap Settings: on a Mac, search for it with Spotlight (Command-Space); on Windows, find it in the Start menu. The setup page opens, and there you change who gets the Brief, its time, the WhatsApp groups and the Sources. Your settings are kept.

Or paste the install line from [Install](#install) again: in Terminal on a Mac, in PowerShell on Windows. Or, in Claude Code type `/parent-recap:manage`, in Codex `$parent-recap-manage`, or just say what you want to change.

### My laptop was closed in the evening. Why did the Brief come the next morning?

The computer wakes up for the Brief, but a closed laptop, on battery especially, can go back to sleep before the Brief is done. Then it is finished when you next open the laptop, and it says so at the top. Nothing is lost: it still covers that evening. If you want the Brief on time every evening without leaving a computer on, ask the maintainers about the hosted version (see [Install](#install)).

### My computer was off at Brief time. When does the Brief come?

If the computer was off, asleep or signed out at Brief time, the missed Brief is sent when the computer is back on, as long as that is within 10 hours of the Brief time (for 21:00, until 07:00 the next morning). It says at the top that it was sent late, and covers everything since the last Brief. Later than that, nothing is sent then: the next evening's Brief covers the missed evening too, so you don't get two Briefs an hour apart. A Brief you start yourself always runs.

### Can I see a real Brief before connecting anything?

Yes. Once Parent Recap is installed, type `parent-recap demo --to you@example.com --language en` in Terminal or PowerShell (`fi` or `zh` for Finnish or Chinese), or ask the setup chat for a demo Brief. Parent Recap then runs once on a made-up family's week and emails you the Brief it writes, which says at the top that it's a demo. No Source is read and nothing of your settings, state or archive changes: only the AI call, with the AI your computer already uses, and the Brief's delivery leave the computer. The Brief is sent from `brief@parentrecap.com` through the maintainers' gateway. Unless your computer already has a Gateway Key that may send there, that address first gets an email with a link to confirm it, as every Recipient does: press it within 15 minutes and the demo Brief follows. If nobody confirms, the Brief is saved as a page on your computer for you to open instead. [SECURITY.md](SECURITY.md#the-demo-brief) has the details.

## Thanks

Parent Recap reads Wilma through Antti Karjalainen's [wilma CLI](https://github.com/aikarjal/wilmai) (WilmAI), a separate project, free and open source under MIT. Without it there would be no Wilma in the Brief.

You can also find Parent Recap on [ClaudeMarketplace](https://www.claudemarketplace.net/), a directory of skills, MCP servers and plugins for Claude Code.

Its hosted Agent Connector is listed on [mcptry](https://mcptry.com/servers/io.github.kinlace/parent-recap), which checks it every 30 minutes: [![mcptry status and score](https://mcptry.com/badge/io.github.kinlace/parent-recap)](https://mcptry.com/servers/io.github.kinlace/parent-recap)

## Disclaimer

An open-source tool made by parents for their own use, not affiliated with or endorsed by Visma (Wilma), Eepos, myClub, Meta (WhatsApp) or Google. Wilma is read through the unofficial, community-maintained [wilma CLI](https://github.com/aikarjal/wilmai). If a Source stops working, contact the maintainers of Parent Recap or the wilma CLI, not these companies.

To contribute, see [CONTRIBUTING.md](CONTRIBUTING.md). To report a security problem privately, see [SECURITY.md](SECURITY.md#reporting-a-security-problem). Licensed under [MIT](LICENSE).

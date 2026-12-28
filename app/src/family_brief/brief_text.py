"""Every piece of text the program itself writes into a Brief or Weekend Picks, reviewed for `en`,
`zh` and `fi`.

The model writes the rest in the same language (see summarize.system_prompt and translate), so a
Brief is never half one language and half the other. Any other language gets these tables
translated once (see languages.py). Terms follow CONTEXT.md: English canonical, with its Chinese
and Finnish names in a `zh` or `fi` Brief."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated
from urllib.parse import quote

from pydantic import BeforeValidator, StringConstraints

# A language by its two- or three-letter code: en, zh, or any other such as sv. Written in any case
# in the config; a region (en-GB) is left out, so en and zh always find their reviewed tables.
Language = Annotated[str, BeforeValidator(lambda v: v.strip().lower() if isinstance(v, str) else v),
                     StringConstraints(pattern=r"^[a-z]{2,3}$")]


# The product name in the subject and at the top of every Brief. The brand stays English in every
# language.
PRODUCT_NAME = "Parent Recap"

# Where a family writes to the people who run Parent Recap.
MAINTAINERS = "hello@parentrecap.com"
# Where a Hosted Household replaces a refused Wilma, Eepos or eVaka sign-in itself (ADR 0067):
# signup/signin.py's page, at the hosted server's own address.
SIGNIN_PAGE = "https://gateway.parentrecap.com/signin"


@dataclass(frozen=True)
class Plural:
    """A count in words: `one` for a single one and `other` for several, with {n} for the number
    and any other placeholder filled from `fields`."""
    one: str
    other: str

    def __call__(self, n: int, **fields: str) -> str:
        return (self.one if n == 1 else self.other).format(n=n, **fields)


@dataclass(frozen=True)
class BriefText:
    # ── What the prompt asks the model for
    language_name: str
    quotes: str                         # what to quote with inside JSON strings instead of "
    weekdays: tuple[str, ...]           # Monday first, for the prompt's date_reference
    household: str                      # `kid` of an entry about the whole Household
    who: tuple[str, str, str]           # mom, dad, either
    re_reminder: str                    # prefix of a re-reminded Action Item

    # ── Coverage line
    read_tonight: str                   # {counts}
    messages: Plural
    events: Plural
    messages_with_events: Plural        # the Messages beside a Source's events, as in "1 message and 4 events"
    not_read: str                       # {source} {reason}
    partly_read: str                    # {source} {reason}
    not_read_since: str                 # {source} {when}, as `date_time` writes it, {reason}
    partly_read_since: str              # {source} {when}, as `date_time` writes it, {reason}
    # A Linked Device a day or more without a connection (#1139): {source} {when}, as `date_time` writes it
    not_connected_since: str
    may_be_incomplete: str              # {missed}
    missed_sep: str
    permission_denied: str
    login_failed: str
    unreachable: str                    # the hosted server couldn't reach the Source (ADR 0046)
    message_unreadable: str            # a Source skipped a Message it couldn't read
    needs_pairing: str                  # the Linked Device's link ended, or it was never paired
    not_hosted: Plural                  # {sources} a Hosted Household can't have (ADR 0029, 0031)
    sources_sep: str                    # between those {sources}

    # ── The short Brief of a night when no Source could be read
    nothing_read: str
    source_problem: str                 # {source} {reason} {fix}
    fix_login: str                      # {assistant} {source}
    fix_permission: str                 # {assistant} {source}
    fix_pairing: str                    # {assistant} {source}
    fix_unreachable: str                # nothing for the family to do
    fix_other: str                     # {assistant}

    # ── The short Brief of a quiet night when a Source keeps failing (#1343), with the fixes above
    still_failing: str
    failing_source: str                 # {problem}, as not_read_since or partly_read_since says it, {fix}
    fix_failing: str                    # {assistant}, instead of fix_other, which is for a first failure

    # ── A Hosted Household's own fixes in both (#1359): it has no assistant to tell, so it writes to
    # the maintainers' {address}, or replaces a refused sign-in itself on the page at {link}, which
    # ends the line (ADR 0067) and also follows the coverage line of a night with other news
    hosted_fix_login: str               # {source} {link}
    hosted_fix_other: str               # {address}, on a first failure
    hosted_fix_failing: str             # {address}, for one that lasts

    # ── Rule-based fallback when the model fails
    fallback_header: str
    fallback_spent: str                 # the header when the Gateway Key used up today's credit
    fallback_slept: str                 # the header when the model failed after the computer slept
    unsorted: str
    fallback_count: str                 # {count}, as `messages` gives it
    fallback_more: str                  # {n}
    # At the top of a Brief made from a model reply that was cut off
    reply_incomplete: str               # {assistant}
    # ── A Hosted Household's own for the same (#1367): it can't open the archive, so each says to read
    # the messages at their Sources or to write to the maintainers' {address}. The server never sleeps.
    hosted_fallback_header: str         # {address}
    hosted_fallback_spent: str
    hosted_fallback_more: str           # {n} {source}
    hosted_reply_incomplete: str        # {assistant} {address}
    # At the top of a Brief the computer slept through, finished when it woke (#887)
    slept: str
    # At the top of a Brief that catches up an evening the computer was off at (#894)
    caught_up: str
    # At the top of a demo Brief, made from the made-up Household's messages (#1029)
    demo: str
    # At the top of a Brief while a Recipient hasn't confirmed their address, so the gateway
    # doesn't send it to them (ADR 0033, #1183): {addresses}
    unconfirmed: str
    # At the top of the first Brief after the evening's update (ADR 0047, #916)
    updated: str                        # {version} it now runs, {link} to what changed in it
    updates_itself: str                 # after the first `updated` line a Household gets
    update_failed: str                  # {version} that failed, {running} the one it still runs
    update_available: str               # {version} that is out, while updates are turned off (#917)
    # {version} that waits for the family to start it, {asks}: the release's own sentence on
    # what they will be asked, in this language or English (#918)
    update_waiting: str
    message_time: str                  # when a message came: {day} {month} {hour} {minute}

    # ── At the top of the original, sent to a Recipient whose translation failed
    translation_failed: str

    # ── Held-back Messages, which the program lists itself, without the AI (ADR 0013)
    held_back: str                      # the heading
    held_back_note: str                 # {assistant}
    held_back_open: str                 # the link to read one, or an Action Item's, at its Source
    held_back_read_in: str              # {source}, for one without a link, such as WhatsApp's
    no_subject: str

    # ── Personal Notes: messages to the Household about one of its Kids, at the top (#1226)
    personal_notes: str                 # the heading
    personal_held_back: str             # {assistant}, for one held back from the AI

    # ── Sections and footer
    action_items: str
    due: str                            # {date}, after an Action Item
    no_date: str                        # in its place, when the message gave no date (#1361)
    # How the Brief writes a date (the header, a due date) and a date with a time (an event's start)
    months: tuple[str, ...]             # short month names, January first, for {month_name}
    date: str                           # {weekday} {day} and {month_name}, or {month} for its number
    date_time: str                      # what `date` has, and {hour} {minute}
    new_events: str
    new_events_line: str                # the plain-text heading
    # The Week Ahead on Sunday's Brief (ADR 0053): its heading, the plain-text one, an event's time,
    # and the line after a day's first few items
    week_ahead: str
    week_ahead_line: str
    clock: str                          # {hour} {minute}
    week_more: str                      # {n}
    # The block at the end of the Brief with the re-reminded Action Items, apart from tonight's new
    # ones (#1053): its heading, the plain-text one, and a line: {day} a short weekday, {kid}, {what}
    dont_forget: str
    dont_forget_line: str
    dont_forget_item: str
    # A Kid's next school day when its hours differ from the usual ones (ADR 0054): {kid}, {date}
    # as `on` writes it, {hours} and {usual}, each two `school_time`s with a dash
    school_hours: str
    school_time: str                    # {hour} {minute}
    # The recent weeks, only in a Household's first Brief (ADR 0066): the heading, the note under
    # it, in place of a sign-up's deadline that isn't known, when an item was sent ({date}), and a
    # message that may be about one Kid, whose title isn't shown
    recent_weeks: str
    recent_weeks_note: str
    recent_weeks_no_deadline: str
    recent_weeks_sent: str
    recent_weeks_one_kid: str
    written_by: str                     # {assistant}
    runs_hosted: str                    # every Brief's footer, from a Hosted Household (#669)
    runs_on_own_computer: str           # every Brief's footer, from the family's own computer
    change_settings: str                # the link after it, to the README's FAQ (#824)
    change_video: str                   # the link after that, to the video of asking one's AI (#1061)
    recommend: str                      # every Brief's footer link that opens WhatsApp with... (#845)
    recommend_message: str              # ...this message, {link} the website; nothing from the Brief
    unread_sender: str                  # {address}, when the gateway's address nobody reads sent it
    hosted_unread_sender: str           # {address}, the maintainers', instead of it to a Hosted Household
    junk_at_first: str                  # the first Brief from that address, to Hotmail or Outlook.com
    untitled: str

    # ── In place of a placeholder the model changed so it can't be put back (ADR 0013)
    phone_number: str
    email_address: str
    link: str
    bank_account: str
    someone: str                        # a person

    # ── Calendar notes
    ics_hint: str
    ics_hint_mixed: str
    reauth: str                         # {assistant}
    calendar_not_authorized: str
    calendar_expired: str
    calendar_write_failed: str          # {error}
    ics_fallback: str
    # The events Parent Recap added that tonight's messages move or cancel but which it left (#1316):
    # {events}, each its title and when
    calendar_left: str

    # ── Archive Markdown, which stays in this language like the rest of the Brief (ADR 0004)
    archive_digest: str
    archive_notices: str
    archive_action_items: str
    archive_new_events: str
    archive_messages: str

    def placeholder_words(self) -> dict[str, str]:
        """What this language says in place of a placeholder the model changed beyond repair, by kind."""
        return {"phone": self.phone_number, "email": self.email_address, "link": self.link, "bank account": self.bank_account,
                "person": self.someone}

    def on(self, day: date) -> str:
        """`day` the way this language writes a date."""
        return self.date.format(**self._date_fields(day))

    def at(self, moment: datetime) -> str:
        """`moment` the way this language writes a date and time, in the timezone it is given in."""
        return self.date_time.format(**self._date_fields(moment), hour=moment.hour, minute=moment.minute)

    @property
    def code(self) -> str:
        """The code of a reviewed language's table, for what a Source is called in it; en for any other."""
        return next((code for code, table in TEXT.items() if table is self), "en")

    def _date_fields(self, day: date) -> dict:
        return {"weekday": self.weekdays[day.weekday()], "day": day.day, "month": day.month,
                "month_name": self.months[day.month - 1]}


EN = BriefText(
    language_name="English",
    quotes="‘single quotes’",
    weekdays=("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    household="Household",
    who=("Mom", "Dad", "Either"),
    re_reminder="(Reminder) ",
    read_tonight="📥 Read today: {counts}",
    messages=Plural("{n} message", "{n} messages"),
    events=Plural("{n} event", "{n} events"),
    messages_with_events=Plural("{n} message", "{n} messages"),
    not_read="{source} not read ({reason})",
    partly_read="{source} partly read ({reason})",
    not_read_since="{source} not read since {when} ({reason})",
    partly_read_since="{source} only partly read since {when} ({reason})",
    not_connected_since="{source} hasn't connected since {when}, so class group messages may be missing "
                        "(update Parent Recap, or ask us through Parent Recap Check)",
    may_be_incomplete="⚠️ {missed}. Today's Brief may be incomplete.",
    missed_sep=", ",
    permission_denied="macOS permission denied",
    login_failed="login failed",
    unreachable="couldn't be reached today, and the maintainers know",
    message_unreadable="a message couldn't be read",
    needs_pairing="needs a new pairing",
    not_hosted=Plural("{sources} isn't read in the hosted version.",
                      "{sources} aren't read in the hosted version."),
    sources_sep=" and ",
    nothing_read="⚠️ No Source could be read today, so there is no Digest. Their messages will be "
                 "in the first Brief after they can be read again.",
    source_problem="• {source}: {reason}. {fix}",
    fix_login="Tell {assistant} “re-authorize {source}” to fix it.",
    fix_permission="Tell {assistant} “Parent Recap can't read {source}” to fix it.",
    fix_pairing="Tell {assistant} “pair {source} again” to fix it.",
    fix_unreachable="There's nothing for you to do.",
    fix_other="If the Mac was offline, this fixes itself. If it happens again, tell {assistant} "
              "“check Parent Recap”.",
    still_failing="⚠️ There is nothing new to tell today, but something may be missing: Parent Recap still "
                  "can't read everything. Once it can, the next Brief will include the messages it missed, up "
                  "to a week back.",
    failing_source="• {problem}. {fix}",
    fix_failing="Tell {assistant} “check Parent Recap” to find out why.",
    hosted_fix_login="If you changed your {source} password, give Parent Recap the new one here: {link}",
    hosted_fix_other="This may fix itself. If it happens again, write to {address}.",
    hosted_fix_failing="Write to {address} and we'll find out why.",
    fallback_header="⚠️ Today's Digest could not be written, so here are the raw messages "
                    "(all of them are in Parent Recap's archive):",
    fallback_spent="⚠️ Today's Digest could not be written: the Gateway Key has used up today's credit. "
                   "It comes back within a day, in time for tomorrow's Brief. Here are the raw "
                   "messages (all of them are in Parent Recap's archive):",
    fallback_slept="⚠️ The Digest still couldn't be written after your computer woke up, so here are the raw "
                   "messages (all of them are in Parent Recap's archive):",
    unsorted="Unsorted",
    fallback_count=" ({count})",
    fallback_more="  …{n} more in the archive",
    reply_incomplete="⚠️ {assistant}'s reply today was cut off, so this Brief may be missing some items. "
                     "All of today's messages are in Parent Recap's archive.",
    hosted_fallback_header="⚠️ Today's Digest could not be written, so here is a list of the messages instead. "
                           "Read them in full where they came from. If this happens again, write to {address}.",
    hosted_fallback_spent="⚠️ Today's Digest could not be written: today's AI credit is used up. It comes back "
                          "within a day, in time for tomorrow's Brief. Here is a list of the messages "
                          "instead. Read them in full where they came from.",
    hosted_fallback_more="  …{n} more in {source}",
    hosted_reply_incomplete="⚠️ {assistant}'s reply today was cut off, so this Brief may be missing some items. "
                            "Check today's messages where they came from. If this happens again, write to "
                            "{address}.",
    slept="💤 Your computer went to sleep while making this Brief, so it was finished when you opened it.",
    caught_up="💤 Your computer was off at the last Brief time, so this Brief was sent when it came back on. "
              "It covers everything since then.",
    demo="🧪 This is a demo Brief. Parent Recap made it from a made-up family's messages: every name, "
         "school and message in it is invented.",
    unconfirmed="✉️ {addresses} doesn't get this Brief yet: that address hasn't confirmed it wants it. "
                "Open the email Parent Recap sent there from brief@parentrecap.com (look in Junk too) "
                "and press the link in it.",
    updated="🔄 Parent Recap updated itself to version {version}. What changed: {link}",
    updates_itself="Parent Recap now installs each new release by itself after the evening Brief. To turn "
                   "this off, open Parent Recap Settings.",
    update_failed="🔄 An update of Parent Recap to version {version} didn't work, so it still runs version "
                  "{running}, as before. Nothing is needed from you.",
    update_available="🔄 Version {version} of Parent Recap is out. Updates are turned off, so it wasn't "
                     "installed. To install it, open Parent Recap Settings and press Update now.",
    update_waiting="🔄 Version {version} of Parent Recap is out, and installing it needs you at the "
                   "computer, so it is waiting for you. {asks} To install it, open Parent Recap Settings "
                   "and press Update now.",
    message_time="{month:02}-{day:02} {hour:02}:{minute:02}",
    translation_failed="⚠️ Today's Brief couldn't be translated, so here it is as it was written.",
    held_back="🔒 Held-back messages",
    held_back_note="These messages looked sensitive, such as health, support, bullying or child welfare, "
                   "so they were not sent to {assistant}. Read them where they came from.",
    held_back_open="open it",
    held_back_read_in="read it in {source}",
    no_subject="(no subject)",
    personal_notes="✉️ Messages to you about your kids",
    personal_held_back="🔒 It looked sensitive, so it was not sent to {assistant}. Read it where it came from.",
    action_items="✅ Action Items",
    due="by {date}",
    no_date="no date given",
    months=("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    date="{weekday} {day} {month_name}",
    date_time="{weekday} {day} {month_name} {hour:02}:{minute:02}",
    new_events="📅 New calendar events",
    new_events_line="📅 New calendar events:",
    week_ahead="🗓️ Next week",
    week_ahead_line="🗓️ Next week:",
    clock="{hour:02}:{minute:02}",
    week_more="…and {n} more",
    dont_forget="📌 Don't forget",
    dont_forget_line="📌 Don't forget:",
    dont_forget_item="{day}: {kid}, {what}",
    school_hours="🕒 {kid}, {date}: {hours} (normally {usual})",
    school_time="{hour}:{minute:02}",
    recent_weeks="🗂️ From recent weeks",
    recent_weeks_note="Only in this first Brief: what still matters from the weeks before. Older messages were "
                      "not opened, because opening one marks it as read in Wilma, so only their title and date "
                      "are here. Open the original for the rest.",
    recent_weeks_no_deadline="deadline not known, check the original",
    recent_weeks_sent="sent {date}",
    recent_weeks_one_kid="a message that may be about one kid only",
    written_by="Written by {assistant}",
    runs_hosted="Parent Recap hosted version, running on the parentrecap.com server",
    runs_on_own_computer="Parent Recap, running on your own computer",
    change_settings="Change settings",
    change_video="How to change it (video)",
    recommend="Recommend to other parents",
    recommend_message="I've been using a free little tool that turns Wilma, school emails and the parents' "
                      "group chats into one short summary every evening, in the language you choose. "
                      "What the kids need to bring, hand in or sign up for is clear at a glance, and it "
                      "saves me a lot of hassle. You could try it too: {link}",
    unread_sender="This email comes from an address nobody reads. To reply, write to {address}, "
                  "who set up Parent Recap.",
    hosted_unread_sender="This email comes from an address nobody reads. If you have a question or something in "
                         "it is wrong, write to {address}.",
    junk_at_first='Found this in Junk? Mark it "Not junk" once, and the rest arrive in the inbox: '
                  "Parent Recap's address is new, so Hotmail and Outlook.com may junk its first Brief.",
    untitled="(untitled)",
    phone_number="a phone number",
    email_address="an email address",
    link="a link",
    bank_account="a bank account",
    someone="someone",
    ics_hint="Each one is attached as an .ics file. Open one to add it to your calendar.",
    ics_hint_mixed="Linked events are in Google Calendar; each of the rest is attached as an .ics file. "
                   "Open one to add it to your calendar.",
    reauth="Tell {assistant} “re-authorize Google Calendar” to fix it. ",
    calendar_not_authorized="⚠️ Google Calendar is not authorized yet, so new events were not added to it. ",
    calendar_expired="⚠️ Google Calendar access has expired, so new events were not added to it. ",
    calendar_write_failed="⚠️ Adding to Google Calendar failed: {error}. ",
    ics_fallback="Each new event is attached to this email as an .ics file; open one to add it to your calendar.",
    calendar_left="⚠️ Parent Recap didn't change these events it added earlier, so they may still be in the "
                  "calendar as they were: {events}. Please check them there.",
    archive_digest="## Digest",
    archive_notices="**Notices:**",
    archive_action_items="**Action Items:**",
    archive_new_events="## New calendar events",
    archive_messages="## Messages",
)

ZH = BriefText(
    language_name="Simplified Chinese",
    quotes="《》 or 「」",
    weekdays=("周一", "周二", "周三", "周四", "周五", "周六", "周日"),
    household="全家",
    who=("妈妈", "爸爸", "任一"),
    re_reminder="（再提醒）",
    read_tonight="📥 今天读取：{counts}",
    messages=Plural("{n} 条", "{n} 条"),
    events=Plural("{n} 个日程", "{n} 个日程"),
    messages_with_events=Plural("{n} 条消息", "{n} 条消息"),
    not_read="{source} 没读到（{reason}）",
    partly_read="{source} 部分没读到（{reason}）",
    not_read_since="{source} 自 {when} 起没读到（{reason}）",
    partly_read_since="{source} 自 {when} 起只读到一部分（{reason}）",
    not_connected_since="{source} 自 {when} 起一直没连上，可能漏了班级群的消息（请更新 Parent Recap，"
                        "或通过 Parent Recap Check 联系我们）",
    may_be_incomplete="⚠️ {missed}，今天的日报可能缺这一块。",
    missed_sep="，",
    permission_denied="macOS 权限被拒绝",
    login_failed="登录失败",
    unreachable="今天连不上，维护人员已经知道",
    message_unreadable="有一条消息读不出来",
    needs_pairing="需要重新关联设备",
    not_hosted=Plural("托管版不读取 {sources}。", "托管版不读取 {sources}。"),
    sources_sep=" 和 ",
    nothing_read="⚠️ 今天所有信息源都没读到，所以没有摘要。等它们恢复后，这些消息会出现在下一份日报里。",
    source_problem="• {source}：{reason}。{fix}",
    fix_login="跟 {assistant} 说「重新授权 {source}」即可修复。",
    fix_permission="跟 {assistant} 说「Parent Recap 读不了 {source}」即可修复。",
    fix_pairing="跟 {assistant} 说「重新关联 {source}」即可修复。",
    fix_unreachable="你这边什么都不用做。",
    fix_other="如果当时 Mac 没联网，会自己恢复。如果再次出现，跟 {assistant} 说「检查 Parent Recap」。",
    still_failing="⚠️ 今天没有新内容，但可能有遗漏：仍有信息源没读到。等恢复后，漏掉的消息会出现在下一份日报里，"
                  "最多补回最近一周的消息。",
    failing_source="• {problem}。{fix}",
    fix_failing="跟 {assistant} 说「检查 Parent Recap」，查一下原因。",
    hosted_fix_login="如果你改过 {source} 的密码，请在这里填上新密码：{link}",
    hosted_fix_other="可能会自己恢复。如果再次出现，请写信给 {address}。",
    hosted_fix_failing="请写信给 {address}，我们来查原因。",
    fallback_header="⚠️ 今日 LLM 总结失败，以下是原始消息清单（详见 Parent Recap 的归档）：",
    fallback_spent="⚠️ 今天没能写摘要：Gateway Key 当天的额度已用完，一天之内会恢复，赶得上明天的日报。"
                   "以下是原始消息清单（详见 Parent Recap 的归档）：",
    fallback_slept="⚠️ 电脑醒来后 LLM 总结仍然失败，以下是原始消息清单（详见 Parent Recap 的归档）：",
    unsorted="未分类",
    fallback_count="（{count}）",
    fallback_more="  …另外 {n} 条，见归档",
    reply_incomplete="⚠️ 今天 {assistant} 的回复不完整，这份日报可能漏了几条。今天的原始消息都在 Parent Recap 的归档里。",
    hosted_fallback_header="⚠️ 今天没能写出摘要，先列出收到的消息，全文请到原处查看。如果再次出现，请写信给 {address}。",
    hosted_fallback_spent="⚠️ 今天没能写出摘要：当天的 AI 额度已用完，一天之内会恢复，赶得上明天的日报。"
                          "先列出收到的消息，全文请到原处查看。",
    hosted_fallback_more="  …另外 {n} 条，请在 {source} 里查看",
    hosted_reply_incomplete="⚠️ 今天 {assistant} 的回复不完整，这份日报可能漏了几条。请到原处查看今天的消息。"
                            "如果再次出现，请写信给 {address}。",
    slept="💤 生成这份日报时电脑进入了休眠，所以它是你打开电脑后才完成的。",
    caught_up="💤 上次日报时间电脑没开，所以这份是开机后补发的，包含从那以后的消息。",
    demo="🧪 这是一份演示日报。Parent Recap 用一个虚构家庭的消息写成：里面的人名、学校和消息都是编的。",
    unconfirmed="✉️ {addresses} 还收不到日报：这个地址还没有确认。请打开 Parent Recap 从 brief@parentrecap.com "
                "发到那里的邮件（也看看垃圾邮件），点里面的链接。",
    updated="🔄 Parent Recap 已自动更新到 {version} 版。更新内容：{link}",
    updates_itself="Parent Recap 现在会在晚间日报发出后自动安装每个新版本。要关掉的话，打开 Parent Recap Settings。",
    update_failed="🔄 Parent Recap 更新到 {version} 版没有成功，所以它仍然运行原来的 {running} 版。你不需要做任何事。",
    update_available="🔄 Parent Recap 有新版本 {version} 了。自动更新已关闭，所以没有安装。要安装的话，"
                     "打开 Parent Recap Settings，点“立即更新”。",
    update_waiting="🔄 Parent Recap 有新版本 {version} 了。安装它需要你在电脑前操作，所以它在等你来安装。{asks}"
                   "要安装的话，打开 Parent Recap Settings，点“立即更新”。",
    message_time="{month:02}-{day:02} {hour:02}:{minute:02}",
    translation_failed="⚠️ 今天的日报没能翻译成功，下面是原文。",
    held_back="🔒 未交给 AI 的消息",
    held_back_note="这些消息看起来涉及健康、特殊支持、霸凌或儿童保护等敏感内容，所以没有交给 {assistant}。请到原处查看。",
    held_back_open="打开原文",
    held_back_read_in="请在 {source} 里查看",
    no_subject="（无主题）",
    personal_notes="✉️ 老师单独发给你们的消息",
    personal_held_back="🔒 这条消息看起来涉及敏感内容，所以没有交给 {assistant}。请到原处查看。",
    action_items="✅ 待办",
    due="by {date}",
    no_date="消息没写日期",
    months=("1月", "2月", "3月", "4月", "5月", "6月", "7月", "8月", "9月", "10月", "11月", "12月"),
    date="{month_name}{day}日 {weekday}",
    date_time="{month_name}{day}日 {weekday} {hour:02}:{minute:02}",
    new_events="📅 新日历事件",
    new_events_line="📅 新加日历事件:",
    week_ahead="🗓️ 下周安排",
    week_ahead_line="🗓️ 下周安排:",
    clock="{hour:02}:{minute:02}",
    week_more="……还有 {n} 项",
    dont_forget="📌 还记得",
    dont_forget_line="📌 还记得:",
    dont_forget_item="{day}：{kid}，{what}",
    school_hours="🕒 {kid} {date}：{hours}（平时 {usual}）",
    school_time="{hour}:{minute:02}",
    recent_weeks="🗂️ 近几周回顾",
    recent_weeks_note="只在第一份日报里出现：之前几周里现在仍有用的内容。较早的消息没有打开过，因为一打开就会在 Wilma "
                      "里变成已读，所以这里只有标题和日期。其余内容请看原文。",
    recent_weeks_no_deadline="截止日期不明，请看原文",
    recent_weeks_sent="{date} 发出",
    recent_weeks_one_kid="一条可能只关于一个孩子的消息",
    written_by="由 {assistant} 生成",
    runs_hosted="Parent Recap 托管版，在 parentrecap.com 的服务器上运行",
    runs_on_own_computer="Parent Recap，在你家的电脑上运行",
    change_settings="修改设置",
    change_video="看看怎么改（视频）",
    recommend="推荐给其他家长",
    recommend_message="我最近在用一个免费小工具，每晚把 Wilma、学校邮件和家长群的消息整理成一封中文日报，"
                      "孩子要带什么、交什么、有什么活动一眼就清楚，省了不少事。你也可以试试：{link}",
    unread_sender="这封邮件的发件地址无人查看。如需回复，请写信给设置 Parent Recap 的人：{address}。",
    hosted_unread_sender="这封邮件的发件地址无人查看。如有疑问，或发现内容有错，请写信给 {address}。",
    junk_at_first="在垃圾邮件里找到这封？把它标记一次“不是垃圾邮件”，之后的就会进收件箱："
                  "Parent Recap 的地址是新的，Hotmail 和 Outlook.com 可能把第一份日报当成垃圾邮件。",
    untitled="(无标题)",
    phone_number="一个电话号码",
    email_address="一个邮箱地址",
    link="一个链接",
    bank_account="一个银行账号",
    someone="某人",
    ics_hint="每个事件都附在邮件里，是一个 .ics 文件，点开就能加入你的日历。",
    ics_hint_mixed="带链接的已写入 Google 日历，其余每个事件都附在邮件里，是一个 .ics 文件，点开就能加入你的日历。",
    reauth="跟 {assistant} 说「重新授权 Google Calendar」即可修复。",
    calendar_not_authorized="⚠️ Google Calendar 还没有授权，新事件没有写入日历。",
    calendar_expired="⚠️ Google Calendar 授权已过期，新事件没有写入日历。",
    calendar_write_failed="⚠️ Google Calendar 写入失败：{error}。",
    ics_fallback="这些新事件都附在邮件里，每个是一个 .ics 文件，点开就能加入日历。",
    calendar_left="⚠️ Parent Recap 没有改动它之前加入的这些事件，日历里可能还是原来的样子：{events}。请在日历里核对。",
    archive_digest="## 摘要",
    archive_notices="**注意事项：**",
    archive_action_items="**待办：**",
    archive_new_events="## 新日历事件",
    archive_messages="## 原始消息",
)

FI = BriefText(
    language_name="Finnish",
    quotes="”näin”",
    weekdays=("ma", "ti", "ke", "to", "pe", "la", "su"),
    household="Koko perhe",
    who=("Äiti", "Isä", "Kumpi tahansa"),
    re_reminder="(Muistutus) ",
    read_tonight="📥 Luettu tänään: {counts}",
    messages=Plural("{n} viesti", "{n} viestiä"),
    events=Plural("{n} tapahtuma", "{n} tapahtumaa"),
    messages_with_events=Plural("{n} viesti", "{n} viestiä"),
    not_read="{source} jäi lukematta ({reason})",
    partly_read="{source} luettiin vain osittain ({reason})",
    not_read_since="{source} on jäänyt lukematta {when} lähtien ({reason})",
    partly_read_since="{source} on luettu vain osittain {when} lähtien ({reason})",
    not_connected_since="{source} ei ole saanut yhteyttä {when} jälkeen, joten luokan ryhmien viestejä voi "
                        "puuttua (päivitä Parent Recap tai kysy meiltä Parent Recap Checkin kautta)",
    may_be_incomplete="⚠️ {missed}. Tämänpäiväisesta koosteesta voi puuttua jotain.",
    missed_sep=", ",
    permission_denied="macOS ei antanut käyttöoikeutta",
    login_failed="kirjautuminen epäonnistui",
    unreachable="siihen ei saatu tänään yhteyttä, ja ylläpitäjät tietävät asiasta",
    needs_pairing="laite on linkitettävä uudelleen",
    not_hosted=Plural("{sources} ei ole mukana ylläpidetyssä versiossa.",
                      "{sources} eivät ole mukana ylläpidetyssä versiossa."),
    sources_sep=" ja ",
    fallback_header="⚠️ Tämänpäiväista yhteenvetoa ei saatu kirjoitettua, joten tässä ovat viestit sellaisenaan "
                    "(kaikki ovat tallessa Parent Recapin arkistossa):",
    fallback_spent="⚠️ Tämänpäiväista yhteenvetoa ei saatu kirjoitettua: gateway-avaimen "
                   "päiväkiintiö on käytetty. Se nollautuu huomiseen mennessä, joten huominen kooste kirjoitetaan "
                   "normaalisti. Tässä ovat viestit sellaisenaan (kaikki ovat tallessa Parent Recapin arkistossa):",
    fallback_slept="⚠️ Yhteenvetoa ei saatu kirjoitettua vielä senkään jälkeen, kun tietokone heräsi, joten tässä "
                   "ovat viestit sellaisenaan (kaikki ovat tallessa Parent Recapin arkistossa):",
    unsorted="Muut viestit",
    fallback_count=" ({count})",
    fallback_more="  …arkistossa vielä {n} lisää",
    reply_incomplete="⚠️ {assistant}-avustajan vastaus jäi tänään kesken, joten koosteesta voi puuttua "
                     "joitakin kohtia. Kaikki tämänpäiväiset viestit ovat tallessa Parent Recapin arkistossa.",
    hosted_fallback_header="⚠️ Tämänpäiväista yhteenvetoa ei saatu kirjoitettua, joten tässä on lista viesteistä. "
                           "Voit lukea ne kokonaan alkuperäisessä lähteessä. Jos ongelma toistuu, kirjoita "
                           "osoitteeseen {address}.",
    hosted_fallback_spent="⚠️ Tämänpäiväista yhteenvetoa ei saatu kirjoitettua: tekoälyn päiväkiintiö on "
                          "käytetty. Se nollautuu huomiseen mennessä, joten huominen kooste kirjoitetaan "
                          "normaalisti. Tässä on lista viesteistä. Voit lukea ne kokonaan alkuperäisessä "
                          "lähteessä.",
    hosted_fallback_more="  …lähteessä {source} vielä {n} lisää",
    hosted_reply_incomplete="⚠️ {assistant}-avustajan vastaus jäi tänään kesken, joten koosteesta voi puuttua "
                            "joitakin kohtia. Tarkista tämänpäiväiset viestit alkuperäisestä lähteestä. Jos "
                            "ongelma toistuu, kirjoita osoitteeseen {address}.",
    slept="💤 Tietokone meni lepotilaan tämän koosteen tekemisen aikana, joten kooste valmistui vasta, kun avasit sen.",
    caught_up="💤 Tietokone ei ollut päällä edellisen koosteen aikaan, joten tämä kooste lähetettiin, kun se "
              "taas käynnistyi. Siinä on kaikki sen jälkeen tullut.",
    demo="🧪 Tämä on esittelykooste. Parent Recap teki sen keksityn perheen viesteistä: kaikki sen nimet, "
         "koulut ja viestit ovat keksittyjä.",
    unconfirmed="✉️ {addresses} ei saa vielä tätä koostetta, koska osoitetta ei ole vahvistettu. Avaa "
                "Parent Recapin osoitteesta brief@parentrecap.com sinne lähettämä viesti (katso myös "
                "roskaposti) ja paina sen linkkiä.",
    updated="🔄 Parent Recap päivitti itsensä versioon {version}. Mitä muuttui: {link}",
    updates_itself="Parent Recap asentaa nyt jokaisen uuden version itse iltakoosteen jälkeen. Sen voi kytkeä "
                   "pois Parent Recap Settingsistä.",
    update_failed="🔄 Parent Recapin päivitys versioon {version} ei onnistunut, joten se toimii edelleen "
                  "aiemmalla versiolla {running}. Sinun ei tarvitse tehdä mitään.",
    update_available="🔄 Parent Recapista on ilmestynyt versio {version}. Päivitykset on kytketty pois, joten "
                     "sitä ei asennettu. Asenna se avaamalla Parent Recap Settings ja painamalla Päivitä nyt.",
    update_waiting="🔄 Parent Recapista on ilmestynyt versio {version}. Sen asennus tarvitsee sinua "
                   "tietokoneen ääressä, joten se odottaa sinua. {asks} Asenna se avaamalla Parent Recap "
                   "Settings ja painamalla Päivitä nyt.",
    message_unreadable="yhtä viestiä ei voitu lukea",
    nothing_read="⚠️ Yhtäkään lähdettä ei voitu lukea tänään, joten yhteenvetoa ei ole. Lähteiden viestit "
                 "tulevat mukaan ensimmäiseen koosteeseen, kun lähteet saadaan taas luettua.",
    source_problem="• {source}: {reason}. {fix}",
    fix_login="Voit korjata tämän kirjoittamalla {assistant}-avustajalle ”valtuuta {source} uudelleen”.",
    fix_permission="Voit korjata tämän kirjoittamalla {assistant}-avustajalle "
                   "”Parent Recap ei pysty lukemaan lähdettä {source}”.",
    fix_pairing="Voit korjata tämän kirjoittamalla {assistant}-avustajalle ”linkitä {source} uudelleen”.",
    fix_unreachable="Sinun ei tarvitse tehdä mitään.",
    fix_other="Jos Macissa ei ollut verkkoyhteyttä, tämä korjaantuu itsestään. Jos ongelma toistuu, kirjoita "
              "{assistant}-avustajalle ”tarkista Parent Recap”.",
    still_failing="⚠️ Tänään ei ole uutta kerrottavaa, mutta jotain voi puuttua: Parent Recap ei vieläkään "
                  "pysty lukemaan kaikkea. Kun lukeminen taas onnistuu, väliin jääneet viestit tulevat "
                  "seuraavaan koosteeseen, enintään viikon ajalta.",
    failing_source="• {problem}. {fix}",
    fix_failing="Syy selviää, kun kirjoitat {assistant}-avustajalle ”tarkista Parent Recap”.",
    hosted_fix_login="Jos olet vaihtanut salasanasi ({source}), anna uusi Parent Recapille täällä: {link}",
    hosted_fix_other="Tämä voi korjaantua itsestään. Jos ongelma toistuu, kirjoita osoitteeseen {address}.",
    hosted_fix_failing="Kirjoita osoitteeseen {address}, niin selvitämme syyn.",
    message_time="{day}.{month}. klo {hour}.{minute:02}",
    translation_failed="⚠️ Tämänpäiväista koostetta ei saatu käännettyä, joten tässä se on alkuperäisellä kielellä.",
    held_back="🔒 Viestit, joita tekoäly ei nähnyt",
    held_back_note="Nämä viestit vaikuttivat arkaluonteisilta (esimerkiksi terveyteen, oppimisen tukeen, "
                   "kiusaamiseen tai lastensuojeluun liittyviltä), joten niitä ei lähetetty "
                   "{assistant}-avustajalle. Lue ne alkuperäisessä lähteessä.",
    held_back_open="avaa viesti",
    held_back_read_in="lue viesti lähteessä {source}",
    no_subject="(ei aihetta)",
    personal_notes="✉️ Teille henkilökohtaisesti lähetetyt viestit",
    personal_held_back="🔒 Viesti vaikutti arkaluonteiselta, joten sitä ei lähetetty {assistant}-avustajalle. "
                       "Lue se alkuperäisessä lähteessä.",
    action_items="✅ Hoidettavat",
    due="viimeistään {date}",
    no_date="päivämäärää ei annettu",
    months=("tammi", "helmi", "maalis", "huhti", "touko", "kesä", "heinä", "elo", "syys", "loka", "marras",
            "joulu"),
    date="{weekday} {day}.{month}.",
    date_time="{weekday} {day}.{month}. klo {hour}.{minute:02}",
    new_events="📅 Uudet kalenteritapahtumat",
    new_events_line="📅 Uudet kalenteritapahtumat:",
    week_ahead="🗓️ Ensi viikolla",
    week_ahead_line="🗓️ Ensi viikolla:",
    clock="klo {hour}.{minute:02}",
    week_more="…ja {n} muuta",
    dont_forget="📌 Muista",
    dont_forget_line="📌 Muista:",
    dont_forget_item="{day}: {kid}, {what}",
    school_hours="🕒 {kid} {date}: {hours} (yleensä {usual})",
    school_time="{hour}.{minute:02}",
    recent_weeks="🗂️ Viime viikoilta",
    recent_weeks_note="Vain tässä ensimmäisessä koosteessa: mikä edeltäneiltä viikoilta on vielä "
                      "ajankohtaista. Vanhempia viestejä ei avattu, koska avattu viesti merkitään Wilmassa "
                      "luetuksi, joten niistä on tässä vain otsikko ja päivämäärä. Katso loput alkuperäisestä.",
    recent_weeks_no_deadline="määräaika ei tiedossa, tarkista alkuperäisestä",
    recent_weeks_sent="lähetetty {date}",
    recent_weeks_one_kid="viesti, joka voi koskea vain yhtä lasta",
    written_by="Kirjoittanut: {assistant}",
    runs_hosted="Parent Recapin ylläpidetty versio, joka toimii parentrecap.com-palvelimella",
    runs_on_own_computer="Parent Recap, joka toimii omalla tietokoneellasi",
    change_settings="Muuta asetuksia",
    change_video="Näin muutat sitä (video)",
    recommend="Suosittele muille vanhemmille",
    recommend_message="Olen käyttänyt ilmaista pientä työkalua, joka kokoaa joka ilta Wilman, koulun "
                      "sähköpostit ja vanhempien WhatsApp-ryhmien viestit yhdeksi lyhyeksi koosteeksi "
                      "haluamallasi kielellä. Siitä näkee yhdellä silmäyksellä, mitä lapsen pitää ottaa "
                      "mukaan tai palauttaa ja mitä tapahtumia on tulossa. Säästää paljon vaivaa! "
                      "Kokeile sinäkin: {link}",
    unread_sender="Tämä viesti tulee osoitteesta, jota kukaan ei lue. Jos haluat vastata, kirjoita "
                  "osoitteeseen {address}: hän otti Parent Recapin käyttöön.",
    hosted_unread_sender="Tämä viesti tulee osoitteesta, jota kukaan ei lue. Jos sinulla on kysyttävää tai "
                         "viestissä on virhe, kirjoita osoitteeseen {address}.",
    junk_at_first="Löytyikö tämä roskapostista? Merkitse se kerran ”Ei roskapostia”, niin loput tulevat "
                  "saapuneisiin: Parent Recapin osoite on uusi, joten Hotmail ja Outlook.com voivat pitää "
                  "sen ensimmäistä koostetta roskapostina.",
    untitled="(ei otsikkoa)",
    phone_number="puhelinnumero",
    email_address="sähköpostiosoite",
    link="linkki",
    bank_account="pankkitili",
    someone="henkilö",
    ics_hint="Jokainen on liitteenä omana .ics-tiedostonaan. Avaa tiedosto, niin saat tapahtuman kalenteriisi.",
    ics_hint_mixed="Osa tapahtumista on lisätty Google Kalenteriin, muut ovat liitteenä kukin omana .ics-tiedostonaan. "
                   "Avaa tiedosto, niin saat tapahtuman kalenteriisi.",
    reauth="Voit korjata tämän kirjoittamalla {assistant}-avustajalle ”valtuuta Google Kalenteri uudelleen”. ",
    calendar_not_authorized="⚠️ Google Kalenteria ei ole vielä yhdistetty, joten uusia tapahtumia ei lisätty siihen. ",
    calendar_expired="⚠️ Google Kalenterin käyttöoikeus on vanhentunut, joten uusia tapahtumia ei lisätty siihen. ",
    calendar_write_failed="⚠️ Tapahtumien lisääminen Google Kalenteriin epäonnistui: {error}. ",
    ics_fallback="Uudet tapahtumat ovat tämän sähköpostin liitteinä, kukin omana .ics-tiedostonaan; avaa tiedosto, "
                 "niin saat tapahtuman kalenteriisi.",
    calendar_left="⚠️ Parent Recap ei muuttanut näitä aiemmin lisäämiään tapahtumia, joten ne voivat olla "
                  "kalenterissa ennallaan: {events}. Tarkista ne kalenterista.",
    archive_digest="## Yhteenveto",
    archive_notices="**Tiedoksi:**",
    archive_action_items="**Hoidettavat:**",
    archive_new_events="## Uudet kalenteritapahtumat",
    archive_messages="## Viestit",
)

TEXT: dict[Language, BriefText] = {"en": EN, "zh": ZH, "fi": FI}  # the reviewed languages

# The README in each reviewed language. Its FAQ says how to change a setting later, under the same
# anchor in each (#824); the `stable` branch's, so it matches the version the family runs.
_README = {"en": "README.md", "zh": "README.zh-CN.md", "fi": "README.fi.md"}
_SETTINGS_HELP = "https://github.com/kinlace/parent-recap/blob/stable/{readme}#change-settings"


# Where a parent's recommendation sends other parents: the homepage, whose demo is a made-up
# family's Brief (#845).
WEBSITE = "https://parentrecap.com"


def recommend_link(t: BriefText) -> str:
    """The footer's WhatsApp link (#845): it opens WhatsApp, on a phone or a computer, with the
    recommendation in the language of `t` ready to send to a person or a group. It carries nothing
    from the Household's Brief."""
    return "https://wa.me/?text=" + quote(t.recommend_message.format(link=WEBSITE), safe="")


def settings_help(t: BriefText) -> str:
    """The README FAQ entry on changing a setting, in the language of `t`: a reviewed one's own,
    or the English one for any other language."""
    return _SETTINGS_HELP.format(readme=_README.get(reviewed_language(t), _README["en"]))


# The website's video of a parent changing Parent Recap by asking their own AI (#1061), for each
# reviewed language that has one yet. The UTM tags tell the website's clicks from the Brief apart.
_CHANGE_VIDEO = {"zh": "https://parentrecap.com/ask-your-ai/zh/?utm_source=brief&utm_medium=email"}


def video_help(t: BriefText) -> str | None:
    """The video on changing Parent Recap by asking one's AI, in the language of `t`, or None for a
    language without its own video: the Brief then has no such link. Unlike `settings_help`, a
    language without reviewed text gets no English fallback, as nobody narrates it in theirs."""
    return _CHANGE_VIDEO.get(reviewed_language(t)) if t in TEXT.values() else None


def reviewed_language(t: BriefText) -> str:
    """The code of the reviewed language `t` is the table of, or `en` for any other language's:
    what the program has text of its own in beside the table."""
    return next((code for code, text in TEXT.items() if text == t), "en")


@dataclass(frozen=True)
class WeekendText:
    """Every piece of text the program itself writes into Weekend Picks."""
    subject: str                        # {weekend}
    heading: str                        # {weekend}
    intro: str
    intro_html: str
    free: str
    price_on_page: str
    place_unknown: str
    locality: str                       # {locality}
    ranking_failed: str
    calendar_note: str
    translation_failed: str             # at the top of the original, sent to a Recipient whose translation failed
    unread_sender: str                  # {address}, when the gateway's address nobody reads sent it
    when: str                           # an event's start: {weekday} {day} {month} {hour} {minute}


WEEKEND_TEXT: dict[Language, WeekendText] = {  # the reviewed languages
    "en": WeekendText(
        subject="Weekend Picks · {weekend}",
        heading="🎪 Weekend Picks ({weekend})",
        intro="Every pick is in your calendar as a tentative event. **Delete the ones you don't want**: "
              "next week's picks learn from what you kept and what you deleted.",
        intro_html="Every pick is in your calendar as a <b>tentative</b> event. <b>Delete the ones you "
                   "don't want</b>: next week's picks learn from what you kept and what you deleted.",
        free="Free",
        price_on_page="Price on the event page",
        place_unknown="Place unknown",
        locality=" ({locality})",
        ranking_failed="(Ranking failed, so these are the first few in order)",
        calendar_note="[From Parent Recap Weekend Picks. Delete it if you don't want it; "
                      "next week's picks learn from what you delete.]",
        translation_failed="⚠️ This week's Weekend Picks couldn't be translated, so here they are as they were written.",
        unread_sender="This email comes from an address nobody reads. To reply, write to {address}, "
                      "who set up Parent Recap.",
        when="{weekday} {month:02}/{day:02} {hour:02}:{minute:02}",
    ),
    "zh": WeekendText(
        subject="周末活动推荐 · {weekend}",
        heading="🎪 周末活动推荐（{weekend}）",
        intro="所有条目已作为 tentative 事件加入日历。**不感兴趣的直接删掉**——下周会根据你保留了哪些、删了哪些来学习偏好。",
        intro_html="所有条目已作为 <b>tentative</b> 事件加入日历。<b>不感兴趣的直接删掉</b>——下周会根据你保留了哪些、删了哪些来学习偏好。",
        free="免费",
        price_on_page="价格见页",
        place_unknown="地点未知",
        locality="（{locality}）",
        ranking_failed="（LLM 排序失败，按顺序展示前几条）",
        calendar_note="[本条来自 Parent Recap 周末活动推荐 — 不想要请直接删除，删除信号会用于下周学习偏好]",
        translation_failed="⚠️ 本周的周末活动推荐没能翻译成功，下面是原文。",
        unread_sender="这封邮件的发件地址无人查看。如需回复，请写信给设置 Parent Recap 的人：{address}。",
        when="{weekday} {month:02}/{day:02} {hour:02}:{minute:02}",
    ),
    "fi": WeekendText(
        subject="Viikonlopun vinkit · {weekend}",
        heading="🎪 Viikonlopun vinkit ({weekend})",
        intro="Jokainen vinkki on kalenterissasi alustavana tapahtumana. **Poista ne, jotka eivät kiinnosta**: "
              "ensi viikon vinkit valitaan sen perusteella, mitkä säilytit ja mitkä poistit.",
        intro_html="Jokainen vinkki on kalenterissasi <b>alustavana</b> tapahtumana. <b>Poista ne, jotka eivät "
                   "kiinnosta</b>: ensi viikon vinkit valitaan sen perusteella, mitkä säilytit ja mitkä poistit.",
        free="Maksuton",
        price_on_page="Hinta tapahtuman sivulla",
        place_unknown="Paikka ei tiedossa",
        locality=" ({locality})",
        ranking_failed="(Vinkkien lajittelu epäonnistui, joten tässä ovat ensimmäiset vinkit alkuperäisessä järjestyksessä)",
        calendar_note="[Parent Recapin viikonlopun vinkki. Poista tapahtuma, jos se ei kiinnosta – "
                      "poistosi huomioidaan ensi viikon vinkeissä.]",
        translation_failed="⚠️ Tämän viikon vinkkejä ei saatu käännettyä, joten tässä ne ovat alkuperäisellä kielellä.",
        unread_sender="Tämä viesti tulee osoitteesta, jota kukaan ei lue. Jos haluat vastata, kirjoita "
                      "osoitteeseen {address}: hän otti Parent Recapin käyttöön.",
        when="{weekday} {day}.{month}. klo {hour}.{minute:02}",
    ),
}

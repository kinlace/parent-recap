from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import sources
from .brief_text import Language
# The sections of the Sources in folders of their own (ADR 0051), listed in Config below.
from .sources.fi.eepos.config import EeposConfig
from .sources.fi.evaka.config import EvakaConfig
# MyClub's links stay on each Kid, where every config written before has them.
from .sources.fi.myclub.config import MyClubConfig, myclub_links
from .sources.nl.konnect.config import KonnectConfig
from .sources.nl.socialschools.config import SocialSchoolsConfig
from .sources.shared.calendar_link.config import CalendarLinksConfig
from .system import macos_only


def _expand(p: str | None) -> str | None:
    if p is None:
        return None
    return os.path.expanduser(os.path.expandvars(p))


# What sets the Kids apart in a Source's kid_hint that names several: a school message that reached
# each of them, such as a city-wide notice in a Wilma every school of the city shares (#1315).
KIDS_APART = ", "


class Kid(BaseModel):
    name: str                           # ideally as Wilma spells it
    everyday_name: str | None = None    # what the Brief calls the Kid everywhere, or else the name
    aliases: list[str] = Field(default_factory=list)
    grade: int | None = None
    class_name: str | None = None
    school: str | None = None
    activities: list[str] = Field(default_factory=list)
    wilma_tenant: str | None = None
    wilma_username: str | None = None
    # Its MyClub calendar links, one per club: one link or a list in the config (ADR 0041).
    myclub_ical_url: list[str] = Field(default_factory=list)

    @field_validator("myclub_ical_url", mode="before")
    @classmethod
    def _links(cls, v: object) -> list[str]:
        if v is not None and not isinstance(v, (str, list)):
            raise ValueError("should be a MyClub calendar link or a list of them")
        return myclub_links(v)

    def called(self) -> str:
        """The name the Brief calls this Kid by everywhere."""
        return self.everyday_name or self.name

    def match_terms(self) -> list[str]:
        return [self.name, *([self.everyday_name] if self.everyday_name else []), *self.aliases]

    def chat_hint_terms(self) -> list[str]:
        """What a WhatsApp chat about this Kid may be named after: the names, the first name of
        a full name as Wilma spells it, the class, the school and the clubs."""
        first = self.name.split()[0] if len(self.name.split()) > 1 else None
        terms = [*self.match_terms(), first, self.class_name, self.school, *self.activities]
        return [t for t in terms if t]


class GmailConfig(BaseModel):
    """Gmail via IMAP + App Password (stored in Keychain).

    Only senders on the allowlist are pulled in. Keyword-based catchall is
    disabled by default because it's too noisy and risks vacuuming up private
    self-notes (e.g. password lists mailed to self).
    """
    username: str | None = None
    lookback_hours: int = 26
    allowlist_domains: list[str] = Field(default_factory=list)
    allowlist_senders: list[str] = Field(default_factory=list)
    # Optional extra keywords — only applied *on top of* allowlist match (never as catchall).
    extra_keywords: list[str] = Field(default_factory=list)


class WilmaStudent(BaseModel):
    """A student the wilma CLI listed for a sign-in when it was checked, as it names them."""
    student_number: str
    name: str


class WilmaSignin(BaseModel):
    """A guardian's sign-in at one Wilma on a Hosted Household (ADR 0061, #1231): what the wilma CLI
    would keep in its own profile, less the password, which is in the secrets store (never here,
    `wilma_hosted.password_name`) and which the CLI gets in its environment for each call."""
    tenant_url: str
    tenant_name: str
    username: str
    students: list[WilmaStudent] = Field(default_factory=list)


class WilmaConfig(BaseModel):
    enabled: bool = False
    lookback_hours: int = 26  # older messages are marked seen without being summarized
    # Only on a Hosted Household: its sign-ins, in place of profiles in the wilma CLI's own config.
    signins: list[WilmaSignin] = Field(default_factory=list)


class WhatsAppChat(BaseModel):
    """A picked group. The Linked Device keeps its messages by `id`, so a renamed group stays
    picked; `name` is for the Brief and the Kid hints. Groups picked before the Linked Device have
    a name only, until a pairing's group list fills the id in."""
    name: str
    id: str | None = None           # its WhatsApp group id, ...@g.us
    kid: str | None = None          # a kid's short name, "both", or None
    label: str | None = None        # short topical label e.g. "class", "football", "piano"
    # The Brief also sums up the group's general talk in a few lines, beyond the Kids' items (#841).
    digest: bool = False


class WhatsAppConfig(BaseModel):
    enabled: bool = False
    chats: list[WhatsAppChat] = Field(default_factory=list)
    lookback_hours: int = 26

    def chat_names(self) -> list[str]:
        return [c.name for c in self.chats]

    def picked_ids(self) -> list[str]:
        """The picked groups' ids, which the Linked Device keeps the messages of."""
        return list(dict.fromkeys(c.id for c in self.chats if c.id))

    def chat_for(self, name: str, group_id: str | None = None) -> WhatsAppChat | None:
        """The picked group with `group_id`, or else the one named `name`."""
        for c in self.chats:
            if group_id is not None and c.id == group_id:
                return c
        for c in self.chats:
            if c.name == name:
                return c
        return None

    def kid_for(self, name: str, group_id: str | None = None) -> str | None:
        """The Kid of the picked group with `group_id`, or else of the one named `name`."""
        chat = self.chat_for(name, group_id)
        return chat.kid if chat else None


class LocalFilesConfig(BaseModel):
    """Local Files: messages from plain files the family puts in a folder of its own choosing
    (ADR 0044), for news from a place Parent Recap doesn't read itself. Parent Recap only reads
    the folder: it never moves, changes or deletes a file in it. A `.json` file is a list of
    messages, each {"time": ISO 8601, "chat": ..., "sender": ..., "text": ...}, `chat` and
    `sender` optional; a `.txt` or `.md` file is one message, in the chat its name gives, at the
    time it was last changed. A Hosted Household never has it."""
    enabled: bool = False
    folder: str = "~/ParentRecap/inbox"
    lookback_hours: int = 26  # older messages are left for good

    def resolved_folder(self) -> Path:
        return Path(_expand(self.folder))


class CalendarConfig(BaseModel):
    # ics: new events ride along in the daily email as a .ics attachment (no OAuth needed)
    # google: written straight into Google Calendar via OAuth, with dedup + auto-invites
    mode: Literal["ics", "google", "off"] = "ics"
    ics_include_myclub: bool = False  # usually subscribe to the MyClub feed in the calendar app instead
    ics_include_calendar_links: bool = False  # the same for the calendar links' feeds
    calendar_id: str = "primary"
    lookahead_days_context: int = 7
    invite_attendees: list[str] = Field(default_factory=list)   # emails to add to every event
    send_updates: str = "all"    # "all" | "externalOnly" | "none"


class IMessageConfig(BaseModel):
    enabled: bool = False
    recipients: list[str] = Field(default_factory=list)


class Recipient(BaseModel):
    """Someone who receives the Brief or Weekend Picks. A plain address in the config is a
    Recipient without a language of their own, who reads the Household's summary_language."""
    address: str
    language: Language | None = None   # any language: en, zh and fi are reviewed, others best effort

    @model_validator(mode="before")
    @classmethod
    def _plain_address(cls, v: object) -> object:
        return {"address": v} if isinstance(v, str) else v


class EmailConfig(BaseModel):
    """Email delivery: from Parent Recap's own address through the maintainers' gateway at
    llm.gateway_url, with the Gateway Key (ADR 0028, ADR 0032), unless `from_gmail` sends it from
    the Household's own Gmail over SMTP with its App Password, which only a Household whose AI
    isn't the gateway may (ADR 0034; Config.sends_from_gmail). Configs written before ADR 0032
    may still say `sender: gmail` or give a `from_addr`; both are ignored, so such a Household
    sends through the gateway until it turns `from_gmail` on."""
    enabled: bool = True
    from_gmail: bool = False
    to: list[Recipient] = Field(default_factory=list)          # Brief Recipients
    weekend_to: list[Recipient] = Field(default_factory=list)  # Weekend Picks Recipients


class LLMConfig(BaseModel):
    # claude: `claude -p`, signed in with a Claude Pro/Max subscription
    # codex:  `codex exec`, signed in with a ChatGPT account
    # gateway: the maintainers' gateway, called with the Gateway Key in the Keychain (ADR 0014)
    backend: Literal["claude", "codex", "gateway"] = "claude"
    model: str | None = None
    timeout_seconds: int = 300
    # Default: the codex bundled in Codex.app / ChatGPT.app, then PATH, the usual folders and the
    # login shell's PATH.
    codex_path: str | None = None
    # Where the gateway backend sends its calls; it adds /v1/messages.
    gateway_url: str = "https://gateway.parentrecap.com"

    @field_validator("backend", mode="before")
    @classmethod
    def _legacy_backend(cls, v: str) -> str:
        return "claude" if v == "cli" else v  # configs written before 0.3.0 say "cli"


class AIFilterConfig(BaseModel):
    """What reaches the AI (ADR 0013). On: before each model call of the evening run, phone
    numbers, email addresses, links and Third Parties' names become placeholders, and identifiers
    the model doesn't need stay out. The real values go back into the reply before anything is
    written or sent. Messages that look sensitive (held_back.py) reach no model call, and the
    Brief lists them itself. Off: the model gets the night's messages as they are.
    mask_kids, while the filter is on: each Kid's names, aliases and their case forms go as Kid A,
    Kid B too. On by default since the eval showed the model attributes items as well without
    them (#268, #300).
    agent_sees_names, while the filter is on: the Agent Connector shows Third Parties' names to the
    Household's own agent, not "classmate A", "teacher B" (ADR 0056). Off by default; only the
    manage skill turns it on."""
    enabled: bool = True
    mask_kids: bool = True
    agent_sees_names: bool = False


class ArchiveConfig(BaseModel):
    dir: str = "~/ParentRecap"
    # On a Hosted Household only, how many days its Briefs, raw messages, Weekend Picks and log
    # lines are kept: older ones are deleted after each evening run (ADR 0057). A family's own
    # computer keeps its archive whatever this says.
    keep_days: int = Field(default=30, ge=1)

    def resolved_dir(self) -> Path:
        return Path(_expand(self.dir))


class WeekendEventsConfig(BaseModel):
    """Friday-afternoon weekend-event scan for the coming Sat/Sun."""
    enabled: bool = False
    recipients: list[str] = Field(default_factory=list)  # if empty, falls back to imessage.recipients
    max_price_eur: float = 20.0
    regions: list[str] = Field(default_factory=lambda: ["Espoo", "Helsinki", "Vantaa"])
    max_candidates: int = 12
    kid_preferences: str = ""     # free-form; passed to LLM as context
    parent_preferences: str = ""
    dir: str = "~/ParentRecap/weekend_events"

    def resolved_dir(self) -> Path:
        return Path(_expand(self.dir))


class ScheduleConfig(BaseModel):
    daily_hour: int = 21
    daily_minute: int = 0
    weekend_weekday: int = 5   # launchd Weekday: 0/7=Sun, 5=Fri
    weekend_hour: int = 16


class UpdatesConfig(BaseModel):
    """Whether Parent Recap on a family's Mac installs each new release by itself after the
    evening Brief (ADR 0047): on unless the family turned it off, on the setup page or with
    `parent-recap update off`. Turned off, the evening run still reads the newest release's
    version, to say in the Brief that one is out, and downloads nothing."""
    enabled: bool = True


class RunReportConfig(BaseModel):
    """Whether the family's computer sends the maintainers' gateway its Run Report after each
    evening run (ADR 0048, run_report.py). Left unset, it follows how the Brief is sent: on for a
    Household that sends it through the gateway, off for one that sends it from its own Gmail
    (ADR 0034). Once set, it stays as set whichever way the Brief is sent
    (Config.sends_run_report)."""
    enabled: bool | None = None


# When the Brief re-reminds an earlier Action Item: `once`, on the evening before it is due
# (#1051), or `daily`, every evening from the day after it was told until then (#1054).
ReReminders = Literal["once", "daily"]


# Sections an older version wrote that this one no longer reads: a config with them still loads,
# since Config ignores keys it doesn't know, and is still Parent Recap's (uninstall.py). Pilot
# feedback's was removed in #939.
RETIRED_SECTIONS = frozenset({"feedback"})


class Config(BaseModel):
    # The config holds secret links (a calendar link, a Kid's MyClub link), and a validation error
    # quotes its input unless the model it is raised for hides it: this is the root, so it counts.
    model_config = ConfigDict(hide_input_in_errors=True)

    timezone: str = "Europe/Helsinki"
    summary_language: Language = "en"   # the language of Recipients who haven't picked one
    city: str | None = None             # the Household's town, in Finnish, as in Wilma's list
    # A Hosted Household, which `signup household` makes (ADR 0031), rather than one on the family's
    # own computer; the Brief's footer says which (#669)
    hosted: bool = False
    # The Demo Household (ADR 0058, #1155), a Hosted Household with made-up Kids and no Source,
    # which `signup demo` makes: its evening job writes a fixture archive dated from today
    # (demo/hosted.py) instead of running the evening run.
    demo: bool = False
    re_reminders: ReReminders = "once"   # not asked in setup; the manage skill changes it
    kids: list[Kid]
    gmail: GmailConfig = GmailConfig()
    wilma: WilmaConfig = WilmaConfig()
    myclub: MyClubConfig = MyClubConfig()
    calendar_links: CalendarLinksConfig = CalendarLinksConfig()
    eepos: EeposConfig = EeposConfig()
    evaka: EvakaConfig = EvakaConfig()
    socialschools: SocialSchoolsConfig = SocialSchoolsConfig()
    konnect: KonnectConfig = KonnectConfig()
    whatsapp: WhatsAppConfig = WhatsAppConfig()
    local_files: LocalFilesConfig = LocalFilesConfig()
    google_calendar: CalendarConfig = CalendarConfig()
    imessage: IMessageConfig = IMessageConfig()
    email: EmailConfig = EmailConfig()
    llm: LLMConfig = LLMConfig()
    ai_filter: AIFilterConfig = AIFilterConfig()
    archive: ArchiveConfig = ArchiveConfig()
    weekend_events: WeekendEventsConfig = WeekendEventsConfig()
    schedule: ScheduleConfig = ScheduleConfig()
    updates: UpdatesConfig = UpdatesConfig()
    run_report: RunReportConfig = RunReportConfig()
    state_path: str = "~/.family/state.json"

    def resolved_state_path(self) -> Path:
        return Path(_expand(self.state_path))

    def language_of(self, recipient: Recipient) -> Language:
        return recipient.language or self.summary_language

    def _by_language(self, recipients: list[Recipient]) -> dict[Language, list[str]]:
        groups: dict[Language, list[str]] = {}
        for r in recipients:
            groups.setdefault(self.language_of(r), []).append(r.address)
        return groups

    def _first_language(self, recipients: list[Recipient]) -> Language:
        return self.language_of(recipients[0]) if recipients else self.summary_language

    def brief_language(self) -> Language:
        """The language the model writes the Brief in: the first Recipient's (ADR 0004)."""
        return self._first_language(self.email.to)

    def brief_languages(self) -> list[Language]:
        """Every language tonight's Brief is in: the original's first."""
        return [*self.brief_recipients_by_language()] or [self.brief_language()]

    def brief_recipients_by_language(self) -> dict[Language, list[str]]:
        """The Brief's addresses grouped by the language they read, the first Recipient's first."""
        return self._by_language(self.email.to)

    def weekend_recipients(self) -> list[Recipient]:
        """Weekend Picks go to email.weekend_to, or to the Brief's Recipients when it is empty."""
        return self.email.weekend_to or self.email.to

    def weekend_language(self) -> Language:
        """The language the model writes Weekend Picks in: their first Recipient's."""
        return self._first_language(self.weekend_recipients())

    def weekend_languages(self) -> list[Language]:
        """Every language this week's Weekend Picks are in: the original's first."""
        return [*self.weekend_recipients_by_language()] or [self.weekend_language()]

    def weekend_recipients_by_language(self) -> dict[Language, list[str]]:
        """Weekend Picks' addresses grouped by the language they read, the first Recipient's first."""
        return self._by_language(self.weekend_recipients())

    def kid_called(self, name: str | None) -> str | None:
        """What the Brief calls the Kid known by `name`, any of their names in any case, or each
        Kid a hint naming several gives (KIDS_APART). Anything else, such as the Household or no
        Kid, is left as it is."""
        if name and KIDS_APART in name:
            return KIDS_APART.join(self.kid_called(part) or part for part in name.split(KIDS_APART))
        wanted = (name or "").strip().casefold()
        for k in self.kids:
            if wanted in (term.casefold() for term in k.match_terms()):
                return k.called()
        return name

    def default_sources(self) -> list[str]:
        """The Sources the evening run reads. A Gmail with no sender ticked is never read when
        another Source brings the news (#361): reading it would search the whole inbox."""
        return [s.name for s in sources.used(self)]

    def sends_imessage(self) -> bool:
        """Whether the Brief also goes out as an iMessage: only on macOS, which has Messages."""
        return self.imessage.enabled and macos_only.offers("imessage")

    def may_send_from_gmail(self) -> bool:
        """Whether sending the Brief from the Household's own Gmail is offered (ADR 0034): its AI
        isn't the gateway, and Gmail is connected with an App Password, whose address it is."""
        return self.llm.backend != "gateway" and bool(self.gmail.username)

    def sends_from_gmail(self) -> bool:
        """Whether the Brief, its first one and Weekend Picks go from the Household's own Gmail
        instead of the gateway: turned on, and still offered. With the gateway as the AI it goes
        through the gateway again, whatever `email.from_gmail` says."""
        return self.email.from_gmail and self.may_send_from_gmail()

    def sends_run_report(self) -> bool:
        """Whether the evening run sends its Run Report to the gateway (ADR 0048): as
        `run_report.enabled` says, or, when it says nothing, unless the Brief goes from the
        Household's own Gmail. A Hosted Household sends none: its status is read on the server."""
        if self.hosted:
            return False
        if self.run_report.enabled is not None:
            return self.run_report.enabled
        return not self.sends_from_gmail()

    def other_sources(self) -> list[str]:
        """The Sources connected besides Gmail, of those this system can read."""
        return [s.name for s in sources.available() if s is not sources.GMAIL and s.connected(self)]

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        path = Path(_expand(str(path))) if path else Path(_expand("~/.family/config.yaml"))
        if not path.exists():
            raise FileNotFoundError(
                f"Config not found at {path}. Copy config.example.yaml and fill it in."
            )
        with path.open(encoding="utf-8") as f:
            data = yaml.safe_load(f)
        return cls.model_validate(data)

"""The AI filter for a Household's own agent (ADR 0056): what the Agent Connector hands the agent.

The evening Brief's filter (ai_filter.py) gives each person an opaque ⟦N1⟧ and puts the real name
back into the model's reply. The agent's answer never passes through the program, so here nothing
is put back: the Household's own Kids stay by their names, and each Third Party becomes a readable
placeholder that says who they are, such as "classmate A", "parent B" or "teacher C", the same
within one result. Phone numbers, email addresses, links and bank accounts become "[phone 1]",
"[email 1]", "[link 1]" and "[bank account 1]". With the switch `ai_filter.agent_sees_names` on, Third Parties keep their names and
only the contact details are placeholders; with the AI filter off, everything goes as it is.

An AgentFilter lives for one tool result, so its letters and numbers start again with the next."""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Literal

from . import ai_filter
from .config import Config
from .summarize import household_names, third_parties

Role = Literal["classmate", "parent", "teacher", "coach", "person"]

# Words in a sender's display name that say what the person is, in the languages the Sources write.
_TEACHER = frozenset("""opettaja ope luokanopettaja luokanvalvoja erityisopettaja rehtori apulaisrehtori
    teacher principal headteacher lärare rektor""".split())
_COACH = frozenset("valmentaja ohjaaja coach trainer tränare".split())
_PARENT = frozenset("huoltaja vanhempi parent guardian mom mum mother dad father".split()) | {"äiti", "isä"}
_CJK_TEACHER = ("老师", "校长", "主任")
_CJK_COACH = ("教练",)
_CJK_PARENT = ("妈妈", "爸爸", "家长", "妈", "爸")
# A family word right after a name: that name is a child's, so Eetun äiti and 小明妈妈 name a classmate.
_CHILD_OF = re.compile(r"⟦N(\d+)⟧(?::\w+|['’]?s)?\s*(?:äiti|isä|huoltaja|mom|mum|mother|dad|father|parents?|"
                       r"guardian|grandma|grandpa|granny|mamma|pappa|förälder|föräldrar|vårdnadshavare|"
                       r"妈妈|爸爸|家长|奶奶|爷爷|外婆|外公|妈|爸)", re.IGNORECASE)
_PERSON = re.compile(r"⟦N(\d+)⟧")
# Where a Source's sender usually is one, when the display name has no word for it.
_BY_SOURCE: dict[str, Role] = {"wilma": "teacher", "whatsapp": "parent", "myclub": "coach"}
_CONTACT_WORDS = {"P": "phone", "E": "email", "L": "link", "A": "bank account"}
# A folder on the family's computer, which an archived Brief may name ("~/FamilyBrief"): it says
# where the Household keeps its archive, and its user name, which is often the parent's own.
_PATH_PART = (r"(?:[^\s/\\]+(?: [^\s/\\]+){1,3}(?=[/\\])"  # one with spaces, when a separator follows it
              r"|[^\s/\\)）,，。:：;]+)")
_LOCAL_PATH = re.compile(rf"(?<![\w/])(?:~(?=/)|/(?i:users|home)/{_PATH_PART}|[A-Za-z]:\\(?i:users)\\{_PATH_PART})"
                         rf"(?:[/\\]{_PATH_PART}?)*")
_LOCAL_FOLDER = "[a folder on the family's computer]"
_ANY = re.compile(r"⟦([NPELA])(\d+)⟧(?::([^\W\d_]+))?")


def letters(index: int) -> str:
    """The letters of the `index`th placeholder, counting from 0: A to Z, then AA, AB and on, as a
    spreadsheet names its columns."""
    out = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        out = chr(ord("A") + rest) + out
    return out


def role_placeholder(role: Role, index: int) -> str:
    """What the agent reads for the `index`th Third Party of a result: "classmate A", "teacher C"."""
    return f"{role} {letters(index)}"


def role_of(display: str, source: str | None) -> Role:
    """What the person a sender's `display` name gives is, from the words beside the name, or else
    from where people who write in that Source usually are: Wilma's senders are teachers, a class
    WhatsApp group's are parents and MyClub's are coaches. Anyone else is a person."""
    words = {w.casefold().rstrip(".:") for w in re.findall(r"[^\W\d_]+[.:]?", display)}
    if words & _TEACHER or any(r in display for r in _CJK_TEACHER):
        return "teacher"
    if words & _COACH or any(r in display for r in _CJK_COACH):
        return "coach"
    if words & _PARENT or any(r in display for r in _CJK_PARENT):
        return "parent"
    return _BY_SOURCE.get(source or "", "person")


class AgentFilter:
    """One tool result's filter: built from the Messages (as Message.to_dict gives them) whose
    senders it masks, then applied to each text of the result."""

    def __init__(self, cfg: Config, messages: Iterable[dict[str, Any]]) -> None:
        self.enabled = cfg.ai_filter.enabled
        self._placeholders = ai_filter.Placeholders()
        self._roles: dict[str, Role] = {}      # a person's ⟦N⟧ number: what they are
        self._shown: dict[str, str] = {}       # a person's ⟦N⟧ number: their placeholder in this result
        self._numbers: dict[tuple[str, str], int] = {}  # a contact detail's kind and ⟦⟧ number: its own
        if not self.enabled or cfg.ai_filter.agent_sees_names:
            return  # no names masked: only contact details, while the filter is on
        messages = list(messages)
        self._placeholders.add_people(third_parties(cfg, messages), keep_names=household_names(cfg))
        for m in messages:
            for display in third_parties(cfg, [m]):
                masked = self._placeholders.mask_text(display)
                children = set(_CHILD_OF.findall(masked))
                for number in _PERSON.findall(masked):
                    role: Role = "classmate" if number in children else role_of(display, m.get("source"))
                    if self._roles.get(number, "person") == "person":
                        self._roles[number] = role

    def text(self, value: str | None) -> str | None:
        """`value` as the agent reads it."""
        if value is None or not self.enabled:
            return value
        return _ANY.sub(self._readable, self._placeholders.mask_text(_LOCAL_PATH.sub(_LOCAL_FOLDER, value)))

    def sender(self, display: str | None) -> str | None:
        """A sender as the agent reads it: a Third Party's placeholder alone ("teacher C") where
        the display name is one person with a role word or nothing else beside them, "parent of
        classmate A" for a classmate's parent (Eetun äiti, 小明妈妈), or else the display name
        filtered as any text is, such as an organisation's."""
        if display is None or not self.enabled:
            return display
        masked = self._placeholders.mask_text(display)
        persons = set(_PERSON.findall(masked))
        child = _CHILD_OF.search(masked)
        if child and persons == {child.group(1)}:
            return f"parent of {self._person(child.group(1))}"
        if len(persons) == 1 and not child:
            return self._person(persons.pop())
        return _ANY.sub(self._readable, masked)

    def _readable(self, m: re.Match[str]) -> str:
        kind, number, ending = m.group(1), m.group(2), m.group(3)
        if kind == "N":
            shown = self._person(number)
        else:
            own = self._numbers.setdefault((kind, number), sum(k == kind for k, _ in self._numbers) + 1)
            shown = f"[{_CONTACT_WORDS[kind]} {own}]"
        return shown + (f":{ending}" if ending else "")

    def _person(self, number: str) -> str:
        if number not in self._shown:
            self._shown[number] = role_placeholder(self._roles.get(number, "person"), len(self._shown))
        return self._shown[number]

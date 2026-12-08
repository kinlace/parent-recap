"""The calendar links' connect step: any iCal or webcal link a parent pastes, each saved under a
name the family gives it and, when it is about one Kid, that Kid."""
from __future__ import annotations

from http import HTTPStatus
from typing import Any

from .. import setup_save, sources
from ..setup_connect import Nothing, Reply, Strict, parse
from .context import Action, Phase

# The calendar links' code is in its folder (ADR 0051); this page's step reaches it through its
# record until the page is split by Source.
setup_calendar_link = sources.CALENDAR_LINK.code("setup")

# What saving a link can say, as `setup calendar-link` does.
RESULTS = ("saved", "not-a-link", "link-failed", "not-a-calendar", "save-failed", "name-exists",
           "already-saved", "too-many", "no-name")
# What removing a link can say.
REMOVE_RESULTS = ("removed", "no-such-link", "remove-failed")


class LinkToSave(Strict):
    name: str
    kid: str | None = None
    link: str  # a secret (ADR 0007)


class LinkToRemove(Strict):
    name: str


class CalendarLinks(Phase):
    def routes(self) -> dict[str, Action]:
        return {"api/calendar-link": self.save_link, "api/calendar-link/remove": self.remove_link,
                "api/calendar-link/done": self.done}

    def state(self, progress: dict[str, Any]) -> dict[str, Any]:
        return {"calendar_links": self._links()}

    def save_link(self, raw: Any) -> Reply:
        """Checks the calendar link pasted into the page's own field and saves it under its name,
        as the chat's `setup calendar-link` saves one. Once a link is saved, the step is done,
        and the parent can add more until they press Continue. When the Source changed since the
        installed version, Parent Recap updates itself first and the answer is one of
        updates.FIRST_RESULTS, with nothing downloaded. The link is a secret (ADR 0007): it's
        never returned, logged or put on a command line."""
        answer = parse(LinkToSave, raw)  # names only: the answers carry the link
        kids = self._kid_names()
        if answer.kid is not None and answer.kid not in kids:
            return HTTPStatus.BAD_REQUEST, setup_save.outcome(
                "invalid-answers", "Pick one of the Kids, or none.",
                errors=["kid: should be a Kid's name"])
        # Before the link goes to the Source's code: an old copy of it is updated first (ADR 0051).
        if (first := self.context.newest_first(sources.CALENDAR_LINK.part)) is not None:
            return HTTPStatus.OK, first
        connect = self.context.connect
        # Downloaded before the lock, so a slow server holds up no other save.
        result, extra = setup_calendar_link.save_link(
            self.context.config, answer.name, answer.link, answer.kid, kids=kids,
            saving=connect.lock)
        if result != "saved":
            return HTTPStatus.OK, {"result": result}  # without the error, which can name files
        # Not moved on from: the parent may have more links, and presses Continue.
        return connect.complete("calendar_link", move_on=False,
                                reply={"name": extra["name"], "events": extra["events"],
                                       "links": self._links()["links"]})

    def remove_link(self, raw: Any) -> Reply:
        """Removes a link by its name, since the page never has the links themselves (ADR 0007)."""
        answer = parse(LinkToRemove, raw)
        connect = self.context.connect
        with connect.lock:
            result = setup_calendar_link.remove_link(self.context.config, answer.name, connect.lock)
            links = self._links()["links"]
            # With none left nothing is connected, so the step is to do again, not done.
            if not links and connect.progress()["sources"]["calendar_link"] == "done":
                status, out = connect.save({"progress": {"sources": {"calendar_link": "to-do"}}})
                if status == HTTPStatus.OK:
                    return HTTPStatus.OK, {"result": result, "links": links,
                                           "progress": out["progress"]}
        return HTTPStatus.OK, {"result": result, "links": links}

    def done(self, raw: Any) -> Reply:
        """Moves setup on from the calendar links once a link is saved."""
        parse(Nothing, raw)
        return self.context.connect.move_on("calendar_link", setup_save.outcome(
            "invalid-answers", "Save a link first, or skip the calendar links.",
            errors=["answers: should be {}, once a link is saved"]))

    def _links(self) -> dict[str, Any]:
        """The links saved, each with its name and Kid but never its address, the Kids a link can
        be for, and how many links there can be."""
        return {"links": setup_calendar_link.named(self.context.config),
                "kids": self._kid_names(), "most": setup_calendar_link.MAX_LINKS}

    def _kid_names(self) -> list[str]:
        return [k["name"] for k in self.context.data().get("kids") or []
                if isinstance(k, dict) and isinstance(k.get("name"), str)]

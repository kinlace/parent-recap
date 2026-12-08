"""The calendar links Source's part of the Household's config: its `calendar_links` section,
which `family_brief.config` lists among the Sources' sections."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_LINKS = 10


class CalendarLinkEntry(BaseModel):
    """One iCal or webcal subscription link a guardian pasted. The link carries a personal token,
    so it is a secret: it is never printed, logged or put in an error, and the config file that
    holds it is owner-only."""
    # A validation error quotes its input, which here is the link: never let it.
    model_config = ConfigDict(hide_input_in_errors=True)

    name: str                       # what the family calls the calendar, such as "Football"
    url: str = Field(repr=False)    # a secret
    kid: str | None = None          # the Kid it is about, as under kids: in the config

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("should name the calendar")
        return v

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = "".join(v.split())
        if not v.startswith(("webcal://", "https://")):
            raise ValueError("should be a webcal:// or https:// link")
        return v

    @field_validator("kid")
    @classmethod
    def _kid(cls, v: str | None) -> str | None:
        return (v.strip() or None) if v else None


class CalendarLinksConfig(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    links: list[CalendarLinkEntry] = Field(default_factory=list)
    # Case-insensitive substrings; matching events are dropped, as MyClub's blocklist does.
    blocklist: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _links(self) -> CalendarLinksConfig:
        if len(self.links) > MAX_LINKS:
            raise ValueError(f"at most {MAX_LINKS} links")
        names = [link.name.casefold() for link in self.links]
        if len(set(names)) != len(names):
            raise ValueError("each link needs a name of its own")
        return self

"""The calendar links' setup step, `setup calendar-link`, and connecting them in setup: checking a
link by downloading it once and saving it in the config under the name the family gives it, and
listing and removing the saved ones by name. `register` adds the command to setup's, which lists it
among the Sources' (setup_steps).
`setup calendar-link` and the setup page's own field both save through this (ADR 0007), so both
give the same results. A link carries a personal token, so it's handled like the other secrets: it
is asked for in a dialog or a hidden prompt, never on a command line or in the chat, and the
results and any error name only the link's name, its server and the HTTP status."""
from __future__ import annotations

import argparse
import os
import shlex
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from .... import ical_feed, secret_dialog
from ....config import Config
from ....setup_report import program, report
from . import collector
from .config import MAX_LINKS


def save_link(path: Path, name: str, url: str, kid: str | None = None, *,
              replace: bool = False, kids: list[str] | None = None,
              saving: AbstractContextManager[Any] = nullcontext()) -> tuple[str, dict[str, Any]]:
    """Checks the calendar link `url` by downloading it once and saves it as `name` in the config
    at `path`, for `kid` when it is about one. A link already saved under `name` is replaced when
    `replace`, and is `name-exists` otherwise. `kids` are the Kids' names in the config, which
    `kid` must be one of. It holds `saving` only while it writes, and returns the step's result
    with what else it reports: the events found, or an error that names only the link's server,
    the HTTP status or the config, never the link."""
    name = name.strip()
    url = "".join(url.split())
    if not name:
        return "no-name", {}
    if not url.startswith(("webcal://", "https://")) or not _host(url):
        return "not-a-link", {}
    if kid is not None and kids is not None and kid not in kids:
        return "no-such-kid", {"kids": kids}
    links = saved(path)
    same = next((i for i, link in enumerate(links) if link["name"].casefold() == name.casefold()), None)
    if same is not None and not replace:
        return "name-exists", {}
    taken = next((link["name"] for i, link in enumerate(links)
                  if i != same and same_link(link["url"], url)), None)
    if taken is not None:
        return "already-saved", {"as": taken}
    if same is None and len(links) >= MAX_LINKS:
        return "too-many", {"most": MAX_LINKS}
    result, extra = check_link(url)
    if result != "checked":
        return result, extra
    entry = {"name": name, "url": url, **({"kid": kid} if kid else {})}
    try:
        with saving:
            kept = saved(path)
            at = next((i for i, link in enumerate(kept) if link["name"].casefold() == name.casefold()),
                      None)
            collector.save_links(path, [*kept[:at], entry, *kept[at + 1:]] if at is not None
                                 else [*kept, entry])
    except (OSError, ValueError) as e:  # names the config, never the link
        return "save-failed", {"error": str(e)[:300]}
    return "saved", {**extra, "name": name}


def remove_link(path: Path, name: str, saving: AbstractContextManager[Any] = nullcontext()) -> str:
    """Removes the link called `name` from the config at `path`: `removed`, `no-such-link`, or
    `remove-failed`."""
    try:
        with saving:
            links = saved(path)
            kept = [link for link in links if link["name"].casefold() != name.strip().casefold()]
            if len(kept) == len(links):
                return "no-such-link"
            collector.save_links(path, kept)
    except (OSError, ValueError):  # names the config, never the link
        return "remove-failed"
    return "removed"


def check_link(url: str) -> tuple[str, dict[str, Any]]:
    """Checks the calendar link `url` by downloading it once, without saving it: `checked` with
    the events found, or `link-failed` or `not-a-calendar`."""
    try:
        text = ical_feed.download(url, "calendar link")
    except ical_feed.FetchError as e:  # names only the server and the HTTP status
        return "link-failed", {"error": str(e)}
    if "BEGIN:VCALENDAR" not in text:
        return "not-a-calendar", {}
    return "checked", {"events": text.count("BEGIN:VEVENT")}


def same_link(a: str, b: str) -> bool:
    """Whether two links are one calendar, a webcal:// link and its https:// twin being one."""
    def plain(url: str) -> str:
        return ical_feed.normalize_url("".join(url.split())).rstrip("/")
    return plain(a) == plain(b)


def saved(path: Path) -> list[dict[str, Any]]:
    """The links in the config at `path`, each with its `name`, `url` and `kid` (None when it has
    none); none when it can't be read."""
    try:
        section = (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get(collector.SECTION)
        given = section.get("links") if isinstance(section, dict) else None
    except (OSError, yaml.YAMLError, AttributeError):
        return []
    return [{"name": link["name"], "url": link["url"], "kid": link.get("kid")}
            for link in given or []
            if isinstance(link, dict) and isinstance(link.get("name"), str)
            and isinstance(link.get("url"), str)]


def named(path: Path) -> list[dict[str, Any]]:
    """What the config at `path` says of each link, as the page and the chat show it: its name
    and Kid, never its address."""
    return [{"name": link["name"], "kid": link["kid"]} for link in saved(path)]


def _host(url: str) -> str:
    return urlsplit(ical_feed.normalize_url(url)).hostname or ""


def register(steps: Any) -> None:
    """Adds `setup calendar-link` to setup's commands, `steps`."""
    step = steps.add_parser("calendar-link", help="Ask for a calendar link (iCal or webcal) in a "
                            "dialog, download it once and save it in the config under a name; "
                            "or list or remove the saved ones")
    step.add_argument("--name", default=None, help="What the family calls the calendar, such as "
                      "Football; a name already saved gets the new link")
    step.add_argument("--kid", default=None, help="The Kid it is about, exactly as under kids: in "
                      "the config; leave it out for a calendar that isn't one Kid's")
    step.add_argument("--list", action="store_true", help="List the saved links by name and Kid, "
                      "never the links")
    step.add_argument("--remove", metavar="NAME", default=None, help="Remove the link called NAME")
    step.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    """`setup calendar-link`: lists or removes a link by name, or asks for one in a dialog, or a
    hidden Terminal prompt, and saves it with `save_link`."""
    path = Path(os.path.expanduser(os.path.expandvars(args.config or "~/.family/config.yaml")))
    if (args.list or args.remove is not None) and not path.exists():
        return report("no-config", "The config isn't written yet, so no link is saved.")
    # Listing and removing read the raw section, so a link that makes the config invalid can still
    # be removed with the tool.
    if args.list:
        return report("read", links=named(path))
    if args.remove is not None:
        result = remove_link(path, args.remove)
        return report(result, {"no-such-link": f"No link is called that. {program()} setup "
                               "calendar-link --list shows the names.",
                               "remove-failed": "The link couldn't be removed from the config."
                               }.get(result), **({"name": args.remove} if result == "removed" else {}))
    try:
        kids = [k.name for k in Config.load(path).kids]
    except FileNotFoundError:
        return report("no-config", "The config isn't written yet. Write it with the Kids first, "
                      "then run this again.")
    except Exception:  # not its error: a config check quotes values, which can be links
        return report("bad-config", f"The config at {path} can't be read. Run {program()} "
                      "doctor, fix what it names, then run this again.")
    if not (args.name or "").strip():
        return report("no-name", f"Run it again with --name and what the family calls the "
                      f"calendar, such as Football: {program()} setup calendar-link --name NAME "
                      "[--kid KID]", links=named(path))
    if args.kid is not None and args.kid not in kids:
        return report("no-such-kid", "Run it again with --kid and one of the Kids' names, or "
                      f"without --kid: {program()} setup calendar-link --name "
                      f"{shlex.quote(args.name)} --kid NAME", kids=kids)
    again = (f"{program()} setup calendar-link --name {shlex.quote(args.name)}"
             + (f" --kid {shlex.quote(args.kid)}" if args.kid else ""))

    try:
        url = secret_dialog.ask(
            f"Paste the calendar link of {args.name.strip()}.\n\nIn the team or club app, look "
            "for Subscribe to calendar, Add to calendar or iCal (on Nimenhuuto: the team page, "
            "Events, Download to your calendar), copy the link, which starts with webcal:// or "
            "https://.")
    except secret_dialog.Cancelled:
        return report("cancelled", "The family closed the dialog. Run this again when they're "
                      f"ready: {again}")
    except secret_dialog.NoWayToAsk:
        return report("no-prompt", "No dialog or Terminal prompt could be shown here. The family "
                      f"runs this in Terminal: {again}")

    result, extra = save_link(path, args.name, url, args.kid, replace=True, kids=kids)
    next_ = {
        "not-a-link": "That wasn't a calendar link. Copy the link the app gives under Subscribe "
                      f"to calendar, starting with webcal:// or https://, and run this again: {again}",
        "link-failed": "The link didn't open, so it wasn't saved. Copy it again from the app and "
                       f"run this again: {again}",
        "not-a-calendar": "The link opened a page, not a calendar, so it wasn't saved. Copy the "
                          "calendar link the app gives, not the browser's address bar: "
                          f"{again}",
        "save-failed": "The link works, but it couldn't be saved in the config (see error).",
        "already-saved": f"That link is already saved as {extra.get('as')}, so nothing changed.",
        "too-many": f"At most {MAX_LINKS} links can be saved. Remove one first: {program()} setup "
                    "calendar-link --remove NAME",
    }.get(result)
    return report(result, next_, **extra)

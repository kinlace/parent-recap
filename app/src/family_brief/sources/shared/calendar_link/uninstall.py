"""What uninstall says of the calendar links, which the record hooks in as `notes`. The links are
in the config, which uninstall removes with the rest, so there is nothing more to remove."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ....config import Config


def notes(cfg: Config) -> list[str]:
    if not cfg.calendar_links.links:
        return []
    return ["The calendar links stay valid in the team apps they came from until you remove or "
            "reset them there: each link carries a personal token."]

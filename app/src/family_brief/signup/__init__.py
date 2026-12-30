"""The hosted version's sign-up (ADR 0031): `parent-recap signup serve`, the always-on service
behind the gateway's web server that turns an Invite Link into a Hosted Household;
`signup invite`, which mints an Invite Link (`sudo admin invite` runs it as the service's user);
`signup household`, which the service runs as a new Household's own user; `signup status`,
which lists every Household's last run and doctor's statuses (`sudo admin households`), from
`signup health` run as each; `signup remove`, which removes a Household with everything of it
(`sudo admin remove`, ops/gateway/admin); and `signup show`, `signup recipients` and `signup
myclub`, run as a Household's user, which show and change its Recipients and MyClub links
(`sudo admin household`, edit.py); `signup signin`, which the service runs as a Household's user to
replace one of its Source sign-ins (ADR 0067, signin.py's page and replace.py); and `signup demo`,
which makes the Demo Household (`sudo admin demo`, demo.py).

The service runs as its own user, on the server's shared copy of the program (ADR 0035), whose
wilma CLI checks a family's sign-in; every Household runs the same copy as its own user. It reads
Bifrost's admin login, which mints the Gateway Keys, from its environment
(ops/gateway/signup.env.example), and from there too the cap on the Households it hosts,
HOSTED_CAP (#1176, ADR 0059). The store, the Invite Links and the list
of Households, is in `~/signup`, owner-only, unless SIGNUP_STORE says otherwise.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from .. import setup_wilma
from .invites import CAP, DAYS, PAGE_LANGUAGES, RECIPIENT_LANGUAGES, Recipient, Store, setting

if TYPE_CHECKING:
    from .host import HouseholdHost
    from .signin import SigninPage

log = logging.getLogger("family_brief.signup")
PORT = 8082  # beside Bifrost's 8080 and the Brief relay's 8081


def register(sub) -> None:
    p = sub.add_parser("signup", help="The hosted version's sign-up: its service, Invite Links, "
                       "and a Household made under its own user (ADR 0031)")
    steps = p.add_subparsers(dest="signup", required=True)
    serve = steps.add_parser("serve", help="Serve the sign-up page on 127.0.0.1 (the systemd "
                             "unit's command)")
    serve.add_argument("--port", type=int, default=PORT)
    serve.set_defaults(func=cmd_serve)

    invite = steps.add_parser("invite", help="Mint an Invite Link and print it")
    invite.add_argument("--recipient", action="append", default=[], metavar="ADDRESS[:LANGUAGE]",
                        help=f"A Recipient the page shows prefilled; LANGUAGE is one of "
                             f"{', '.join(RECIPIENT_LANGUAGES)} (default: --language)")
    invite.add_argument("--language", choices=PAGE_LANGUAGES, default="fi",
                        help="The page's language until the family picks another")
    invite.add_argument("--days", type=int, default=DAYS, help="How many days the link works")
    invite.add_argument("--seats", type=int, default=1, help="How many Households the link signs "
                        "up, each its own (default: 1); a link with more than one carries no "
                        "--recipient")
    invite.add_argument("--public", action="store_true", help="The public Invite Link anyone may "
                        "have (#1176): the open one, or a new one when none is. It never expires "
                        "on its own and signs up Households until HOSTED_CAP are hosted")
    invite.add_argument("--url", default=None, help="The address the link starts with "
                        "(default: https://$GATEWAY_HOST)")
    invite.add_argument("--note", default="", help="The maintainers' own note, such as whose "
                        "the link is: signup status shows it beside the Household, the family's "
                        "page never")
    invite.set_defaults(func=cmd_invite)

    from .status import cmd_health, cmd_status
    status = steps.add_parser("status", help="List every Hosted Household with its last run "
                              "and doctor's statuses, and nothing of its messages")
    status.add_argument("--cap", type=int, default=None, help="The sign-up's cap, which the "
                        f"summary counts the Households of (default: HOSTED_CAP, else {CAP}); "
                        "sudo admin households gives the sign-up service's")
    status.add_argument("--evening", type=date.fromisoformat, default=None, metavar="YYYY-MM-DD",
                        help="Also print one line per Household, for a script, on how its evening "
                        "run of this day ended (sudo admin check --mail logs them)")
    status.set_defaults(func=cmd_status)

    health = steps.add_parser("health", help="Print this user's Household's last run and "
                              "doctor's statuses as one line of JSON (signup status runs it)")
    health.set_defaults(func=cmd_health)

    remove = steps.add_parser("remove", help="Remove a Hosted Household: its jobs, its Gateway "
                              "Key, its user and its home (sudo admin remove runs it, with "
                              "Bifrost's admin login on its stdin)")
    remove.add_argument("label", help="The Household's user, ph-XXXXXXXX")
    remove.set_defaults(func=cmd_remove)

    household = steps.add_parser("household", help="Make this user's Hosted Household from the "
                                 "answers on stdin (the sign-up service runs it)")
    from .household import cmd_household
    household.set_defaults(func=cmd_household)

    encrypt = steps.add_parser("encrypt-secrets", help="Encrypt this Hosted Household's plain "
                               "secrets through the server's decrypt service and remove the plain "
                               "files (sudo admin secrets encrypt runs it as each Household)")
    encrypt.set_defaults(func=cmd_encrypt_secrets)

    demo = steps.add_parser("demo", help="Make the Demo Household, with made-up data and no Source, "
                            "for the hosted Agent Connector's reviewers (sudo admin demo runs it)")
    demo.set_defaults(func=cmd_demo)

    from . import edit, replace
    edit.register(steps)
    replace.register(steps)


def cmd_encrypt_secrets(args: argparse.Namespace) -> int:
    """ADR 0061, #1230 and #1231: the one-off migration of one Household, run as its own user
    because the decrypt service encrypts only for its caller's Household. It encrypts the plain
    secrets, then moves the Wilma sign-in from the wilma CLI's config, with its password, into the
    config and the encrypted secrets, and scrubs the CLI's sessions of the password's hash. Prints
    counts, never a secret, a secret's name or a hash."""
    from .. import wilma_hosted
    from ..system import secrets
    try:
        done, already = secrets.encrypt_plain()
    except secrets.SecretsError as e:
        print(f"❌ {e}. The secrets not yet encrypted are still plain files; run it again once "
              "the service answers.", file=sys.stderr)
        return 1
    print(f"encrypted {done}, already encrypted {already}", end="")
    config = Path(os.path.expanduser(getattr(args, "config", None) or "~/.family/config.yaml"))
    try:
        moved, moved_before = wilma_hosted.migrate(config) if config.is_file() else (0, 0)
    except secrets.SecretsError as e:
        print(f"\n❌ The Wilma sign-in wasn't moved: {e}. It is still in the wilma CLI's config; "
              "run it again once the service answers.", file=sys.stderr)
        return 1
    except (OSError, ValueError, yaml.YAMLError) as e:  # the config's, never a secret
        print(f"\n❌ The Wilma sign-in wasn't moved: {str(e)[:300]}", file=sys.stderr)
        return 1
    print(f"; Wilma sign-ins moved {moved}, already moved {moved_before}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    from .demo import make
    from .host_linux import LinuxHost
    # No Gateway Key is minted: the gateway's admin login isn't needed.
    return make(store(), LinuxHost("", ""))


def store() -> Store:
    return Store(Path(os.path.expanduser(os.environ.get("SIGNUP_STORE") or "~/signup")))


def cmd_invite(args: argparse.Namespace) -> int:
    if args.public:
        return _public(args)
    recipients = []
    for given in args.recipient:
        address, _, language = given.rpartition(":") if ":" in given else (given, "", "")
        language = language or args.language
        if language not in RECIPIENT_LANGUAGES or "@" not in address:
            print(f"❌ Not a Recipient: {given}. Give it as ADDRESS or ADDRESS:LANGUAGE, with "
                  f"LANGUAGE one of {', '.join(RECIPIENT_LANGUAGES)}.", file=sys.stderr)
            return 2
        recipients.append(Recipient(address, language))
    base = _base(args)
    if base is None:
        return 2
    if args.days < 1:
        print("❌ --days is at least 1.", file=sys.stderr)
        return 2
    try:
        invite = store().mint(recipients, args.language, datetime.now(timezone.utc), args.days,
                              args.note, args.seats)
    except ValueError as e:
        print(f"❌ {e} Nothing was minted.", file=sys.stderr)
        return 2
    from .server import PREFIX
    print(f"{base.rstrip('/')}{PREFIX}{invite.code}")
    works = "once" if invite.seats == 1 else f"for {invite.seats} Households"
    print(f"It works {works}, until {invite.expires:%Y-%m-%d %H:%M} UTC.", file=sys.stderr)
    return 0


def _public(args: argparse.Namespace) -> int:
    """`signup invite --public`: the public link, the same one each time while it's open."""
    if args.recipient or args.seats != 1 or args.days != DAYS:
        print("❌ The public link takes no --recipient, --seats or --days: it carries no Recipients "
              "and never expires on its own, and HOSTED_CAP is its only stop. Nothing was minted.",
              file=sys.stderr)
        return 2
    base = _base(args)
    if base is None:
        return 2
    invite, minted = store().public(datetime.now(timezone.utc), args.language, args.note)
    from .server import PREFIX
    print(f"{base.rstrip('/')}{PREFIX}{invite.code}")
    print(("Minted the public link" if minted else "The public link is open already")
          + ": it signs up Households until the sign-up service's cap (HOSTED_CAP) are hosted, "
          f"{invite.used} so far through it.", file=sys.stderr)
    return 0


def _base(args: argparse.Namespace) -> str | None:
    """The address a link starts with: --url, or https://$GATEWAY_HOST."""
    host = os.environ.get("GATEWAY_HOST")
    base = args.url or (f"https://{host}" if host else None)
    if base is None:
        print("❌ Give the address the link starts with: --url, or GATEWAY_HOST.", file=sys.stderr)
    return base


def cmd_remove(args: argparse.Namespace) -> int:
    from .host import HostError
    from .host_linux import LinuxHost
    from .remove import remove
    try:
        host = LinuxHost.from_stdin(sys.stdin)
    except HostError as e:
        print(f"❌ {e}. Nothing was removed.", file=sys.stderr)
        return 1
    return remove(args.label, store(), host)


def _signin_page(host: HouseholdHost) -> SigninPage | None:
    """The page that replaces a Source sign-in (ADR 0067), or None without the key its mails go
    through the Brief relay under, which leaves the sign-up served all the same."""
    from ..email_code import RELAY_MAIL, RelayMail
    from .signin import Households, SigninPage
    # Out of the environment, which every program the service starts would otherwise get.
    key = os.environ.pop("AGENTS_MAIL_KEY", "")
    if not key:
        log.error("AGENTS_MAIL_KEY isn't set (gateway-setup.sh writes it), so the page that "
                  "replaces a sign-in isn't served")
        return None
    return SigninPage(Households(store(), host), host, RelayMail(RELAY_MAIL, key))


def cmd_serve(args: argparse.Namespace) -> int:
    from .host import HostError
    from .host_linux import LinuxHost
    from .server import Service, SignupServer
    try:
        host = LinuxHost.from_env()
        cap = setting(os.environ, "HOSTED_CAP", CAP)
    except (HostError, ValueError) as e:
        log.error("%s", e)
        return 78
    # The shared copy's wilma CLI, which gateway-setup.sh installed, checks each family's sign-in;
    # the service can't install one in a copy root owns.
    if not setup_wilma.installed():
        log.error("The shared program has no wilma CLI, so no sign-in can be checked: run "
                  "gateway-setup.sh with PARENT_RECAP_RELEASE again")
        return 1
    server = SignupServer(Service(store(), host, cap=cap), args.port, signin=_signin_page(host))
    log.info("The sign-up page is served on %s, for up to %d Households", server.url, cap)
    server.serve_forever()
    return 0

"""The Agent Relay's switch in `manage` (ADR 0062, #1265): `parent-recap setup relay on|off|status`.

Off by default on every install and update: nothing but `on` installs the relay's login item, and
that login item is the switch's whole state. There is no config key, so the config and the login
item can't disagree. install.sh reads the same login item to keep `cryptography` in a new venv
(relay_packages.py).

`on` first only shows the notice, in the parent's language (NOTICE): what the gateway can see
(that an agent connected, when, how much) and that it can't read or keep the content, and that
turning the relay on accepts Let's Encrypt's Subscriber Agreement on the family's behalf, with
the link. Nothing is changed until it runs again with `--agreed`, the parent's yes. Then it:
1. gets a send-only Gateway Key when the Household has none (send_key.py, ADR 0033);
2. installs `cryptography` when it's missing (relay_packages.py);
3. releases any address an earlier time on left at the gateway, so the address is new and no
   agent connected before can reach it, and removes that address's certificate;
4. installs the resident process's login item, which starts it now (relay_process.py), and waits
   while it connects, gets its address and gets its certificate;
5. says the address to add to the agent.

`off` removes the login item, which stops the process and closes its connection, then asks the
gateway to revoke the Household's grants and release its address (agent_relay.release), and then
removes that address's certificate. A gateway that can't be reached leaves the relay off and the
connection closed, but the grants and the address stand until `off` runs again; uninstall does
what `off` does (uninstall.py).

Mac only, as the resident process is. Each command prints one line of JSON (setup_report.py).
"""
from __future__ import annotations

import argparse
import asyncio
import time
from pathlib import Path
from typing import Any

from . import agent_relay, gateway, relay_certificate, relay_link, relay_packages, relay_process, send_key
from .config import Config
from .setup_report import outcome, program, report
from .system import jobs, profile

TERMS = "https://letsencrypt.org/repository/"  # lists the current Subscriber Agreement first
WAIT = 180.0  # for the address and the certificate, after the login item is installed
POLL = 1.0
# The files of an address's certificate, which go with the address; the ACME account key stays.
CERTIFICATE_FILES = (relay_certificate.KEY, relay_certificate.CERTIFICATE, relay_certificate.STATUS)

NOTICE = {
    "en": (
        "Turning on the Agent Relay lets a cloud agent, such as ChatGPT or Muse, ask Parent Recap on "
        "this Mac about your Household. This Mac then keeps a connection to Parent Recap's gateway "
        "and gets its own address, which you add to your agent. The gateway sees only that an agent "
        "connected, when, and how much data passed. It can't read your agent's questions or this "
        "Mac's answers, which are encrypted between the two, and it keeps none of them. Your agent "
        "gets answers only while this Mac is on, awake and online.\n\n"
        "To encrypt them, this Mac gets its own certificate from Let's Encrypt. Turning the relay on "
        "accepts Let's Encrypt's Subscriber Agreement on your family's behalf: {terms}\n\n"
        "Parent Recap also installs the package it needs for the certificate, and a login item that "
        "keeps the connection. If your Household has no Gateway Key yet, it asks the gateway for one "
        "that can only send the Brief, and your Recipients get an email to confirm their address. "
        "You can turn the relay off at any time, which disconnects every agent."),
    "fi": (
        "Kun avustajan välitys on päällä, pilvessä toimiva tekoälyavustaja, kuten ChatGPT tai Muse, "
        "voi kysyä tämän Macin Parent Recapilta perheesi asioista. Mac pitää silloin yhteyden Parent "
        "Recapin gatewayhin ja saa oman osoitteen, jonka lisäät avustajaasi. Gateway näkee vain, että "
        "avustaja otti yhteyden, milloin ja kuinka paljon dataa kulki. Se ei pysty lukemaan "
        "avustajan kysymyksiä eikä tämän Macin vastauksia, jotka salataan niiden välillä, eikä se "
        "tallenna niistä mitään. Avustaja saa vastauksia vain, kun tämä Mac on päällä, hereillä ja "
        "verkossa.\n\n"
        "Salausta varten tämä Mac hakee oman varmenteen Let's Encryptiltä. Kun otat välityksen "
        "käyttöön, hyväksyt perheesi puolesta Let's Encryptin tilaajasopimuksen (Subscriber "
        "Agreement): {terms}\n\n"
        "Parent Recap asentaa myös varmenteeseen tarvittavan paketin sekä kirjautumiskohteen, joka "
        "pitää yhteyden auki. Jos perheelläsi ei vielä ole gateway-avainta, se pyytää gatewaylta "
        "avaimen, jolla voi vain lähettää koosteen, ja vastaanottajat saavat sähköpostin osoitteensa "
        "vahvistamiseksi. Voit poistaa välityksen käytöstä milloin tahansa, jolloin kaikki avustajat "
        "katkaistaan."),
    "zh": (
        "打开助手中转后，ChatGPT、Muse 这类云端 AI 助手就能向这台 Mac 上的 Parent Recap 询问你家的"
        "情况。打开后，这台 Mac 会和 Parent Recap 的网关保持一条连接，并得到一个自己的地址，你把它"
        "添加到 AI 助手里。网关只能看到有助手连接了、什么时候连接、传了多少数据。它看不到助手的提问"
        "和这台 Mac 的回答，两者之间是加密的，它也不保存任何内容。只有这台 Mac 开着、没有睡眠并且"
        "联网时，助手才能得到回答。\n\n"
        "为了加密，这台 Mac 会从 Let's Encrypt 获取自己的证书。打开助手中转，就代表你家同意 "
        "Let's Encrypt 的订户协议（Subscriber Agreement）：{terms}\n\n"
        "Parent Recap 还会安装获取证书所需的软件包，以及一个保持连接的登录项。如果你家还没有网关"
        "密钥，它会向网关申请一个只能用来发送日报的密钥，收件人会收到一封确认地址的邮件。你随时可以"
        "关闭助手中转，关闭后所有助手都会断开。"),
}


def notice(language: str) -> tuple[str, str]:
    """The notice in `language`, or in English where the program has no text in it, and the
    language it is in."""
    shown = language if language in NOTICE else "en"
    return NOTICE[shown].format(terms=TERMS), shown


def parents_language(cfg: Config) -> str:
    """The first Recipient's language, the parent who set Parent Recap up."""
    return cfg.language_of(cfg.email.to[0]) if cfg.email.to else cfg.summary_language


def is_on() -> bool:
    return relay_packages.wanted()


def held(where: Path | None = None) -> bool:
    """Whether the gateway may still hold an address for this Household: the relay is on, or an
    address's certificate is still here, as after an `off` that couldn't reach the gateway."""
    return is_on() or ((where or relay_certificate.folder()) / relay_certificate.STATUS).exists()


def address(host: str) -> str:
    return f"https://{host}/mcp"


def release(cfg: Config) -> None:
    """Asks the gateway to revoke the Household's grants and release its address, then removes the
    address's certificate. Raises agent_relay.RelayError when the gateway can't be reached or
    couldn't yet; nothing to release (no Gateway Key, a gateway that isn't https) is no error."""
    url = cfg.llm.gateway_url
    try:
        key = gateway.key()
    except gateway.NoKey:
        key = None
    if key and relay_process.secure_enough(url):
        asyncio.run(agent_relay.release(url, key))
    _forget()


def _forget(where: Path | None = None) -> None:
    folder = where or relay_certificate.folder()
    for name in (*CERTIFICATE_FILES, relay_link.FILE):  # the connection's state goes with its address
        (folder / name).unlink(missing_ok=True)


# ── on, off, status

def turn_on(cfg: Config, wait: float | None = None) -> dict[str, Any]:
    """Turns the relay on, as the module says; the outcome to print."""
    if profile.current().system != "macos":
        return outcome("mac-only", "The Agent Relay works only on a Mac for now.")
    if cfg.hosted or not relay_process.secure_enough(cfg.llm.gateway_url):
        return outcome("not-offered", "The Agent Relay is for a Household whose Parent Recap runs on its "
                       "own Mac and uses Parent Recap's gateway at an https address.")
    keyed = _key(cfg)
    confirmation = {} if keyed is None else {
        "recipients": keyed.recipients, "unconfirmed": keyed.unconfirmed,
        **({"key_requested": True} if keyed.requested else {})}
    if keyed is not None and keyed.result == send_key.NO_KEY and not send_key.may_request(cfg):
        return outcome("no-key", "The gateway writes this Household's Brief, so its Gateway Key comes "
                       f"from the Parent Recap team: store it with {program()} setup gateway, then "
                       "run this again.", **confirmation)
    if keyed is not None and keyed.result in (send_key.NO_KEY, send_key.FAILED):
        return outcome(keyed.result, f"{keyed.error} Nothing was turned on; run this again later.",
                       **confirmation)
    if not relay_packages.installed():
        failed = relay_packages.install()
        if failed:
            return outcome("packages-failed", "Parent Recap couldn't install the package the relay needs "
                           f"for its certificate. Nothing was turned on. Run {program()} update, then "
                           "this again.", error=failed, **confirmation)
    if not is_on():
        try:
            release(cfg)  # a new address, which no agent connected before knows
        except agent_relay.RelayRefused:
            return outcome("key-refused", "The gateway doesn't take this Household's Gateway Key. Run "
                           f"{program()} doctor and do what its gateway line says.", **confirmation)
        except agent_relay.RelayError as e:
            return outcome("unreachable", "The gateway can't be reached, so nothing was turned on. Check "
                           "that the Mac is online, then run this again.", error=str(e), **confirmation)
        try:
            relay_process.install(cfg)
        except RuntimeError as e:
            return outcome("mac-only", str(e))
    return _reached(cfg, WAIT if wait is None else wait, confirmation)


def _key(cfg: Config) -> send_key.Status | None:
    """The Household's Gateway Key, which opens the relay's connection: a send-only one asked for
    when there is none (ADR 0033), and the Recipients bound to it as doctor binds them. A key the
    Household's Recipients don't confirm (one from the Parent Recap team, or one kept while the
    Brief goes from the Household's own Gmail) is left as it is: None."""
    try:
        gateway.key()
    except gateway.NoKey:
        return send_key.ensure(cfg)
    return send_key.ensure(cfg) if send_key.confirms(cfg) else None


def _reached(cfg: Config, wait: float, extra: dict[str, Any]) -> dict[str, Any]:
    """The outcome once the resident process has its address and certificate, or `wait` is up."""
    end = time.monotonic() + wait
    while True:
        status = relay_certificate.read_status()
        if status.host and (status.expires or status.kind):
            break
        if time.monotonic() >= end:
            return outcome("connecting", "The relay is on, but this Mac hasn't got its address yet. Run "
                           f"{program()} setup relay status in a few minutes. If it still has none, the "
                           f"last lines of {_log(cfg)} say why.", **extra)
        time.sleep(POLL)
    where = address(status.host)
    if status.expires is None:
        return outcome("certificate-waiting", "The relay is on and connected, but Let's Encrypt hasn't "
                       f"given this Mac its certificate yet ({status.error}). The Mac tries again by "
                       f"itself; {program()} setup relay status says once it has one. Until then agents "
                       "can't connect to the address.", address=where, kind=status.kind, **extra)
    hint = ("Add the address to the agent as a custom connector (in ChatGPT and Muse, a custom MCP "
            "connector). The agent then asks for one of the Household's Recipient addresses and the "
            "6-digit code mailed to it.")
    if extra.get("unconfirmed"):
        hint += (" The code goes only to a Recipient who confirmed their address: those in "
                 "`unconfirmed` press the link in the email from brief@parentrecap.com first.")
    return outcome("on", hint, address=where, certificate_expires=status.expires.isoformat(), **extra)


def _log(cfg: Config) -> Path:
    return cfg.archive.resolved_dir() / "logs" / f"{jobs.RELAY}-stderr.log"


def turn_off(cfg: Config) -> dict[str, Any]:
    """Turns the relay off, as the module says; the outcome to print."""
    was_on = is_on()
    if was_on:
        jobs.remove_relay()  # stops the process, which closes its connection
    if not was_on and not held():
        return outcome("off")
    try:
        release(cfg)
    except agent_relay.RelayError as e:
        return outcome("release-failed", "The relay is off and this Mac's connection is closed, but the "
                       "gateway couldn't be asked to disconnect the agents and release the address. "
                       f"Check that the Mac is online, then run {program()} setup relay off again.",
                       error=str(e))
    return outcome("off")


def state(cfg: Config) -> dict[str, Any]:
    """Whether the relay is on, and its address and certificate as this Mac last kept them."""
    if not is_on():
        return outcome("off")
    status = relay_certificate.read_status()
    return outcome("on", address=address(status.host) if status.host else None,
                   certificate_expires=status.expires.isoformat() if status.expires else None,
                   **({"error": status.error, "kind": status.kind} if status.error else {}))


# ── The command

def register(steps: Any) -> None:
    p = steps.add_parser("relay", help="Turn the Agent Relay on or off, or say whether it's on (Mac only, "
                         "ADR 0062): `on` shows the notice, and with --agreed turns it on")
    p.add_argument("action", choices=["on", "off", "status"])
    p.add_argument("--agreed", action="store_true",
                   help="The parent read the notice and agreed: turn it on")
    p.add_argument("--language", default=None,
                   help="The notice's language (default: the first Recipient's)")
    p.set_defaults(func=cmd_relay)


def cmd_relay(args: argparse.Namespace) -> int:
    try:
        cfg = Config.load(args.config)
    except Exception:
        return report("bad-config", f"The config can't be read. Run {program()} doctor, fix what it "
                      "names, then run this again.")
    if args.action == "status":
        return _print(state(cfg))
    if args.action == "off":
        return _print(turn_off(cfg))
    if not args.agreed:
        text, language = notice(args.language or parents_language(cfg))
        return report("notice", "Show the parent this notice as it is, in their language, with the link. "
                      "Turn the relay on only once they agree: run this again with --agreed.",
                      notice=text, language=language, terms=TERMS, on=is_on())
    return _print(turn_on(cfg))


def _print(done: dict[str, Any]) -> int:
    return report(done.pop("result"), done.pop("next", None), **done)

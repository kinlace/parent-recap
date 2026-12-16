"""The Agent Relay's SNI forwarding (ops/gateway/agent_relay.py, ADR 0062, #1260), driven end to end
on real sockets: a test computer opens its outbound connection with the Mac's side
(family_brief/agent_relay.py) under its Gateway Key, which a fake Bifrost admin API checks; it
gets its relay hostname, and serves TLS for that name with its own certificate. An agent then
opens a TLS connection to that name at the gateway's SNI listener and must see the test
computer's certificate and answer: the gateway forwards encrypted bytes and holds no certificate.

Also: a wrong or revoked key is refused, the hostname is stable across reconnects and restarts, a
name with no computer fails and nothing is answered or stored, a newer connection with the same
key replaces the older one, and the log has only times and byte counts per Household.

And for its sign-in (#1262): the computer is sent the gateway's public key and its own Household's
grants as they stand, at once when it connects and again whenever they change, so a revoked grant
reaches it in moments; and the agents service, alone, can ask which key a connected hostname is."""
from __future__ import annotations

import asyncio
import contextlib
import datetime
import importlib.util
import json
import logging
import ssl
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from family_brief import agent_relay as mac
from test_brief_relay import br  # noqa: F401 - loads ops/gateway/brief_relay.py, which the relay imports

SOURCE = Path(__file__).resolve().parents[3] / "ops" / "gateway" / "agent_relay.py"
_spec = importlib.util.spec_from_file_location("agent_relay", SOURCE)
gw = sys.modules["agent_relay"] = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gw)

KEY = "sk-bf-relay-household-one"
OTHER_KEY = "sk-bf-relay-household-two"
DOMAIN = "relay.example"
QUESTION = b"GET /mcp HTTP/1.1\r\nHost: x\r\n\r\nwhat do the kids need tomorrow"
ANSWER = b"HTTP/1.1 200 OK\r\nContent-Length: 18\r\n\r\ngym clothes for Leo"


class FakeKeys:
    """Bifrost's virtual-key list, as brief_relay.Bifrost reads it through its admin API."""

    def __init__(self) -> None:
        self.keys = [{"id": "id-1", "name": "household-1", "value": KEY, "is_active": True},
                     {"id": "id-2", "name": "household-2", "value": OTHER_KEY, "is_active": True}]

    def __call__(self, path: str, body: dict | None = None) -> dict:
        return {"virtual_keys": self.keys, "total_count": len(self.keys)}

    def revoke(self, value: str) -> None:
        for k in self.keys:
            if k["value"] == value:
                k["is_active"] = False


def certificate(host: str, tmp_path: Path) -> tuple[ssl.SSLContext, bytes, ssl.SSLContext]:
    """A self-signed certificate for `host`, as the test computer's own: its server context, the
    certificate's DER, and a client context that trusts only it."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM)
    cert_file, key_file = tmp_path / f"{host}.pem", tmp_path / f"{host}.key"
    cert_file.write_bytes(pem)
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert_file, key_file)
    client = ssl.create_default_context(cadata=pem.decode())
    return server, cert.public_bytes(serialization.Encoding.DER), client


class Computer:
    """A test computer: its outbound connection to the gateway, and a TLS server for its relay
    hostname, with its own certificate, that answers ANSWER (or `answer`) to whatever it reads."""

    def __init__(self, connection: Any, tmp_path: Path, answer: bytes = ANSWER) -> None:
        self.connection = connection
        self.host = connection.host
        self.answer = answer
        self.heard: list[bytes] = []
        self.server_ctx, self.der, self.client_ctx = certificate(self.host, tmp_path)

    async def start(self) -> None:
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0, ssl=self.server_ctx)
        port = self.server.sockets[0].getsockname()[1]
        self.task = asyncio.create_task(self.connection.serve(("127.0.0.1", port)))

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.heard.append(await reader.read(65536))
        writer.write(self.answer)
        await writer.drain()
        writer.close()

    async def stop(self) -> None:
        self.connection.close()
        await asyncio.wait_for(self.task, 5)
        self.server.close()


async def gateway(tmp_path: Path, keys: FakeKeys, **kw: Any) -> Any:
    relay = gw.AgentRelay(br.Bifrost("http://bifrost", "u", "p", fetch=keys), tmp_path / "state",
                          DOMAIN, **kw)
    await relay.start(("127.0.0.1", 0), ("127.0.0.1", 0))
    return relay


async def connect(relay: Any, key: str = KEY) -> Any:
    host, port = relay.connect_address
    return await mac.open_connection(f"http://{host}:{port}", key)


async def ask(relay: Any, host: str, client_ctx: ssl.SSLContext,
              question: bytes = QUESTION) -> tuple[bytes, bytes]:
    """An agent's TLS connection to `host` at the gateway's SNI listener: the certificate it was
    shown (DER) and the answer."""
    sni_host, sni_port = relay.sni_address
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(sni_host, sni_port, ssl=client_ctx, server_hostname=host), 5)
    shown = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    writer.write(question)
    await writer.drain()
    answer = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    return shown, answer


def run(scenario: Callable[[], Awaitable[None]]) -> None:
    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_a_valid_key_gets_a_random_relay_hostname_and_the_agent_reaches_the_computer(tmp_path):
    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        computer = Computer(await connect(relay), tmp_path)
        await computer.start()

        shown, answer = await ask(relay, computer.host, computer.client_ctx)

        assert computer.host.endswith("." + DOMAIN)
        assert len(computer.host.split(".")[0]) >= 10 and computer.host.count(".") == 2
        assert shown == computer.der  # the computer's own certificate: TLS ends there
        assert answer == ANSWER and computer.heard == [QUESTION]
        await computer.stop()
        await relay.stop()

    run(scenario)


def test_the_gateway_holds_no_certificate_for_relay_names():
    assert not hasattr(gw.AgentRelay, "ssl_context")
    source = SOURCE.read_text()
    assert "load_cert_chain" not in source and "wrap_socket" not in source


def test_a_wrong_or_revoked_key_is_refused(tmp_path):
    async def scenario() -> None:
        keys = FakeKeys()
        relay = await gateway(tmp_path, keys)
        with pytest.raises(mac.RelayRefused):
            await connect(relay, "sk-bf-not-a-key")
        keys.revoke(KEY)
        with pytest.raises(mac.RelayRefused):
            await connect(relay, KEY)
        await relay.stop()

    run(scenario)


def test_a_key_revoked_while_connected_closes_the_connection(tmp_path):
    async def scenario() -> None:
        keys = FakeKeys()
        relay = await gateway(tmp_path, keys, recheck_every=0.1)
        computer = Computer(await connect(relay), tmp_path)
        await computer.start()
        keys.revoke(KEY)

        await asyncio.wait_for(computer.task, 5)  # serve() returns once the gateway closed it
        with pytest.raises((ssl.SSLError, ConnectionError, OSError, asyncio.IncompleteReadError)):
            await ask(relay, computer.host, computer.client_ctx)
        await relay.stop()

    run(scenario)


def test_the_hostname_is_stable_across_reconnects_and_restarts_and_differs_per_household(tmp_path):
    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        first = await connect(relay)
        first.close()
        again = await connect(relay)
        other = await connect(relay, OTHER_KEY)
        await relay.stop()
        restarted = await gateway(tmp_path, FakeKeys())
        after_restart = await connect(restarted)

        assert first.host == again.host == after_restart.host
        assert other.host != first.host
        for c in (again, other, after_restart):
            c.close()
        await restarted.stop()

    run(scenario)


def test_a_hostname_with_no_connected_computer_fails_and_nothing_is_stored(tmp_path):
    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        computer = Computer(await connect(relay), tmp_path)
        await computer.start()
        await ask(relay, computer.host, computer.client_ctx)
        await computer.stop()
        await asyncio.sleep(0.1)

        # Trusting any certificate, so only the gateway closing the connection fails it.
        anything = ssl.create_default_context()
        anything.check_hostname, anything.verify_mode = False, ssl.CERT_NONE
        for host in (computer.host, "nobody00000." + DOMAIN, "gateway.example"):
            with pytest.raises((ConnectionError, ssl.SSLEOFError, asyncio.IncompleteReadError)):
                await ask(relay, host, anything)
        await relay.stop()

        kept = {p.name: p.read_text() for p in (tmp_path / "state").rglob("*") if p.is_file()}
        assert sorted(kept) == ["relay-connections.json", "relay-hosts.json"]
        assert json.loads(kept["relay-hosts.json"]) == {"id-1": computer.host.split(".")[0]}
        # For `admin relay` (#1266): the key's name, and times only.
        [record] = json.loads(kept["relay-connections.json"]).values()
        assert sorted(record) == ["connected", "last_connected", "last_disconnected", "name"]
        assert record["name"] == "household-1" and record["connected"] is False

    run(scenario)


def test_a_newer_connection_with_the_same_key_replaces_the_older_one(tmp_path):
    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        (tmp_path / "older").mkdir()
        (tmp_path / "newer").mkdir()
        older = Computer(await connect(relay), tmp_path / "older", answer=b"older")
        await older.start()
        newer = Computer(await connect(relay), tmp_path / "newer", answer=b"newer")
        await newer.start()

        await asyncio.wait_for(older.task, 5)  # the older one was closed
        shown, answer = await ask(relay, newer.host, newer.client_ctx)

        assert newer.host == older.host
        assert shown == newer.der and answer == b"newer" and older.heard == []
        await newer.stop()
        await relay.stop()

    run(scenario)


def test_many_streams_pass_at_once_and_large_answers_arrive_whole(tmp_path):
    big = b"HTTP/1.1 200 OK\r\n\r\n" + bytes(range(256)) * 2000

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        computer = Computer(await connect(relay), tmp_path, answer=big)
        await computer.start()

        answers = await asyncio.gather(*(ask(relay, computer.host, computer.client_ctx)
                                         for _ in range(8)))

        assert [a for _, a in answers] == [big] * 8
        await computer.stop()
        await relay.stop()

    run(scenario)


def test_only_times_and_byte_counts_are_logged_per_household(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        computer = Computer(await connect(relay), tmp_path)
        await computer.start()
        await ask(relay, computer.host, computer.client_ctx)
        await computer.stop()
        await asyncio.sleep(0.1)
        await relay.stop()

    run(scenario)
    lines = [r.getMessage() for r in caplog.records if r.name == "agent-relay"]
    assert any("household-1" in line and "connected" in line for line in lines)
    stream, = [line for line in lines if "stream" in line]
    assert "household-1" in stream and "seconds=" in stream
    assert f"bytes_in={len(QUESTION)}" not in stream  # TLS bytes, not the plain request
    assert "bytes_in=" in stream and "bytes_out=" in stream
    text = caplog.text
    for secret in (b"kids need tomorrow", b"gym clothes", KEY.encode()):
        assert secret.decode() not in text


# ── The gateway's key and the Household's grants, pushed to its computer (#1262)

TOKEN_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMlgmC+GM8Ibijhy11C2GbmAI1+XZ2fafcGMDPOHEDWw"
AGENTS_KEY = "agents-key-0123456789abcdef"


class FakeGrants:
    """The agents service's GET /v1/relay/grants: the gateway's public key, and each relay
    Household's grants that stand, by hostname."""

    def __init__(self) -> None:
        self.households: dict[str, dict[str, Any]] = {}
        self.down = False

    def __call__(self) -> dict[str, Any]:
        if self.down:
            raise OSError("the agents service isn't answering")
        return {"key": TOKEN_KEY, "households": json.loads(json.dumps(self.households))}


async def until(condition: Callable[[], bool], seconds: float = 5) -> None:
    for _ in range(int(seconds / 0.02)):
        if condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("never happened")


def test_the_computer_gets_the_gateways_key_and_its_own_grants_at_once_and_each_change(tmp_path):
    async def scenario() -> None:
        feed = FakeGrants()
        relay = await gateway(tmp_path, FakeKeys(), grants=feed, grants_every=0.05)
        mine = await connect(relay)
        other = await connect(relay, OTHER_KEY)
        feed.households = {mine.host: {"serial": 2, "grants": ["g-1", "g-2"]},
                           other.host: {"serial": 1, "grants": ["g-9"]}}
        tasks = [asyncio.create_task(c.serve(("127.0.0.1", 9))) for c in (mine, other)]

        await until(lambda: mine.access.grants == {"g-1", "g-2"})
        assert mine.access.key == TOKEN_KEY and mine.access.serial == 2
        assert mine.access.audience == f"https://{mine.host}/mcp"
        await until(lambda: other.access.grants == {"g-9"})

        feed.households[mine.host] = {"serial": 2, "grants": ["g-2"]}  # g-1 revoked
        await until(lambda: mine.access.grants == {"g-2"})
        assert other.access.grants == {"g-9"}

        # A computer that connects again gets them before anything else.
        mine.close()
        again = await connect(relay)
        task = asyncio.create_task(again.serve(("127.0.0.1", 9)))
        await until(lambda: again.access.grants == {"g-2"}, seconds=1)
        for c in (again, other):
            c.close()
        await asyncio.gather(*tasks, task)
        await relay.stop()

    run(scenario)


def test_a_household_with_no_grant_gets_an_empty_list_and_an_unanswered_feed_keeps_the_last(tmp_path):
    async def scenario() -> None:
        feed = FakeGrants()
        relay = await gateway(tmp_path, FakeKeys(), grants=feed, grants_every=0.05)
        c = await connect(relay)
        task = asyncio.create_task(c.serve(("127.0.0.1", 9)))
        await until(lambda: c.access.ready)
        assert c.access.grants == set() and c.access.serial == 0

        feed.households = {c.host: {"serial": 1, "grants": ["g-1"]}}
        await until(lambda: c.access.grants == {"g-1"})
        feed.down = True
        await asyncio.sleep(0.2)
        assert c.access.grants == {"g-1"}
        c.close()
        await task
        await relay.stop()

    run(scenario)


def test_without_the_feed_the_computer_gets_no_key_and_takes_no_token(tmp_path):
    async def scenario() -> None:
        feed = FakeGrants()
        feed.down = True
        relay = await gateway(tmp_path, FakeKeys(), grants=feed, grants_every=0.05)
        c = await connect(relay)
        task = asyncio.create_task(c.serve(("127.0.0.1", 9)))
        await asyncio.sleep(0.2)
        assert not c.access.ready
        c.close()
        await task
        await relay.stop()

    run(scenario)


async def lookup(relay: Any, host: str, key: str | None = AGENTS_KEY) -> tuple[str, dict[str, Any]]:
    address, port = relay.connect_address
    reader, writer = await asyncio.open_connection(address, port)
    writer.write((f"GET /v1/relay/household?host={host} HTTP/1.1\r\nHost: x\r\n"
                  + (f"x-agents-key: {key}\r\n" if key is not None else "") + "\r\n").encode())
    await writer.drain()
    answer = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    head, _, body = answer.partition(b"\r\n\r\n")
    return head.split(b" ")[1].decode(), json.loads(body or b"{}")


def test_the_agents_service_alone_learns_which_key_a_connected_hostname_is(tmp_path):
    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys(), agents_key=AGENTS_KEY)
        c = await connect(relay)

        assert await lookup(relay, c.host) == ("200", {"key_id": "id-1", "name": "household-1"})
        assert (await lookup(relay, c.host.upper()))[0] == "200"
        assert (await lookup(relay, c.host, key=None))[0] == "401"
        assert (await lookup(relay, c.host, key="wrong"))[0] == "401"
        assert (await lookup(relay, "nobody00000." + DOMAIN))[0] == "404"
        c.close()
        await asyncio.sleep(0.1)
        assert (await lookup(relay, c.host))[0] == "404"  # only while its computer is connected
        await relay.stop()
        without = await gateway(tmp_path, FakeKeys())
        assert (await lookup(without, c.host))[0] == "404"
        await without.stop()

    run(scenario)


# ── Turning the relay off (#1265)

class FakeRevoke:
    """The agents service's POST /v1/relay/revoke: each hostname whose grants it revoked."""

    def __init__(self) -> None:
        self.hosts: list[str] = []
        self.down = False

    def __call__(self, host: str) -> None:
        if self.down:
            raise OSError("the agents service isn't answering")
        self.hosts.append(host)


def url_of(relay: Any) -> str:
    return "http://%s:%d" % relay.connect_address


def test_turning_off_closes_the_connection_revokes_the_grants_and_releases_the_address(tmp_path):
    async def scenario() -> None:
        revoke = FakeRevoke()
        relay = await gateway(tmp_path, FakeKeys(), revoke=revoke)
        mine, other = await connect(relay), await connect(relay, OTHER_KEY)

        await mac.release(url_of(relay), KEY)

        assert revoke.hosts == [mine.host]
        await until(lambda: mine.host not in relay.by_host)
        assert await asyncio.wait_for(mine.reader.read(), 5) == b""  # its connection closed
        assert other.host in relay.by_host  # another Household's is left alone
        again = await connect(relay)
        assert again.host != mine.host  # the address went: turned on again, it gets a new one
        await mac.release(url_of(relay), KEY)
        await mac.release(url_of(relay), KEY)  # nothing left to release is no error
        assert revoke.hosts == [mine.host, again.host]
        other.close()
        await relay.stop()

    run(scenario)


def test_an_address_whose_grants_couldnt_be_revoked_is_kept_and_a_wrong_key_releases_nothing(tmp_path):
    async def scenario() -> None:
        revoke = FakeRevoke()
        relay = await gateway(tmp_path, FakeKeys(), revoke=revoke)
        mine = await connect(relay)
        revoke.down = True

        with pytest.raises(mac.RelayError):
            await mac.release(url_of(relay), KEY)
        assert (await connect(relay)).host == mine.host  # still its address, to release again

        with pytest.raises(mac.RelayRefused):
            await mac.release(url_of(relay), "sk-bf-not-a-key")
        revoke.down = False
        with pytest.raises(mac.RelayRefused):
            await mac.release(url_of(relay), "sk-bf-not-a-key")
        assert revoke.hosts == []
        await relay.stop()

    run(scenario)


# ── Rate limits and flow control (#1267)

class Answering(Computer):
    """A test computer whose answer depends on the question: `answers` maps a word in it to the
    answer, and anything else gets ANSWER."""

    def __init__(self, connection: Any, tmp_path: Path, answers: dict[bytes, bytes]) -> None:
        super().__init__(connection, tmp_path)
        self.answers = answers

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        question = await reader.read(65536)
        self.heard.append(question)
        writer.write(next((a for word, a in self.answers.items() if word in question), ANSWER))
        with contextlib.suppress(ConnectionError, OSError):
            await writer.drain()
        writer.close()


def test_a_hostname_opening_streams_too_fast_is_cut_off_and_other_households_are_not(tmp_path, caplog):
    caplog.set_level(logging.INFO)

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys(), limits=gw.Limits(streams_per_minute=6, stream_burst=3))
        (tmp_path / "one").mkdir()
        (tmp_path / "two").mkdir()
        one = Computer(await connect(relay), tmp_path / "one")
        two = Computer(await connect(relay, OTHER_KEY), tmp_path / "two")
        await one.start()
        await two.start()

        for _ in range(3):
            assert (await ask(relay, one.host, one.client_ctx))[1] == ANSWER
        with pytest.raises((ConnectionError, ssl.SSLError, asyncio.IncompleteReadError)):
            await ask(relay, one.host, one.client_ctx)  # the fourth within the minute: closed unanswered
        assert len(one.heard) == 3
        assert (await ask(relay, two.host, two.client_ctx))[1] == ANSWER  # another Household's own limit

        await one.stop()
        await two.stop()
        await relay.stop()

    run(scenario)
    limited = [r.getMessage() for r in caplog.records if r.name == "agent-relay" and "limited" in r.getMessage()]
    assert limited == ["relay limited household=household-1 limit=streams"]


def test_a_key_that_reconnects_too_often_gets_429_before_bifrost_is_asked(tmp_path):
    async def scenario() -> None:
        keys = FakeKeys()
        asked: list[str] = []

        def counting(path: str, body: dict | None = None) -> dict:
            asked.append(path)
            return keys(path, body)
        relay = await gateway(tmp_path, counting, limits=gw.Limits(connects_per_hour=60, connect_burst=2))
        for _ in range(2):
            (await connect(relay)).close()
        before = len(asked)
        with pytest.raises(mac.RelayLimited) as limited:
            await connect(relay)
        assert limited.value.retry_after >= 1
        assert not isinstance(limited.value, mac.RelayRefused)
        assert len(asked) == before  # the key wasn't even looked up
        (await connect(relay, OTHER_KEY)).close()  # another key has its own
        await relay.stop()

    run(scenario)


def test_a_households_bytes_are_paced_to_its_rate(tmp_path):
    big = b"HTTP/1.1 200 OK\r\n\r\n" + b"x" * 600_000

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys(),
                              limits=gw.Limits(bytes_per_second=400_000, byte_burst=200_000))
        computer = Computer(await connect(relay), tmp_path, answer=big)
        await computer.start()

        since = asyncio.get_running_loop().time()
        assert (await ask(relay, computer.host, computer.client_ctx))[1] == big
        assert asyncio.get_running_loop().time() - since >= 0.9  # (600 kB - 200 kB) at 400 kB/s
        await computer.stop()
        await relay.stop()

    run(scenario)


def test_an_agent_that_stops_reading_loses_its_stream_without_stalling_the_households_others(tmp_path):
    huge = b"HTTP/1.1 200 OK\r\n\r\n" + b"y" * (48 * 1024 * 1024)

    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        computer = Answering(await connect(relay), tmp_path, {b"huge": huge})
        await computer.start()

        sni_host, sni_port = relay.sni_address
        reader, writer = await asyncio.open_connection(sni_host, sni_port, ssl=computer.client_ctx,
                                                       server_hostname=computer.host)
        writer.write(b"GET /huge HTTP/1.1\r\n\r\n")  # and never reads the answer
        await writer.drain()
        await until(lambda: len(computer.heard) == 1)

        assert (await ask(relay, computer.host, computer.client_ctx))[1] == ANSWER
        writer.close()
        await computer.stop()
        await relay.stop()

    run(scenario)


def test_a_stream_the_computers_server_doesnt_read_is_closed_and_the_connection_keeps_serving(tmp_path):
    async def scenario() -> None:
        relay = await gateway(tmp_path, FakeKeys())
        connection = await connect(relay)
        server_ctx, _, client_ctx = certificate(connection.host, tmp_path)
        stuck = asyncio.Event()

        async def never_reads(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            first = await reader.read(5)
            if first.startswith(b"GET /"):
                writer.write(ANSWER)
                await writer.drain()
                writer.close()
                return
            stuck.set()
            await asyncio.sleep(60)
        server = await asyncio.start_server(never_reads, "127.0.0.1", 0, ssl=server_ctx)
        serving = asyncio.create_task(connection.serve(("127.0.0.1", server.sockets[0].getsockname()[1])))

        sni_host, sni_port = relay.sni_address
        reader, writer = await asyncio.open_connection(sni_host, sni_port, ssl=client_ctx,
                                                       server_hostname=connection.host)

        async def flood() -> None:
            with contextlib.suppress(ConnectionError, OSError, ssl.SSLError):
                for _ in range(64 * 16):
                    writer.write(b"z" * 65536)
                    await writer.drain()
        flooding = asyncio.create_task(flood())
        await asyncio.wait_for(stuck.wait(), 5)
        try:  # closed by the computer's side, which the agent sees as an end or a broken pipe
            assert await asyncio.wait_for(reader.read(), 20) == b""
        except (ConnectionError, ssl.SSLError):
            pass
        flooding.cancel()
        await asyncio.gather(flooding, return_exceptions=True)

        assert (await ask(relay, connection.host, client_ctx, question=b"GET / HTTP/1.1\r\n\r\n"))[1] == ANSWER
        connection.close()
        await serving
        server.close()
        await relay.stop()

    run(scenario)


def test_limits_come_from_the_settings_file():
    limits = gw.Limits.from_env({"AGENT_RELAY_STREAMS_PER_MINUTE": "30", "AGENT_RELAY_CONNECTS_PER_HOUR": "12",
                                 "AGENT_RELAY_BYTES_PER_SECOND": "1000"})
    assert (limits.streams_per_minute, limits.connects_per_hour, limits.bytes_per_second) == (30, 12, 1000)
    assert gw.Limits.from_env({}) == gw.Limits()

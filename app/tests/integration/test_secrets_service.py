"""The gateway's decrypt service (ops/gateway/secrets_service.py, ADR 0061, #1229): a caller gets
back only its own Household's secrets. A caller that isn't a Household's user is refused, and so
is one Household asking for another's token, before Vault is asked; a plaintext or a ciphertext is
never logged. OCI Vault is faked, by a Vault that is deliberately lenient about the associated data
so that the service's own label check is what is tested; no test calls OCI."""
from __future__ import annotations

import base64
import importlib.machinery
import importlib.util
import json
import logging
import re
import socket
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("grp", reason="the decrypt service runs on the Linux gateway only")

GATEWAY = Path(__file__).resolve().parents[3] / "ops" / "gateway"


def _load():
    loader = importlib.machinery.SourceFileLoader("secrets_service", str(GATEWAY / "secrets_service.py"))
    spec = importlib.util.spec_from_loader("secrets_service", loader)
    module = sys.modules["secrets_service"] = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


svc = _load()

MIA = "ph-0123abcd"
OTTO = "ph-89abcdef"
PASSWORD = "wilma-pa55-w0rd"


class FakeVault:
    """Encrypts by reversing the bytes. It takes any associated data, as if Vault didn't refuse a
    ciphertext asked for under another one: the service's own check must stand alone."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.down = False

    def encrypt(self, plaintext: bytes, context: dict[str, str]) -> str:
        self.calls.append(("encrypt", context))
        if self.down:
            raise svc.VaultDown("ServiceError")
        return base64.b64encode(plaintext[::-1]).decode()

    def decrypt(self, ciphertext: str, context: dict[str, str]) -> bytes:
        self.calls.append(("decrypt", context))
        if self.down:
            raise svc.VaultDown("ServiceError")
        return base64.b64decode(ciphertext)[::-1]


@pytest.fixture
def vault() -> FakeVault:
    return FakeVault()


UIDS = {1001: MIA, 1002: OTTO}  # Households' users; anything else isn't one


def who(uid: int) -> str | None:
    return UIDS.get(uid)


def ask(vault: FakeVault, uid: int, request: object | bytes) -> dict:
    """One call as the process with `uid`, over a socket pair served by serve_one."""
    server, client = socket.socketpair()
    thread = threading.Thread(target=svc.serve_one, args=(server, vault),
                              kwargs={"peer": lambda _conn: uid, "household": who})
    thread.start()
    with client:
        client.settimeout(5)
        client.sendall(request if isinstance(request, bytes) else json.dumps(request).encode() + b"\n")
        data = b""
        while not data.endswith(b"\n"):
            chunk = client.recv(65536)
            if not chunk:
                break
            data += chunk
    thread.join(5)
    return json.loads(data)


def encrypt(vault: FakeVault, uid: int, text: str = PASSWORD) -> str:
    answer = ask(vault, uid, {"op": "encrypt", "plaintext": base64.b64encode(text.encode()).decode()})
    assert answer["ok"], answer
    return answer["token"]


def decrypt(vault: FakeVault, uid: int, token: str) -> dict:
    return ask(vault, uid, {"op": "decrypt", "token": token})


# ── The caller's uid

def test_a_household_gets_back_its_own_secret(vault):
    token = encrypt(vault, 1001)
    assert token.startswith(f"pr1:{MIA}:")
    answer = decrypt(vault, 1001, token)
    assert base64.b64decode(answer["plaintext"]).decode() == PASSWORD


def test_vault_gets_the_label_as_the_associated_data_of_both_calls(vault):
    decrypt(vault, 1001, encrypt(vault, 1001))
    assert vault.calls == [("encrypt", {"household": MIA}), ("decrypt", {"household": MIA})]


@pytest.mark.parametrize("uid", [0, 1000, 65534, 4242])
def test_a_caller_that_isnt_a_household_user_is_refused_and_vault_is_not_asked(vault, uid):
    token = encrypt(vault, 1001)
    vault.calls.clear()
    assert ask(vault, uid, {"op": "encrypt", "plaintext": base64.b64encode(b"x").decode()}) == \
        {"ok": False, "error": "refused"}
    assert decrypt(vault, uid, token) == {"ok": False, "error": "refused"}
    assert vault.calls == []


def test_anyone_may_ping_and_it_asks_vault_nothing(vault):
    assert ask(vault, 0, {"op": "ping"}) == {"ok": True}
    assert ask(vault, 1001, {"op": "ping"}) == {"ok": True}
    assert vault.calls == []


def test_the_uid_comes_from_the_socket_not_from_the_request(vault):
    token = encrypt(vault, 1001)
    # Claiming to be the other Household, in every field a request could carry, changes nothing.
    answer = ask(vault, 1002, {"op": "decrypt", "token": token, "label": MIA, "uid": 1001,
                               "household": MIA})
    assert answer == {"ok": False, "error": "refused"}


def household_of_with(monkeypatch, *, name: str, gid: int = 5000, members=(), group_gid: int = 900):
    monkeypatch.setattr(svc.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_name=name, pw_gid=gid))
    monkeypatch.setattr(svc.grp, "getgrnam",
                        lambda _name: SimpleNamespace(gr_gid=group_gid, gr_mem=list(members)))
    return svc.household_of(1001)


def test_a_user_named_for_a_household_in_the_group_is_that_household(monkeypatch):
    assert household_of_with(monkeypatch, name=MIA, members=[MIA]) == MIA
    assert household_of_with(monkeypatch, name=MIA, gid=900) == MIA  # the group as its primary one


@pytest.mark.parametrize("name", ["root", "mini", "parent-recap-signup", "ph-0123ABCD",
                                  "ph-0123abc", "xph-0123abcd", "ph-0123abcd2"])
def test_a_user_not_named_for_a_household_is_none(monkeypatch, name):
    assert household_of_with(monkeypatch, name=name, members=[name]) is None


def test_a_household_named_user_outside_the_group_is_none(monkeypatch):
    assert household_of_with(monkeypatch, name=MIA, members=[]) is None


def test_an_unknown_uid_or_a_missing_group_is_none(monkeypatch):
    def unknown(_uid):
        raise KeyError(_uid)

    monkeypatch.setattr(svc.pwd, "getpwuid", unknown)
    assert svc.household_of(4242) is None
    monkeypatch.setattr(svc.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_name=MIA, pw_gid=1))
    monkeypatch.setattr(svc.grp, "getgrnam", unknown)
    assert svc.household_of(1001) is None


def test_peer_uid_takes_the_uid_of_struct_ucred_not_its_pid(monkeypatch):
    # struct ucred is pid, uid, gid (unix(7)); runs on any OS, unlike the real socket below.
    import struct

    monkeypatch.setattr(socket, "SO_PEERCRED", 17, raising=False)
    conn = SimpleNamespace(getsockopt=lambda *_: struct.pack("3i", 2637, 1001, 1002))
    assert svc.peer_uid(conn) == 1001


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="SO_PEERCRED is Linux's")
def test_peer_uid_is_the_calling_process_s_uid():
    import os

    server, client = socket.socketpair()
    with server, client:
        assert svc.peer_uid(server) == os.getuid()


# ── The label

def test_another_household_s_token_is_refused_and_vault_is_not_asked(vault):
    mias = encrypt(vault, 1001)
    vault.calls.clear()
    assert decrypt(vault, 1002, mias) == {"ok": False, "error": "refused"}
    assert vault.calls == []


def test_a_token_whose_label_was_changed_is_refused(vault):
    mias = encrypt(vault, 1001)
    forged = mias.replace(MIA, OTTO)
    vault.calls.clear()
    assert decrypt(vault, 1001, forged) == {"ok": False, "error": "refused"}  # it names Otto
    assert decrypt(vault, 1002, forged)["ok"] is True  # it's Otto's own now; Vault is lenient
    assert vault.calls == [("decrypt", {"household": OTTO})]


@pytest.mark.parametrize("token", ["", "pr1:ph-0123abcd:", "pr2:ph-0123abcd:AAAA", "ph-0123abcd:AAAA",
                                   "pr1:root:AAAA", "pr1:ph-0123abcd:A A", 5, None, ["x"]])
def test_a_token_that_isnt_one_is_a_bad_request(vault, token):
    assert decrypt(vault, 1001, token) == {"ok": False, "error": "bad request"}
    assert vault.calls == []


# ── Bad requests

@pytest.mark.parametrize("request_", [
    b"not json\n", b"[]\n", b"5\n", b"\n", b'{"op": "delete"}\n', b'{"op": 5}\n', b"{}\n",
    b'{"op": "encrypt"}\n', b'{"op": "encrypt", "plaintext": 5}\n',
    b'{"op": "encrypt", "plaintext": "not base64!"}\n',
    b'{"op": "encrypt", "plaintext": ""}\n', b'\xff\xfe\n',
])
def test_a_request_that_isnt_one_is_a_bad_request(vault, request_):
    assert ask(vault, 1001, request_) == {"ok": False, "error": "bad request"}
    assert vault.calls == []


def test_a_request_past_the_limit_is_refused(vault):
    big = b'{"op": "ping", "pad": "' + b"x" * svc.MAX_REQUEST + b'"}\n'
    assert ask(vault, 1001, big) == {"ok": False, "error": "bad request"}


def test_a_plaintext_past_the_limit_is_refused(vault):
    text = base64.b64encode(b"x" * (svc.MAX_PLAINTEXT + 1)).decode()
    assert ask(vault, 1001, {"op": "encrypt", "plaintext": text}) == \
        {"ok": False, "error": "bad request"}
    assert vault.calls == []


def test_a_vault_that_doesnt_answer_is_said_without_why(vault):
    vault.down = True
    answer = ask(vault, 1001, {"op": "encrypt", "plaintext": base64.b64encode(b"x").decode()})
    assert answer == {"ok": False, "error": "vault unavailable"}


# ── The log

def test_no_plaintext_and_no_ciphertext_is_ever_logged(vault, caplog):
    caplog.set_level(logging.DEBUG)
    token = encrypt(vault, 1001)
    ciphertext = token.split(":")[2]
    decrypt(vault, 1001, token)
    decrypt(vault, 1002, token)  # refused
    decrypt(vault, 1001, "pr1:" + MIA + ":not base64 at all")  # bad request
    ask(vault, 4242, {"op": "decrypt", "token": token})  # not a Household
    vault.down = True
    encrypt_down = {"op": "encrypt", "plaintext": base64.b64encode(PASSWORD.encode()).decode()}
    ask(vault, 1001, encrypt_down)
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert logged
    for secret in (PASSWORD, base64.b64encode(PASSWORD.encode()).decode(), ciphertext, token):
        assert secret not in logged


def test_the_log_says_who_asked_for_what_and_how_it_went(vault, caplog):
    caplog.set_level(logging.INFO)
    token = encrypt(vault, 1001)
    decrypt(vault, 1002, token)
    ask(vault, 4242, {"op": "encrypt", "plaintext": "eA=="})
    ask(vault, 1001, {"op": "ping"})  # one a night, from the check: not worth a line
    assert [r.getMessage() for r in caplog.records] == [
        f"{MIA} encrypt: ok", f"{OTTO} decrypt: refused", "not a Household encrypt: refused"]


# ── The socket

class Listener:
    """A listening socket's accept() and settimeout(): each client is one end of a socket pair."""

    def __init__(self) -> None:
        self.waiting: list[socket.socket] = []

    def settimeout(self, _seconds: float) -> None:
        pass

    def connect(self) -> socket.socket:
        server, client = socket.socketpair()
        self.waiting.append(server)
        return client

    def accept(self):
        if not self.waiting:
            raise TimeoutError
        return self.waiting.pop(0), None


def test_serve_answers_each_connection_until_stopped(vault):
    listener = Listener()
    stop = threading.Event()
    thread = threading.Thread(target=svc.serve, args=(listener, vault, stop),
                              kwargs={"peer": lambda _conn: 1001, "household": who})
    thread.start()
    try:
        for _ in range(2):
            with listener.connect() as client:
                client.settimeout(5)
                client.sendall(b'{"op": "ping"}\n')
                assert json.loads(client.recv(4096)) == {"ok": True}
    finally:
        stop.set()
        thread.join(5)
    assert not thread.is_alive()


def test_without_its_settings_the_service_exits_78_and_says_what_is_missing(monkeypatch, capsys):
    monkeypatch.delenv("KEY_ID", raising=False)
    monkeypatch.setenv("CRYPTO_ENDPOINT", "https://x-crypto.kms.eu-stockholm-1.oraclecloud.com")
    assert svc.main() == 78
    assert "KEY_ID and CRYPTO_ENDPOINT" in capsys.readouterr().err


# ── What gateway-setup.sh installs, read as written

SETUP = (GATEWAY / "gateway-setup.sh").read_text()


def test_the_metadata_endpoint_is_closed_to_the_households_group_and_kept_across_reboots():
    rule = ("metadata_rule=(OUTPUT -d 169.254.169.254 -m owner --gid-owner "
            "parent-recap-households --suppl-groups -j REJECT)")
    assert rule in SETUP
    # Inserted first in OUTPUT, once (checked with -C), then saved by iptables-persistent. It
    # names the group, so root, which the service runs as, isn't matched.
    assert 'iptables -C "${metadata_rule[@]}"' in SETUP
    insert = 'iptables -I "${metadata_rule[0]}" 1 "${metadata_rule[@]:1}"'
    assert insert in SETUP
    assert SETUP.index(insert) < SETUP.index("netfilter-persistent save")
    assert "--uid-owner" not in SETUP and "root" not in rule


def test_the_metadata_endpoint_is_closed_on_ipv6_too():
    rule = ("metadata_rule6=(OUTPUT -d fd00:c1::a9fe:a9fe -m owner --gid-owner "
            "parent-recap-households --suppl-groups -j REJECT)")
    assert rule in SETUP
    assert 'ip6tables -C "${metadata_rule6[@]}"' in SETUP
    insert = 'ip6tables -I "${metadata_rule6[0]}" 1 "${metadata_rule6[@]:1}"'
    assert SETUP.index(insert) < SETUP.index("netfilter-persistent save")


def test_the_services_packages_are_installed_only_prebuilt_and_by_hash():
    assert "--only-binary :all: --require-hashes -r" in SETUP and "secrets-requirements.txt" in SETUP
    lines = (GATEWAY / "secrets-requirements.txt").read_text().replace("\\\n", " ").splitlines()
    pins = [line for line in lines if line and not line.startswith("#")]
    assert any(line.startswith("oci==2.190.0 ") for line in pins)
    for line in pins:  # every package, the SDK's own requirements included
        assert re.fullmatch(r"[A-Za-z0-9._-]+==[0-9A-Za-z.+!-]+( +--hash=sha256:[0-9a-f]{64})+", line.strip()), line


def test_only_the_households_group_can_connect_to_the_socket():
    unit = (GATEWAY / "parent-recap-secrets.socket").read_text()
    assert "ListenStream=/run/parent-recap-secrets.sock" in unit
    assert "SocketGroup=parent-recap-households" in unit and "SocketMode=0660" in unit
    assert "Accept=" not in unit  # one long-running service, which takes the socket as fd 3
    service = (GATEWAY / "parent-recap-secrets.service").read_text()
    assert "User=" not in service  # root's: it is the only process that asks Vault
    assert "EnvironmentFile=-/etc/parent-recap-secrets/vault.env" in service


def test_the_quota_makes_a_private_vault_impossible_and_sets_none_for_hsm_keys():
    statements = json.loads((GATEWAY / "oci-quota.json").read_text())
    assert "zero kms quota virtual-private-vault-count in tenancy" in statements
    assert not [s for s in statements if "kms" in s and "virtual-private" not in s]


def test_the_readme_has_the_vault_commands_software_key_and_default_vault():
    readme = (GATEWAY / "README.md").read_text()
    assert "--vault-type DEFAULT" in readme and "--protection-mode SOFTWARE" in readme
    assert "VIRTUAL_PRIVATE" in readme and "HSM" in readme

"""The wilma CLI's requests to Wilma say they come from Parent Recap (#1436): `user_agent.mjs`,
loaded by the environment `own_node.wilma_env` makes, on a real Node against a local server. Node's
own `fetch` is undici too and stands in for the CLI's, with the headers the CLI sends; the CLI
itself is checked where CI installs it (`scripts/check_wilma_user_agent.py`)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from family_brief import failure, own_node

NODE = own_node.node() or shutil.which("node")
BROWSER = "Mozilla/5.0 (Macintosh) Chrome/123.0"
FETCH = """
const [url, headers] = JSON.parse(process.argv[1]);
const answer = await fetch(url, { headers });
console.log(await answer.text());
"""


@pytest.fixture
def node() -> str:
    if NODE is None:
        if os.environ.get("CI"):
            pytest.fail("CI has no Node to run user_agent.mjs")
        pytest.skip("no Node: neither Parent Recap's own nor one on PATH")
    return str(NODE)


@pytest.fixture
def server():
    """A local server, its address and the User-Agents each request to it carried."""
    seen: list[list[str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.headers.get_all("User-Agent") or [])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a: Any) -> None:
            pass
    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{http.server_port}", seen
    http.shutdown()
    http.server_close()


def fetch(node: str, url: str, headers: dict[str, str], env: dict[str, str]) -> None:
    proc = subprocess.run([node, "--input-type=module", "-e", FETCH, json.dumps([url, headers])],
                          capture_output=True, text=True, encoding="utf-8", timeout=30, env=env)
    assert (proc.returncode, proc.stdout.strip()) == (0, "ok"), proc.stderr


def test_a_request_to_wilma_carries_our_name_version_and_address(node, server) -> None:
    base, seen = server
    fetch(node, f"{base}/messages", {"User-Agent": BROWSER, "Referer": f"{base}/"}, own_node.wilma_env())
    version = failure.about()["version"]
    assert seen == [[f"ParentRecap/{version} (contact: hello@parentrecap.com)"]]


@pytest.mark.parametrize("referer", [{}, {"Referer": "https://example.inschool.fi/"}, {"Referer": "?"}])
def test_a_request_to_another_site_is_left_as_the_cli_sends_it(node, server, referer) -> None:
    base, seen = server
    fetch(node, f"{base}/file.pdf", {"User-Agent": BROWSER, **referer}, own_node.wilma_env())
    assert seen == [[BROWSER]]


def test_node_options_already_set_still_apply(node, server, monkeypatch) -> None:
    base, seen = server
    monkeypatch.setenv("NODE_OPTIONS", "--no-warnings")
    env = own_node.wilma_env()
    assert env["NODE_OPTIONS"].startswith("--no-warnings --import=file:")
    fetch(node, base, {"User-Agent": BROWSER, "Referer": f"{base}/"}, env)
    assert seen[0][0].startswith("ParentRecap/")


def test_a_folder_with_a_space_in_its_name(node, server, monkeypatch, tmp_path: Path) -> None:
    base, seen = server
    moved = tmp_path / "Äiti ja isä" / "user_agent.mjs"
    moved.parent.mkdir()
    shutil.copy(own_node.IDENTIFY, moved)
    monkeypatch.setattr(own_node, "IDENTIFY", moved)
    fetch(node, base, {"User-Agent": BROWSER, "Referer": f"{base}/"}, own_node.wilma_env())
    assert seen[0][0].startswith("ParentRecap/")


def test_without_the_file_the_cli_runs_as_it_did(node, server, monkeypatch, tmp_path: Path) -> None:
    base, seen = server
    monkeypatch.setattr(own_node, "IDENTIFY", tmp_path / "gone.mjs")
    env = own_node.wilma_env()
    assert "PARENT_RECAP_USER_AGENT" not in env
    fetch(node, base, {"User-Agent": BROWSER, "Referer": f"{base}/"}, env)
    assert seen == [[BROWSER]]

"""Checks that the wilma CLI installed in Parent Recap's folder tells Wilma it's Parent Recap (#1436).

Runs the real CLI, as the evening run does, with a made-up sign-in for a local server that plays
no Wilma, and looks at what its requests carried: a new version of the CLI, or of undici, that
`user_agent.mjs` no longer reaches fails here. Run with the installed program's own Python."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from family_brief import own_node

seen: list[list[str]] = []


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        seen.append(self.headers.get_all("User-Agent") or [])
        self.send_response(404)
        self.end_headers()

    do_POST = do_GET

    def log_message(self, *a: object) -> None:
        pass


command = own_node.wilma()
if command is None:
    sys.exit("the wilma CLI isn't installed")
http = HTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=http.serve_forever, daemon=True).start()
config = Path(tempfile.mkdtemp()) / "config.json"  # none of the computer's own sign-ins
env = {**own_node.wilma_env(config), "WILMA_TENANT": f"http://127.0.0.1:{http.server_port}",
       "WILMA_USERNAME": "nobody", "WILMA_PASSWORD": "not-a-password", "WILMAI_NO_SESSION_CACHE": "1"}
proc = subprocess.run([*command, "news", "list", "--json"], capture_output=True, text=True,
                      encoding="utf-8", timeout=60, env=env)
ours = env.get("PARENT_RECAP_USER_AGENT")
if not seen:
    sys.exit(f"the wilma CLI asked the local server nothing: {proc.stdout[-500:]} {proc.stderr[-500:]}")
if ours is None or any(agents != [ours] for agents in seen):
    sys.exit(f"the wilma CLI's requests carried {seen}, not {ours!r}")
print(f"{len(seen)} request(s) to Wilma, each from {ours}")

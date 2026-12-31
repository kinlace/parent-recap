// Has the wilma CLI's requests to Wilma say they come from Parent Recap (#1436).
//
// The CLI sends a desktop browser's User-Agent and has no setting for another. Node loads this file
// before the CLI (`own_node.wilma_env` puts it in NODE_OPTIONS), and undici, which the CLI sends its
// requests with, tells its diagnostics channel of each request before it goes out: here its
// User-Agent becomes the one in PARENT_RECAP_USER_AGENT.
//
// Only a request to Wilma itself is changed. The CLI gives each of those a Referer of the same
// Wilma, and gives none to a file it fetches from another site, which stays as the CLI sends it.
//
// Nothing here may stop the CLI: whatever isn't as expected leaves the request as it was.
// tests/integration/test_wilma_user_agent.py runs it on undici and the CLI's own headers.
import { subscribe } from "node:diagnostics_channel";

const userAgent = process.env.PARENT_RECAP_USER_AGENT;

function originOf(url) {
  try {
    return new URL(String(url)).origin;
  } catch {
    return null;
  }
}

function identify({ request }) {
  try {
    const headers = request.headers; // [name, value, name, value, …]
    if (!Array.isArray(headers)) return;
    let ours = -1;
    let toWilma = false;
    for (let i = 0; i + 1 < headers.length; i += 2) {
      const name = String(headers[i]).toLowerCase();
      if (name === "user-agent") ours = i + 1;
      if (name === "referer") {
        const from = originOf(headers[i + 1]);
        toWilma = from !== null && from === originOf(request.origin);
      }
    }
    if (toWilma && ours !== -1) headers[ours] = userAgent;
  } catch {
    // the request goes out as the CLI made it
  }
}

if (userAgent) subscribe("undici:request:create", identify);

// NX-S demo site as a standard fetch handler.
// Deploy as-is to Cloudflare Workers / Deno / any fetch-runtime:
// the NX-S program (demo.nxs) is embedded and executed per request
// by the JS runtime in nxs.mjs. No Python, no server to babysit.
import { runPage, Trap } from "./nxs.mjs";
import { readFileSync } from "fs";
import { fileURLToPath } from "url";
import { dirname, join } from "path";

let SOURCE;
try {
  const here = dirname(fileURLToPath(import.meta.url));
  SOURCE = readFileSync(join(here, "demo.nxs"), "utf-8").trim();
} catch {
  SOURCE = globalThis.__NXS_DEMO_SOURCE__; // injected when bundled
}

export default {
  async fetch(request) {
    try {
      const url = new URL(request.url);
      const query = Object.fromEntries(url.searchParams.entries());
      const page = runPage(SOURCE, {
        method: request.method,
        path: url.pathname,
        query,
      });
      return new Response(page.body, {
        status: page.status,
        headers: { "content-type": page.type },
      });
    } catch (e) {
      // Round 22: program traps (usually bad input) -> 400 with a
      // short reason; host internal errors stay a generic 500.
      if (e instanceof Trap) {
        let reason = String(e.message || "program trap");
        const cut = reason.indexOf(" [item ");
        if (cut >= 0) reason = reason.slice(0, cut);
        reason = reason
          .replace(/[\r\n]+/g, " ").slice(0, 80);
        return new Response("bad request: " + reason, {
          status: 400,
          headers: { "content-type": "text/plain; charset=utf-8" },
        });
      }
      return new Response("internal error", { status: 500 });
    }
  },
};

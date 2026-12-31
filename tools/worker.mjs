// NX-S demo site as a standard fetch handler.
// Deploy as-is to Cloudflare Workers / Deno / any fetch-runtime:
// the NX-S program (demo.nxs) is embedded and executed per request
// by the JS runtime in nxs.mjs. No Python, no server to babysit.
import { runPage } from "./nxs.mjs";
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
    } catch {
      return new Response("internal error", { status: 500 });
    }
  },
};

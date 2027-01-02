#!/usr/bin/env python3
"""Small KV admin helper for the vending machine (nxs-apps-data).

Usage:
  python3 apps_kv_admin.py list
  python3 apps_kv_admin.py delete <key>
  python3 apps_kv_admin.py put <key> <json-value>

Used for E2E cleanup and for marking orders as done when a new app
is shelved (see APPS.md). Goes through the cloudflare connector like
the deploy scripts.
"""
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLI = "/opt/hatch/bin/cloudflare"
KV_TITLE = "nxs-apps-data"

TEMPLATE = """async () => {
  const accounts = await cloudflare.request({ method: "GET", path: "/accounts" });
  const accountId = accounts.result[0].id;
  const list = await cloudflare.request({ method: "GET",
    path: "/accounts/" + accountId + "/storage/kv/namespaces?per_page=100" });
  const ns = list.result.find((n) => n.title === __TITLE__);
  if (!ns) return { error: "namespace not found" };
  const base = "/accounts/" + accountId + "/storage/kv/namespaces/" + ns.id;
  const op = __OP__;
  if (op === "list") {
    const r = await cloudflare.request({ method: "GET",
      path: base + "/keys?prefix=order%3A&limit=100" });
    return { keys: r.result.map((k) => k.name) };
  }
  if (op === "delete") {
    const r = await cloudflare.request({ method: "DELETE",
      path: base + "/values/" + encodeURIComponent(__KEY__) });
    return { deleted: r.success === true };
  }
  if (op === "put") {
    const r = await cloudflare.request({ method: "PUT",
      path: base + "/values/" + encodeURIComponent(__KEY__),
      body: __VALUE__, headers: { "content-type": "application/json" } });
    return { put: r.success === true };
  }
  return { error: "unknown op" };
}"""


def main() -> None:
    op = sys.argv[1]
    code = TEMPLATE.replace("__TITLE__", json.dumps(KV_TITLE))
    code = code.replace("__OP__", json.dumps(op))
    code = code.replace("__KEY__",
                        json.dumps(sys.argv[2] if len(sys.argv) > 2 else ""))
    code = code.replace("__VALUE__",
                        json.dumps(sys.argv[3] if len(sys.argv) > 3 else ""))
    body = json.dumps({"code": code})
    out = subprocess.run([CLI, "execute", "--arguments-json", body],
                         capture_output=True, text=True)
    print(out.stdout.strip()[:800])
    if out.returncode != 0:
        raise SystemExit(f"admin op failed: {out.stderr[:300]}")


if __name__ == "__main__":
    main()

// Local E2E for the vending machine: drives the built apps_worker.mjs
// with a mock KV through the storefront / order / board / app-page
// flow. Run: node test_apps_worker.mjs
import worker from "./apps_worker.mjs";

const store = new Map();
const env = {
  APPS_KV: {
    get: async (k) => (store.has(k) ? store.get(k) : null),
    put: async (k, v) => { store.set(k, v); },
    delete: async (k) => { store.delete(k); },
    list: async ({ prefix }) => ({
      keys: [...store.keys()].filter((k) => k.startsWith(prefix))
        .map((name) => ({ name })),
      list_complete: true,
    }),
  },
};

let pass = 0, fail = 0;
function check(name, cond, extra = "") {
  if (cond) { pass++; console.log("OK ", name); }
  else { fail++; console.log("NG ", name, extra); }
}
async function req(method, path, form) {
  const headers = {};
  let body;
  if (form) {
    body = new URLSearchParams(form).toString();
    headers["content-type"] = "application/x-www-form-urlencoded";
  }
  const res = await worker.fetch(
    new Request("https://apps.test" + path, { method, headers, body }),
    env);
  return { status: res.status, loc: res.headers.get("location"),
           type: res.headers.get("content-type"), body: await res.text() };
}

// storefront: catalog + seeded board
{
  const r = await req("GET", "/");
  check("GET / 200", r.status === 200, r.status);
  check("home has title", r.body.includes("一言アプリ自動販売機"));
  for (const id of ["warikan", "lottery", "password", "convert",
                    "days", "textcount"]) {
    check("home links /app/" + id, r.body.includes("/app/" + id));
  }
  check("home warns orders are public", r.body.includes("公開されます"));
  check("home shows seed order", r.body.includes("割り勘アプリがほしい"));
  check("home shows seed as done", r.body.includes("並びました"));
}

// order flow: POST -> 303 -> board + orders.json
{
  const r = await req("POST", "/order",
    { name: "テスト太郎", text: "BMIを計算するやつ" });
  check("POST /order 303", r.status === 303, r.status);
  check("redirect to board", r.loc === "/#board", r.loc);
  const home = await req("GET", "/");
  check("board shows order", home.body.includes("BMIを計算するやつ"));
  check("board shows name", home.body.includes("テスト太郎"));
  check("board shows open badge", home.body.includes("受付中"));
  const j = await req("GET", "/orders.json");
  check("orders.json 200", j.status === 200, j.status);
  const orders = JSON.parse(j.body);
  const mine = orders.find((o) => o.text === "BMIを計算するやつ");
  check("orders.json has the order", !!mine);
  check("orders.json status open", mine && mine.status === "open");
  check("orders.json has seed done",
    orders.some((o) => o.status === "done" && o.app === "warikan"));
}

// order validation
{
  const r = await req("POST", "/order", { name: "x", text: "" });
  check("empty order rejected", r.status === 400, r.status);
  const r2 = await req("POST", "/order",
    { name: "x", text: "あ".repeat(201) });
  check("overlong order rejected", r2.status === 400, r2.status);
}

// XSS: order text is escaped on the board
{
  await req("POST", "/order",
    { name: "<b>evil</b>", text: "<script>alert(1)</script>" });
  const home = await req("GET", "/");
  check("order text escaped",
    !home.body.includes("<script>alert(1)</script>") &&
    home.body.includes("&lt;script&gt;"));
}

// app pages
for (const id of ["warikan", "lottery", "password", "convert",
                  "days", "textcount"]) {
  const r = await req("GET", "/app/" + id);
  check("GET /app/" + id + " 200", r.status === 200, r.status);
  check("app page embeds NX-S source",
    r.body.includes("id='asrc'") && r.body.includes("s1 "));
  check("app page imports runtime", r.body.includes("runtime.mjs"));
}
{
  const r = await req("GET", "/app/warikan");
  check("warikan page has fields",
    r.body.includes("f_total") && r.body.includes("f_people"));
  const r2 = await req("GET", "/app/nope");
  check("unknown app 404", r2.status === 404, r2.status);
  const r3 = await req("GET", "/nope");
  check("unknown path 404", r3.status === 404, r3.status);
}

console.log(`\n${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);

// Local E2E for the vending machine: drives the built apps_worker.mjs
// with a mock KV through the storefront / board / app-page flow.
// The order form was closed on 2027-01-02, so POST /order must be
// rejected and nothing new may reach the board.
// Run: node test_apps_worker.mjs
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
  check("home has no order form",
    !r.body.includes("<form") && !r.body.includes("action='/order'"));
  check("home shows direct-contact note", r.body.includes("直接の声かけ"));
  check("home shows seed order", r.body.includes("割り勘アプリがほしい"));
  check("home shows seed as done", r.body.includes("並びました"));
}

// order form closed (2027-01-02): POST is rejected, nothing is stored
{
  const r = await req("POST", "/order",
    { name: "テスト太郎", text: "BMIを計算するやつ" });
  check("POST /order rejected 403", r.status === 403, r.status);
  const home = await req("GET", "/");
  check("board does not show rejected order",
    !home.body.includes("BMIを計算するやつ"));
  const j = await req("GET", "/orders.json");
  check("orders.json 200", j.status === 200, j.status);
  const orders = JSON.parse(j.body);
  check("orders.json has only the seed done",
    orders.length === 1 && orders[0].status === "done" &&
    orders[0].app === "warikan");
}

// any POST /order is rejected, whatever the content
{
  const r = await req("POST", "/order", { name: "x", text: "" });
  check("empty order rejected", r.status === 403, r.status);
  const r2 = await req("POST", "/order",
    { name: "x", text: "あ".repeat(201) });
  check("overlong order rejected", r2.status === 403, r2.status);
}

// a rejected order never reaches the board (no stored XSS surface)
{
  await req("POST", "/order",
    { name: "<b>evil</b>", text: "<script>alert(1)</script>" });
  const home = await req("GET", "/");
  check("rejected order not on board",
    !home.body.includes("alert(1)") && !home.body.includes("evil"));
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

// Verifies the left sidebar stays fixed at a desktop viewport (>=1024px).
// Talks to a headless Edge/Chrome started with --remote-debugging-port=9333.
const PORT = process.argv[2] || "9333";
const APP = process.argv[3] || "http://localhost:3000/overview";

const list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const target = list.find((t) => t.type === "page");
if (!target) throw new Error("no page target");
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });

let id = 0;
const pending = new Map();
ws.onmessage = (m) => {
  const msg = JSON.parse(m.data);
  if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); }
};
function send(method, params = {}) {
  return new Promise((resolve) => {
    const myId = ++id;
    pending.set(myId, resolve);
    ws.send(JSON.stringify({ id: myId, method, params }));
  });
}
async function evaluate(expression) {
  const res = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (res.result?.exceptionDetails) throw new Error(JSON.stringify(res.result.exceptionDetails));
  return res.result?.result?.value;
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

await send("Page.enable");
await send("Runtime.enable");
await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 600, deviceScaleFactor: 1, mobile: false });
await send("Page.navigate", { url: new URL("/login", APP).toString() });
await sleep(3000);
await evaluate(`(() => {
  const set = (el, v) => {
    const proto = Object.getPrototypeOf(el);
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, v);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  };
  const inputs = [...document.querySelectorAll("input")];
  const user = inputs.find(i => i.type !== "password");
  const pass = inputs.find(i => i.type === "password");
  if (!user || !pass) return "no form";
  set(user, "lakshmi");
  set(pass, "Demo1234!");
  const btn = [...document.querySelectorAll("form button")].find(b => /sign in|log in|continue/i.test(b.textContent))
    || [...document.querySelectorAll("button[type=submit]")][0];
  if (btn) { btn.click(); return "submitted"; }
  return "no button";
})()`);
await sleep(6000);
await evaluate("navigator.serviceWorker.getRegistrations().then(rs => Promise.all(rs.map(r => r.unregister()))).then(() => 'sw cleared')");
await send("Page.navigate", { url: APP });
await sleep(5000);

const measure = `(() => {
  const aside = document.querySelector('aside');
  if (!aside) return { error: 'no aside' };
  const r = aside.getBoundingClientRect();
  const cs = getComputedStyle(aside);
  const doc = document.documentElement;
  return {
    viewportWidth: window.innerWidth,
    position: cs.position,
    top: Math.round(r.top),
    left: Math.round(r.left),
    height: Math.round(r.height),
    scrollY: Math.round(window.scrollY),
    canScroll: doc.scrollHeight > window.innerHeight,
    scrollHeight: doc.scrollHeight,
  };
})()`;

const before = await evaluate(measure);
await evaluate("window.scrollTo(0, 600); new Promise(r => setTimeout(r, 500))");
const after = await evaluate(measure);
const nav = await evaluate(`(() => { const n = document.querySelector('aside nav a[data-active="true"]'); return n ? n.textContent.trim() : null; })()`);

const sticky = before.position === "sticky" && after.position === "sticky";
const heldTop = before.top === 0 && after.top === 0;
const heldLeft = before.left === after.left;
console.log(JSON.stringify({ before, after, activeNav: nav, sticky, heldTop, heldLeft }, null, 2));
console.log((sticky && heldTop && heldLeft) ? "RESULT: PASS - sidebar stays fixed while the page scrolls" : "RESULT: FAIL");
ws.close();
process.exit(0);

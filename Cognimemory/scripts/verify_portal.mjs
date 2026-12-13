// Browser check: family portal separation, simple/expert nav and toggle persistence.
// Usage: node scripts/verify_portal.mjs [port] [app] [shotDir]
import { writeFileSync } from "node:fs";

const PORT = process.argv[2] || "9351";
const APP = process.argv[3] || "http://localhost:3000";
const SHOTS = process.argv[4] || "";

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
const send = (method, params = {}) => new Promise((resolve) => {
  const myId = ++id;
  pending.set(myId, resolve);
  ws.send(JSON.stringify({ id: myId, method, params }));
});
async function evaluate(expression) {
  const res = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (res.result?.exceptionDetails) throw new Error(JSON.stringify(res.result.exceptionDetails));
  return res.result?.result?.value;
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function shot(name) {
  if (!SHOTS) return;
  const png = await send("Page.captureScreenshot", { format: "png" });
  writeFileSync(`${SHOTS}/${name}.png`, Buffer.from(png.result.data, "base64"));
}
async function go(path, wait = 2500) {
  await send("Page.navigate", { url: `${APP}${path}` });
  await sleep(wait);
}
async function signIn(user) {
  await go("/login", 2500);
  for (let i = 0; i < 20; i += 1) {
    const ready = await evaluate(`document.querySelectorAll('input').length >= 2`);
    if (ready) break;
    await sleep(500);
  }
  await evaluate(`(() => {
    const set = (el, v) => { Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set.call(el, v); el.dispatchEvent(new Event("input", { bubbles: true })); };
    const inputs = [...document.querySelectorAll('input')];
    set(inputs.find(i => i.type !== "password"), ${JSON.stringify(user)});
    set(inputs.find(i => i.type === "password"), "Demo1234!");
    [...document.querySelectorAll('form button')].find(b => /sign in/i.test(b.textContent))?.click();
    return "ok";
  })()`);
  await sleep(4000);
}
async function navLabels() {
  return evaluate(`(() => [...document.querySelectorAll('nav a')].map(a => a.textContent.trim()).filter(Boolean))()`);
}
const results = {};
await send("Page.enable");
await send("Runtime.enable");
await send("Emulation.setDeviceMetricsOverride", { width: 1360, height: 950, deviceScaleFactor: 1, mobile: false });

// family account: lands in the portal, sees only family navigation
await signIn("anu");
await sleep(1800);
results.familyUrl = await evaluate("location.pathname");
results.familyNav = await navLabels();
results.familyHasToggle = await evaluate(`(() => [...document.querySelectorAll('button')].some(b => /expert mode/i.test(b.textContent)))()`);
await shot("01-portal-home");

for (const path of ["/portal/assistant", "/portal/memories", "/portal/reminders", "/portal/messages", "/portal/settings"]) {
  await go(path, 2600);
  results[`page${path}`] = {
    url: await evaluate("location.pathname"),
    heading: await evaluate(`(() => document.querySelector('h1')?.textContent?.trim() ?? '')()`),
  };
  await shot(`02${path.replaceAll("/", "-")}`);
}

// family member cannot open the owner dashboard
await go("/overview", 3000);
results.familyOnOverview = await evaluate("location.pathname");

// patient account keeps patient mode
await signIn("lakshmi");
results.patientUrl = await evaluate("location.pathname");

// owner (admin) sees the simple view first, then expert mode after the toggle and reload
await go("/login", 2500);
await evaluate(`(() => {
  const set = (el, v) => { Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set.call(el, v); el.dispatchEvent(new Event("input", { bubbles: true })); };
  const inputs = [...document.querySelectorAll('input')];
  set(inputs.find(i => i.type !== "password"), "cm_test_admin");
  set(inputs.find(i => i.type === "password"), "Demo1234!");
  [...document.querySelectorAll('form button')].find(b => /sign in/i.test(b.textContent))?.click();
  return "ok";
})()`);
await sleep(4000);
if ((await evaluate("location.pathname")) === "/login") {
  results.adminLogin = "failed with Demo1234!";
} else {
  await go("/ask", 3000);
  results.ownerUrl = await evaluate("location.pathname");
  results.simpleNav = await navLabels();
  results.toggleText = await evaluate(`(() => [...document.querySelectorAll('button')].find(b => /expert mode/i.test(b.textContent))?.textContent?.trim() ?? 'missing')()`);
  await shot("03-owner-simple");
  await evaluate(`(() => { const b = [...document.querySelectorAll('button')].find(x => /expert mode/i.test(x.textContent)); b?.click(); return "ok"; })()`);
  await sleep(1200);
  results.expertNav = await navLabels();
  await shot("04-owner-expert");
  await go("/ask", 3000);
  results.expertAfterReload = (await navLabels()).includes("Overview");
  results.storedMode = await evaluate("localStorage.getItem('cm_expert_mode')");
}
console.log(JSON.stringify(results, null, 2));
ws.close();


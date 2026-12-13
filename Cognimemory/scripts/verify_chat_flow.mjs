// End-to-end browser check: reminder follow-up survives navigation, history persists.
// Usage: node scripts/verify_chat_flow.mjs [port] [app] [shotDir]
import { writeFileSync } from "node:fs";

const PORT = process.argv[2] || "9333";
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
async function typeInAsk(text) {
  await evaluate(`(() => {
    const area = document.querySelector('textarea');
    if (!area) return 'no textarea';
    const proto = Object.getPrototypeOf(area);
    Object.getOwnPropertyDescriptor(proto, "value").set.call(area, ${JSON.stringify(text)});
    area.dispatchEvent(new Event("input", { bubbles: true }));
    const btn = [...document.querySelectorAll('form button')].find(b => /send/i.test(b.textContent));
    if (btn) btn.click();
    return 'sent';
  })()`);
}
const results = {};

await send("Page.enable");
await send("Runtime.enable");
await send("Emulation.setDeviceMetricsOverride", { width: 1360, height: 950, deviceScaleFactor: 1, mobile: false });

// sign in as the patient
await go("/login", 3000);
await evaluate(`(() => {
  const set = (el, v) => { Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set.call(el, v); el.dispatchEvent(new Event("input", { bubbles: true })); };
  const inputs = [...document.querySelectorAll('input')];
  set(inputs.find(i => i.type !== "password"), "lakshmi");
  set(inputs.find(i => i.type === "password"), "Demo1234!");
  [...document.querySelectorAll('form button')].find(b => /sign in/i.test(b.textContent))?.click();
  return "ok";
})()`);
await sleep(4000);

// fresh conversation
await go("/ask", 3500);
await evaluate(`(() => { const b = [...document.querySelectorAll('button')].find(x => /new conversation/i.test(x.textContent)); if (b) b.click(); return "ok"; })()`);
await sleep(1500);
await typeInAsk("Remind me to meet my son tomorrow");
await sleep(7000);
results.afterFirst = await evaluate(`(() => [...document.querySelectorAll('li p')].map(p => p.textContent.trim()).filter(Boolean).slice(-3))()`);
await shot("01-reminder-question");

// navigate away and come back
await go("/people", 2500);
await go("/photos", 2500);
await go("/audio", 2500);
await go("/ask", 4000);
results.restored = await evaluate(`(() => [...document.querySelectorAll('li p')].map(p => p.textContent.trim()).filter(Boolean).slice(-3))()`);
await shot("02-restored");

await typeInAsk("10 AM");
await sleep(8000);
results.afterAnswer = await evaluate(`(() => [...document.querySelectorAll('li p')].map(p => p.textContent.trim()).filter(Boolean).slice(-3))()`);
results.toolBadges = await evaluate(`(() => [...document.querySelectorAll('span')].map(s => s.textContent.trim()).filter(t => /reminder saved/i.test(t)))()`);
await shot("03-reminder-created");

// history list should contain this conversation
results.history = await evaluate(`(() => [...document.querySelectorAll('aside ~ * li span')].map(s => s.textContent.trim()).filter(Boolean).slice(0, 8))()`);
await go("/tasks", 3000);
results.tasksPage = await evaluate(`(() => [...document.querySelectorAll('li p')].map(p => p.textContent.trim()).filter(t => /son/i.test(t)).slice(0, 4))()`);
await shot("04-tasks");

// reload keeps the conversation
await go("/ask", 4000);
await evaluate("location.reload()");
await sleep(6000);
results.afterReload = await evaluate(`(() => [...document.querySelectorAll('li p')].map(p => p.textContent.trim()).filter(Boolean).slice(-3))()`);

// the floating assistant exists on other pages
await go("/overview", 2500);
results.dock = await evaluate(`(() => !!document.querySelector('button[aria-label="Open the assistant"]'))()`);

const restoredOk = JSON.stringify(results.restored) === JSON.stringify(results.afterFirst);
const createdOk = JSON.stringify(results.afterAnswer).toLowerCase().includes("done");
const reloadOk = JSON.stringify(results.afterReload) === JSON.stringify(results.afterAnswer);
const tasksOk = JSON.stringify(results.tasksPage).toLowerCase().includes("meet my son");
console.log(JSON.stringify({ ...results, restoredOk, createdOk, reloadOk, tasksOk }, null, 2));
console.log(
  restoredOk && createdOk && reloadOk && tasksOk && results.dock
    ? "RESULT: PASS - the reminder follow-up survives navigation, reload and shows on Tasks & Reminders"
    : "RESULT: FAIL",
);
ws.close();
process.exit(0);


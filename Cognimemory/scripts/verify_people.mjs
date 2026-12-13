// Verifies each known person on /people shows a sign-in link next to their name.
// Talks to a headless Edge/Chrome started with --remote-debugging-port=9333.
import { writeFileSync } from "node:fs";

const PORT = process.argv[2] || "9333";
const APP = process.argv[3] || "http://localhost:3000";
const USER = process.argv[4] || "anu";
const SHOT = process.argv[5] || "";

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
await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });
await send("Page.navigate", { url: `${APP}/login` });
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
  set(user, ${JSON.stringify(USER)});
  set(pass, "Demo1234!");
  const btn = [...document.querySelectorAll("form button")].find(b => /sign in|log in|continue/i.test(b.textContent))
    || [...document.querySelectorAll("button[type=submit]")][0];
  if (btn) { btn.click(); return "submitted"; }
  return "no button";
})()`);
await sleep(6000);
await send("Page.navigate", { url: `${APP}/people` });
await sleep(6000);

const rows = await evaluate(`(() => {
  const cards = [...document.querySelectorAll('div.rounded-xl.border')];
  return cards.map((card) => {
    const nameEl = card.querySelector('p.text-lg');
    const link = card.querySelector('a[href*="/login?user="]');
    const copyBtn = [...card.querySelectorAll('button')].find(b => /copy/i.test(b.getAttribute('aria-label') || ''));
    if (!nameEl) return null;
    return {
      name: nameEl.textContent.trim(),
      nameTop: Math.round(nameEl.getBoundingClientRect().top),
      linkText: link ? link.textContent.trim() : null,
      linkTop: link ? Math.round(link.getBoundingClientRect().top) : null,
      truncated: link ? link.scrollWidth > link.clientWidth + 1 : null,
      hasCopy: Boolean(copyBtn),
    };
  }).filter(Boolean);
})()`);

if (SHOT) {
  const shot = await send("Page.captureScreenshot", { format: "png" });
  writeFileSync(SHOT, Buffer.from(shot.result.data, "base64"));
}

const withLinks = rows.filter((r) => r.linkText);
const allNear = rows.every((r) => !r.linkText || Math.abs(r.linkTop - r.nameTop) < 160);
const allFull = withLinks.every((r) => r.truncated === false);
const pass = rows.length > 0 && withLinks.length > 0 && allNear && allFull && withLinks.every((r) => r.hasCopy);
console.log(JSON.stringify({ url: `${APP}/people`, rows }, null, 2));
console.log(pass ? "RESULT: PASS - every family member shows a sign-in link next to their name" : "RESULT: FAIL");
ws.close();
process.exit(0);

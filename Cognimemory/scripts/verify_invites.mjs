// End-to-end: admin creates an invitation link, a new member accepts it and lands in the portal.
// Usage: node scripts/verify_invites.mjs [port] [app] [shotDir]
import { writeFileSync } from "node:fs";

const PORT = process.argv[2] || "9381";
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
async function waitFor(expr, tries = 24) {
  for (let i = 0; i < tries; i += 1) {
    if (await evaluate(expr)) return true;
    await sleep(500);
  }
  return false;
}
const results = {};
await send("Page.enable");
await send("Runtime.enable");
await send("Emulation.setDeviceMetricsOverride", { width: 1360, height: 950, deviceScaleFactor: 1, mobile: false });

await go("/login");
await waitFor(`document.querySelectorAll('input').length >= 2`);
await evaluate(`(() => {
  const set = (el, v) => { Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set.call(el, v); el.dispatchEvent(new Event("input", { bubbles: true })); };
  const inputs = [...document.querySelectorAll('input')];
  set(inputs.find(i => i.type !== "password"), "cm_test_admin");
  set(inputs.find(i => i.type === "password"), "Demo1234!");
  [...document.querySelectorAll('form button')].find(b => /sign in/i.test(b.textContent))?.click();
  return "ok";
})()`);
await sleep(4500);
await go("/people", 3500);
results.inviteSection = await waitFor(`[...document.querySelectorAll('h2')].some(h => /invitation links/i.test(h.textContent))`);
await shot("01-invites-empty");

await evaluate(`(() => {
  const set = (el, v) => { Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set.call(el, v); el.dispatchEvent(new Event("input", { bubbles: true })); };
  const input = [...document.querySelectorAll('input')].find(i => /Nikhil/.test(i.placeholder || ""));
  set(input, "E2E invite test");
  [...document.querySelectorAll('button')].find(b => /create link/i.test(b.textContent))?.click();
  return "ok";
})()`);
await sleep(2500);
results.inviteHref = await evaluate(`(() => [...document.querySelectorAll('a')].map(a => a.href).find(h => h.includes('/join?invite=')) || '')()`);
await shot("02-invite-created");

if (results.inviteHref) {
  await send("Page.navigate", { url: results.inviteHref });
  await sleep(3000);
  results.joinHeading = await evaluate(`(() => document.querySelector('h1')?.textContent?.trim() ?? '')()`);
  await shot("03-join-page");
  const user = `e2e_${Date.now().toString(36)}`;
  await evaluate(`(() => {
    const set = (el, v) => { Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set.call(el, v); el.dispatchEvent(new Event("input", { bubbles: true })); };
    const inputs = [...document.querySelectorAll('input')];
    set(inputs[0], "E2E Member");
    set(inputs[1], ${JSON.stringify(user)});
    set(inputs[2], "StrongPass1");
    [...document.querySelectorAll('form button')].find(b => /join the family/i.test(b.textContent))?.click();
    return "ok";
  })()`);
  await sleep(4500);
  results.afterAcceptPath = await evaluate("location.pathname");
  results.afterAcceptNav = await evaluate(`(() => [...document.querySelectorAll('nav a')].map(a => a.textContent.trim()))()`);
  results.me = await evaluate(`fetch('/api/auth/me').then(r => r.json()).then(j => j.username + ':' + j.role)`);
  await shot("04-new-member-portal");
  await go("/people", 2500);
  results.newMemberCanSeeInvites = await evaluate(`[...document.querySelectorAll('h2')].some(h => /invitation links/i.test(h.textContent))`);
}
console.log(JSON.stringify(results, null, 2));
ws.close();

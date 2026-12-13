// Diagnose the chat provider state across navigation. Usage: node scripts/debug_chat_state.mjs [port]
const PORT = process.argv[2] || "9333";
const APP = "http://localhost:3000";
const list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
const target = list.find((t) => t.type === "page");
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
async function go(path, wait = 3000) {
  await send("Page.navigate", { url: `${APP}${path}` });
  await sleep(wait);
}
const state = `(() => ({
  url: location.pathname,
  stored: localStorage.getItem("cm_chat_session"),
  bubbles: [...document.querySelectorAll("li p")].map(p => p.textContent.trim()).filter(Boolean).slice(-4),
  historyCount: [...document.querySelectorAll("aside + * li, .lg\\\\:grid-cols-\\\\[260px_minmax\\\\(0\\\\,1fr\\\\)\\\\] li")].length
}))()`;

await send("Page.enable");
await send("Runtime.enable");
await go("/login");
await evaluate(`(() => {
  const set = (el, v) => { Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set.call(el, v); el.dispatchEvent(new Event("input", { bubbles: true })); };
  const inputs = [...document.querySelectorAll('input')];
  set(inputs.find(i => i.type !== "password"), "lakshmi");
  set(inputs.find(i => i.type === "password"), "Demo1234!");
  [...document.querySelectorAll('form button')].find(b => /sign in/i.test(b.textContent))?.click();
  return "ok";
})()`);
await sleep(3500);

await go("/ask");
console.log("loaded ask", JSON.stringify(await evaluate(state)));
await evaluate(`(() => { const b = [...document.querySelectorAll('button')].find(x => /new conversation/i.test(x.textContent)); if (b) b.click(); return !!b; })()`);
await sleep(2000);
console.log("after new", JSON.stringify(await evaluate(state)));

await evaluate(`(() => {
  const area = document.querySelector('textarea');
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(area), "value").set.call(area, "Remind me to buy flowers tomorrow");
  area.dispatchEvent(new Event("input", { bubbles: true }));
  [...document.querySelectorAll('form button')].find(b => /send/i.test(b.textContent)).click();
  return "sent";
})()`);
await sleep(6000);
console.log("after ask", JSON.stringify(await evaluate(state)));

await go("/people");
console.log("people", JSON.stringify(await evaluate(state)));
await go("/ask", 4500);
console.log("back", JSON.stringify(await evaluate(state)));

await evaluate("location.reload()");
await sleep(6000);
console.log("reloaded", JSON.stringify(await evaluate(state)));
ws.close();
process.exit(0);

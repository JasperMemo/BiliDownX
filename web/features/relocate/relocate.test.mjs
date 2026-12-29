import assert from "node:assert/strict";
import { mountRelocate } from "./relocate.js";

class Element {
  children = [];
  ownerDocument = { createElement: () => new Element() };
  setAttribute(key, value) { this[key] = value; }
  addEventListener(event, callback) { this[event] = callback; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
}

const calls = [];
function show(status, candidates, confirm = value => calls.push(value)) {
  const container = new Element();
  mountRelocate(container, { asset_id: "a", status, candidates }, confirm);
  return container.children;
}

for (const status of ["no_match", "copy", "present", "conflict"]) {
  const [message, list, button] = show(status, status === "copy" ? ["copy.mp4"] : []);
  assert.ok(message.textContent);
  assert.ok(button.disabled && list.disabled);
  if (status === "copy") assert.match(message.textContent, /副本/);
  await button.click();
}
const [message, list, button] = show("multiple", ["one", "two"]);
assert.ok(button.disabled);
await button.click();
assert.deepEqual(calls, []);
const [radio, text] = list.children[2].children;
assert.equal(text, "two");
radio.checked = true;
radio.change();
assert.equal(button.disabled, false);
const pending = button.click();
assert.ok(button.disabled && list.disabled);
assert.match(message.textContent, /正在/);
await button.click();
await pending;
assert.deepEqual(calls, [{ asset_id: "a", relative_path: "two" }]);
assert.match(message.textContent, /已更新/);

const [error, , retry] = show("matched", ["file"], () => { throw Error(); });
assert.equal(retry.disabled, false);
await retry.click();
assert.ok(retry.disabled);
assert.match(error.textContent, /失败/);

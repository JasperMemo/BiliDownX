import assert from "node:assert/strict";
import { mountRepair } from "./repair.js";

class Element {
  children = [];
  ownerDocument = { createElement: () => new Element() };
  setAttribute(name, value) { this[name] = value; }
  addEventListener(name, fn) { this[name] = fn; }
  append(node) { this.children.push(node); }
  replaceChildren(...nodes) { this.children = nodes; }
}

const local = { expected: true, kind: "danmaku", format: "ass", action: "derive_local", can_repair: true };
const remote = { ...local, kind: "cover", format: "jpg", action: "fetch_remote" };
const unavailable = { expected: true, kind: "subtitle", lang: "en", format: "srt", reason: "SOURCE_UNAVAILABLE" };
function show(items, confirm, primary = "verified") {
  const container = new Element();
  mountRepair(container, {
    archive_id: "archive", plan_digest: "digest", preset_snapshot: { root: "private" },
    primary_verified: primary === "verified", items: [{ primary: true, state: primary }, ...items],
  }, confirm);
  return container.children;
}

const calls = [];
const [main, list, button, status] = show([local, remote, unavailable], value => calls.push(value));
assert.match(main.textContent, /通过/);
assert.deepEqual(list.children.map(row => row.textContent), [
  "弹幕 ASS · 本地派生", "封面 JPG · 远程获取", "字幕 en SRT · 不可用",
]);
assert.match(button.textContent, /2 项/);
const submitted = button.click();
assert.match(status.textContent, /正在提交/);
await button.click();
await submitted;
await button.click();
assert.deepEqual(calls, [{ archive_id: "archive", plan_digest: "digest" }]);
assert.match(status.textContent, /已提交/);

for (const state of ["missing_at_path", "hash_changed", "inaccessible"]) {
  const [message, , blocked] = show([local], assert.fail, state);
  assert.doesNotMatch(message.textContent, /校验通过/);
  assert.ok(blocked.disabled);
  await blocked.click();
}
assert.ok(show([unavailable], assert.fail)[2].disabled);
assert.ok(show([local, { ...remote, reason: "REVIEW_EXISTING" }], assert.fail)[2].disabled);
let attempts = 0;
const [, , retry, feedback] = show([local], () => {
  if (++attempts === 1) throw new Error();
  throw Object.assign(new Error(), { status: 409 });
});
await retry.click();
assert.ok(!retry.disabled);
assert.match(feedback.textContent, /重试/);
await retry.click();
assert.ok(retry.disabled);
assert.match(feedback.textContent, /重新核验/);

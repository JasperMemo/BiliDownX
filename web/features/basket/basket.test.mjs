import assert from "node:assert/strict";
import { drawerState, renderDrawer, updateDrawer, visibleRows } from "./basket.js";

const source = { kind: "favorite", list_id: 7, title: "收藏夹" };
const first = { source, ref: "av1", p: 1, cid: 8, title: "<test>", overrides: { root_id: "special" } };
const selections = [
  first,
  { ...first, source: { kind: "up", mid: 4 }, overrides: {} },
  { ...first, ref: "av2", cid: 9 },
  { ...first, ref: "av3", cid: 10 },
];
const basket = { selections, defaults: {}, previous: null, revision: 5 };
const view = {
  pageSize: 1,
  page: 2,
  matches: item => item.ref !== "av3",
  complete: item => item.source.kind === "up",
};
let state = drawerState(basket);
function act(type, data = {}) {
  state = updateDrawer(state, { type, ...data }, view);
}
act("selectPage");
assert.deepEqual([...state.checked], [1]);
act("selectFiltered");
assert.deepEqual(state.checked, new Set([0, 1, 2]));
act("toggle", { index: 3 });
act("unfinished");
assert.deepEqual(visibleRows(state, view), { filtered: [0, 2], page: [2] });
act("invert");
assert.deepEqual(state.checked, new Set([1, 3]));
assert.equal(state.basket, basket);

act("removeSource", { source: { ...source }, index: 0 });
assert.deepEqual(state.basket.selections, selections.slice(1));
act("undo");
assert.deepEqual(state.basket.selections, selections);
assert.equal(state.basket.previous, null);
act("removeSource", { source });
assert.deepEqual(state.basket.selections, [selections[1]]);
act("undo");
act("applyDefaults", { defaults: { root_id: "another" } });
assert.equal(state.basket.selections[0].overrides.root_id, "special");
act("clear");
assert.equal(state.basket.selections.length, 0);
act("undo");
assert.deepEqual(state.basket.selections, selections);
assert.equal(state.basket.revision, 12);
act("conflict");
const stale = state;
act("clear");
assert.equal(state, stale);

const nodes = [];
const root = {
  ownerDocument: {
    createElement(tag) {
      const node = {
        tag,
        append() {},
        setAttribute(key, value) { this[key] = value; },
        addEventListener(event, listener) { this[event] = listener; },
      };
      nodes.push(node);
      return node;
    },
  },
  replaceChildren(child) { assert.equal(child.tag, "aside"); },
};
let action;
function draw() {
  nodes.length = 0;
  renderDrawer(root, state, event => { action = event; });
}
draw();
assert.ok(nodes.some(node => node.role === "alert"));
assert.ok(nodes.find(node => node.textContent === "清空").disabled);
nodes.find(node => node.textContent === "刷新草稿").click();
assert.equal(action.type, "refresh");
act("reload", { basket });
draw();
assert.equal(state.conflict, false);
assert.equal(nodes.filter(node => node.tag === "input").length, 4);
nodes.find(node => node.textContent === "移除来源").click();
assert.deepEqual(action, { type: "removeSource", source, index: 0 });

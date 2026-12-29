"""Exercise the jobs page with synthetic DOM nodes and a local in-memory API."""

from test_web_ui import javascript

PAGE = r"""
import { jobs } from "./js/jobs.js";
const flush = () => new Promise(resolve => setImmediate(resolve));
const timers = new Map();
globalThis.setTimeout = (fn, ms) => { timers.set(ms, fn); return ms; };
globalThis.clearTimeout = ms => timers.delete(ms);
const retry = {dataset: {action: "retry_failed"}, toggleAttribute() {}};
const items = {hidden: true, insertAdjacentHTML() {}, querySelectorAll: () => []};
const toggle = {setAttribute() {}};
const article = {
  querySelector: key => ({".items": items, ".text": toggle})[key],
  querySelectorAll: () => list.innerHTML.includes("data-action=\"retry_failed\"") ? [retry] : [],
};
const list = {
  children: [], insertAdjacentHTML() {},
  querySelectorAll: key => key === "article" ? [article] : [],
};
const root = {
  contains: () => true,
  querySelectorAll: () => [],
  querySelector: key => key === ".list" ? list : {classList: {toggle() {}}},
};
globalThis.document = {querySelector: key => key === "#jobs" ? root : {}};
let summary = {status: "cancelled", counts: {completed: 2, failed: 1, cancelled: 1},
               progress_percent: 100, downloaded_bytes: 50, estimated_bytes: 150};
let disconnect, receive;
const writes = [], prompts = [];
globalThis.confirm = message => { prompts.push(message); return true; };
const api = {
  async request(path, body) {
    if (body) {
      writes.push({path, body});
      return {status: "queued"};
    }
    if (path.startsWith("/jobs?")) return {jobs: [{job_id: "a", status: summary.status}]};
    if (path === "/jobs/a?detail=summary") return summary;
    assert.equal(path, "/jobs/a?detail=assets&limit=10&cursor=0");
    return {items: [
      {status: "failed", stage: "failed", error: {code: "ERR_VERIFY", failed_stage: "publishing"}},
      {status: "failed", stage: "failed", error: {code: "ERR_ENGINE_FAILED"}},
      {status: "retry_wait", stage: "retry_wait", next_retry: 1730000000},
    ]};
  },
  watch(id, update, done, lost) {
    receive = update;
    disconnect = lost;
    return {close() {}};
  },
};
"""


def test_details_and_retry_confirmation():
    javascript(
        PAGE
        + """
        const stop = jobs({api});
        await flush();
        assert.match(list.innerHTML, /100%/);
        assert.match(list.innerHTML, /成功 2 · 失败 1 · 取消 1/);
        assert.match(list.innerHTML, /剩余 未知/);
        assert.match(list.innerHTML, /已下载 50 B　估计总量 150 B/);
        await toggle.onclick();
        assert.match(items.innerHTML, /失败阶段 publishing/);
        assert.match(items.innerHTML, /失败阶段 未知/);
        assert.match(items.innerHTML, /需手动处理 · 错误码 ERR_VERIFY/);
        assert.ok(items.innerHTML.includes("等待自动重试 · 下次重试 " +
          new Date(1730000000000).toLocaleString("zh-CN")));
        summary = {status: "cancelled", counts: {failed: 3, cancelled: 2}};
        await Promise.all([retry.onclick(), retry.onclick()]);
        assert.deepEqual(prompts, ["重试失败 3 项及已取消 2 项？"]);
        assert.deepEqual(writes, [{path: "/jobs/a/retry_failed",
          body: {expected: {failed: 3, cancelled: 2}}}]);
        await flush();
        summary = {status: "running"};
        await retry.onclick();
        assert.equal(writes.length, 1);
        assert.equal(prompts.length, 1);
        stop();
        """
    )


def test_disconnect_uses_read_only_refresh_and_ignores_late_snapshot():
    javascript(
        PAGE
        + """
        summary = {status: "running", progress_percent: 40};
        const stop = jobs({api});
        await flush();
        assert.match(list.innerHTML, /40%/);
        disconnect();
        summary = {status: "failed", counts: {failed: 1}, progress_percent: 100};
        await timers.get(3500)();
        receive({status: "running", progress_percent: 10});
        assert.match(list.innerHTML, /100%/);
        assert.match(list.innerHTML, /重试失败项/);
        assert.equal(writes.length, 0);
        stop();
        """
    )

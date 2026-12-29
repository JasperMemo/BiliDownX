import { active, progress, states, time } from "./model.js";
import { $, $$, assetBadges, badge, busy, empty, errorText, esc, feedback, icon, pager, toast } from "./ui.js";

const filters = {
  全部: () => true,
  进行中: active,
  已完成: s => s === "completed",
  已暂停: s => s === "paused",
  失败: s => ["failed", "partial_failed"].includes(s),
};
const limit = 10;
const reason = item => item.error?.message || item.errors?.[0]?.message || item.error_message || item.error_code || "";
const retryable = status => ["failed", "partial_failed", "cancelled"].includes(status);
const bytes = value => Number.isFinite(value) && value >= 0 ? value.toLocaleString("zh-CN") + " B" : "未知";
const transfer = item => `已下载 ${bytes(item.downloaded_bytes)}　估计总量 ${bytes(item.estimated_bytes)}`;
function recovery(item) {
  const waiting = item.status === "retry_wait" || item.counts?.retry_wait;
  const manual = retryable(item.status);
  const next = item.next_retry > 0 ? new Date(item.next_retry * 1000).toLocaleString("zh-CN") : "未知";
  const code = item.error?.code || item.errors?.[0]?.code || item.error_code;
  return [
    waiting ? "等待自动重试 · 下次重试 " + next : "",
    manual ? "需手动处理" : "",
    code ? "错误码 " + code : "",
    reason(item),
  ].filter(Boolean).map(esc).join(" · ");
}
function meter(job) {
  const percent = progress(job.progress_percent);
  const speed = job.speed_bps == null ? "—" : (job.speed_bps / 1048576).toFixed(1) + " MiB/s";
  const eta = time(job.eta_sec ?? job.eta_seconds);
  const { completed = 0, skipped = 0, failed = 0, cancelled = 0 } = job.counts || {};
  return `<progress max="100" aria-label="任务进度" ${percent == null ? "" : `value="${percent}"`}></progress>
    <div class="between wrap"><strong>${percent == null ? "进度未知" : percent + "%"}</strong>
    <small>速度 ${esc(job.speed ?? speed)}　剩余 ${eta === "—" ? "未知" : eta}</small></div>
    <div>${transfer(job)}</div>
    ${job.counts ? `<div>成功 ${completed} · 失败 ${failed} · 取消 ${cancelled} · 已归档跳过 ${skipped}</div>` : ""}
    <div class="bad">${recovery(job)}</div>`;
}
function itemRow(item) {
  const failed = item.status === "failed" ? " · 失败阶段 " + esc(item.error?.failed_stage || "未知") : "";
  return `<div class="item">
    P${esc(item.p_index ?? "—")} · ${esc(item.title)} · ${esc(states[item.status] || item.status)}
    · 阶段 ${esc(item.stage || "未知")}${failed}
    <div>${transfer(item)}</div>
    <div class="tags">${assetBadges(item.assets || [])}<span class="bad">${recovery(item)}</span></div></div>`;
}
function card(job) {
  const running = active(job.status), paused = job.status === "paused";
  return `<article class="panel padded stack">
    <div class="between wrap"><h2>${esc(job.title || job.job_id)}</h2>
      ${badge(states[job.status] || job.status, running ? "blue" : job.status === "completed" ? "green" : "")}</div>
    <div class="meter">${meter(job)}</div>
    <div class="tags">${assetBadges(job.assets || [])}${esc(job.preset)}</div>
    <div class="between wrap"><button class="text" aria-expanded="false">子项明细</button>
    <div class="line">${running ? `<button data-action="pause">${icon("pause")}暂停</button>` : ""}
    ${paused ? `<button data-action="resume" data-remote>${icon("play")}恢复</button>` : ""}
    ${running || paused ? '<button data-action="cancel">取消</button>' : ""}
    ${retryable(job.status) && job.counts ? '<button data-action="retry_failed" data-remote>重试失败项</button>' : ""}</div></div>
    <div class="items stack" hidden></div></article>`;
}
export function jobs({ api, pendingJobs: pending = new Set() }) {
  const root = $("#jobs");
  root.innerHTML = `<div class="between wrap"><div class="tabs">${Object.keys(filters).map(label =>
    `<button>${label}</button>`).join("")}</div><button class="refresh">${icon("refresh")}刷新</button></div>
    <div class="feedback" role="status"></div><div class="stack list"></div>`;
  const list = $(".list", root), message = $(".feedback", root);
  let filter = "全部", offset = 0, generation = 0, timer;
  const streams = [], expanded = new Map();
  function stop() {
    generation++;
    clearTimeout(timer);
    streams.splice(0).forEach(stream => stream.close());
  }
  function attach(node, job, rev) {
    const id = job.job_id, path = "/jobs/" + encodeURIComponent(id);
    const toggle = $(".text", node), items = $(".items", node);
    let reading = false, requestId = 0;
    async function details(cursor, refresh = false) {
      const current = ++requestId;
      reading = true;
      expanded.set(id, cursor);
      toggle.setAttribute("aria-expanded", "true");
      items.hidden = false;
      if (!refresh) items.textContent = "读取中…";
      try {
        const data = await api.request(`${path}?detail=assets&limit=${limit}&cursor=${cursor}`);
        if (rev !== generation || current !== requestId || expanded.get(id) !== cursor) return;
        items.innerHTML = (data.items || []).map(itemRow).join("") || "暂无子项";
        items.insertAdjacentHTML("beforeend", pager(cursor, data.next_cursor, limit, data.total));
        for (const b of $$("[data-page]", items)) b.onclick = () => details(+b.dataset.page);
      } catch (err) {
        if (current === requestId && rev === generation) items.textContent = errorText(err);
      } finally {
        if (current === requestId) reading = false;
      }
    }
    toggle.onclick = () => {
      if (items.hidden) return details(0);
      expanded.delete(id);
      items.hidden = true;
      toggle.setAttribute("aria-expanded", "false");
    };
    if (expanded.has(id)) details(expanded.get(id));
    const actions = $$("[data-action]", node);
    for (const button of actions) {
      button.disabled = pending.has(id);
      button.onclick = async () => {
        const action = button.dataset.action;
        if (pending.has(id) || (action === "cancel" && !confirm("确认取消此任务？"))) return;
        pending.add(id);
        actions.forEach(b => busy(b, true));
        try {
          const body = {};
          if (action === "retry_failed") {
            const latest = await api.request(path + "?detail=summary");
            if (!root.contains(node) || root.hidden) return;
            const { failed = 0, cancelled = 0 } = latest.counts || {};
            if (!retryable(latest.status) || !(failed + cancelled)) throw Error("任务状态已变化，请查看最新进度");
            if (api.cooling?.()) throw Error("风控冷却中，请稍后手动重试");
            if (!confirm(`重试失败 ${failed} 项及已取消 ${cancelled} 项？`)) return;
            body.expected = { failed, cancelled };
          }
          const receipt = await api.request(path + "/" + action, body);
          toast(states[receipt.desired_state || receipt.status] || "操作已受理");
        } catch (err) {
          toast(err.status === 409 ? "任务状态已变化，请查看最新进度" : errorText(err));
        } finally {
          pending.delete(id);
          if (root.contains(list) && !root.hidden) load();
        }
      };
    }
    if (!active(job.status)) return;
    const poll = () => {
      if (rev !== generation || timer) return;
      timer = setTimeout(load, 3500);
    };
    const stream = api.watch(id, data => {
      if (rev !== generation) return;
      if (data.status && data.status !== job.status) return load();
      Object.assign(job, data);
      $(".meter", node).innerHTML = meter(job);
      if (expanded.has(id) && !reading) details(expanded.get(id), true);
    }, () => { if (rev === generation) load(); }, poll);
    if (stream) streams.push(stream);
    else poll();
  }
  async function load() {
    stop();
    timer = null;
    const rev = generation;
    for (const b of $$(".tabs button", root)) b.setAttribute("aria-pressed", b.textContent === filter);
    feedback(message, list.children.length ? "" : "正在读取任务…");
    try {
      let cursor = 0;
      const matches = [];
      do {
        const data = await api.request(`/jobs?limit=100&offset=${cursor}`);
        if (rev !== generation) return;
        matches.push(...data.jobs.filter(job => filters[filter](job.status)));
        if (data.next_cursor == null || data.next_cursor <= cursor) break;
        cursor = data.next_cursor;
      } while (true);
      feedback(message);
      if (offset >= matches.length) offset = 0;
      const page = matches.slice(offset, offset + limit);
      if (!api.demo) {
        await Promise.all(page.map(async job => {
          const data = await api.request("/jobs/" + encodeURIComponent(job.job_id) + "?detail=summary");
          Object.assign(job, data);
        }));
        if (rev !== generation) return;
      }
      list.innerHTML = page.map(card).join("") || (filter === "全部" ?
        empty("暂无任务", "通过新建任务开始归档。") : empty("没有匹配的任务", "请选择其他状态。"));
      list.insertAdjacentHTML("beforeend", pager(offset, offset + limit < matches.length ? offset + limit : null, limit, matches.length));
      for (const b of $$("[data-page]", list)) b.onclick = () => { offset = +b.dataset.page; load(); };
      $$("article", list).forEach((node, i) => attach(node, page[i], rev));
      if (!timer && page.some(job => pending.has(job.job_id))) timer = setTimeout(load, 3500);
    } catch (err) {
      if (rev !== generation) return;
      feedback(message, errorText(err), true);
      timer = setTimeout(load, 3500);
    }
  }
  for (const b of $$(".tabs button", root)) b.onclick = () => { filter = b.textContent; offset = 0; load(); };
  $(".refresh", root).onclick = load;
  load();
  return stop;
}

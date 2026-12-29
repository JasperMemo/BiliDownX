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
function meter(job) {
  const percent = progress(job.progress_percent);
  const speed = job.speed_bps == null ? "—" : (job.speed_bps / 1048576).toFixed(1) + " MiB/s";
  return `<progress max="100" aria-label="任务进度" ${percent == null ? "" : `value="${percent}"`}></progress>
    <div class="between wrap"><strong>${percent == null ? "进度未知" : percent + "%"}</strong>
    <small>速度 ${esc(job.speed ?? speed)}　剩余 ${time(job.eta_sec ?? job.eta_seconds)}</small></div>`;
}
function card(job) {
  const running = active(job.status), paused = job.status === "paused";
  return `<article class="panel padded stack">
    <div class="between wrap"><h2>${esc(job.title || job.job_id)}</h2>
      ${badge(states[job.status] || job.status, running ? "blue" : job.status === "completed" ? "green" : "")}</div>
    <div class="meter">${meter(job)}</div>
    <div class="tags">${assetBadges(job.assets || [])}${esc(job.preset)}</div>
    ${reason(job) ? `<div class="bad">${esc(reason(job))}</div>` : ""}
    <div class="between wrap"><button class="text" aria-expanded="false">子项明细</button>
    <div class="line">${running ? `<button data-action="pause">${icon("pause")}暂停</button>` : ""}
    ${paused ? `<button data-action="resume" data-remote>${icon("play")}恢复</button>` : ""}
    ${running || paused ? '<button data-action="cancel">取消</button>' : ""}</div></div>
    <div class="items stack" hidden></div></article>`;
}
export function jobs({ api }) {
  const root = $("#jobs");
  root.innerHTML = `<div class="between wrap"><div class="tabs">${Object.keys(filters).map(label =>
    `<button>${label}</button>`).join("")}</div><button class="refresh">${icon("refresh")}刷新</button></div>
    <div class="feedback" role="status"></div><div class="stack list"></div>`;
  const list = $(".list", root), message = $(".feedback", root);
  let filter = "全部", offset = 0, generation = 0, timer;
  const streams = [], expanded = new Map(), pending = new Set();
  function stop() {
    generation++;
    clearTimeout(timer);
    streams.splice(0).forEach(stream => stream.close());
  }
  function attach(node, job, rev) {
    const id = job.job_id, path = "/jobs/" + encodeURIComponent(id);
    const toggle = $(".text", node), items = $(".items", node);
    async function details(cursor) {
      expanded.set(id, cursor);
      toggle.setAttribute("aria-expanded", "true");
      items.hidden = false;
      items.textContent = "读取中…";
      try {
        const data = await api.request(`${path}?detail=assets&limit=${limit}&cursor=${cursor}`);
        if (rev !== generation || expanded.get(id) !== cursor) return;
        items.innerHTML = (data.items || []).map(item => `<div class="item">
          P${esc(item.p_index ?? "—")} · ${esc(item.title)} · ${esc(item.stage)} · ${esc(states[item.status] || item.status)}
          <div class="tags">${assetBadges(item.assets || [])}<span class="bad">${esc(reason(item))}</span></div></div>`).join("") || "暂无子项";
        items.insertAdjacentHTML("beforeend", pager(cursor, data.next_cursor, limit, data.total));
        for (const b of $$("[data-page]", items)) b.onclick = () => details(+b.dataset.page);
      } catch (err) { items.textContent = errorText(err); }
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
          const receipt = await api.request(path + "/" + action, {});
          toast(states[receipt.desired_state || receipt.status] || "操作已受理");
        } catch (err) { toast(errorText(err)); }
        finally {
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
      Object.assign(job, data);
      $(".meter", node).innerHTML = meter(job);
      if (!active(job.status)) load();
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
      list.innerHTML = page.map(card).join("") || (filter === "全部" ?
        empty("暂无任务", "通过新建任务开始归档。") : empty("没有匹配的任务", "请选择其他状态。"));
      list.insertAdjacentHTML("beforeend", pager(offset, offset + limit < matches.length ? offset + limit : null, limit, matches.length));
      for (const b of $$("[data-page]", list)) b.onclick = () => { offset = +b.dataset.page; load(); };
      $$("article", list).forEach((node, i) => attach(node, page[i], rev));
    } catch (err) {
      if (rev === generation) feedback(message, errorText(err), true);
    }
  }
  for (const b of $$(".tabs button", root)) b.onclick = () => { filter = b.textContent; offset = 0; load(); };
  $(".refresh", root).onclick = load;
  load();
  return stop;
}

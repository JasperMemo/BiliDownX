import { mountRelocate } from "../features/relocate/relocate.js";
import { mountRepair } from "../features/repair/repair.js";
import { preview, validatePreset } from "./model.js";
import { $, $$, assetBadges, assetFields, assetStatus, badge, busy, empty, errorText, esc, feedback, icon,
  options, pager, presetLabel, readAssets, toast } from "./ui.js";

function checkedTime(seconds) {
  return seconds ? "核验于 " + new Date(seconds * 1000).toLocaleString("zh-CN") : "";
}
function entry(row, scan) {
  const assets = (row.assets || []).map(asset => {
    const result = scan?.assets.get(asset.asset_id);
    if (!result || result.created !== asset.created) return asset;
    const state = asset.state === "inaccessible" ? asset.state : result.state;
    return { ...asset, ...result, state };
  });
  const media = assets.find(a => ["video", "audio"].includes(a.kind));
  const probe = media?.probe || row.probe || {};
  const quality = probe.quality || (probe.height ? probe.height + "p" : "画质未知");
  const codec = probe.codec || probe.video_codec || probe.audio_codec || "编码未知";
  const when = assets.find(a => a.checked_at)?.checked_at;
  const issues = new Set(assets.filter(a => a.state && !["verified", "unverified"].includes(a.state)));
  let status = badge("暂无已登记资产");
  if (issues.size) status = badge("异常 " + issues.size, "bad");
  else if (assets.some(a => a.state !== "verified")) status = badge("已记录·待核验");
  else if (assets.length) status = badge("已登记资产核验通过", "green");
  return `<article class="panel padded stack">
    <div class="between wrap"><h2>${esc(row.title || row.bvid)}</h2>
      ${status}</div>
    <div class="meta">${esc([row.uploader, media?.kind === "video" && quality, media && codec,
      checkedTime(when)].filter(Boolean).join(" · "))}</div>
    <code>${esc(row.archive_id)}</code>
    ${assets.map(a => `<div><div class="tags">${badge((a.primary ?? (a === media)) ? "主件" : "附件")}${assetBadges([a])}
      ${esc([a.lang, a.format].filter(Boolean).join(" · "))}
      ${badge(assetStatus(a.state, a.diagnostic), issues.has(a) ? "bad" : "")}</div>
      <code>${esc(a.abs_path)}</code>
      ${a.asset_id ? `<details><summary>重新定位</summary>
        <form class="stack" data-locate="${esc(a.asset_id)}">
          <label>同一归档根目录内的相对路径，每行一个
            <textarea required rows="2" placeholder="新目录/文件名"></textarea>
          </label><button>核对候选文件</button>
        </form><div class="location stack" role="status"></div></details>` : ""}</div>`).join("")}
    ${row.archive_id ? `<div class="stack"><button data-repair="${esc(row.archive_id)}">核验并仅补附件</button>
      <div class="repair stack" role="status"></div></div>` : ""}</article>`;
}
function renderReport(result, scans) {
  if (result.checked === 0) return '<div class="notice">暂无已登记资产可供核验。</div>';
  const issues = result.diagnostics || result.issues || [];
  const counts = result.checked == null ? "" :
    `已检查 ${esc(result.checked)} · 哈希核验 ${esc(result.hashed)} · 流检查 ${esc(result.probed)} · `;
  return `<div class="notice">全库已登记资产 · ${esc(checkedTime(result.checked_at))}
    ${counts}检查复用 ${esc(result.reused ?? result.skipped ?? 0)} · 异常 ${issues.length}
    ${issues.map(i => {
      const asset = scans.get(i.archive_id)?.assets.get(i.asset_id);
      return `<div class="bad">${esc(i.archive_id)} ${assetBadges([i.kind || asset?.kind || "资产"])}
        ${esc(i.asset_id || i.abs_path)} · ${esc(assetStatus(asset?.state, i.reason))}</div>`;
    }).join("")}</div>`;
}
export function library({ api }) {
  const root = $("#library");
  root.innerHTML = `<div class="between wrap"><form class="line grow"><input aria-label="标题或 UP 主" placeholder="搜索标题或 UP 主">
      <button>${icon("search")}搜索</button></form>
    <div class="line"><button data-verify="quick" title="跳过未变化的文件">增量巡检</button>
      <button data-verify="deep" title="额外检查媒体流">深度巡检</button></div></div>
    <div class="feedback" role="status"></div><div class="report"></div>
    <div class="list stack"></div>`;
  const list = $(".list", root), message = $(".feedback", root), input = $("input", root);
  const buttons = $$("[data-verify]", root);
  const report = $(".report", root);
  let query = "", revision = 0, offset = 0;
  let scans = new Map();
  async function load(page = 0) {
    const rev = ++revision;
    offset = page;
    buttons.forEach(btn => busy(btn, false));
    feedback(message);
    try {
      const data = await api.request(`/library?query=${encodeURIComponent(query)}&limit=10&offset=${offset}`);
      if (rev !== revision) return;
      const pages = pager(offset, data.next_cursor, 10, data.total);
      list.innerHTML = data.entries.map(row => entry(row, scans.get(row.archive_id))).join("") + pages;
      if (!data.entries.length) {
        if (offset || data.total) list.innerHTML = empty("本页暂无可显示的档案", "请检查归档目录是否可访问。") + pages;
        else if (query) {
          list.innerHTML = empty("未找到匹配的归档", "请尝试其他标题或 UP 主。") + '<button class="text">清除搜索</button>';
          $("button", list).onclick = () => { input.value = query = ""; load(); };
        } else list.innerHTML = empty("媒体库为空", "完成归档后，可在这里查看文件和巡检结果。") +
          '<a href="#workspace">返回视频解析</a>';
      }
      for (const b of $$("[data-page]", list)) b.onclick = () => load(+b.dataset.page);
    } catch (err) { if (rev === revision) feedback(message, errorText(err), true); }
  }
  list.onsubmit = async event => {
    event.preventDefault();
    const form = event.target, button = $("button", form), panel = form.nextElementSibling;
    if (button.disabled) return;
    const input = $("textarea", form);
    const candidates = input.value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
    if (!candidates.length || candidates.length > 100 ||
        candidates.some(name => /^(?:[\\/]|[a-z]:)|:|(?:^|[\\/])\.\.(?:[\\/]|$)/i.test(name))) {
      return feedback(panel, "请填写 1–100 个同根相对路径", true);
    }
    const rev = revision;
    busy(button, true);
    input.disabled = true;
    feedback(panel, "正在核对文件内容…");
    try {
      const result = await api.libraryLocate({ asset_id: form.dataset.locate, candidates });
      if (rev !== revision) return;
      mountRelocate(panel, result, async selection => {
        busy(button, true);
        input.disabled = true;
        try {
          await api.libraryLocate(selection);
          if (rev !== revision) return;
          scans.delete(result.archive_id);
          report.replaceChildren();
          toast("已更新归档位置");
          await load(offset);
        } finally {
          busy(button, false);
          input.disabled = false;
        }
      });
      input.oninput = () => panel.replaceChildren();
    } catch (err) { feedback(panel, errorText(err), true); }
    finally {
      busy(button, false);
      input.disabled = false;
    }
  };
  list.onclick = async event => {
    const button = event.target.closest("[data-repair]");
    if (!button || button.disabled) return;
    const panel = button.nextElementSibling;
    feedback(panel, "正在核验主件和附件…");
    busy(button, true);
    try {
      const plan = await api.libraryRepair({ archive_id: button.dataset.repair });
      mountRepair(panel, plan, async ({ archive_id, plan_digest }) => {
        busy(button, true);
        try {
          const receipt = await api.libraryRepair({ archive_id, plan_digest });
          toast(`已创建补件任务 ${receipt.job_id}`);
        } finally { busy(button, false); }
      });
    } catch (err) { feedback(panel, errorText(err), true); }
    finally { busy(button, false); }
  };
  $("form", root).onsubmit = e => {
    e.preventDefault();
    query = input.value.trim();
    load();
  };
  for (const b of buttons) b.onclick = async () => {
    const rev = ++revision;
    buttons.forEach(btn => busy(btn, true));
    feedback(message, "正在巡检本机文件…");
    const deep = b.dataset.verify === "deep";
    try {
      const result = await api.request("/library/verify", { incremental: !deep, deep });
      if (rev !== revision) return;
      scans = new Map((result.entries || []).map(row => [row.archive_id,
        { assets: new Map(row.assets.map(a => [a.asset_id, a])) }]));
      report.innerHTML = renderReport(result, scans);
      await load(offset);
    } catch (err) {
      if (rev !== revision) return;
      buttons.forEach(btn => busy(btn, false));
      feedback(message, errorText(err), true);
    }
  };
  load();
  return () => { revision++; };
}

function describe(fields) {
  return Object.entries(fields).map(([label, value]) => `<div><small>${label}</small>
    <code>${esc(typeof value === "object" && value ? JSON.stringify(value) : value ?? "未知")}</code></div>`).join("");
}
function editor(app, form, roots, name) {
  const preset = app.presets.find(p => p.preset_id === name) || app.presets[0];
  const entries = Object.fromEntries(app.presets.map(p => [p.preset_id, presetLabel(p)]));
  form.innerHTML = `<h2>${icon("sliders")}下载预设</h2>
    <label>选择预设<select name="preset">${options(entries, preset.preset_id)}</select></label>
    <small>${preset.is_builtin ? "内置预设只读，填写新名称以保存副本。" : "保留名称更新当前预设，修改名称另存副本。"}</small>
    <div class="two"><label>预设名称<input name="presetName" required maxlength="48" placeholder="my_archive"
      value="${preset.is_builtin ? "" : esc(preset.preset_id)}"></label>
    <label>归档根目录<select name="root_id" required>${options(roots, preset.root_id)}</select></label></div>
    <label>相对路径模板<input required name="naming_template" maxlength="180" value="${esc(preset.naming_template)}"></label>
    <code class="preview"></code>
    ${assetFields(preset)}
    <div class="feedback" role="alert"></div><button class="primary" ${Object.keys(roots).length ? "" : "disabled"}>保存预设</button>`;
  const f = form.elements, message = $(".feedback", form);
  f.preset.onchange = () => editor(app, form, roots, f.preset.value);
  function render() {
    const node = $(".preview", form);
    try { feedback(node, preview(f.naming_template.value, f.presetName.value || preset.preset_id)); }
    catch (err) { feedback(node, err.message, true); }
  }
  f.naming_template.oninput = f.presetName.oninput = render;
  render();
  form.onsubmit = async e => {
    e.preventDefault();
    const button = $("button", form);
    if (button.disabled) return;
    const name = f.presetName.value, naming_template = f.naming_template.value;
    try {
      validatePreset(name, naming_template);
      const update = name === preset.preset_id;
      if (!update && app.presets.some(p => p.preset_id === name)) throw Error("该名称已存在，请先选择对应预设");
      const { engine, assets, audio_format, audio_policy } = readAssets(form);
      const format = audio_format ? { audio_codec: audio_format === "m4a" ? "aac" : audio_format, audio_policy } : {};
      busy(button, true);
      f.preset.disabled = true;
      await app.api.request(update ? "/presets/" + name : "/presets",
        { name, base: preset.base, root_id: f.root_id.value, naming_template, engine, assets, format }, update ? "PUT" : "POST");
      await app.refreshPresets(name);
      editor(app, form, roots, name);
      toast("已保存预设");
    } catch (err) { feedback(message, errorText(err), true); }
    finally { busy(button, false); f.preset.disabled = false; }
  };
}
export function settings(app) {
  const root = $("#settings");
  root.innerHTML = `<div class="grid"><form class="panel padded stack">正在读取预设…</form>
    <aside class="stack"><div class="panel padded stack"><h2>${icon("user")}账号</h2>
    <button></button></div><div class="panel padded stack info"></div></aside></div>`;
  const form = $("form", root), info = $(".info", root), account = $("aside button", root);
  app.updateIdentity = () => { account.textContent = app.loggedIn ? app.identity + " · 注销" : "扫码登录"; };
  app.updateIdentity();
  account.onclick = () => $("#account").click();
  Promise.all([app.api.request("/settings"), app.api.request("/health").catch(() => ({}))])
    .then(([data, health]) => {
      const roots = data.roots || {};
      const choices = Array.isArray(roots) ? Object.fromEntries(roots.map(r => typeof r === "string" ?
        [r, r] : [r.root_id, r.path || r.root_id])) : roots;
      info.innerHTML = `<h2>${icon("folder")}工作区</h2>` + describe({
        "Home": data.home ?? app.boot.home, "已登记目录": choices, "隔离状态": data.isolation ?? data.isolated,
        "SQLite": data.sqlite_version ?? health.sqlite_version, "引擎版本": data.engines ?? data.engine_versions,
        "工作进程": health.worker_state, "FFmpeg": health.ffmpeg_available,
      });
      editor(app, form, choices, app.defaultPreset);
    }).catch(err => feedback(form, errorText(err), true));
}

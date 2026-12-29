import { ExploreNavigation } from "../features/explore/navigation.mjs";
import { drawerState, renderDrawer, updateDrawer, visibleRows } from "../features/basket/basket.js";
import { mountTracks, sizeHint, trackPanel } from "../features/tracks/tracks.mjs";
import { codecCandidates, codecHint, collection, offlinePreview, parseParts, pathPreview, qualityNames, time } from "./model.js";
import { $, $$, assetFields, badge, busy, empty, errorText, esc, feedback, icon,
  options, presetLabel, readAssets, toast } from "./ui.js";

const example = "BV1xx411c7mD";
const maxBytes = 2 * 1024 * 1024;

function batch(node, api, submitted) {
  node.innerHTML = `<form class="stack">
    <div class="drop">
      ${icon("upload")}<strong>拖放 Manifest 至此，或 <button type="button" class="text">选择文件</button></strong>
      <small>JSON、YAML、JSONL · UTF-8 · 最大 2 MiB</small>
      <input type="file" hidden accept=".json,.yaml,.yml,.jsonl">
    </div>
    <label>清单内容<textarea required rows="6" spellcheck="false" placeholder='{"items":["BV1xx411c7mD", "av170001"]}'></textarea></label>
    <div class="between wrap">
      <select aria-label="清单格式"><option value="json">JSON</option><option value="yaml">YAML</option><option value="jsonl">JSONL</option></select>
      <div class="line"><button value="check">静态校验</button><button class="primary" value="go" data-remote disabled>提交批量任务</button></div>
    </div>
    <div role="status" class="feedback"></div><div class="report"></div>
  </form>`;
  const area = $("textarea", node), format = $("select", node), drop = $(".drop", node);
  const file = $("input", drop), report = $(".report", node), message = $(".feedback", node);
  const go = $('[value="go"]', node), validate = $('[value="check"]', node);
  let revision = 0, checked = -1;
  function invalidate() {
    revision++;
    go.disabled = true;
    report.replaceChildren();
    feedback(message);
  }
  area.oninput = format.onchange = invalidate;
  $("button", drop).onclick = () => file.click();
  async function read(f) {
    if (!f) return;
    invalidate();
    const rev = revision;
    try {
      const ext = f.name.split(".").pop().toLowerCase();
      if (!["json", "jsonl", "yaml", "yml"].includes(ext)) throw Error("请选择 JSON、JSONL 或 YAML 文件");
      if (f.size > maxBytes) throw Error("文件超过 2 MiB");
      const content = new TextDecoder("utf-8", { fatal: true }).decode(await f.arrayBuffer());
      if (rev !== revision) return;
      format.value = ext === "yml" ? "yaml" : ext;
      area.value = content;
    } catch (err) { feedback(message, err.message, true); }
    finally { file.value = ""; }
  }
  file.onchange = () => read(file.files[0]);
  drop.ondragover = e => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = e => { e.preventDefault(); drop.classList.remove("over"); read(e.dataTransfer.files[0]); };
  $("form", node).onsubmit = async e => {
    e.preventDefault();
    const submit = e.submitter === go;
    if (validate.disabled || (submit && checked !== revision)) return;
    const payload = { content: area.value, format: format.value };
    if (!payload.content.trim() || new Blob([payload.content]).size > maxBytes) {
      return feedback(message, "请填写不超过 2 MiB 的非空清单", true);
    }
    const rev = revision;
    if (!submit) checked = -1;
    busy(validate, true);
    go.disabled = true;
    feedback(message, submit ? "正在提交…" : "正在校验…");
    try {
      const data = await api.request(submit ? "/batch/submit" : "/batch/validate", payload);
      if (submit) {
        checked = -1;
        feedback(message, "已提交");
        submitted(data);
      } else if (rev === revision) {
        if (data.valid === false || data.errors?.length) throw Error(data.errors?.[0]?.message || "清单未通过校验");
        if ((data.accepted_inputs ?? data.items?.length) > 500) throw Error("最多支持 500 个输入");
        checked = rev;
        feedback(message, "静态校验通过，远端内容将在任务中展开");
        report.innerHTML = `<div class="notice">
          ${esc(offlinePreview(data))}
          ${(data.path_previews || (data.path_preview ? [data.path_preview] : [])).map(path =>
            `<div>${esc(path.preset)} · ${esc(pathPreview(path))}</div>`).join("")}
          <div class="tags">${(data.source_kinds || []).map(k => badge(k, "blue")).join("")}</div>
          ${(data.items || data.details || []).map(i => `<div>${esc(i.input ?? JSON.stringify(i))} ${esc(i.preset)}</div>`).join("")}
        </div>`;
      }
    } catch (err) { if (rev === revision) feedback(message, errorText(err), true); }
    finally { busy(validate, false); go.disabled = checked !== revision; }
  };
}

function cover(src) {
  if (!/^https:\/\/i[0-9]+\.hdslb\.com\/|^\/static\/art\//i.test(src)) return "";
  return `<img src="${esc(src)}" alt="" referrerpolicy="no-referrer">`;
}

const qualityLabel = id => qualityNames[id] || `档位 ${id}`;

export function specification(data) {
  const part = data.inspected_part;
  const advertised = data.advertised_qualities || [], available = data.available_qualities || [];
  const missing = advertised.filter(id => !available.includes(id));
  const row = ids => ids.map(id => badge(qualityLabel(id))).join("") || "未返回";
  const video = (data.tracks || []).filter(t => t.type === "video");
  const rates = [...new Set(video.map(t => t.frame_rate ? `${t.frame_rate} fps` : "未知"))];
  const cid = part?.cid ?? data.cid;
  return `<section class="panel padded stack">
    <h2>仅查看 P${esc(part?.page ?? data.p_index ?? 1)} · ${esc(part?.title || data.p_title || "未命名")}
      ${cid ? " · CID " + esc(cid) : ""}</h2>
    ${data.already_archived ? badge("有记录·待核验") : ""}
    <div class="tags">平台宣称 ${row(advertised)}</div>
    <div class="tags">实返可选 ${row(available)}</div>
    <div>帧率 ${esc(rates.join(" / ") || "未知")}</div>
    ${missing.length ? `<p>本次未返回可选流，以下档位不可用：${esc(missing.map(qualityLabel).join("、"))}。请核对登录状态、账号权益和片源限制。</p>` : ""}
    <p>严格 4K 归档需登录并具备相应权益。${available.includes(120) ? "" : "当前分 P 未返回 4K 档位，严格 4K 下载将失败。"}其他分 P 的规格需分别确认。</p>
    ${data.subtitle_error?.code === "ERR_AUTH_REQUIRED" ? "<p>查看字幕需登录。</p>" : ""}
    ${data.available_subtitle_langs?.length ? `<div>字幕 ${esc(data.available_subtitle_langs.join("、"))}</div>` : ""}
  </section>`;
}

export function encodingPanel(data) {
  const candidates = codecCandidates(data);
  if (!candidates.length && !trackPanel(data)) return "";
  const qualities = [...new Set(candidates.map(c => c.quality))];
  const audio = data.tracks.filter(t => t.type === "audio" && t.codecs)
    .map(t => t.codecs + (t.bandwidth > 0 ? ` · ${t.bandwidth / 1000} kb/s` : ""));
  return `<section class="panel padded stack" id="encoding">
    <h2>编码用途提示 · 仅核验组合 · P${esc(data.inspected_part?.page ?? data.p_index ?? 1)}</h2>
    <div id="tracks" class="stack"><label>用途
      <select id="purpose">${options({ play: "通用播放", source: "保留素材", space: "节省空间" }, "play")}</select></label>
    ${candidates.some(c => c.codec === "HEVC") ? '<label class="check" hidden><input type="checkbox" id="hevc">已确认目标软件支持 HEVC</label>' : ""}
    <small>${sizeHint}</small></div>
    <p id="editing" hidden>剪辑兼容性待验证，请确认剪辑软件支持原始编码和动态范围。</p>
    <div role="status" id="advice"></div>
    <details><summary>高级选项 · 编码与参数</summary><div class="stack">
      <small>手动偏好仅用于提示，实际下载由预设决定。</small>
      ${qualities.map(id => {
        const group = candidates.filter(c => c.quality === id);
        const codecs = [...new Set(group.map(c => c.codec))];
        const choices = Object.fromEntries(codecs.map(name => [name, name]));
        return `<label>${esc(id ? qualityLabel(id) : "视频")} · 手动偏好
          <select class="preference" data-quality="${esc(id ? qualityLabel(id) : "视频")}">${options({ "": "按用途提示", ...choices }, "")}</select></label>
          ${group.map(c => `<div>${esc([c.codec, ...c.details].join(" · "))}</div>`).join("")}`;
      }).join("")}
      ${audio.length ? `<div>音频 ${esc(audio.join(" / "))}</div>` : ""}
      ${candidates.some(c => c.codec === "AV1") ? "<small>仅在已确认目标软件支持时选用 AV1。</small>" : ""}
    </div></details>
  </section>`;
}

export function bindEncoding(panel, data, api, download) {
  const root = $("#tracks", panel);
  let selection, revision = 0;
  mountTracks(root, data, value => {
    selection = value;
    revision++;
    const result = $("#track-result", root);
    if (result) feedback(result);
  });
  const purpose = $('[name="purpose"]', root), support = $('[name="support"]', root);
  if (!purpose) return;
  const details = $("details", root);
  details.insertAdjacentHTML("beforeend", `<small>仅核验组合。手选轨道只用于检查，下载按预设执行。</small>
    <button type="button" id="track-check">核验轨道组合</button>
    <div role="status" id="track-result"></div>`);
  const check = $("#track-check", root), result = $("#track-result", root);
  check.onclick = async () => {
    const constraints = {};
    const video = data.tracks[selection.video], audio = data.tracks[selection.audio];
    if (video) {
      const codec = $('[name="video"]', root).selectedOptions[0].dataset.codec;
      if (codec) constraints.codec = codec;
      if (video.height) constraints.height = video.height;
      if (video.frame_rate && !video.vfr && !video.variable_frame_rate && !video.variableFrameRate) {
        constraints.fps = String(video.frame_rate);
      }
      if (video.dynamic_range) constraints.dynamic_range = video.dynamic_range;
    }
    if (audio) {
      const codec = $('[name="audio"]', root).selectedOptions[0].dataset.codec;
      if (codec) constraints.audio_codec = codec;
      if (audio.id) constraints.audio_id = audio.id;
    }
    if (!Object.keys(constraints).length) return feedback(result, "请选择有可核验参数的轨道", true);
    const rev = ++revision;
    const engine = download.elements.engine.value;
    busy(check, true);
    feedback(result, "正在核验…");
    try {
      const plan = await api.tracksPlan({
        bvid: data.bvid, cid: data.inspected_part?.cid ?? data.cid, engine, constraints,
      });
      if (rev === revision) feedback(result, [engine, "仅核验组合", "匹配成功", plan.video.codec,
        plan.video.height && plan.video.height + "p", plan.audio?.codec].filter(Boolean).join(" · "));
    } catch (err) {
      if (rev === revision) feedback(result, errorText(err), true);
    } finally { busy(check, false); }
  };
  download.onchange = () => { revision++; feedback(result); };
  const preferences = $$(".preference", panel);
  function update() {
    $("#editing", panel).hidden = purpose.value !== "source";
    $("#advice", panel).hidden = selection.video !== null;
    $('[role="status"]', root).hidden = preferences.length > 0 && selection.video === null;
    $("#advice", panel).textContent = preferences.map(select => {
      const codecs = [...select.options].map(option => option.value);
      const hint = codecHint(codecs, purpose.value, support?.checked, select.value);
      return `${select.dataset.quality} · ${hint}`;
    }).join("。");
  }
  panel.onchange = update;
  update();
}

const trackNotice = "手选轨道仅用于检查，未绑定到下载。";

function outputSummary(preset, policy) {
  if (!preset) return `${policy.preset} · 预设信息不可用`;
  const parts = [presetLabel(preset)];
  const engine = policy.engine || preset.engine;
  if (engine) parts.push(engine === "yt_dlp" ? "yt-dlp" : engine);
  if (preset.mode === "assets_only" || preset.base === "ai_transcript") {
    parts.push("仅附件");
  } else if (preset.mode === "audio_only" || preset.base === "audio_podcast") {
    const codec = policy.format?.audio_codec || preset.format?.audio_codec || "aac";
    parts.push(codec === "aac" ? "M4A · AAC 原样复制" : codec.toUpperCase() + " 转码");
  } else {
    if (preset.quality) parts.push(qualityLabel(preset.quality));
    if (preset.container) parts.push(preset.container.toUpperCase());
    parts.push("视频编码 " + (preset.video_codec || preset.codec || "自动"));
  }
  const assets = policy.assets || preset.assets || {};
  const extras = [];
  for (const [name, value] of [["封面", assets.cover], ["字幕", assets.subtitles], ["弹幕", assets.danmaku]]) {
    if (value && value !== "none") extras.push(value === true ? name : name + " " + value.toUpperCase());
  }
  if (assets.metadata_json) extras.push("元数据");
  if (assets.nfo) extras.push("NFO");
  if (extras.length) parts.push(extras.join("、"));
  return parts.join(" · ");
}

function basketSummary(basket, app) {
  const groups = new Map();
  for (const item of basket.selections) {
    const policy = { ...basket.defaults };
    for (const [key, value] of Object.entries(item.overrides || {})) {
      if (value != null) policy[key] = value;
    }
    policy.preset ||= app.defaultPreset || "archive_1080p";
    const preset = app.presets?.find(p => p.preset_id === policy.preset);
    const summary = outputSummary(preset, policy);
    groups.set(summary, (groups.get(summary) || 0) + 1);
  }
  if (!groups.size) return "";
  const rows = Array.from(groups, ([summary, count]) => `${count} 条 · ${summary}`);
  return ["全篮生效预设", ...rows, trackNotice].join("\n");
}

export function basketDrawer(api, submitted, app = {}) {
  const dialog = $("#basket"), draft = $("#draft"), status = $(".feedback", dialog);
  const preview = $("#basket-preview"), submit = $("#basket-submit"), remove = $("#remove-checked");
  const prev = $("#basket-prev"), next = $("#basket-next"), report = $("#basket-report");
  let state = drawerState({ revision: 0, selections: [] });
  let loading = false, plan, key, restore, previewRevision = 0;
  const summary = $("#basket-summary");
  const completed = new Set();
  const view = { page: 1, pageSize: 50, complete: item => completed.has(JSON.stringify(item)) };

  function render() {
    const count = visibleRows(state, view).filtered.length;
    const pages = Math.max(1, Math.ceil(count / view.pageSize));
    view.page = Math.min(pages, view.page);
    // A refreshed server snapshot may describe another window's last edit.
    // Only offer this page's acknowledged removals after a batch operation.
    const basket = restore ? { ...state.basket, previous: restore.length ? restore : null } : state.basket;
    renderDrawer(draft, { ...state, basket }, dispatch, view);
    summary.textContent = state.conflict ? "" : basketSummary(state.basket, app);
    $("#basket-page").textContent = `${view.page} / ${pages}`;
    prev.disabled = view.page === 1;
    next.disabled = view.page === pages;
    remove.disabled = state.conflict || !state.checked.size;
    preview.disabled = state.conflict || !state.basket.selections.length;
    submit.disabled = state.conflict || !plan?.targets.length || Boolean(plan.unresolved.length);
    const actions = { download: "下载", skip: "已完成", repair: "补件", confirm: "需确认" };
    report.innerHTML = plan ? `<div class="notice">${Object.entries(plan.counts).map(([name, n]) =>
      `${actions[name]} ${n}`).join(" · ")}
      ${plan.unresolved.map(row => `<div class="bad">${esc(row.selection.ref)} · ${esc(row.code)}</div>`).join("")}
      ${plan.targets.map(row => `<div>${esc(row.ref)} · ${actions[row.action]}
        ${row.directory ? `<code>${esc(row.directory)}</code>` : ""}</div>`).join("")}</div>` : "";
  }
  function replace(basket) {
    state = drawerState(basket);
    plan = null;
    completed.clear();
    view.page = 1;
  }
  async function run(operation) {
    if (loading) return;
    loading = true;
    draft.inert = true;
    for (const button of [preview, submit, remove, prev, next]) button.disabled = true;
    feedback(status, "处理中…");
    try {
      const result = await operation();
      feedback(status, result);
    } catch (err) {
      if (err.status === 409) {
        state = updateDrawer(state, { type: "conflict" });
        plan = null;
      }
      feedback(status, err.status === 429 ? "风控冷却中，请稍后手动重试" : errorText(err), true);
    } finally {
      loading = false;
      draft.inert = false;
      render();
    }
  }
  async function edit(change) {
    const updated = await api.basketEdit({ revision: state.basket.revision, ...change });
    replace(updated);
    restore = null;
  }
  function clearBasket() {
    const items = state.basket.selections;
    const sources = new Map(items.map(item => [JSON.stringify(item.source), item.source]));
    if (!items.length || !confirm(`确认清空 ${sources.size} 个来源的 ${items.length} 条暂存项？逐来源清空，撤销仅限本页。`)) return;
    const changes = Array.from(sources.values(), source => ({ source }));
    return run(() => removeRows(items, changes, "清空"));
  }
  async function removeRows(items, changes, action) {
    const removed = new Set();
    plan = null;
    report.textContent = "";
    try {
      for (const change of changes) {
        const revision = state.basket.revision;
        const updated = await api.basketEdit({ action: "remove_source", revision, ...change });
        if (updated?.revision !== revision + 1 || !Array.isArray(updated.selections)) {
          throw Error("移除响应异常");
        }
        replace(updated);
        removed.add(change.item || JSON.stringify(change.source));
      }
      return `已${action} ${items.length} 条，撤销仅限本页。`;
    } catch (err) {
      const unknown = !(err.status >= 400 && err.status < 500) || err.status === 408;
      const reason = unknown ? "响应待核对" : err.status === 409 ? "版本冲突" : errorText(err);
      try {
        await reload();
      } catch {
        state = updateDrawer(state, { type: "conflict" });
        throw Error(`${action}已停止（${reason}），刷新失败，剩余条数待核对。请刷新草稿。`);
      }
      const current = state.basket.selections;
      const present = new Set(current.map(item => JSON.stringify(item)));
      const remaining = items.filter(item => present.has(JSON.stringify(item))).length;
      throw Error(`${action}已停止（${reason}），原有条目中还剩 ${remaining} 条未${action}，当前全篮共 ${current.length} 条。`);
    } finally {
      // Never use server undo here. It could revert a concurrent addition.
      restore = items.filter(item => removed.has(item) || removed.has(JSON.stringify(item.source)));
    }
  }
  function dispatch(action) {
    if (loading) return;
    if (action.type === "refresh") return run(reload);
    if (state.conflict) return;
    if (action.type === "clear") return clearBasket();
    if (action.type === "undo") {
      if (restore && !restore.length) return;
      return run(() => edit(restore ? { action: "add", items: restore } : { action: "undo" }));
    }
    if (action.type === "removeSource") return run(() => edit({
      action: "remove_source", source: action.source, item: state.basket.selections[action.index],
    }));
    const controls = "button, input";
    const focus = $$(controls, draft).indexOf(document.activeElement);
    state = updateDrawer(state, action, view);
    if (action.type === "unfinished") {
      view.page = 1;
      if (!plan) feedback(status, "预览全篮后可识别已完成项");
    }
    render();
    $$(controls, draft)[focus]?.focus();
  }
  async function reload() {
    const basket = await api.basket();
    if (!Number.isSafeInteger(basket?.revision) || !Array.isArray(basket.selections)) {
      throw Error("暂存篮响应异常");
    }
    replace(basket);
  }
  $("#open-basket").onclick = () => {
    dialog.showModal();
    return run(reload);
  };
  prev.onclick = () => { view.page--; render(); };
  next.onclick = () => { view.page++; render(); };
  remove.onclick = () => {
    const items = state.basket.selections.filter((item, index) => state.checked.has(index));
    const changes = items.map(item => ({ source: item.source, item }));
    return run(() => removeRows(items, changes, "移除"));
  };
  preview.onclick = () => run(async () => {
    plan = null;
    completed.clear();
    const revision = ++previewRevision;
    report.textContent = "";
    const result = await api.basketPreview({ revision: state.basket.revision });
    if (revision !== previewRevision || result.revision !== state.basket.revision) {
      return "预设或暂存篮已变化，请重新预览";
    }
    key = Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
    plan = result;
    for (const target of plan.targets) {
      if (target.action === "skip") {
        for (const item of target.selections) completed.add(JSON.stringify(item));
      }
    }
    return "预览覆盖全篮，勾选仅用于移除";
  });
  submit.onclick = () => run(async () => {
    if (!plan || state.conflict || !plan.targets.length || plan.unresolved.length) return;
    const receipt = await api.basketSubmit({
      revision: plan.revision, plan_digest: plan.plan_digest, idempotency_key: key,
    });
    plan = null;
    dialog.close();
    submitted(receipt);
  });
  function stage(items) {
    if (!items.length || loading) return;
    if (!dialog.open) dialog.showModal();
    return run(async () => {
      await reload();
      await edit({ action: "add", items });
      return `已加入暂存篮 · 共 ${state.basket.selections.length} 项`;
    });
  }
  stage.invalidatePreview = () => {
    previewRevision++;
    if (plan) feedback(status, "预设已变化，请重新预览");
    plan = null;
    completed.clear();
    submit.disabled = true;
    report.textContent = "";
    if (dialog.open && !loading) render();
  };
  return stage;
}

export function exploreWorkspace(api, stage, inspect) {
  const root = $("#explore"), browse = $("#browse"), input = $("#source");
  const message = $(".feedback", $("#inspect"));
  let navigation, depth = 0, forward = 0, generation = 0;
  function reset() {
    generation++;
    navigation = null;
    depth = forward = 0;
    root.hidden = true;
    root.innerHTML = "";
    root.inert = false;
    busy(browse, false);
  }
  function rememberScroll() {
    const list = $(".scroll", root);
    if (list && navigation) navigation.update({ scroll: Math.max(0, list.scrollTop) });
  }
  async function open(request, update = false) {
    rememberScroll();
    const rev = ++generation;
    busy(browse, true);
    root.inert = true;
    feedback(message, "正在读取稿件…");
    try {
      const result = await api.explore(request);
      if (rev !== generation) return;
      const view = { ...result, mid: request.mid };
      if (!navigation) navigation = new ExploreNavigation(view);
      else if (!update) {
        navigation.open(view);
        depth++;
        forward = 0;
      }
      const page = result.page || result.current?.page || 1;
      navigation.update({ view, page: Math.min(page, 100) });
      if (update && !request.page) {
        const { keyword, since, until } = request;
        navigation.update({ filters: { keyword, since, until }, scroll: 0 });
      }
      feedback(message);
      root.inert = false;
      render();
    } catch (err) {
      if (rev === generation) feedback(message, errorText(err), true);
    } finally {
      if (rev === generation) {
        root.inert = false;
        busy(browse, false);
      }
    }
  }
  function render() {
    const { view, filters, page, scroll, selected } = navigation.current;
    const season = view.ugc_season;
    const rows = [];
    const selectedKeys = new Set(selected.map(rowKey));
    function rowKey(item) {
      return JSON.stringify([item.bvid, item.page, item.cid]);
    }
    function row(item, source) {
      const index = rows.push({ ...item, source }) - 1;
      const checked = selectedKeys.has(rowKey(item));
      return `<div class="line">
        <label class="check grow"><input type="checkbox" data-row="${index}" ${checked ? "checked" : ""}>
          ${item.page ? "P" + esc(item.page) + " · " : ""}${esc(item.title || item.bvid)}</label>
        <button data-open="${index}" data-remote>浏览</button>
        <button data-inspect="${index}" data-remote>解析</button></div>`;
    }
    const up = view.mid;
    root.hidden = false;
    root.innerHTML = `<div class="between wrap">
      <h2>${up ? `同 UP 投稿 · 已载入 ${page} 页` : esc(view.title || view.bvid)}</h2>
      <div class="line"><button id="back" ${depth ? "" : "disabled"}>返回</button>
        <button id="forward" ${forward ? "" : "disabled"}>前进</button>
        <button id="end-browse">收起浏览</button></div></div>
      ${up ? `<form class="line wrap">
        <label class="grow">标题关键词<input name="keyword" value="${esc(filters.keyword)}"></label>
        <label>起始日期<input type="date" name="since" value="${esc(filters.since)}"></label>
        <label>截止日期<input type="date" name="until" value="${esc(filters.until)}"></label>
        <button>筛选已载入稿件</button></form>` : ""}
      <div class="scroll stack">
      ${up ? view.items.map(item => row(item, { kind: "up", mid: up, title: `UP ${up}` })).join("") :
        `${view.current ? `<strong>当前 P${esc(view.current.page)} · ${esc(view.current.title)}</strong>` : ""}
        ${view.pages.map(item => row(item, { kind: "parts", title: view.title })).join("")}
        ${(season?.sections || []).map(section => `<h3>${esc(season.title)} · ${esc(section.title)}</h3>
          ${section.episodes.map(item => row(item, season.id ?
            { kind: "ugc_season", list_id: season.id, chapter: section.title, title: season.title } :
            { kind: "single" })).join("")}`).join("")}`}
      ${rows.length ? "" : "<p>暂无匹配稿件</p>"}</div>
      <div class="line wrap">
        ${view.up ? '<button id="same-up" data-remote>浏览同 UP 投稿</button>' : ""}
        ${view.next_page ? '<button id="more-up" data-remote>加载下一页</button>' : ""}
        ${view.limited ? "<small>已达 100 页上限</small>" : ""}
        <button id="stage-selected"></button></div>`;
    const list = $(".scroll", root), add = $("#stage-selected", root);
    $("h2", root).tabIndex = -1;
    $("h2", root).focus({ preventScroll: true });
    list.scrollTop = scroll;
    $("#end-browse", root).onclick = () => { reset(); browse.focus(); };
    $("#back", root).onclick = () => {
      rememberScroll();
      navigation.back();
      depth--;
      forward++;
      render();
    };
    $("#forward", root).onclick = () => {
      rememberScroll();
      navigation.forward();
      depth++;
      forward--;
      render();
    };
    if (view.up) $("#same-up", root).onclick = () => open({ mid: view.up.mid, page: 1 });
    if (up) {
      const filter = $("form", root);
      const request = { mid: up, view_id: view.view_id };
      filter.onsubmit = event => {
        event.preventDefault();
        const values = Object.fromEntries([...new FormData(filter)].filter(([, value]) => value));
        return open({ ...request, ...values }, true);
      };
      if (view.next_page) $("#more-up", root).onclick = () =>
        open({ ...request, ...filters, page: view.next_page }, true);
    }
    function label(count) {
      add.disabled = !count;
      add.textContent = `加入暂存篮（${count}）`;
    }
    label(selected.length);
    const boxes = $$("[data-row]", root);
    for (const box of boxes) box.onchange = () => {
      const item = rows[box.dataset.row];
      label(navigation.select(item, box.checked).selected.length);
      for (const other of boxes) {
        if (rowKey(rows[other.dataset.row]) === rowKey(item)) other.checked = box.checked;
      }
    };
    add.onclick = () => stage(navigation.current.selected.map(item => ({
      source: item.source, ref: item.bvid, p: item.page || 1, title: item.title,
      ...(item.cid && { cid: item.cid }),
    })));
    const ref = item => item.bvid + (item.page ? "?p=" + item.page : "");
    for (const button of $$("[data-open]", root)) button.onclick = () =>
      open({ input: ref(rows[button.dataset.open]) });
    for (const button of $$("[data-inspect]", root)) button.onclick = () =>
      inspect(ref(rows[button.dataset.inspect]));
  }
  browse.onclick = () => {
    const source = input.value.trim();
    if (!source) return feedback(message, "请输入链接或编号", true);
    const mid = source.match(/^https:\/\/space\.bilibili\.com\/([1-9]\d*)(?:[/?#]|$)/i)?.[1];
    return open(mid ? { mid: Number(mid), page: 1 } : { input: source });
  };
  return reset;
}

export function workspace(app) {
  const { api } = app;
  const result = $("#result"), input = $("#source"), form = $("#inspect"), dialog = $("#create");
  const download = $("#download"), message = $(".feedback", form), plan = $(".feedback", download);
  let current, preset, seq = 0, planRevision = 0, submitting = false;

  function submitted(data) {
    if (dialog.open) dialog.close();
    toast(`已创建任务 ${data.job_id || ""}`);
    app.show("jobs");
  }
  const stage = basketDrawer(api, submitted, app);
  const resetBrowse = exploreWorkspace(api, stage, source => {
    input.value = source;
    form.requestSubmit();
  });
  for (const root of [$("#workspace"), dialog]) {
    batch($(".batch", root), api, submitted);
    for (const button of $$("[data-tab]", root)) button.onclick = () => {
      const isBatch = button.dataset.tab === "batch";
      for (const tab of $$("[data-tab]", root)) tab.setAttribute("aria-pressed", tab === button);
      $("form", root).hidden = isBatch;
      $(".batch", root).hidden = !isBatch;
      if (root !== dialog) {
        $("#work-grid").hidden = isBatch;
        $("#explore").hidden = isBatch || !$("#explore").childElementCount;
      }
    };
  }
  $("#new-task").onclick = () => {
    $('[data-tab="link"]', dialog).click();
    dialog.showModal();
    $("input", dialog).focus();
  };
  $("form", dialog).onsubmit = event => {
    event.preventDefault();
    resetBrowse();
    input.value = $("input", dialog).value.trim();
    dialog.close();
    $('[data-tab="link"]', $("#workspace")).click();
    app.show("workspace");
    form.requestSubmit();
  };
  function downloadOptions() {
    return { preset: download.elements.preset.value, ...readAssets(download) };
  }
  function stageOptions() {
    const { engine, assets, preset, audio_format, audio_policy } = downloadOptions();
    const overrides = { engine, assets, preset };
    if (audio_format) overrides.format = {
      audio_codec: audio_format === "m4a" ? "aac" : audio_format, audio_policy,
    };
    return overrides;
  }
  function invalidatePlan() {
    planRevision++;
    $("#download-summary").textContent = `生效预设 · ${outputSummary(preset, stageOptions())}\n${trackNotice}`;
    feedback(plan);
  }
  function showPath() {
    const node = $("#output-path");
    const page = current?.page;
    const selected = !current?.invalid && (!Array.isArray(current?.parts) || current.parts.includes(page));
    node.textContent = pathPreview(current?.target, selected && current?.sample, page);
    node.hidden = !node.textContent;
  }
  function refreshOptions(name = app.defaultPreset) {
    stage.invalidatePreview();
    preset = app.presets.find(p => p.preset_id === name) || app.presets[0];
    const entries = Object.fromEntries(app.presets.map(p => [p.preset_id, presetLabel(p)]));
    $("#options").innerHTML = `<label>下载预设<select name="preset">${options(entries, preset.preset_id)}</select></label>
      <small id="output-path" role="status" hidden></small>${assetFields(preset)}`;
    download.elements.preset.onchange = e => refreshOptions(e.target.value);
    if (current) {
      download.onchange?.();
      current.sample = null;
      current.target = presetTarget();
      showPath();
    }
    invalidatePlan();
  }
  function presetTarget(path) {
    const root = path?.root_id === preset.root_id ? path.root :
      preset.root_id === "default" ? app.boot?.default_root : preset.root;
    return { ...preset, preset: preset.preset_id, root };
  }
  function ready() {
    $("#stage").disabled = !current?.bvid || current.invalid || submitting;
    for (const btn of $$(".submit button", download)) btn.disabled = !current || current.invalid || submitting;
  }
  function reset() {
    seq++;
    current = null;
    download.onchange = null;
    showPath();
    feedback(message);
    feedback(plan);
    result.innerHTML = empty("等待解析", "输入视频或集合链接后，在这里选择要归档的内容。", "video");
    ready();
  }
  function showVideo(data, source) {
    const grouped = collection(source);
    const pages = data.pages || data.parts || [];
    const total = pages.length || data.page_count || undefined;
    const duration = time(data.duration_sec);
    const fixedPart = data.inspected_part?.explicit || /[?&]p=\d+/.test(source);
    result.innerHTML = `<div class="panel video">
      <div class="poster">${icon(grouped ? "folder" : "video")}${cover(data.cover || data.pic)}
        ${duration !== "—" ? `<small>${duration}</small>` : ""}</div>
      <div class="summary stack">
        <h2>${esc(data.title || data.collection || source)}</h2>
        <div class="meta">${data.uploader ? `${icon("user")}${esc(data.uploader)}<span>·</span>` : ""}
          ${esc(data.bvid || data.source_kind || "集合")} ${data.pubdate ? " · " + esc(data.pubdate) : ""}</div>
      </div>
    </div>${grouped ? "" : specification(data) + encodingPanel(data)}`;
    const panel = $("#encoding", result);
    if (panel) bindEncoding(panel, data, api, download);
    const image = $("img", result);
    if (image) image.onerror = () => image.remove();
    current = { source, total, bvid: data.bvid, title: data.title, page: data.p_index, sample: data.path_preview, target: presetTarget(data.path_preview) };
    showPath();
    if (grouped || fixedPart || total === 1) {
      result.insertAdjacentHTML("beforeend", `<div class="panel padded stack">
        <h2>${icon("list")}${grouped ? "集合展开" : "当前分 P"}</h2>
        <p>${grouped ? "提交后按来源展开。可在筛选条件中限定日期、关键词和条数。" : "将归档当前链接对应的分 P。"}</p>
      </div>`);
      return;
    }
    result.insertAdjacentHTML("beforeend", `<div class="panel parts">
      <div class="between wrap"><h2>${icon("list")}分 P 选择 <small id="selected"></small></h2>
        <label class="line range">范围<input aria-label="分 P 范围" id="range" maxlength="4096" value="${total ? "all" : "1"}" placeholder="1,3-5 或 all"></label>
      </div>
      <div class="feedback bad" role="alert"></div>
      ${pages.length ? `<label class="part all"><input type="checkbox" id="all" checked>全选<span>时长</span></label>
        <div class="scroll">${pages.map((p, i) => `<label class="part">
          <input type="checkbox" value="${i + 1}" checked><b>P${String(i + 1).padStart(2, "0")}</b>
          <span>${esc(p.part || p.p_title || p.title || "分 P " + (i + 1))}</span>
          <time>${time(p.duration ?? p.duration_sec)}</time></label>`).join("")}</div>` :
        "<p>来源未提供分 P 明细，可填序号、范围或 all。提交时由服务端解析。</p>"}
    </div>`);
    const range = $("#range"), all = $("#all"), boxes = $$(".scroll input", result);
    const sync = () => {
      invalidatePlan();
      const note = $(".parts .feedback");
      try {
        const parts = parseParts(range.value.trim(), total);
        current.parts = parts;
        current.invalid = false;
        feedback(note);
        const selected = parts === "all" ? total : parts.length;
        $("#selected").textContent = `已选 ${selected ?? "全部"}${total ? " / " + total : ""}`;
        boxes.forEach(box => { box.checked = parts === "all" || parts.includes(+box.value); });
        if (all) {
          all.checked = selected === total;
          all.indeterminate = !all.checked;
        }
      } catch (err) {
        current.invalid = true;
        if (!range.value.trim() && all) {
          all.checked = all.indeterminate = false;
          boxes.forEach(box => { box.checked = false; });
        }
        $("#selected").textContent = "请检查范围";
        feedback(note, err.message, true);
      }
      showPath();
      ready();
    };
    range.oninput = sync;
    if (all) all.onchange = () => {
      boxes.forEach(box => { box.checked = all.checked; });
      range.value = all.checked ? "all" : "";
      sync();
    };
    boxes.forEach(box => {
      box.onchange = () => {
        const on = boxes.filter(b => b.checked);
        range.value = on.length === total ? "all" : on.map(b => b.value).join(",");
        if (!on.length) { all.checked = false; all.indeterminate = false; }
        sync();
      };
    });
    sync();
  }

  $("#stage").onclick = () => {
    if (!current?.bvid || current.invalid) return;
    if (current.parts === "all" && !current.total) return feedback(plan, "请指定要暂存的分 P 范围", true);
    const pages = current.parts === "all" ? Array.from({ length: current.total }, (_, i) => i + 1) :
      current.parts || [Number(current.page) || 1];
    const overrides = stageOptions();
    return stage(pages.map(p => ({
      ref: current.bvid, p, title: current.title, overrides,
      source: { kind: current.parts ? "parts" : "single" },
    })));
  };
  input.oninput = () => { resetBrowse(); reset(); };
  $("#example").onclick = () => { resetBrowse(); reset(); input.value = example; input.focus(); };
  form.onsubmit = async e => {
    e.preventDefault();
    reset();
    const source = input.value.trim(), rev = seq;
    const button = $(".primary", form);
    if (!source) return feedback(message, "请输入链接或编号", true);
    busy(button, true);
    feedback(message, "正在解析…");
    try {
      let data;
      if (collection(source)) {
        const check = await api.request("/batch/validate", {
          format: "json", content: JSON.stringify({ items: [source] }),
        });
        if (check.valid === false || check.errors?.length) throw Error(check.errors?.[0]?.message || "集合链接无效");
        data = { title: source, source_kind: check.source_kinds?.[0] || "集合" };
      } else data = await api.request("/inspect", { input: source });
      if (seq !== rev) return;
      showVideo(data, source);
      feedback(message);
    } catch (err) {
      if (seq === rev) feedback(message, errorText(err), true);
    } finally {
      busy(button, false);
      ready();
    }
  };
  download.oninput = invalidatePlan;
  download.onsubmit = async e => {
    e.preventDefault();
    if (!current || submitting) return;
    const f = download.elements, dry = e.submitter?.value !== "go", rev = seq, revision = planRevision;
    const body = { inputs: [current.source], ...downloadOptions(), dry_run: dry };
    const button = e.submitter || $(".submit button");
    try {
      if ($("#range")) {
        const value = $("#range").value.trim();
        const parts = parseParts(value, current.total);
        body.expand = "parts";
        body.parts = parts;
        const count = parts === "all" ? current.total : parts.length;
        if (count > Number(f.max_items.value || 1000)) throw Error("选择的分 P 数量超过条数上限");
      }
      if (f.since_pubdate.value) body.since_pubdate = f.since_pubdate.value;
      if (f.keyword_filter.value.trim()) body.keyword_filter = f.keyword_filter.value.trim();
      if (f.max_items.value) body.max_items = +f.max_items.value;
      submitting = true;
      busy(button, true);
      ready();
      feedback(plan, dry ? "正在校验…" : "正在提交…");
      const receipt = await api.request("/jobs", body);
      if (!dry) submitted(receipt);
      if (rev !== seq || (dry && revision !== planRevision)) return;
      if (dry && receipt.path_preview) {
        current.target = receipt.path_preview;
        showPath();
      }
      feedback(plan, dry ?
        `试跑通过 · ${body.preset} · ${offlinePreview(receipt)}${body.parts ? " · 分 P " + body.parts : ""}` : "");
    } catch (err) {
      if (rev === seq && (!dry || revision === planRevision)) feedback(plan, errorText(err), true);
    } finally {
      submitting = false;
      busy(button, false);
      ready();
    }
  };
  refreshOptions();
  reset();
  if (api.demo) {
    input.value = example;
    form.requestSubmit();
  }
  return refreshOptions;
}

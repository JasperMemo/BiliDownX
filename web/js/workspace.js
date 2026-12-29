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
  if (!candidates.length) return "";
  const qualities = [...new Set(candidates.map(c => c.quality))];
  const audio = data.tracks.filter(t => t.type === "audio" && t.codecs)
    .map(t => t.codecs + (t.bandwidth > 0 ? ` · ${t.bandwidth / 1000} kb/s` : ""));
  return `<section class="panel padded stack" id="encoding">
    <label>编码用途提示 · P${esc(data.inspected_part?.page ?? data.p_index ?? 1)}
      <select id="purpose">${options({ play: "通用播放", source: "保留素材", space: "节省空间" }, "play")}</select></label>
    <p id="editing" hidden>剪辑兼容性待验证，请确认剪辑软件支持原始编码和动态范围。</p>
    ${candidates.some(c => c.codec === "HEVC") ? '<label class="check" hidden><input type="checkbox" id="hevc">已确认目标软件支持 HEVC</label>' : ""}
    <div role="status" id="advice"></div>
    <small>同一清晰度下，不同编码的文件大小可能差很多。文件更大，画面未必更清晰。</small>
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

function bindEncoding(panel) {
  const purpose = $("#purpose", panel), support = $("#hevc", panel);
  const preferences = $$(".preference", panel);
  function update() {
    $("#editing", panel).hidden = purpose.value !== "source";
    if (support) support.parentElement.hidden = purpose.value !== "space";
    $("#advice", panel).textContent = preferences.map(select => {
      const codecs = [...select.options].map(option => option.value);
      const hint = codecHint(codecs, purpose.value, support?.checked, select.value);
      return `${select.dataset.quality} · ${hint}`;
    }).join("。");
  }
  panel.onchange = update;
  update();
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
  for (const root of [$("#workspace"), dialog]) {
    batch($(".batch", root), api, submitted);
    for (const button of $$("[data-tab]", root)) button.onclick = () => {
      const isBatch = button.dataset.tab === "batch";
      for (const tab of $$("[data-tab]", root)) tab.setAttribute("aria-pressed", tab === button);
      $("form", root).hidden = isBatch;
      $(".batch", root).hidden = !isBatch;
      if (root !== dialog) $("#work-grid").hidden = isBatch;
    };
  }
  $("#new-task").onclick = () => {
    $('[data-tab="link"]', dialog).click();
    dialog.showModal();
    $("input", dialog).focus();
  };
  $("form", dialog).onsubmit = event => {
    event.preventDefault();
    input.value = $("input", dialog).value.trim();
    dialog.close();
    $('[data-tab="link"]', $("#workspace")).click();
    app.show("workspace");
    form.requestSubmit();
  };
  function invalidatePlan() {
    planRevision++;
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
    preset = app.presets.find(p => p.preset_id === name) || app.presets[0];
    const entries = Object.fromEntries(app.presets.map(p => [p.preset_id, presetLabel(p)]));
    $("#options").innerHTML = `<label>下载预设<select name="preset">${options(entries, preset.preset_id)}</select></label>
      <small id="output-path" role="status" hidden></small>${assetFields(preset)}`;
    download.elements.preset.onchange = e => refreshOptions(e.target.value);
    if (current) {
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
    for (const btn of $$(".submit button", download)) btn.disabled = !current || current.invalid || submitting;
  }
  function reset() {
    seq++;
    current = null;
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
    if (panel) bindEncoding(panel);
    const image = $("img", result);
    if (image) image.onerror = () => image.remove();
    current = { source, total, page: data.p_index, sample: data.path_preview, target: presetTarget(data.path_preview) };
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

  input.oninput = reset;
  $("#example").onclick = () => { reset(); input.value = example; input.focus(); };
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
    const body = { inputs: [current.source], preset: f.preset.value, ...readAssets(download), dry_run: dry };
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

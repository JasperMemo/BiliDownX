import { builtins, defaultAssets } from "./model.js";

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
export const esc = text => String(text ?? "").replace(/[&<>"']/g,
  char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
const paths = {
  plus: "M12 5v14M5 12h14", close: "M6 6l12 12M18 6 6 18",
  link: "M9 15l6-6M10 6l2-2a5.7 5.7 0 018 8l-3 3M14 18l-2 2a5.7 5.7 0 01-8-8l3-3",
  search: "M17 10a7 7 0 11-14 0 7 7 0 0114 0ZM15 15l6 6",
  files: "M8 3h8l4 4v11H8zM15 3v5h5M4 7v15h12M11 12h6M11 15h4",
  sliders: "M3 6h6m4 0h8M3 12h11m4 0h3M3 18h4m4 0h10M9 4h4v4H9zM14 10h4v4h-4zM7 16h4v4H7z",
  filter: "M3 5h18l-7 8v5l-4 2v-7z", download: "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
  check: "M3 12a9 9 0 1018 0 9 9 0 10-18 0M8 12l3 3 5-6",
  user: "M8 8a4 4 0 108 0 4 4 0 10-8 0M4 21a8 6 0 0116 0",
  auto: "M3 4h18v13H3zM12 17v3M8 20h8",
  light: "M7 12a5 5 0 1010 0 5 5 0 10-10 0M12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5M18.5 18.5 20 20M4 20l1.5-1.5M18.5 5.5 20 4",
  dark: "M21 13a9 9 0 11-10-10 8 8 0 0010 10Z",
  list: "M8 5h13M8 12h13M8 19h13M3 5h.5M3 12h.5M3 19h.5",
  video: "M3 5h18v14H3zM10 9l5 3-5 3z",
  upload: "M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5",
  folder: "M3 5h7l2 3h9v12H3ZM3 10h18",
  refresh: "M20 10a8 8 0 10-1 7M20 4v6h-6",
  clock: "M3 12a9 9 0 1018 0 9 9 0 10-18 0M12 7v5l4 2",
  pause: "M8 5v14M16 5v14", play: "M6 4l13 8-13 8z",
};
export function icon(name) {
  return `<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name]}"/></svg>`;
}
export const badge = (text, tone = "") => `<span class="badge ${tone}">${esc(text)}</span>`;
export const empty = (title, description, symbol = "folder") => `<div class="panel empty">
  ${icon(symbol)}<h2>${esc(title)}</h2><p>${esc(description)}</p></div>`;
export const errorText = err => err instanceof TypeError ? "连接中断，请检查本地服务与任务状态后再重试" : err.message;
export function feedback(node, text = "", error = false) {
  node.textContent = text;
  node.classList.toggle("bad", error);
}
let toastTimer;
export function toast(text) {
  const node = $("#toast");
  node.textContent = text;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, 3600);
}
export function busy(button, value) {
  button.disabled = value;
  button.toggleAttribute("aria-busy", value);
}
export function options(entries, value) {
  return Object.entries(entries).map(([id, label]) =>
    `<option value="${esc(id)}" ${id === value ? "selected" : ""}>${esc(label)}</option>`).join("");
}
export const presetLabel = p => p.is_builtin ? `${builtins[p.preset_id]} · ${p.preset_id}` : p.preset_id;
export const check = (name, label, checked, disabled = false) =>
  `<label class="check"><input type="checkbox" name="${name}" ${checked ? "checked" : ""} ${disabled ? "disabled" : ""}>${label}</label>`;
export function assetFields(preset) {
  const assets = { ...defaultAssets, ...preset.assets };
  const audio = preset.base === "audio_podcast", transcript = preset.base === "ai_transcript";
  return `<div class="two">
      <label>弹幕<select name="danmaku">${options({ none: "不下载", xml: "XML", ass: "ASS", both: "XML + ASS" }, assets.danmaku)}</select></label>
      <label>封面<select name="cover">${options({ jpg: "JPG", webp: "WebP", none: "不下载" }, assets.cover)}</select></label>
    </div>
    <div class="checks">
      ${check("subtitles", "字幕 SRT", transcript || assets.subtitles === "srt" || assets.subtitles === true, transcript)}
      ${check("metadata_json", "元数据", assets.metadata_json)}
      ${check("nfo", "NFO", assets.nfo)}
    </div>
    ${audio ? `<label>音频格式<select name="audio_format">
      ${options({ m4a: "M4A · AAC 原样复制", mp3: "MP3 · 有损转码", flac: "FLAC · 有损源转码" }, preset.format?.audio_codec)}
      </select><small>有损源转码为 FLAC 无法恢复已丢失的音质。</small></label>` : ""}
    <label class="horizontal">下载引擎<select name="engine">${options({ yutto: "yutto", yt_dlp: "yt-dlp" }, preset.engine)}</select></label>`;
}
export function readAssets(form) {
  const f = form.elements;
  return {
    engine: f.engine.value,
    assets: {
      cover: f.cover.value, danmaku: f.danmaku.value, subtitles: f.subtitles.checked ? "srt" : "none",
      metadata_json: f.metadata_json.checked, nfo: f.nfo.checked,
    },
    ...(f.audio_format && { audio_format: f.audio_format.value,
      audio_policy: f.audio_format.value === "m4a" ? "copy" : "transcode" }),
  };
}
export function pager(cursor, next, limit, total) {
  if (!cursor && next == null) return "";
  return `<div class="pager">
    <button data-page="${Math.max(cursor - limit, 0)}" ${cursor ? "" : "disabled"}>上一页</button>
    <span>第 ${Math.floor(cursor / limit) + 1} 页 ${total != null ? "· 共 " + esc(total) + " 项" : ""}</span>
    <button data-page="${esc(next)}" ${next == null ? "disabled" : ""}>下一页</button>
  </div>`;
}
const kinds = { video: "视频", audio: "音频", cover: "封面", subtitle: "字幕", danmaku: "弹幕",
  metadata: "元数据", metadata_json: "元数据", nfo: "NFO" };
const states = {
  verified: "核验通过", unverified: "已记录·待核验", inaccessible: "暂不可访问",
  missing_at_path: "原位置缺失", hash_changed: "内容变化（哈希不符）", size_changed: "内容变化（大小不符）",
  stream_invalid: "流异常", unstable: "核验期间文件变化，请重查", invalid: "核验异常",
};
const reasons = {
  IO_ERROR: "暂不可访问", MISSING: "原位置缺失", HASH_MISMATCH: states.hash_changed,
  SIZE_MISMATCH: states.size_changed, STREAM_INVALID: states.stream_invalid,
  CHANGED_DURING_SCAN: states.unstable, EMPTY: "内容变化（空文件）", NOT_FILE: "路径指向非文件",
  HASH_MISSING: "缺少登记哈希", PATH_INVALID: "路径无效",
};
export function assetStatus(state, reason) {
  if (state === "inaccessible") return states.inaccessible;
  return reasons[reason] || reason || states[state] || states.unverified;
}
export function assetBadges(assets = []) {
  return [...new Set(assets.map(a => a.kind || a))].map(k => badge(kinds[k] || k)).join("");
}

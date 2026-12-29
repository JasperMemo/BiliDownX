export const builtins = {
  archive_4k: "4K 超清归档",
  archive_1080p: "1080P 高清归档",
  audio_podcast: "音频播客",
  ai_transcript: "AI 文稿",
};
export const template = "{uploader}/{year}/{pubdate}_{title}";
export const defaultAssets = { cover: "jpg", subtitles: "srt", danmaku: "none", metadata_json: true, nfo: true };
export const presets = Object.keys(builtins).map(preset_id => ({
  preset_id, base: preset_id, is_builtin: true, engine: "yutto", root_id: "default",
  naming_template: template, assets: defaultAssets, format: {},
}));
export const qualityNames = {
  127: "8K", 126: "杜比视界", 125: "HDR", 120: "4K 档位", 116: "1080P（116 档）", 112: "1080P+",
  80: "1080P", 74: "720P（74 档）", 64: "720P", 32: "480P", 16: "360P",
};
export const states = {
  running: "进行中", retry_wait: "等待重试", queued: "排队中", paused: "已暂停",
  completed: "已完成", skipped: "已归档", cancelled: "已取消", failed: "失败", partial_failed: "部分失败",
};
export const active = status => ["queued", "running", "retry_wait"].includes(status);
export function progress(value) {
  return Number.isFinite(value) ? Math.max(0, Math.min(100, Math.round(value * 10) / 10)) : null;
}
export function time(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "—";
  const t = Math.floor(seconds);
  const pair = n => String(n).padStart(2, "0");
  return (t >= 3600 ? Math.floor(t / 3600) + ":" : "") + pair(Math.floor(t / 60) % 60) + ":" + pair(t % 60);
}
export function parseParts(input, total) {
  if (!String(input).trim()) {
    const limit = total ? `有效范围 P1–P${total}` : "最多选择 1000 个分 P";
    throw Error(`请选择分 P 或填写范围，如 1,3-5 或 all（${limit}）`);
  }
  if (input === "all") return "all";
  const parts = new Set();
  for (const part of String(input).split(",")) {
    const match = /^([1-9]\d{0,4})(?:-([1-9]\d{0,4}))?$/.exec(part.trim());
    if (!match) throw Error("请填写 all 或分 P 范围，如 1,3-5");
    const start = +match[1], end = +(match[2] || match[1]);
    if (end < start || end - start >= 1000 || end > total) throw Error("分 P 范围倒序或超出上限");
    for (let n = start; n <= end; n++) parts.add(n);
    if (parts.size > 1000) throw Error("最多选择 1000 个分 P");
  }
  return [...parts].sort((a, b) => a - b);
}
export function pathPreview(target, sample, page) {
  if (!target?.naming_template || !target.root) return "";
  const location = `授权根目录 ${target.root} · 模板 ${target.naming_template}`;
  if (!sample?.sample_directory || !page ||
      !["preset", "base", "root_id", "root", "naming_template"].every(key => sample[key] === target[key])) {
    return location;
  }
  return `样例目录（P${page}） ${sample.sample_directory} · 成品清晰度、编码、文件名、扩展名和体积待定，最终路径可能变化。`;
}

export function offlinePreview(receipt) {
  const count = receipt.accepted_inputs ?? receipt.inputs?.length ?? receipt.items?.length ?? "未知";
  return `输入数 ${count} · 未展开 · 目标数待定 · 未创建任务` +
    (receipt.max_items ? ` · 上限 ${receipt.max_items} 条` : "");
}

function codecName(raw) {
  if (/^(avc|h\.?264)/i.test(raw)) return "AVC";
  if (/^(hev|hvc|h\.?265)/i.test(raw)) return "HEVC";
  if (/^av0?1/i.test(raw)) return "AV1";
}
export function codecCandidates(data) {
  const candidates = [];
  for (const track of data.tracks || []) {
    if (track.type !== "video") continue;
    const codec = codecName(track.codecs);
    if (!codec) continue;
    const details = [];
    if (track.width > 0 && track.height > 0) details.push(`${track.width}×${track.height}`);
    if (track.frame_rate) details.push(`${track.frame_rate} fps`);
    if (track.dynamic_range) details.push(track.dynamic_range);
    if (track.bandwidth > 0) details.push(`${track.bandwidth / 1000} kb/s`);
    if (track.size_bytes > 0) details.push(`大小 ${track.size_bytes} B`);
    else if (track.average_total_bitrate > 0 && data.duration_sec > 0) {
      details.push(`粗估 ${Math.ceil(track.average_total_bitrate * data.duration_sec / 8)} B`);
    }
    candidates.push({ quality: track.id, codec, details });
  }
  return candidates;
}
export function codecHint(codecs, purpose, hevcSupported, manual) {
  if (manual && codecs.includes(manual)) return `手动偏好 ${manual}`;
  if (purpose === "space" && hevcSupported && codecs.includes("HEVC")) return "同档优先考虑 HEVC";
  if (codecs.includes("AVC")) return "分享或兼容性未知时优先考虑 AVC";
  return "请先确认目标软件支持所选编码";
}
export const collection = source => /^https:\/\/(space\.bilibili\.com\/|www\.bilibili\.com\/(list\/|watchlater))/i.test(source);
export const sampleFields = {
  title: "山海之间", uploader: "远山影像", year: "2026", pubdate: "2026-09-18",
  bvid: "BV1xx411c7mD", cid: "1337", p_index: "02", preset: "archive_4k",
  uploader_mid: "1024", p_title: "星河入夜", category: "旅行", collection: "山海纪行",
  quality: "2160p", codec: "hevc",
};
export function preview(value, preset) {
  const parts = value.split("/");
  if (value.length > 180 || parts.length > 6) throw Error("模板最多 180 字符，目录最多 6 层");
  return parts.map(part => {
    const segment = part.replace(/\{(\w+)(?::([^{}]+))?\}/g, (_, key, fmt) => {
      if (!Object.hasOwn(sampleFields, key)) throw Error("未知变量 " + key);
      if (!fmt) return key === "preset" ? preset : sampleFields[key];
      if (key === "p_index" && /^0?[1-6]d$/.test(fmt)) return "2".padStart(parseInt(fmt), fmt.startsWith("0") ? "0" : " ");
      if (key === "pubdate" && /^(?:%[Yymd]|[-_. ]){1,24}$/.test(fmt)) {
        return fmt.replace(/%([Yymd])/g, (_, code) => ({ Y: "2026", y: "26", m: "09", d: "18" })[code]);
      }
      throw Error("变量格式不受支持");
    });
    if (!segment || /[{}<>:"\\|?*\x00-\x1f]|[. ]$/.test(segment) ||
        /^(?:\.kilidown-tmp|(?:con|aux|prn|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\..*)?)$/i.test(segment)) {
      throw Error("请使用相对目录和安全文件名，检查空目录、保留名称与特殊字符");
    }
    return segment;
  }).join("/");
}
export function validatePreset(name, value) {
  if (!/^[a-z][a-z0-9_-]{0,47}$/.test(name)) throw Error("名称以小写字母开头，可用小写字母、数字、_ 和 -，最长 48 位");
  if (Object.hasOwn(builtins, name)) throw Error("内置预设只读，请使用其他名称");
  return preview(value, name);
}
export function riskUntil(info, status, now = Date.now()) {
  if (!info && status !== 412) return 0;
  const raw = info?.cooldown_until;
  const until = typeof raw === "string" && isNaN(Number(raw)) ? Date.parse(raw) :
    Number(raw) * (Number(raw) > 1e12 ? 1 : 1000);
  if (until > now) return until;
  if (status === 412 || /(?:412|-352|RISK_CONTROL_352)$/.test(info?.code)) {
    return now + (Number(info?.retry_after_sec) || 60) * 1000;
  }
  return 0;
}

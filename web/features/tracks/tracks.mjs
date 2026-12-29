export const sizeHint = "同一清晰度下，不同编码的文件大小可能差很多。文件更大，画面未必更清晰。";

const codecs = [
  [/^(avc[13]?|h\.?264)$/i, "AVC"],
  [/^(hevc|hev1|hvc1|h\.?265)$/i, "HEVC"],
  [/^av0?1$/i, "AV1"],
  [/^(mp4a|aac)$/i, "AAC"],
  [/^flac$/i, "FLAC"],
  [/^(ec-3|e-?ac-?3)$/i, "E-AC-3"],
  [/^ac-?3$/i, "AC-3"],
  [/^opus$/i, "Opus"],
];

function positive(value) {
  return Number.isSafeInteger(value) && value > 0;
}

function describe(track, duration) {
  const raw = String(track.codec || track.codecs || "");
  const codec = codecs.find(([pattern]) => pattern.test(raw) || pattern.test(raw.split(".")[0]))?.[1];
  const details = [];
  if (positive(track.id)) details.push(track.type === "video" ? `档位 ${track.id}` : `音轨 ${track.id}`);
  if (codec) details.push(codec);
  if (positive(track.width) && positive(track.height)) details.push(`${track.width}×${track.height}`);
  const rate = String(track.frame_rate);
  const variable = track.variable_frame_rate || track.variableFrameRate || track.vfr;
  if (!variable && /^\d+(?:[./]\d+)?$/.test(rate) && rate.split("/").every(n => Number(n) > 0)) {
    details.push(`${rate} fps`);
  }
  if (["SDR", "HDR", "HDR10", "HDR10+", "HLG", "PQ", "DV", "Dolby Vision"].includes(track.dynamic_range)) {
    details.push(track.dynamic_range);
  }
  if (positive(track.channels)) details.push(`${track.channels} 声道`);
  if (positive(track.sample_rate)) details.push(`${track.sample_rate} Hz`);
  if (positive(track.bit_depth)) details.push(`${track.bit_depth} bit`);
  if (positive(track.bandwidth)) details.push(`${track.bandwidth / 1000} kb/s`);
  if (positive(track.size_bytes)) {
    details.push(`${track.estimated ? "粗估" : "大小"} ${track.size_bytes} B`);
  } else if (positive(track.average_total_bitrate) && Number.isFinite(duration) && duration > 0) {
    details.push(`粗估 ${Math.ceil(track.average_total_bitrate * duration / 8)} B`);
  }
  return { codec, label: details.join(" · ") };
}

export function trackPanel({ tracks = [], duration_sec }) {
  function choices(type, title) {
    const options = [];
    tracks.forEach((track, index) => {
      if (track.type !== type) return;
      const { codec, label } = describe(track, duration_sec);
      if (label) options.push(`<option value="${index}" data-codec="${codec || ""}">${label}</option>`);
    });
    if (!options.length) return "";
    return `<label>${title}<select name="${type}"><option value="">未指定</option>${options.join("")}</select></label>`;
  }
  const video = choices("video", "视频轨道");
  const audio = choices("audio", "独立音轨");
  if (!video && !audio) return "";
  return `<label>用途<select name="purpose">
    <option value="play">通用播放</option>
    <option value="source">保留素材</option>
    <option value="space">节省空间</option>
  </select></label>
  <label hidden><input type="checkbox" name="support">已确认目标软件支持 HEVC</label>
  <p role="status"></p>
  <small>${sizeHint}</small>
  <details><summary>高级轨道选项</summary>${video}${audio}
    ${video.includes('data-codec="AV1"') ? "<small>确认目标软件支持后可选 AV1。</small>" : ""}
  </details>`;
}

// Indices refer only to this render's tracks. A refresh requires a new selection.
export function mountTracks(root, data, onChange = () => {}) {
  root.innerHTML = trackPanel(data);
  const field = name => root.querySelector(`[name="${name}"]`);
  const purpose = field("purpose");
  if (!purpose) return;
  const support = field("support");
  const video = field("video");
  const audio = field("audio");
  const available = Array.from(video?.options || [], option => option.dataset.codec);
  function update() {
    const space = purpose.value === "space";
    support.parentElement.hidden = !space || !available.includes("HEVC");
    const manual = video?.selectedOptions[0]?.dataset.codec;
    let hint = "";
    if (video?.value) hint = `手动选择 ${manual || "视频轨道"}`;
    else if (space && support.checked && available.includes("HEVC")) hint = "同档优先考虑 HEVC";
    else if (available.includes("AVC")) hint = "分享或兼容性未知时优先考虑 AVC";
    if (purpose.value === "source") hint += " 请确认剪辑软件支持原始编码和动态范围。";
    root.querySelector('[role="status"]').textContent = hint.trim();
    onChange({
      purpose: purpose.value,
      video: video?.value ? Number(video.value) : null,
      audio: audio?.value ? Number(audio.value) : null,
    });
  }
  for (const input of [purpose, support, video, audio]) input?.addEventListener("change", update);
  update();
}

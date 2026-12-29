import assert from "node:assert/strict";
import test from "node:test";
import { mountTracks, trackPanel } from "./tracks.mjs";

const data = {
  duration_sec: 10,
  tracks: [
    { type: "video", id: 120, codecs: "avc1.640032", width: 3840, height: 2160,
      frame_rate: "30000/1001", bandwidth: 64000, size_bytes: 1234, average_total_bitrate: 8000,
      baseUrl: "https://secret", Cookie: "secret" },
    { type: "video", id: 120, codecs: "hev1", dynamic_range: "HDR", average_total_bitrate: 8000 },
    { type: "video", codecs: "av01", bandwidth: 64000, frame_rate: "VFR" },
    { type: "audio", codecs: "mp4a.40.2", id: 30280 },
    { type: "audio", codecs: "flac", id: 30251 },
    { type: "video", codecs: "https://secret", dynamic_range: "<script>", id: "secret" },
  ],
};

test("renders only available evidence and independent audio", () => {
  const panel = trackPanel(data);
  for (const label of ["通用播放", "保留素材", "节省空间", "高级轨道选项", "3840×2160", "30000/1001 fps",
    "HEVC", "AV1", "HDR", "64 kb/s", "大小 1234 B", "粗估 10000 B", "独立音轨", "AAC", "FLAC",
    "同一清晰度下，不同编码的文件大小可能差很多。文件更大，画面未必更清晰。"]) {
    assert.ok(panel.includes(label), label);
  }
  assert.equal(panel.match(/粗估/g).length, 1);
  assert.doesNotMatch(panel, /secret|script|120 fps|VFR|undefined|null|NaN/);
  assert.equal(trackPanel({}), "");
});

test("purpose hints preserve manual video and audio selections", () => {
  const options = ["", "AVC", "HEVC", "AV1"].map(codec => ({ dataset: { codec } }));
  const purpose = { value: "play" };
  const support = { parentElement: {} };
  const video = { value: "", options, selectedOptions: [options[0]] };
  const audio = { value: "" };
  const status = {};
  const controls = { purpose, support, video, audio, status };
  for (const control of Object.values(controls)) {
    control.addEventListener = (name, listener) => { control[name] = listener; };
  }
  const root = { querySelector: selector => controls[selector.split('"')[1]] };
  let selection;
  mountTracks(root, data, value => { selection = value; });
  assert.match(status.textContent, /AVC/);
  purpose.value = "space";
  purpose.change();
  assert.equal(support.parentElement.hidden, false);
  assert.match(status.textContent, /AVC/);
  support.checked = true;
  support.change();
  assert.match(status.textContent, /HEVC/);
  video.value = "0";
  video.selectedOptions = [options[1]];
  video.change();
  audio.value = "4";
  audio.change();
  purpose.value = "source";
  purpose.change();
  assert.match(status.textContent, /手动选择 AVC.*剪辑/);
  assert.deepEqual(selection, { purpose: "source", video: 0, audio: 4 });
});

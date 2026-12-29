import { drawerState, updateDrawer } from "../features/basket/basket.js";
import { active, collection, presets, sampleFields, validatePreset } from "./model.js";

function validateSource(input) {
  if (typeof input !== "string" || !(collection(input) ||
      /^(?:BV[a-z0-9]{10}|av\d+|https:\/\/(?:www\.bilibili\.com\/video\/|b23\.tv\/)\S+)$/i.test(input))) {
    throw Error("请输入有效的视频编号或 B 站链接");
  }
  return collection(input) ? "collection" : "video";
}
function manifest({ content, format }) {
  if (new Blob([content]).size > 2097152) throw Error("文件超过 2 MiB");
  let items, max_items = 1000;
  if (format === "json") {
    const data = JSON.parse(content);
    items = data.items;
    max_items = data.max_items ?? max_items;
  } else if (format === "jsonl") {
    items = content.split(/\r?\n/).filter(line => line.trim()).map(line => JSON.parse(line));
  } else if (format === "yaml") {
    items = [];
    for (const line of content.split(/\r?\n/)) {
      const value = line.trim();
      if (!value || value.startsWith("#") || value === "items:") continue;
      if (/^max_items:\s*\d+$/.test(value)) max_items = Number(value.split(":")[1]);
      else if (/^-\s+/.test(value)) items.push(value.replace(/^-\s+(?:input:\s*)?/, "").replace(/^['"]|['"]$/g, ""));
      else throw Error("演示 YAML 支持 items 列表和 max_items，请检查格式");
    }
  }
  if (!Array.isArray(items) || !items.length || items.length > 500) throw Error("清单需包含 1–500 个输入");
  if (!Number.isInteger(max_items) || max_items < 1 || max_items > 1000) throw Error("上限应在 1–1000 之间");
  items = items.map(i => typeof i === "string" ? { input: i } : i);
  const kinds = items.map(i => validateSource(i?.input));
  return { items, source_kinds: [...new Set(kinds)], accepted_inputs: items.length, max_items };
}
function page(rows, query, key) {
  const start = Number(query.get("offset") || query.get("cursor")), end = start + Number(query.get("limit") || 10);
  return { [key]: rows.slice(start, end), total: rows.length, next_cursor: end < rows.length ? end : null };
}
export function createMock() {
  const catalog = structuredClone(presets);
  const profiles = {
    archive_4k: { mode: "video", quality: 120, container: "mkv" },
    archive_1080p: { mode: "video", quality: 80, container: "mp4" },
    audio_podcast: { mode: "audio_only", container: "m4a" },
    ai_transcript: { mode: "assets_only" },
  };
  for (const preset of catalog) Object.assign(preset, profiles[preset.base]);
  const titles = ["山海之间 · 沿着海岸线去看日出", "走进云杉林", "星轨摄影手记", "城市与河流"];
  const pages = ["蓝调时刻", "海上日出", "穿越山谷", "潮汐与礁石", "星河入夜"].map((part, i) =>
    ({ part, duration: 240 + i * 35 }));
  const entries = titles.slice(1).map((title, i) => ({
    archive_id: "archive-" + i, title, uploader: ["远山影像", "天文笔记", "街巷漫游"][i],
    assets: [{ asset_id: "asset-" + i, kind: "video", abs_path: "D:/Archive/" + title + ".mkv", probe: { height: 2160, codec: "HEVC" } }],
  }));
  const jobs = ["running", "paused", "completed", "failed"].map((status, i) => ({
    job_id: "demo-" + (i + 1), title: titles[i], status, preset: "archive_4k",
    progress_percent: [36, 12, 100, null][i], assets: entries[i]?.assets || [],
    error_message: i === 3 ? "源视频暂不可用" : "",
  }));
  let logged_in = false, polls = 0;
  let basket = { revision: 0, previous: null, defaults: {}, selections: [] };
  const receipts = new Map();
  const videos = titles.map((title, i) => ({ title, bvid: "BV1xx411c7m" + "DEFG"[i] }));
  const tracks = [
    { type: "video", id: 80, codecs: "avc1", width: 1920, height: 1080, frame_rate: "30" },
    { type: "video", id: 80, codecs: "hev1", width: 1920, height: 1080, frame_rate: "30" },
    { type: "audio", id: 30280, codecs: "mp4a", bandwidth: 128000 },
  ];
  function video(input) {
    validateSource(input.replace(/\?p=\d+$/, ""));
    const bvid = input.match(/BV1[a-z0-9]{9}/i)?.[0] || videos[0].bvid;
    const index = Math.max(0, videos.findIndex(row => row.bvid === bvid));
    const parts = pages.map(({ part }, i) => ({
      bvid, title: part, page: i + 1, cid: 100 * (index + 1) + i,
    }));
    const part = Number(input.match(/[?&]p=(\d+)/)?.[1]);
    if (part > parts.length) throw Error("分 P 超出范围");
    return { bvid, title: titles[index], current: parts[part - 1], pages: parts, up: { mid: 42 },
      ugc_season: { id: 7, title: "山海纪行", sections: [{ title: "外景", episodes: videos }] } };
  }
  function enqueue(title) {
    const job = { job_id: "demo-" + (jobs.length + 1), title, status: "queued", progress_percent: 0 };
    jobs.unshift(job);
    return job;
  }
  function checkRevision(body) {
    if (basket.revision !== body.revision) throw Object.assign(Error("暂存篮已变化"), { status: 409 });
  }
  return async (path, body, method = body === undefined ? "GET" : "POST") => {
    const [route, search] = path.split("?"), query = new URLSearchParams(search);
    switch (route) {
      case "/bootstrap": return { version: "demo", home: "D:/Kilidown", default_root: "default" };
      case "/health": return { status: "ok", worker_state: "演示", ffmpeg_available: false };
      case "/settings": return { roots: { default: "D:/Archive" }, isolation: "内存演示" };
      case "/auth/status": return { logged_in, username_masked: logged_in ? "远***像" : null };
      case "/auth/logout": logged_in = false; return {};
      case "/auth/qr/start":
        polls = 0;
        return { qrcode_key: "demo", svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 160"><rect width="160" height="160" fill="white"/><text x="80" y="87" text-anchor="middle" fill="#3954D8" font-size="24">DEMO</text></svg>' };
      case "/auth/qr/poll":
        logged_in = ++polls >= 3;
        return { status: logged_in ? "success" : polls === 2 ? "scanned" : "waiting" };
      case "/inspect": {
        const { bvid, title, current, pages: parts } = video(body.input);
        const part = current || parts[0];
        return { ...sampleFields, title, bvid, cover: "/static/art/coast.svg", tracks,
          p_index: part.page, cid: part.cid, inspected_part: { ...part, explicit: Boolean(current) },
          duration_sec: 1550, pages, available_qualities: [120, 80, 64, 32] };
      }
      case "/explore": {
        if (body.input) return video(body.input);
        const loaded = body.page || Number(body.view_id);
        return { page: loaded, next_page: loaded < 2 ? 2 : null, view_id: String(loaded),
          items: videos.slice(0, loaded * 2).filter(row => row.title.includes(body.keyword || "")) };
      }
      case "/tracks/plan":
        return { video: { codec: body.constraints.codec || "AVC", height: 1080 },
          audio: body.constraints.audio_id ? { codec: "AAC" } : null };
      case "/basket": return structuredClone(basket);
      case "/basket/edit": {
        checkRevision(body);
        if (body.action === "add") {
          const { selections, defaults } = basket;
          const unique = new Map([...selections, ...body.items].map(item => [JSON.stringify(item), item]));
          basket = { revision: basket.revision + 1, defaults, previous: { selections, defaults },
            selections: [...unique.values()] };
        } else {
          const index = body.item && basket.selections.findIndex(item =>
            JSON.stringify(item) === JSON.stringify(body.item));
          const action = body.action === "remove_source" ? { type: "removeSource", source: body.source, index } :
            { type: body.action };
          basket = updateDrawer(drawerState(basket), action).basket;
        }
        return structuredClone(basket);
      }
      case "/basket/preview": {
        checkRevision(body);
        const targets = basket.selections.map(item => ({ ref: item.ref, selections: [item],
          action: item.ref === videos[1].bvid ? "skip" : "download" }));
        const skip = targets.filter(row => row.action === "skip").length;
        return { revision: basket.revision, plan_digest: "demo-" + basket.revision,
          targets, unresolved: [], counts: { download: targets.length - skip, skip } };
      }
      case "/basket/submit":
        checkRevision(body);
        if (!receipts.has(body.idempotency_key)) {
          receipts.set(body.idempotency_key, enqueue(`暂存篮 · ${basket.selections.length} 项`));
        }
        return receipts.get(body.idempotency_key);
      case "/library/locate": {
        const entry = entries.find(row => row.assets[0].asset_id === body.asset_id);
        if (body.candidates) return { ...body, archive_id: entry.archive_id,
          status: body.candidates.length > 1 ? "multiple" : "matched" };
        entry.assets[0].abs_path = "D:/Archive/" + body.relative_path;
        return {};
      }
      case "/library/repair":
        if (body.plan_digest) return enqueue("补齐附件 · " + body.archive_id);
        return { archive_id: body.archive_id, plan_digest: "demo", primary_verified: true,
          items: [{ kind: "cover", format: "jpg", expected: true, can_repair: true, action: "fetch_remote" }] };
      case "/batch/validate": return manifest(body);
      case "/jobs":
      case "/batch/submit": {
        if (method === "GET") {
          for (const j of jobs.filter(j => active(j.status))) {
            j.progress_percent = Math.min(100, j.progress_percent + 4);
            j.status = j.progress_percent === 100 ? "completed" : "running";
            j.speed_bps = active(j.status) ? 5500000 : null;
            j.eta_sec = 100 - j.progress_percent;
          }
          return page(jobs, query, "jobs");
        }
        const batch = route === "/batch/submit" ? manifest(body) : null;
        if (body.dry_run) return { accepted_inputs: 1, max_items: body.max_items || 1000, preview: body.inputs[0] };
        const job = enqueue(batch ? "批量归档 · " + batch.accepted_inputs + " 项" : body.inputs[0]);
        job.preset = body.preset;
        return job;
      }
      case "/library":
        return page(entries.filter(e => (e.title + e.uploader).includes(query.get("query") || "")), query, "entries");
      case "/library/verify": {
        const skipped = body.incremental && entries[0].health ? 2 : 0;
        entries.forEach((e, i) => { e.health = i === 2 ? "missing" : "healthy"; });
        return { healthy: 2 - skipped, skipped, missing: 1, damaged: 0,
          issues: [{ abs_path: entries[2].assets[0].abs_path, reason: "文件缺失" }] };
      }
      case "/presets":
        if (method === "GET") return { presets: structuredClone(catalog), default_preset_id: "archive_4k" };
    }
    if (route.startsWith("/presets")) {
      validatePreset(body.name, body.naming_template);
      const index = catalog.findIndex(p => p.preset_id === body.name);
      if ((index >= 0) !== (method === "PUT")) throw Error("请检查预设名称");
      const value = { ...profiles[body.base], ...body, preset_id: body.name, is_builtin: false };
      if (index >= 0) catalog[index] = value;
      else catalog.push(value);
      return value;
    }
    const [, , id, action] = route.split("/");
    const job = jobs.find(j => j.job_id === id);
    if (!job) throw Error("找不到演示数据");
    if (action) {
      job.status = { pause: "paused", resume: "running", cancel: "cancelled" }[action];
      job.speed_bps = job.eta_sec = null;
      return job;
    }
    return page(pages.map((p, i) => ({ ...job, title: p.part, p_index: i + 1,
      stage: job.status === "completed" ? "归档" : "下载" })), query, "items");
  };
}

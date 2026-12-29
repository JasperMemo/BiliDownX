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
  const titles = ["山海之间 · 沿着海岸线去看日出", "走进云杉林", "星轨摄影手记", "城市与河流"];
  const pages = ["蓝调时刻", "海上日出", "穿越山谷", "潮汐与礁石", "星河入夜"].map((part, i) =>
    ({ part, duration: 240 + i * 35 }));
  const entries = titles.slice(1).map((title, i) => ({
    title, uploader: ["远山影像", "天文笔记", "街巷漫游"][i],
    assets: [{ kind: "video", abs_path: "D:/Archive/" + title + ".mkv", probe: { height: 2160, codec: "HEVC" } }],
  }));
  const jobs = ["running", "paused", "completed", "failed"].map((status, i) => ({
    job_id: "demo-" + (i + 1), title: titles[i], status, preset: "archive_4k",
    progress_percent: [36, 12, 100, null][i], assets: entries[i]?.assets || [],
    error_message: i === 3 ? "源视频暂不可用" : "",
  }));
  let logged_in = false, polls = 0;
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
      case "/inspect":
        validateSource(body.input);
        return { ...sampleFields, title: titles[0], bvid: body.input, cover: "/static/art/coast.svg",
          duration_sec: 1550, pages, available_qualities: [120, 80, 64, 32] };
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
        const job = { job_id: "demo-" + (jobs.length + 1), title: batch ? "批量归档 · " + batch.accepted_inputs + " 项" : body.inputs[0],
          status: "queued", preset: body.preset, progress_percent: 0 };
        jobs.unshift(job);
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
      const value = { ...body, preset_id: body.name, is_builtin: false };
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

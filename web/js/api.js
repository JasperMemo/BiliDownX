export class ApiError extends Error {
  constructor(info, status) {
    super(info.message || info.code || `本地服务返回 HTTP ${status}`);
    this.status = status;
    this.info = info;
  }
}

export function unwrap(reply, status = 200) {
  if (reply?.ok === true && status >= 200 && status < 300) return reply.data;
  throw new ApiError(reply?.error || { message: "本地服务响应格式异常，请检查服务版本" }, status);
}

function desktopBridge() {
  const core = globalThis.__TAURI__?.core ?? globalThis.__TAURI_INTERNALS__;
  if (core || globalThis.location?.protocol === "tauri:" ||
      globalThis.location?.hostname === "tauri.localhost") return core ?? {};
}

export class Client {
  #desktop = desktopBridge();
  #token = "";
  #mock;
  constructor(transport = globalThis.fetch, onStatus = () => {}) {
    this.transport = (...args) => transport(...args);
    this.onStatus = onStatus;
  }

  get demo() { return Boolean(this.#mock); }

  async connect(forceDemo = false) {
    if (this.#desktop) return this.request("/bootstrap");
    if (!forceDemo) {
      try {
        const data = await this.request("/bootstrap");
        const token = data?.csrf_token ?? data?.token;
        if (!token) throw new ApiError({ message: "启动令牌缺失，请重新连接" });
        this.#token = token;
        return data;
      } catch (err) {
        // Only an absent initial API can select the demo. Never replay a failed write.
        if (!(err instanceof TypeError || err.name === "TimeoutError" || err.status === 404)) throw err;
      }
    }
    const { createMock } = await import("./mock.js");
    this.#mock = createMock();
    return this.request("/bootstrap");
  }

  explore(body) { return this.request("/explore", body); }
  basket() { return this.request("/basket"); }
  basketEdit(body) { return this.request("/basket/edit", body); }
  basketPreview(body) { return this.request("/basket/preview", body); }
  basketSubmit(body) { return this.request("/basket/submit", body); }
  libraryLocate(body) { return this.request("/library/locate", body); }
  libraryRepair(body) { return this.request("/library/repair", body); }
  tracksPlan(body) { return this.request("/tracks/plan", body); }

  async request(path, body, method = body === undefined ? "GET" : "POST") {
    const remote = ["/inspect", "/auth/qr/start", "/auth/qr/poll", "/batch/submit"].includes(path) ||
      ["/basket/preview", "/basket/submit"].includes(path) ||
      (path === "/explore" && (body.input || !body.view_id || body.page)) ||
      (path === "/jobs" && body && !body.dry_run) || path.endsWith("/resume");
    if (remote && this.cooling?.()) {
      throw new ApiError({ message: "风控冷却中，请稍后手动重试" });
    }
    if (this.#desktop) {
      let result, timer;
      try {
        const request = this.#desktop.invoke("api_request", { path, method, body: body ?? null });
        const deadline = new Promise((_, reject) => {
          timer = setTimeout(reject, path === "/bootstrap" ? 15000 : 65000);
        });
        result = await Promise.race([request, deadline]);
        if (!result?.reply || !Number.isInteger(result.status)) throw Error();
      } catch (err) {
        if (err === "missing_tools") {
          throw new ApiError({ code: "MISSING_TOOLS", message: "缺少媒体工具，请检查安装目录" });
        }
        throw new ApiError({ code: "DESKTOP_DISCONNECTED", message: "桌面服务连接中断，请重新连接并核对任务状态" });
      } finally {
        clearTimeout(timer);
      }
      const { reply, status } = result;
      this.onStatus(reply.error || reply.data, status);
      if ([401, 403, 404].includes(status) || status >= 500) {
        throw new ApiError({ ...reply.error, message: (reply.error?.message || `桌面服务返回 HTTP ${status}`) +
          "，请重新连接并核对任务状态" }, status);
      }
      return unwrap(reply, status);
    }
    if (this.#mock) return this.#mock(path, body, method);
    const headers = { Accept: "application/json" };
    const init = { method, headers, cache: "no-store", mode: "same-origin", redirect: "error" };
    if (path === "/bootstrap") init.signal = AbortSignal.timeout(5000);
    if (method !== "GET") {
      if (!this.#token) throw new ApiError({ message: "尚未连接本地服务" });
      headers["X-Kilidown-Token"] = this.#token;
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body ?? {});
    }
    const response = await this.transport("/api" + path, init);
    const reply = await response.json().catch(() => null);
    this.onStatus(reply?.error || reply?.data, response.status);
    if (response.status === 403 || response.status === 401) {
      throw new ApiError({ message: (reply?.error?.message || "认证已失效") + "，请重新连接" }, response.status);
    }
    return unwrap(reply, response.status);
  }

  watch(id, receive, finish, lost) {
    if (this.#desktop) {
      if (!this.#desktop.Channel) return null;
      const events = new this.#desktop.Channel();
      const subscription = Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
      let closed = false;
      const close = () => {
        if (closed) return;
        closed = true;
        this.#desktop.invoke("unwatch", { subscription }).catch(() => {});
      };
      events.onmessage = reply => {
        if (closed) return;
        if (reply.done) {
          close();
          finish();
        } else {
          const data = unwrap(reply);
          this.onStatus(data);
          receive(data);
        }
      };
      this.#desktop.invoke("watch", { id, subscription, events }).catch(() => {
        if (closed) return;
        close();
        lost();
      });
      return { close };
    }
    if (this.demo || !globalThis.EventSource) return null;
    let stream;
    try { stream = new EventSource(`/api/jobs/${encodeURIComponent(id)}/events`); }
    catch { return null; }
    const fail = () => {
      stream.close();
      lost();
    };
    const update = event => {
      try {
        const reply = JSON.parse(event.data);
        if (reply.ok === false) this.onStatus(reply.error);
        const data = reply.ok === undefined ? reply : unwrap(reply);
        this.onStatus(data);
        receive(data);
      } catch { fail(); }
    };
    stream.onmessage = update;
    stream.addEventListener("progress", update);
    stream.addEventListener("job.snapshot", update);
    stream.addEventListener("done", () => {
      stream.close();
      finish();
    });
    stream.onerror = fail;
    return stream;
  }
}

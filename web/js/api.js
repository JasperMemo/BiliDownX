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

export class Client {
  #token = "";
  #mock;
  constructor(transport = globalThis.fetch, onStatus = () => {}) {
    this.transport = (...args) => transport(...args);
    this.onStatus = onStatus;
  }

  get demo() { return Boolean(this.#mock); }

  async connect(forceDemo = false) {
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

  async request(path, body, method = body === undefined ? "GET" : "POST") {
    const remote = ["/inspect", "/auth/qr/start", "/auth/qr/poll", "/batch/submit"].includes(path) ||
      (path === "/jobs" && body && !body.dry_run) || path.endsWith("/resume");
    if (remote && this.cooling?.()) {
      throw new ApiError({ message: "风控冷却中，请稍后手动重试" });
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

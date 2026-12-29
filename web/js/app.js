import { Client } from "./api.js";
import { riskUntil } from "./model.js";
import { $, $$, badge, busy, errorText, feedback, icon, toast } from "./ui.js";
import { workspace } from "./workspace.js";
import { jobs } from "./jobs.js";
import { library, settings } from "./archive.js";

const theme = $("#theme");
theme.value = document.documentElement.dataset.theme || "auto";
for (const node of $$("[data-icon]")) node.innerHTML = icon(node.dataset.icon);
$("#theme-icon").innerHTML = icon(theme.value);
theme.onchange = () => {
  document.documentElement.dataset.theme = theme.value;
  $("#theme-icon").innerHTML = icon(theme.value);
  try { localStorage.setItem("kilidown-theme", theme.value); } catch { /* Session only. */ }
};
for (const button of $$("[data-close]")) button.onclick = () => button.closest("dialog").close();

let until = 0, timer;
function status(info, code) {
  const end = code === 429 ?
    (info?.next_retry ? info.next_retry * 1000 : Date.now() + (Number(info?.retry_after_sec) || 60) * 1000) :
    riskUntil(info, code);
  if (end <= until) return;
  until = end;
  const banner = $("#risk");
  function tick() {
    const seconds = Math.ceil((until - Date.now()) / 1000);
    banner.hidden = seconds <= 0;
    document.body.classList.toggle("cooling", !banner.hidden);
    if (banner.hidden) clearInterval(timer);
    else banner.textContent = `触发风控，远端操作暂停 · 剩余 ${seconds} 秒。等待自动重试的子项会自行恢复，手动操作请在冷却结束后重试。`;
  }
  clearInterval(timer);
  timer = setInterval(tick, 1000);
  tick();
}
const api = new Client(globalThis.fetch, status);
api.cooling = () => Date.now() < until;
const app = { api, show, refreshAccount, refreshPresets, pendingJobs: new Set() };
const account = $("#account"), login = $("#login"), renew = $("#renew");
let qrSession = 0, pollTimer;
function stopQR() {
  qrSession++;
  clearTimeout(pollTimer);
  $("#qr").replaceChildren();
}
login.onclose = stopQR;
renew.onclick = async () => {
  stopQR();
  const session = qrSession, message = $("p", login);
  const valid = () => login.open && session === qrSession;
  message.textContent = "正在获取二维码…";
  busy(renew, true);
  try {
    const { qrcode_key, svg } = await api.request("/auth/qr/start", {});
    if (!valid()) return;
    if (!qrcode_key || !svg) throw Error("二维码不可用，请刷新");
    const image = new Image();
    image.alt = "登录二维码";
    image.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
    $("#qr").append(image);
    message.textContent = api.demo ? "演示模式 · 正在模拟扫码" : "请使用哔哩哔哩客户端扫码";
    async function poll() {
      if (!valid()) return;
      try {
        const data = await api.request("/auth/qr/poll", { qrcode_key });
        if (!valid()) return;
        if (["success", "confirmed", "logged_in", "authenticated"].includes(data.status)) {
          login.close();
          await refreshAccount();
          toast("登录成功");
          return;
        }
        const labels = { waiting: "等待扫码", pending: "等待扫码", scanned: "已扫码，请在手机上确认",
          expired: "二维码已过期，请刷新" };
        message.textContent = data.message || labels[data.status] || "登录失败，请刷新";
        if (["waiting", "pending", "scanned"].includes(data.status)) pollTimer = setTimeout(poll, 2000);
      } catch (err) { if (valid()) message.textContent = errorText(err); }
    }
    pollTimer = setTimeout(poll, 2000);
  } catch (err) { if (valid()) message.textContent = errorText(err); }
  finally { if (session === qrSession) busy(renew, false); }
};
async function refreshAccount() {
  const data = await api.request("/auth/status");
  const user = data.username_masked || data.user?.username_masked || data.user?.name_masked;
  app.loggedIn = data.logged_in ?? data.authenticated;
  app.identity = app.loggedIn ? user || "已登录" : "未登录";
  account.innerHTML = icon("user") + "<span></span>";
  $("span", account).textContent = app.loggedIn ? app.identity : "扫码登录";
  account.disabled = false;
  app.updateIdentity?.();
}
account.onclick = async () => {
  if (!app.loggedIn) {
    login.showModal();
    renew.disabled = false;
    renew.click();
    return;
  }
  if (!confirm("确认注销当前账号？")) return;
  busy(account, true);
  try {
    await api.request("/auth/logout", {});
    await refreshAccount();
  } catch (err) { toast(errorText(err)); }
  finally { busy(account, false); }
};
let presetRevision = 0;
async function refreshPresets(name) {
  const revision = ++presetRevision;
  const data = await api.request("/presets");
  if (revision !== presetRevision) return;
  app.presets = data.presets;
  app.defaultPreset = data.default_preset_id;
  app.refreshOptions?.(name);
}
let leave;
function show(page) {
  const links = $$("nav a");
  const link = links.find(a => a.hash === "#" + page) || links[0];
  page = link.hash.slice(1);
  leave?.();
  app.updateIdentity = null;
  if (location.hash !== link.hash) history.pushState(null, "", link.hash);
  for (const a of links) a.removeAttribute("aria-current");
  link.setAttribute("aria-current", "page");
  for (const section of $$("main > section")) section.hidden = section.id !== page;
  $("h1").textContent = link.textContent;
  document.title = "Kilidown · " + link.textContent;
  window.scrollTo(0, 0);
  leave = ({ jobs, library, settings })[page]?.(app);
}
const reconnect = '<a href="/">重新连接</a>';
try {
  app.boot = await api.connect(new URLSearchParams(location.search).get("demo") === "1");
  $("#connection").innerHTML = api.demo ? badge("演示模式", "amber") + " " + reconnect :
    badge("本地服务已连接", "green") + " " + reconnect;
  await Promise.all([refreshPresets(), refreshAccount()]);
  app.refreshOptions = workspace(app);
  $("#new-task").disabled = false;
  window.onhashchange = () => show(location.hash.slice(1));
  window.onhashchange();
} catch (err) {
  $("#connection").innerHTML = reconnect;
  $("#fatal").hidden = false;
  feedback($("#fatal"), errorText(err), true);
}

const kinds = { subtitle: "字幕", cover: "封面", danmaku: "弹幕" };
const actions = { derive_local: "本地派生", fetch_remote: "远程获取" };

function describe(item) {
  if (item.reason === "SOURCE_UNAVAILABLE") return "不可用";
  if (item.reason === "REVIEW_EXISTING") return "内容冲突";
  return actions[item.action] ?? "待核验";
}

// The host owns the trusted snapshot. Confirmation only echoes its identifiers.
export function mountRepair(container, plan, confirm) {
  const create = tag => container.ownerDocument.createElement(tag);
  const primary = create("p");
  const list = create("ul");
  const status = create("p");
  status.setAttribute("role", "status");
  const button = create("button");
  button.type = "button";
  const { archive_id, plan_digest, primary_verified, items } = plan;
  const main = items.find(item => item.primary);
  const failures = {
    missing_at_path: "主件丢失",
    size_changed: "主件大小已变化",
    hash_changed: "主件哈希已变化",
    inaccessible: "无法访问主件",
  };
  primary.textContent = primary_verified ? "主件校验通过" : failures[main?.state] ?? "主件未通过校验";
  const pending = items.filter(item => !item.primary && item.expected && item.state !== "verified");
  for (const item of pending) {
    const row = create("li");
    const name = [kinds[item.kind], item.lang, item.format.toUpperCase()].filter(Boolean).join(" ");
    row.textContent = `${name} · ${describe(item)}`;
    list.append(row);
  }

  const count = pending.filter(item => item.can_repair && actions[item.action]).length;
  const conflict = pending.some(item => item.reason === "REVIEW_EXISTING");
  const ready = primary_verified && count > 0 && !conflict && archive_id && plan_digest;
  button.textContent = count ? `确认补齐 ${count} 项附件` : "暂无可补附件";
  button.disabled = !ready;
  button.addEventListener("click", async () => {
    if (button.disabled) return;
    button.disabled = true;
    status.textContent = "正在提交…";
    try {
      await confirm({ archive_id, plan_digest });
      status.textContent = "补件任务已提交";
    } catch (error) {
      if (error?.code === "ERR_CONFLICT" || error?.status === 409) {
        status.textContent = "计划已变化，请重新核验";
        return;
      }
      status.textContent = "提交失败，请重试";
      button.disabled = false;
    }
  });
  container.replaceChildren(primary, list, button, status);
}

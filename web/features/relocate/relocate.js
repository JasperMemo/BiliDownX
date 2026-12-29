const messages = {
  no_match: "未找到匹配文件，原位置仍缺失。",
  present: "原件仍在原位置。",
  conflict: "原位置已被其他内容占用。",
  copy: "原件仍在，以下文件为副本。",
  multiple: "找到多份匹配文件，请选择一份。",
  matched: "文件内容一致，请确认新位置。",
  pending: "正在确认新位置…",
  done: "已更新归档位置。",
  failed: "确认失败，请重新定位。"
};

export function mountRelocate(container, result, onConfirm) {
  const { status, candidates, asset_id } = result;
  const doc = container.ownerDocument;
  const message = doc.createElement("p");
  message.setAttribute("role", "status");
  message.textContent = messages[status];
  const list = doc.createElement("fieldset");
  const confirm = doc.createElement("button");
  confirm.type = "button";
  confirm.textContent = "确认新位置";
  const selectable = status === "multiple" || status === "matched";
  let selected = status === "matched" && candidates.length === 1 ? candidates[0] : null;
  let finished = false;
  confirm.disabled = !selected;
  list.hidden = !candidates.length;
  list.disabled = !selectable;

  for (const name of candidates) {
    const label = doc.createElement("label");
    const radio = doc.createElement("input");
    radio.type = "radio";
    radio.name = "relocate-" + asset_id;
    radio.checked = selected === name;
    radio.addEventListener("change", () => {
      if (finished || !selectable || !radio.checked) return;
      selected = name;
      confirm.disabled = false;
    });
    label.append(radio, name);
    list.append(label, doc.createElement("br"));
  }
  confirm.addEventListener("click", async () => {
    if (finished || !selected) return;
    finished = true;
    list.disabled = confirm.disabled = true;
    message.textContent = messages.pending;
    try {
      await onConfirm({ asset_id, relative_path: selected });
      message.textContent = messages.done;
    } catch {
      message.textContent = messages.failed;
    }
  });
  container.replaceChildren(message, list, confirm);
}

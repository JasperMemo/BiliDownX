/** Keep transient checks and completion status out of the persisted Basket DTO. */
export function drawerState(basket) {
  return { basket, checked: new Set(), unfinishedOnly: false, conflict: false };
}

// Index by selection, since two sources can point to the same resolved target.
export function visibleRows(state, { matches = () => true, complete = () => false,
  page = 1, pageSize = 50 } = {}) {
  const filtered = [];
  state.basket.selections.forEach((item, index) => {
    if (matches(item) && (!state.unfinishedOnly || !complete(item))) filtered.push(index);
  });
  const start = (page - 1) * pageSize;
  return { filtered, page: filtered.slice(start, start + pageSize) };
}

function edit(state, selections, defaults, previous) {
  return {
    ...state,
    checked: new Set(),
    basket: { selections, defaults, previous, revision: state.basket.revision + 1 },
  };
}

function sameSource(left, right) {
  return left.kind === right.kind && (left.list_id ?? null) === (right.list_id ?? null)
    && (left.mid ?? null) === (right.mid ?? null) && (left.chapter ?? "") === (right.chapter ?? "")
    && (left.title ?? "") === (right.title ?? "");
}

export function updateDrawer(state, action, view) {
  const { selections, defaults, previous } = state.basket;
  const snapshot = { selections, defaults };
  if (action.type === "conflict") return { ...state, conflict: true };
  if (action.type === "reload") return drawerState(action.basket);
  if (state.conflict) return state;
  switch (action.type) {
    case "unfinished":
      return { ...state, unfinishedOnly: !state.unfinishedOnly };
    case "toggle":
    case "selectPage":
    case "selectFiltered":
    case "invert": {
      const rows = visibleRows(state, view);
      let indices = action.type === "selectPage" ? rows.page : rows.filtered;
      if (action.type === "toggle") indices = [action.index];
      const checked = new Set(state.checked);
      for (const index of indices) {
        if ((action.type === "invert" || action.type === "toggle") && checked.has(index)) {
          checked.delete(index);
        } else {
          checked.add(index);
        }
      }
      return { ...state, checked };
    }
    case "removeSource": {
      const remaining = selections.filter((item, index) =>
        !sameSource(item.source, action.source) || (action.index != null && index !== action.index));
      return remaining.length === selections.length ? state : edit(state, remaining, defaults, snapshot);
    }
    case "clear":
      return selections.length ? edit(state, [], defaults, snapshot) : state;
    case "undo":
      return previous ? edit(state, previous.selections, previous.defaults, null) : state;
    case "applyDefaults":
      return edit(state, selections, action.defaults, snapshot);
    default:
      throw new Error("未知暂存篮操作");
  }
}

/** The host supplies dispatch and handles refresh by fetching a basket and dispatching reload. */
export function renderDrawer(root, state, dispatch, view) {
  const doc = root.ownerDocument;
  const drawer = doc.createElement("aside");
  drawer.setAttribute("aria-label", "暂存篮");
  function element(parent, tag, text) {
    const node = doc.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
  }
  function button(parent, label, action, disabled = false) {
    const node = element(parent, "button", label);
    node.type = "button";
    node.disabled = disabled || (state.conflict && action.type !== "refresh");
    node.addEventListener("click", () => dispatch(action));
    return node;
  }
  const { selections, previous } = state.basket;
  element(drawer, "h2", `暂存篮 · 已选 ${state.checked.size} / ${selections.length}`);
  if (state.conflict) {
    element(drawer, "p", "其他窗口已更新暂存篮，请刷新后重试。").setAttribute("role", "alert");
    button(drawer, "刷新草稿", { type: "refresh" });
  }
  button(drawer, "撤销", { type: "undo" }, !previous);
  button(drawer, "清空", { type: "clear" }, !selections.length);
  button(drawer, "全选本页", { type: "selectPage" });
  button(drawer, "全选全部筛选结果", { type: "selectFiltered" });
  button(drawer, "反选筛选结果", { type: "invert" });
  button(drawer, "仅未完成", { type: "unfinished" })
    .setAttribute("aria-pressed", String(state.unfinishedOnly));
  const list = element(drawer, "ul", "");
  for (const index of visibleRows(state, view).page) {
    const item = selections[index];
    const row = element(list, "li", "");
    const label = element(row, "label", "");
    const check = element(label, "input", "");
    check.type = "checkbox";
    check.checked = state.checked.has(index);
    check.disabled = state.conflict;
    check.addEventListener("change", () => dispatch({ type: "toggle", index }));
    label.append(`${item.title || item.ref} · P${item.p ?? 1} · ${item.source.title || item.source.kind}`);
    if (Object.values(item.overrides ?? {}).some(value => value != null)) {
      element(row, "span", "单项覆盖");
    }
    button(row, "移除来源", { type: "removeSource", source: item.source, index });
  }
  root.replaceChildren(drawer);
}

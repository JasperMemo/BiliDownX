// Each history entry owns its view data and selections. No network or storage.
export class ExploreNavigation {
  #history = [];
  #index = -1;

  constructor(view) {
    this.open(view);
  }

  open(view) {
    const frame = {
      view: structuredClone(view),
      page: 1,
      scroll: 0,
      filters: {},
      selected: [],
    };
    this.#history.splice(this.#index + 1, Infinity, frame);
    this.#index++;
    return this.current;
  }

  get current() {
    return structuredClone(this.#history[this.#index]);
  }

  update({ page, scroll, filters, view }) {
    const frame = this.#history[this.#index];
    if (page !== undefined && (!Number.isInteger(page) || page < 1 || page > 100)) {
      throw new RangeError("Page outside 1..100");
    }
    if (scroll !== undefined && (!Number.isFinite(scroll) || scroll < 0)) {
      throw new RangeError("Invalid scroll position");
    }
    const changes = structuredClone({ page, scroll, filters, view });
    for (const [key, value] of Object.entries(changes)) {
      if (value !== undefined) frame[key] = value;
    }
    return this.current;
  }

  select(item, checked) {
    const { selected } = this.#history[this.#index];
    const index = selected.findIndex(row =>
      row.bvid === item.bvid && row.page === item.page && row.cid === item.cid
    );
    if (checked && index < 0) selected.push(structuredClone(item));
    if (!checked && index >= 0) selected.splice(index, 1);
    return this.current;
  }

  back() {
    if (this.#index > 0) this.#index--;
    return this.current;
  }

  forward() {
    if (this.#index + 1 < this.#history.length) this.#index++;
    return this.current;
  }
}

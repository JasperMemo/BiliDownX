"""Bounded, read-only expansion through the normal throttled Bili client."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from kilidown.adapters.bilibili import API
from kilidown.domain import Failure, digest, normalize, require

MAX_PAGES = 100


@dataclass
class CollectionPage:
    rows: list
    data: dict
    number: int
    size: int
    kind: str

    @property
    def token(self):
        return digest([r.get("bvid") or r.get("aid") for r in self.rows])

    @property
    def title(self):
        meta = self.data.get("meta") or self.data.get("info") or {}
        return meta.get("title") or meta.get("name") or ""

    @property
    def more(self):
        pg = self.data.get("page") or {}
        count = pg.get("total", pg.get("count"))
        more = self.data.get("has_more")
        if more is not None:
            return more
        if count is not None:
            size = pg.get("page_size") or pg.get("ps") or pg.get("size") or self.size
            return self.number * int(size) < int(count)
        return self.kind != "toview" and len(self.rows) >= self.size


def read_page(client, origin, number):
    """Read one raw archive page through the caller's throttled client."""
    require(type(number) is int and 1 <= number <= MAX_PAGES, message="Page outside 1..100")
    kind = origin["kind"]
    params = {k: v for k, v in origin.items() if k != "kind"}
    size = 20 if kind == "favorite" else 30
    page = {**params, "pn": number, "ps": size}
    if kind == "up":
        data = client.signed("/x/space/wbi/arc/search", {**page, "order": "pubdate", "tid": 0})
        rows = data["list"]["vlist"]
    elif kind == "season":
        data = client.json(
            API + "/x/polymer/web-space/seasons_archives_list",
            {**params, "sort_reverse": "false", "page_num": number, "page_size": size},
        )
        rows = data["archives"]
    elif kind == "series":
        data = client.json(API + "/x/series/archives", {**page, "only_normal": "true"})
        rows = data["archives"]
    elif kind == "favorite":
        data = client.json(API + "/x/v3/fav/resource/list", {**page, "platform": "web"})
        rows = data["medias"] or []
    elif kind == "toview":
        require(client.cookies.get("SESSDATA"), "AUTH_REQUIRED")
        # The web endpoint normally returns one complete snapshot.
        data = client.json(API + "/x/v2/history/toview/web", page)
        rows = data["list"] or []
    else:
        raise Failure("INVALID_INPUT")
    require(isinstance(rows, list), "VERIFY")
    return CollectionPage(rows, data, number, size, kind)


def listed(client, origin, tick):
    kind = origin["kind"]
    if kind == "toview":
        require(client.cookies.get("SESSDATA"), "AUTH_REQUIRED")
    visited = set()
    # Independent cap on page work, even for sources whose filters keep no records.
    for number in range(1, MAX_PAGES + 1):
        tick("expanding")
        page = read_page(client, origin, number)
        token = page.token
        require(token not in visited, "VERIFY", "Upstream repeated a page")
        visited.add(token)
        title = page.title
        for row in page.rows:
            if kind == "favorite" and row.get("type", 2) != 2:
                continue
            if row.get("bvid"):
                # A declared multi-part archive expands explicitly. Unknown lengths
                # remain unresolved, so the single-video guard cannot silently take P1.
                count = row.get("videos") or (row.get("page") if kind == "favorite" else None)
                if type(count) is int and count > 1:
                    require(count <= 1000)
                    for part in range(1, count + 1):
                        yield {**row, "p": part, "cid": None}, title
                else:
                    yield row, title
        if not page.more:
            return
        require(page.rows, "VERIFY", "Empty upstream page with more results")
    raise Failure("INVALID_INPUT", "Too many source pages")


def publication_time(row):
    return row.get("pubdate") or row.get("created") or row.get("pubtime") or row.get("pubts")


def include(selector, row):
    keyword = selector.get("keyword")
    if keyword and keyword.casefold() not in str(row.get("title", "")).casefold():
        return False
    if selector.get("since"):
        stamp = publication_time(row)
        if not stamp:
            return False
        return (
            datetime.fromtimestamp(int(stamp), timezone(timedelta(hours=8))).date().isoformat()
            >= selector["since"]
        )
    return True


def candidates(client, selector, tick):
    source = selector["origin"]
    kind = source["kind"]
    if kind in ("single", "parts", "ugc_season"):
        tick("expanding")
        info, page = client.video_info(source["ref"])
        if kind == "ugc_season":
            season = info.get("ugc_season") or {}
            sections = season.get("sections") or []
            require(sections, "NOT_FOUND", "No attached UGC season")
            for section in sections:
                for episode in section.get("episodes", []):
                    row = {**(episode.get("arc") or {}), **episode}
                    page_detail = episode.get("page") or {}
                    if isinstance(page_detail, dict) and page_detail.get("page"):
                        row.update(p=page_detail["page"], cid=page_detail.get("cid", episode.get("cid")))
                    if row.get("bvid"):
                        yield row, season.get("title", "")
            return
        pages = info.get("pages") or []
        parts = source["parts"] if kind == "parts" else [int(page or 1)]
        require(
            kind == "parts" or page or len(pages) == 1,
            "INVALID_INPUT",
            "Choose a part or request explicit expansion",
        )
        for index in parts or range(1, len(pages) + 1):
            require(index <= len(pages), "INVALID_INPUT", "Part outside the video")
            p = pages[index - 1]
            yield (
                {
                    "bvid": info["bvid"],
                    "p": index,
                    "cid": p["cid"],
                    "title": info["title"] + " " + p.get("part", ""),
                    "pubdate": info["pubdate"],
                },
                "",
            )
        return
    yield from listed(client, source, tick)


def expand(client, spec, tick):
    """Freeze ordered references only. Playback URLs are never persisted."""
    children = []
    seen = set()
    for i, selector in enumerate(spec["batch"]):
        policy = digest(selector["options"])
        for row, collection in candidates(client, selector, tick):
            if not include(selector, row):
                continue
            ref = normalize(row["bvid"])
            require(ref.startswith("BV") and "?" not in ref, "VERIFY")
            if row.get("p"):
                ref = normalize(f"{ref}?p={row['p']}")
            token = (
                ref,
                policy,
                collection if "{collection}" in selector["options"]["naming_template"] else "",
            )
            if token in seen:
                continue
            seen.add(token)
            require(len(children) < spec["max_items"], "INVALID_INPUT", "Expansion exceeds max_items")
            children.append(
                {
                    "index": i,
                    "ref": ref,
                    "cid": row.get("cid") if row.get("p") else None,
                    "collection": str(collection)[:256],
                }
            )
    require(children, "NOT_FOUND", "No matching media")
    return children

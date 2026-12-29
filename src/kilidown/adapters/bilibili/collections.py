"""Bounded, read-only expansion through the normal throttled Bili client."""

from datetime import datetime, timedelta, timezone

from kilidown.adapters.bilibili import API
from kilidown.domain import Failure, digest, normalize, require


def listed(client, origin, tick):
    kind = origin["kind"]
    params = {k: v for k, v in origin.items() if k != "kind"}
    if kind == "toview":
        require(client.cookies.get("SESSDATA"), "AUTH_REQUIRED")
    visited = set()
    # Independent cap on page work, even for sources whose filters keep no records.
    for number in range(1, 101):
        tick("expanding")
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
            # The web endpoint normally returns one complete snapshot.
            data = client.json(API + "/x/v2/history/toview/web", page)
            rows = data["list"] or []
        else:
            raise Failure("INVALID_INPUT")
        require(isinstance(rows, list), "VERIFY")
        token = digest([r.get("bvid") or r.get("aid") for r in rows])
        require(token not in visited, "VERIFY", "Upstream repeated a page")
        visited.add(token)
        meta = data.get("meta") or data.get("info") or {}
        title = meta.get("title") or meta.get("name") or ""
        for row in rows:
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
        pg = data.get("page") or {}
        count = pg.get("total", pg.get("count"))
        more = data.get("has_more")
        if more is None:
            if count is not None:
                more = number * int(pg.get("page_size") or pg.get("ps") or pg.get("size") or size) < int(
                    count
                )
            else:
                more = kind != "toview" and len(rows) >= size
        if not more:
            return
        require(rows, "VERIFY", "Empty upstream page with more results")
    raise Failure("INVALID_INPUT", "Too many source pages")


def include(selector, row):
    keyword = selector.get("keyword")
    if keyword and keyword.casefold() not in str(row.get("title", "")).casefold():
        return False
    if selector.get("since"):
        stamp = row.get("pubdate") or row.get("created") or row.get("pubtime") or row.get("pubts")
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

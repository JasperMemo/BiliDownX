"""Read-only discovery from a single Bili.video_info response."""

import re

from kilidown.domain import require


def _season(season):
    if not season:
        return None
    sections = []
    for section in season.get("sections") or []:
        episodes = []
        for episode in section.get("episodes") or []:
            arc = episode.get("arc") or {}
            bvid = episode.get("bvid") or arc.get("bvid")
            if not bvid:
                continue
            detail = episode.get("page")
            if not isinstance(detail, dict):
                detail = {"page": detail}
            episodes.append(
                {
                    "bvid": bvid,
                    "page": detail.get("page"),
                    "cid": detail.get("cid") or episode.get("cid") or arc.get("cid"),
                    "title": episode.get("title") or arc.get("title", ""),
                }
            )
        sections.append(
            {"id": section.get("id"), "title": section.get("title", ""), "episodes": episodes}
        )
    return {"id": season.get("id"), "title": season.get("title", ""), "sections": sections}


def explore_single(client, value):
    """Return page selection and optional links. Client failures propagate unchanged.

    A missing link is None. An attached season can itself have zero sections.
    """
    info, requested = client.video_info(value)
    pages = [
        {
            "bvid": info["bvid"],
            "page": index,
            "cid": part["cid"],
            "title": part.get("part") or info.get("title", ""),
        }
        for index, part in enumerate(info.get("pages") or [], 1)
    ]
    current = None
    state = "choose_part" if pages else "empty"
    if requested or len(pages) == 1:
        index = int(requested or 1)
        require(1 <= index <= len(pages), "INVALID_INPUT", f"P{index} outside the video")
        current = pages[index - 1]
        state = "ready"

    mid = (info.get("owner") or {}).get("mid")
    up = None
    if re.fullmatch(r"[1-9][0-9]{0,17}", str(mid)):
        up = {"kind": "up", "mid": int(mid)}

    return {
        "bvid": info["bvid"],
        "title": info.get("title", ""),
        "state": state,
        "current": current,
        "pages": pages,
        "ugc_season": _season(info.get("ugc_season")),
        "up": up,
    }

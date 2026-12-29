"""On-demand uploader discovery. Keep one UpPages per open uploader view."""

import re
from datetime import date, datetime, timedelta, timezone

from kilidown.adapters.bilibili.collections import MAX_PAGES, publication_time, read_page
from kilidown.domain import Failure, require


def _date(value):
    if value is None:
        return None
    require(isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value))
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise Failure("INVALID_INPUT", "Invalid date") from None


def filter_items(items, *, keyword="", since=None, until=None):
    """Filter loaded rows only. Both calendar bounds are inclusive in UTC+8."""
    require(isinstance(keyword, str))
    keyword = keyword.strip().casefold()
    start, end = _date(since), _date(until)
    require(not start or not end or start <= end, message="Reversed date range")
    matches = []
    for item in items:
        if keyword not in item["title"].casefold():
            continue
        if start or end:
            if not item["pubdate"]:
                continue
            try:
                day = datetime.fromtimestamp(item["pubdate"], timezone(timedelta(hours=8))).date()
            except OSError, OverflowError, ValueError:
                raise Failure("VERIFY", "Invalid publication date") from None
            if (start and day < start) or (end and day > end):
                continue
        matches.append(item)
    return matches


class UpPages:
    """Consume numbered pages once. Retry a failed read with the same number."""

    def __init__(self, client, mid):
        require(re.fullmatch(r"[1-9][0-9]{0,17}", str(mid)))
        self._client = client
        self._mid = int(mid)
        self._visited = set()
        self._more = True

    def read(self, number):
        require(type(number) is int and 1 <= number <= MAX_PAGES, message="Page outside 1..100")
        require(number > len(self._visited), message="Repeated page cursor")
        require(self._more, "NOT_FOUND", "No more pages")
        require(number == len(self._visited) + 1, message="Unexpected page cursor")
        origin = {"kind": "up", "mid": self._mid}
        try:
            page = read_page(self._client, origin, number)
            pn = (page.data.get("page") or {}).get("pn")
            require(pn is None or str(pn) == str(number), "VERIFY", "Upstream repeated or wrong cursor")
            token = page.token
            require(token not in self._visited, "VERIFY", "Upstream repeated a page")
            more = page.more
            require(page.rows or not more, "VERIFY", "Empty upstream page with more results")
            items = []
            for row in page.rows:
                bvid = row["bvid"]
                require(isinstance(bvid, str) and re.fullmatch(r"BV1[0-9A-Za-z]{9}", bvid), "VERIFY")
                stamp = publication_time(row)
                items.append(
                    {
                        "bvid": bvid,
                        "cid": row.get("cid"),
                        "title": str(row.get("title") or ""),
                        "pubdate": int(stamp) if stamp else None,
                        "origin": {**origin, "page": number},
                    }
                )
        except AttributeError, KeyError, TypeError, ValueError, OverflowError:
            raise Failure("VERIFY", "Malformed uploader page") from None

        self._visited.add(token)
        self._more = bool(more)
        limited = self._more and number == MAX_PAGES
        return {
            "state": "ready" if items else "empty",
            "page": number,
            "items": items,
            "next_page": number + 1 if self._more and not limited else None,
            "limited": limited,
        }

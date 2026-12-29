"""Single-video metadata. Signed URLs and credentials never leave this boundary."""

import hashlib
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from urllib.parse import urlencode, urljoin, urlsplit

from curl_cffi import CurlOpt, requests

from kilidown.adapters.storage.sqlite_store import uid
from kilidown.core.spawner import FileLock
from kilidown.core.track_options import track_evidence
from kilidown.domain import Failure, Media, digest, normalize, require

API = "https://api.bilibili.com"
MIX = (
    46,
    47,
    18,
    2,
    53,
    8,
    23,
    32,
    15,
    50,
    10,
    31,
    58,
    3,
    45,
    35,
    27,
    43,
    5,
    49,
    33,
    9,
    42,
    19,
    29,
    28,
    14,
    39,
    12,
    38,
    41,
    13,
)


def sign(params, key, ts):
    pairs = {
        k: "".join(ch for ch in str(v) if ch not in "!'()*")
        for k, v in sorted({**params, "wts": ts}.items())
    }
    pairs["w_rid"] = hashlib.md5((urlencode(pairs) + key).encode(), usedforsecurity=False).hexdigest()
    return pairs


def public_url(url):
    if url.startswith("//"):
        url = "https:" + url
    if url.startswith("http://"):
        url = "https://" + url[7:]
    u = urlsplit(url)
    require(
        u.scheme == "https"
        and u.hostname
        and u.netloc == u.hostname
        and (
            u.hostname.endswith(".hdslb.com")
            or u.hostname.endswith(".bilivideo.com")
            or u.hostname
            in {
                "i0.hdslb.com",
                "comment.bilibili.com",
                "aisubtitle.hdslb.com",
                "api.bilibili.com",
                "b23.tv",
                "passport.bilibili.com",
            }
        ),
        "INVALID_INPUT",
        "Unexpected upstream URL",
    )
    return url


class Bili:
    def __init__(self, store, cookies=None, session=None):
        self.store = store
        self.cookies = cookies or {}
        self.http = session or requests.Session(
            trust_env=False,
            impersonate="chrome",
            curl_options={CurlOpt.MAXFILESIZE_LARGE: 32 * 1024**2},
            headers={"Referer": "https://www.bilibili.com/"},
        )
        self.lock = threading.RLock()

    def request(self, url, params=None, binary=False, redirect=False):
        with self.lock:
            url = public_url(url)
            self.store.pace()
            owner = uid()
            probe = self.store.admit(owner)
            host = urlsplit(url).hostname
            headers = {}
            if host == "api.bilibili.com" and self.cookies:
                headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
            try:
                r = self.http.get(
                    url, params=params, headers=headers, allow_redirects=False, timeout=(6, 18)
                )
            except requests.RequestsError:
                raise Failure("NETWORK_TIMEOUT") from None
            if r.status_code == 412:
                raise self.store.hit("RATE_LIMITED_412")
            if redirect:
                require(
                    r.status_code in (301, 302, 303, 307, 308), "INVALID_INPUT", "Invalid short link"
                )
                result = r.headers["location"]
            else:
                require(r.status_code == 200, "NOT_FOUND" if r.status_code == 404 else "NETWORK_TIMEOUT")
                require(len(r.content) <= 32 * 1024**2, "VERIFY")
                if binary:
                    result = r.content
                else:
                    try:
                        result = r.json()
                    except ValueError:
                        raise Failure("NETWORK_TIMEOUT", "Bad upstream response") from None
                    code = result.get("code", 0)
                    if code == -352:
                        raise self.store.hit("RISK_CONTROL_352")
                    if code == -101 and url.endswith("/nav") and result.get("data"):
                        code = 0
                    if code:
                        raise Failure(
                            {
                                -101: "AUTH_EXPIRED",
                                -404: "NOT_FOUND",
                                -403: "AUTH_REQUIRED",
                                -400: "WBI_SIGN_FAILED",
                                -10403: "VIP_REQUIRED",
                            }.get(code, "NOT_FOUND")
                        )
            if probe:
                self.store.probe_ok(owner)
            return result

    def json(self, url, params=None):
        return self.request(url, params)["data"]

    def nav(self):
        return self.json(API + "/x/web-interface/nav")

    def key(self, previous=None):
        with FileLock("wbi.lock"):
            row = self.store.one("SELECT * FROM cache WHERE name='wbi'")
            if row and time.time() < row["expiry"] <= time.time() + 43201 and row["value"] != previous:
                return row["value"]
            images = self.nav().get("wbi_img") or {}
            raw = "".join(
                PurePosixPath(urlsplit(images.get(k, "")).path).stem for k in ("img_url", "sub_url")
            )
            require(len(raw) >= 64, "WBI_SIGN_FAILED")
            key = "".join(raw[i] for i in MIX)
            with self.store.tx() as c:
                c.execute("INSERT OR REPLACE INTO cache VALUES('wbi',?,?)", (key, time.time() + 43200))
            return key

    def signed(self, path, params):
        key = self.key()
        try:
            return self.json(API + path, sign(params, key, int(time.time())))
        except Failure as e:
            if e.code != "WBI_SIGN_FAILED":
                raise
            return self.json(API + path, sign(params, self.key(key), int(time.time())))

    def video_info(self, value):
        ref = normalize(value)
        for _ in range(3):
            if not ref.startswith("https:"):
                break
            location = self.request(ref, redirect=True)
            ref = normalize(urljoin(ref, location))
        require(not ref.startswith("https:"))
        ident, _, page = ref.partition("?p=")
        info = self.json(
            API + "/x/web-interface/view",
            {"bvid": ident} if ident.startswith("BV") else {"aid": ident[2:]},
        )
        bvid = normalize(info["bvid"])
        require(
            bvid.startswith("BV") and "?" not in bvid and not info.get("redirect_url"),
            "INVALID_INPUT",
            "Only ordinary videos are supported",
        )
        if ident.startswith("BV"):
            require(ident == bvid, "CONFLICT", "Upstream media identity changed")
        return info, page

    def resolve(self, value):
        info, page = self.video_info(value)
        return self.media_from_info(info, page)

    @staticmethod
    def media_from_info(info, page):
        bvid = info["bvid"]
        pages = info.get("pages") or []
        require(page or len(pages) == 1, "INVALID_INPUT", "Choose a single part with ?p=N")
        ix = int(page or 1)
        require(ix <= len(pages), "INVALID_INPUT", "Missing part")
        p = pages[ix - 1]
        return Media(
            bvid,
            int(p["cid"]),
            ix,
            info["title"],
            info["owner"]["name"],
            datetime.fromtimestamp(info["pubdate"], timezone(timedelta(hours=8))).date().isoformat(),
            int(p.get("duration", info.get("duration", 0))),
            info.get("pic", ""),
            str(info["owner"].get("mid", "")),
            p.get("part", ""),
            (info.get("ugc_season") or {}).get("title", ""),
            info.get("tname", ""),
        )

    def formats(self, media):
        data = self.signed(
            "/x/player/wbi/playurl",
            {"bvid": media.bvid, "cid": media.cid, "qn": 120, "fnver": 0, "fnval": 4048, "fourk": 1},
        )
        dash = data.get("dash") or {}
        tracks = []
        streams = [
            ("video", dash.get("video")),
            ("audio", dash.get("audio")),
            ("audio", (dash.get("dolby") or {}).get("audio")),
            ("audio", (dash.get("flac") or {}).get("audio")),
        ]
        for stream, entries in streams:
            if isinstance(entries, dict):
                entries = [entries]
            for f in entries or []:
                evidence = track_evidence(f)
                if evidence["id"] is None and stream == "video":
                    continue
                tracks.append(
                    evidence
                    | {
                        "type": stream,
                        "identity": digest(urlsplit(f.get("baseUrl") or f.get("base_url") or "").path),
                    }
                )
        qualities = sorted({t["id"] for t in tracks if t["type"] == "video"}, reverse=True)
        return {
            "available_qualities": qualities,
            "advertised_qualities": data.get("accept_quality", []),
            "tracks": tracks,
        }

    def languages(self, media):
        data = self.signed("/x/player/wbi/v2", {"bvid": media.bvid, "cid": media.cid})
        require(not data.get("need_login_subtitle"), "AUTH_REQUIRED")
        return (data.get("subtitle") or {}).get("subtitles") or []

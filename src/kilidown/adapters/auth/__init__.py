"""Local platform vaults and credential-free external engine access."""

import json
import logging
import os
import re
import sys
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from kilidown.core.spawner import FileLock
from kilidown.domain import Failure, require

COOKIE_NAMES = ("SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "buvid3", "buvid4", "sid")


def redact(text):
    return re.sub(
        r"(?i)(?:cookie|sessdata|bili_jct|buvid\d|refresh_token|qrcode_key|w_rid|https?://).*",
        "[redacted]",
        str(text),
    )


def secure_logs():
    old = logging.getLogRecordFactory()

    def filtered(*args, **kwargs):
        rec = old(*args, **kwargs)
        rec.msg = redact(rec.getMessage())
        rec.args = ()
        rec.exc_info = rec.exc_text = None
        return rec

    logging.setLogRecordFactory(filtered)


def private_dir():
    require(sys.platform == "win32", "VAULT", "Windows private directory required")
    import pywintypes
    import win32api
    import win32con
    import win32file
    import win32security as sec

    from kilidown.core.template import home, within

    parent = home()
    parent.mkdir(parents=True, exist_ok=True)
    path = within(parent, parent / "private")
    token = sec.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        sid = sec.GetTokenInformation(token, sec.TokenUser)[0]
    finally:
        token.Close()
    sddl = "D:P(A;OICI;FA;;;" + sec.ConvertSidToStringSid(sid) + ")"
    sa = pywintypes.SECURITY_ATTRIBUTES()
    sa.bInheritHandle = False
    sa.SECURITY_DESCRIPTOR = sec.ConvertStringSecurityDescriptorToSecurityDescriptor(sddl, 1)
    try:
        win32file.CreateDirectory(str(path), sa)
    except pywintypes.error as e:
        if e.winerror != 183:
            raise Failure("VAULT") from None
    require(path.is_dir(), "VAULT")
    sd = sec.GetFileSecurity(str(path), sec.DACL_SECURITY_INFORMATION | sec.OWNER_SECURITY_INFORMATION)
    acl = sd.GetSecurityDescriptorDacl()
    require(
        sd.GetSecurityDescriptorOwner() == sid
        and sd.GetSecurityDescriptorControl()[0] & sec.SE_DACL_PROTECTED
        and acl is not None
        and acl.GetAceCount() == 1,
        "VAULT",
        "Unsafe credentials ACL",
    )
    (kind, flags), mask, trustee = acl.GetAce(0)
    require(kind == 0 and flags & 3 == 3 and trustee == sid and mask & 0x1F01FF == 0x1F01FF, "VAULT")
    return path


@dataclass(frozen=True, slots=True)
class EngineAccess:
    """Only the access decision crosses the adapter boundary."""

    engine: str
    authenticated: bool

    def require_guest(self, engine):
        require(engine == self.engine, "VAULT")
        require(
            not self.authenticated,
            "LOGIN_MEMORY_HANDOFF_UNSUPPORTED",
            f"{engine} 暂不支持安全的内存凭据传递，请使用访客模式。",
        )


class Vault:
    def __init__(self):
        self.keychain = None
        if sys.platform == "darwin":
            from .keychain import Keychain

            self.keychain = Keychain()
        elif sys.platform == "win32":
            self.root = private_dir()
            self.path = self.root / "session.dpapi"
        else:
            raise Failure("VAULT", f"Unsupported credential platform: {sys.platform}")

    def session(self):
        if self.keychain is not None:
            return self.keychain.session()

        import pywintypes
        import win32crypt

        from kilidown.core.template import within

        if not self.path.exists():
            return {"generation": "guest", "cookies": {}}
        try:
            data = within(self.root, self.path).read_bytes()
            return json.loads(win32crypt.CryptUnprotectData(data, None, None, None, 1)[1])
        except ValueError, OSError, pywintypes.error:
            raise Failure("VAULT", "Cannot decrypt session") from None

    def save(self, auth, expected):
        with FileLock("auth.lock"):
            require(self.session()["generation"] == expected, "CONFLICT", "Login state changed")
            auth = {**auth, "generation": uuid.uuid4().hex}
            raw = json.dumps(auth).encode()
            if self.keychain is not None:
                self.keychain.save(raw)
            else:
                self._save_windows(raw)

    def _save_windows(self, raw):
        import win32crypt

        enc = win32crypt.CryptProtectData(raw, "Kilidown", None, None, None, 1)
        require(win32crypt.CryptUnprotectData(enc, None, None, None, 1)[1] == raw, "VAULT")
        tmp = self.root / (uuid.uuid4().hex + ".dpapi")
        with tmp.open("xb") as f:
            f.write(enc)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def logout(self):
        self.save({"cookies": {}}, self.session()["generation"])

    def status(self):
        s = self.session()
        return {
            "authenticated": bool(s["cookies"].get("SESSDATA")),
            "username_masked": s.get("masked"),
            "vip_status": s.get("vip_status", "unknown"),
            "last_verified_at": s.get("verified"),
            "refresh_capable": bool(s.get("refresh_token")),
        }

    def sweep(self):
        """Only called under the sole worker lock, never during a concurrent login."""
        if self.keychain is not None:
            return
        from kilidown.core.template import within

        for p in self.root.glob("engine-*"):
            if re.fullmatch(r"engine-[a-f0-9]{32}\.(toml|txt)", p.name):
                within(self.root, p).unlink(missing_ok=True)

    @contextmanager
    def credentials(self, engine, cookies):
        require(engine in ("yutto", "yt_dlp"), "ENGINE_MISSING")
        require(isinstance(cookies, dict), "VAULT")
        yield EngineAccess(engine, bool(cookies))


def identity(nav):
    require(nav.get("isLogin"), "AUTH_EXPIRED")
    name = nav.get("uname") or "?"
    return {
        "masked": name[0] + "***",
        "vip_status": "active"
        if nav.get("vipStatus") == 1 or (nav.get("vip") or {}).get("status") == 1
        else "inactive",
        "verified": time.time(),
    }


QR_BASE = "https://passport.bilibili.com/x/passport-login/web/qrcode/"


class QRLogin:
    def __init__(self, vault, client):
        self.vault = vault
        self.client = client
        self.generation = vault.session()["generation"]
        qr = client.json(QR_BASE + "generate", {"source": "main-fe-header"})
        self.url = qr["url"]
        require(
            urlsplit(self.url).hostname
            in {"account.bilibili.com", "passport.bilibili.com", "www.bilibili.com"}
            and self.url.startswith("https://"),
            "AUTH_REQUIRED",
        )
        self.key = qr["qrcode_key"]
        self.expires = time.monotonic() + 180

    def poll(self):
        require(time.monotonic() < self.expires, "AUTH_EXPIRED", "QR expired")
        client = self.client
        r = client.json(QR_BASE + "poll", {"qrcode_key": self.key, "source": "main-fe-header"})
        if r["code"] in (86101, 86090):
            return {"status": "waiting" if r["code"] == 86101 else "scanned"}
        require(r["code"] == 0, "AUTH_EXPIRED", "QR expired or rejected")
        query = parse_qs(urlsplit(r.get("url", "")).query)
        cookies = {k: v[0] for k, v in query.items() if k in COOKIE_NAMES and v}
        for cookie in client.http.cookies.jar:
            if cookie.name in COOKIE_NAMES and cookie.domain.lstrip(".") == "bilibili.com":
                cookies[cookie.name] = cookie.value
        require(cookies.get("SESSDATA"), "AUTH_REQUIRED", "QR returned no session")
        client.cookies = cookies
        nav = client.nav()
        self.vault.save(
            {"cookies": cookies, "refresh_token": r.get("refresh_token"), **identity(nav)},
            self.generation,
        )
        return {"status": "authenticated", **self.vault.status()}


def login(vault, client, display=None):
    import segno

    session = QRLogin(vault, client)
    if display:
        display(session.url)
    else:
        require(sys.stderr.isatty(), "AUTH_REQUIRED", "Use an interactive local terminal")
        segno.make(session.url).terminal(out=sys.stderr, compact=True)
        print("请使用哔哩哔哩 App 扫描上方二维码登录（180 秒内有效）...", file=sys.stderr, flush=True)
    while True:
        time.sleep(2)
        result = session.poll()
        status = result.pop("status")
        if status == "authenticated":
            return result
        if status == "scanned" and not display:
            print("已扫码，请在哔哩哔哩客户端确认登录。", file=sys.stderr)

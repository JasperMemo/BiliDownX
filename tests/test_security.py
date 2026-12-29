import json
import time
import tomllib

import pytest
import win32security as sec

from kilidown.adapters.auth import Vault, login, redact
from kilidown.core.template import home, render, root_for, units, within
from kilidown.domain import Failure
from kilidown.schemas import Request


def test_dpapi_and_dacl(vault):
    marker = "test-only-credential-231"
    creds = {"SESSDATA": marker, "bili_jct": "abc", "refresh_token": "hidden"}
    vault.save({"cookies": creds, "refresh_token": "hidden"}, "guest")
    generation = vault.session()["generation"]
    assert marker.encode() not in vault.path.read_bytes()
    assert marker not in json.dumps(vault.status())
    sd = sec.GetFileSecurity(str(vault.root), sec.DACL_SECURITY_INFORMATION)
    assert sd.GetSecurityDescriptorControl()[0] & sec.SE_DACL_PROTECTED
    assert sd.GetSecurityDescriptorDacl().GetAceCount() == 1
    for engine in ("yutto", "yt_dlp"):
        with vault.credentials(engine, creds) as f:
            doc = f.read_text("utf-8")
            assert marker in doc and "hidden" not in doc
            if engine == "yutto":
                assert tomllib.loads(doc)["profiles"]["default"]["SESSDATA"] == marker
            else:
                assert doc.startswith("# Netscape") and "\tSESSDATA\t" in doc
            acl = sec.GetFileSecurity(str(f), sec.DACL_SECURITY_INFORMATION).GetSecurityDescriptorDacl()
            assert (
                acl.GetAceCount() == 1
                and acl.GetAce(0)[2] == sd.GetSecurityDescriptorDacl().GetAce(0)[2]
            )
        assert not f.exists()
    assert marker not in redact("error: Cookie: SESSDATA=" + marker)
    vault.logout()
    assert not vault.status()["authenticated"]
    assert generation != vault.session()["generation"]
    with pytest.raises(Failure):
        vault.save({"cookies": creds}, generation)


def test_unprotected_private_dir_is_rejected():
    (home() / "private").mkdir()
    with pytest.raises(Failure):
        Vault()


def test_sweep_only_owned(vault):
    p = vault.root / ("engine-" + "1" * 32 + ".txt")
    p.write_text("test")
    unrelated = vault.root / "engine-my-file.txt"
    unrelated.write_text("test")
    vault.sweep()
    assert not p.exists() and unrelated.exists()


def test_qr_login_only_synthetic(vault, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(time, "sleep", lambda s: None)

    class Fake:
        http = SimpleNamespace(cookies=SimpleNamespace(jar=[]))

        def json(self, url, params):
            if url.endswith("generate"):
                return {
                    "url": "https://account.bilibili.com/h5/account-h5/auth/scan-web?oauthKey=mock",
                    "qrcode_key": "key",
                }
            return {
                "url": "https://passport.bilibili.com/?SESSDATA=private%252Ftoken&bili_jct=mock",
                "code": 0,
                "refresh_token": "secret",
            }

        def nav(self):
            return {"isLogin": True, "uname": "Example", "vipStatus": 1}

    result = login(vault, Fake(), lambda qr: None)
    assert result["vip_status"] == "active" and result["username_masked"] == "E***"
    assert "secret" not in str(result)
    assert vault.session()["cookies"]["SESSDATA"] == "private%2Ftoken"


def test_template_limits(client, media, tmp_path):
    root = root_for()
    for t in [
        "../bad",
        "x/../bad",
        "C:/evil",
        "//server/folder",
        "x\\y",
        "AUX.txt",
        "con",
        "{title.__class__}",
        "{title[0]}",
        "a:b",
        "x.",
        "x ",
        ".kilidown-tmp",
    ]:
        with pytest.raises(Failure):
            render(root, t, media, "archive_4k")
    with pytest.raises(Failure):
        root_for("unauthorized")
    with pytest.raises(Failure):
        within(root, root.parent / "escape")
    dest = render(root, "😀" * 155 + "{title}", media, "archive_4k")
    assert media.bvid in str(dest) and units(str(dest)) <= 232
    assert not root.exists()
    req = Request(inputs=[media.bvid], preset="archive_4k")
    assert client.request(req, True)["status"] == "dry_run" and not client.store.recent()


def test_windows_junction(tmp_path):
    root = root_for()
    root.mkdir()
    link = root / "junction"
    import _winapi

    _winapi.CreateJunction(str(tmp_path), str(link))
    try:
        with pytest.raises(Failure):
            within(root, link / "file")
    finally:
        link.rmdir()

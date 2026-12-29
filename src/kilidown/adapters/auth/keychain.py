"""Non-synchronizing macOS generic passwords.

macOS 真机 Keychain 与签名 helper 访问待原生 runner 实测。
"""

import ctypes as ct
import json
import sys
from contextlib import ExitStack, contextmanager

from kilidown.domain import Failure, digest, require

NOT_FOUND = -25300
RECOVERY = "无法访问本机钥匙串，请解锁钥匙串或重新扫码登录。"


class Keychain:
    """Bind directly to Security.framework, never a configurable password backend."""

    def __init__(self):
        require(sys.platform == "darwin", "VAULT", "macOS Keychain required")

    def session(self):
        try:
            raw = _Security().read()
            if raw is None:
                return {"generation": "guest", "cookies": {}}
            session = json.loads(raw)
            require(
                isinstance(session, dict)
                and isinstance(session.get("cookies"), dict)
                and isinstance(session.get("generation"), str)
                and session["generation"],
                "VAULT",
                RECOVERY,
            )
            return session
        except AttributeError, ValueError, OSError, ImportError, ct.ArgumentError:
            raise Failure("VAULT", RECOVERY) from None

    def save(self, raw):
        try:
            _Security().write(raw)
        except AttributeError, ValueError, OSError, ImportError, ct.ArgumentError:
            raise Failure("VAULT", RECOVERY) from None


class _Security:
    def __init__(self):
        frameworks = "/System/Library/Frameworks/"
        self.cf = ct.CDLL(frameworks + "CoreFoundation.framework/CoreFoundation")
        self.sec = ct.CDLL(frameworks + "Security.framework/Security")
        ptr = ct.c_void_p
        self.cf.CFRelease.argtypes = [ptr]
        self.cf.CFRelease.restype = None
        self.cf.CFStringCreateWithCString.argtypes = [ptr, ct.c_char_p, ct.c_uint32]
        self.cf.CFStringCreateWithCString.restype = ptr
        self.cf.CFDataCreate.argtypes = [ptr, ct.c_char_p, ct.c_long]
        self.cf.CFDataCreate.restype = ptr
        self.cf.CFDataGetLength.argtypes = [ptr]
        self.cf.CFDataGetLength.restype = ct.c_long
        self.cf.CFDataGetBytePtr.argtypes = [ptr]
        self.cf.CFDataGetBytePtr.restype = ptr
        self.cf.CFDictionaryCreate.argtypes = [ptr, ptr, ptr, ct.c_long, ptr, ptr]
        self.cf.CFDictionaryCreate.restype = ptr
        self.sec.SecItemCopyMatching.argtypes = [ptr, ct.POINTER(ptr)]
        self.sec.SecItemUpdate.argtypes = [ptr, ptr]
        self.sec.SecItemAdd.argtypes = [ptr, ct.POINTER(ptr)]

    @contextmanager
    def _query(self, raw=None):
        from kilidown.core.template import home

        with ExitStack() as stack:

            def own(ref):
                require(ref, "VAULT", RECOVERY)
                stack.callback(self.cf.CFRelease, ref)
                return ref

            def string(value):
                return own(self.cf.CFStringCreateWithCString(None, value.encode(), 0x08000100))

            def dictionary(entries):
                # Borrow all keys and values until the Security call returns.
                array = ct.c_void_p * len(entries)
                keys = array(*(ct.c_void_p.in_dll(self.sec, k) for k in entries))
                return own(
                    self.cf.CFDictionaryCreate(
                        None, keys, array(*entries.values()), len(entries), None, None
                    )
                )

            attrs = {
                "kSecClass": ct.c_void_p.in_dll(self.sec, "kSecClassGenericPassword"),
                "kSecAttrService": string("Kilidown.session"),
                "kSecAttrAccount": string(digest(str(home().resolve()))),
                "kSecAttrSynchronizable": ct.c_void_p.in_dll(self.cf, "kCFBooleanFalse"),
            }
            if raw is None:
                attrs["kSecReturnData"] = ct.c_void_p.in_dll(self.cf, "kCFBooleanTrue")
                yield dictionary(attrs), None, None
            else:
                changes = {"kSecValueData": own(self.cf.CFDataCreate(None, raw, len(raw)))}
                yield dictionary(attrs), dictionary(changes), dictionary(attrs | changes)

    def read(self):
        data = ct.c_void_p()
        with self._query() as (query, _, _):
            status = self.sec.SecItemCopyMatching(query, ct.byref(data))
            if status == NOT_FOUND:
                return None
            require(status == 0 and data, "VAULT", RECOVERY)
            try:
                return ct.string_at(self.cf.CFDataGetBytePtr(data), self.cf.CFDataGetLength(data))
            finally:
                self.cf.CFRelease(data)

    def write(self, raw):
        with self._query(raw) as (query, changes, new_item):
            status = self.sec.SecItemUpdate(query, changes)
            if status == NOT_FOUND:
                status = self.sec.SecItemAdd(new_item, None)
            require(status == 0, "VAULT", RECOVERY)

"""Private, versioned basket drafts. Serialize readers and writers across windows."""

import os
import re
from pathlib import Path
from uuid import uuid4

from pydantic import StrictInt, ValidationError

from kilidown.adapters.auth import private_dir
from kilidown.core.basket import Basket, RevisionConflict
from kilidown.core.spawner import FileLock
from kilidown.core.template import home, within
from kilidown.schemas import DTO

MAX_DRAFT_BYTES = 8 * 1024 * 1024
SCHEMA_VERSION = 1
_CREDENTIAL = re.compile(
    r"(?i)(?:cookie|token|authorization|access_key|qrcode_key|w_rid|buvid[34]|sid|"
    r"sessdata|bili_jct|dedeuserid(?:__ckmd5)?)\s*[:=]|bearer\s+\S+|//[^\s/]+"
)


class _Document(DTO):
    schema_version: StrictInt
    basket: Basket


def _decode(data: bytes) -> Basket:
    if len(data) > MAX_DRAFT_BYTES:
        raise ValueError("草稿过大，请分篮")
    document = _Document.model_validate_json(data, strict=True)
    if document.schema_version != SCHEMA_VERSION:
        raise ValueError("不支持的草稿版本")
    basket = document.basket
    if not {"revision", "selections", "defaults", "previous"} <= basket.model_fields_set:
        raise ValueError("草稿不完整")
    for draft in (basket, basket.previous):
        if draft is None:
            continue
        texts = [draft.defaults.naming_template]
        for item in draft.selections:
            texts.extend(
                (item.title, item.source.title, item.source.chapter, item.overrides.naming_template)
            )
        if any(_CREDENTIAL.search(text) for text in texts if text):
            raise ValueError("草稿禁止保存链接或凭据")
    return basket


def _encode(basket: Basket) -> bytes:
    document = _Document(schema_version=SCHEMA_VERSION, basket=basket)
    data = document.model_dump_json().encode()
    # Revalidate even untrusted model_copy/model_construct instances before writing any bytes.
    _decode(data)
    return data


def _replace(path: Path, data: bytes) -> None:
    temp = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    stream = temp.open("xb")
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _read(path: Path) -> Basket:
    with path.open("rb") as stream:
        return _decode(stream.read(MAX_DRAFT_BYTES + 1))


class BasketStore:
    def __init__(self):
        root = home()
        if not re.fullmatch("[A-BD-Z]:", root.drive, re.IGNORECASE):
            raise ValueError("草稿需要非 C 盘本地目录")
        within(root, root)
        self.root = private_dir()
        self.path = self.root / "basket.draft.json"
        self.backup = self.path.with_suffix(".json.bak")

    def _load_locked(self) -> Basket:
        within(home(), self.path)
        within(home(), self.backup)
        try:
            return _read(self.path)
        except FileNotFoundError:
            if not self.backup.exists():
                return Basket()
        except ValidationError as exc:
            # Only recover broken JSON. Never downgrade an unknown version or invalid schema.
            if exc.errors(include_input=False)[0]["type"] != "json_invalid":
                raise
            if not self.backup.exists():
                raise
        recovered = _read(self.backup)
        _replace(self.path, _encode(recovered))
        return recovered

    def load(self) -> Basket:
        with FileLock(self.root / "basket.lock"):
            return self._load_locked()

    def save(self, basket: Basket, *, expected_revision: int) -> Basket:
        if type(basket) is not Basket:
            raise TypeError("需要 Basket 草稿")
        with FileLock(self.root / "basket.lock"):
            current = self._load_locked()
            if type(expected_revision) is not int or expected_revision != current.revision:
                raise RevisionConflict(f"暂存篮版本冲突，当前版本为 {current.revision}")
            if basket == current:
                return current
            if basket.revision != expected_revision + 1:
                raise RevisionConflict("草稿必须递增一个版本")
            data = _encode(basket)
            _replace(self.backup, _encode(current))
            _replace(self.path, data)
            return basket

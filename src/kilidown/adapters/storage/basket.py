"""Private, versioned basket drafts. Serialize readers and writers across windows."""

import os
import re
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from pydantic import StrictInt, ValidationError

from kilidown.adapters.auth import private_dir
from kilidown.core.basket import Basket, RevisionConflict
from kilidown.core.basket_preview import BasketPreview
from kilidown.core.spawner import FileLock
from kilidown.core.template import home, within
from kilidown.domain import digest, require
from kilidown.schemas import DTO, RequestKey

MAX_DRAFT_BYTES = 8 * 1024 * 1024
SCHEMA_VERSION = 1
_CREDENTIAL = re.compile(
    r"(?i)(?:cookie|token|authorization|access_key|qrcode_key|w_rid|buvid[34]|sid|"
    r"sessdata|bili_jct|dedeuserid(?:__ckmd5)?)\s*[:=]|bearer\s+\S+|//[^\s/]+"
)


class _Document(DTO):
    schema_version: StrictInt
    basket: Basket


class Submission(DTO, frozen=True):
    schema_version: StrictInt = SCHEMA_VERSION
    idempotency_key: RequestKey
    plan_digest: str
    preview: BasketPreview
    receipt: dict | None = None


def _check_private(value):
    if isinstance(value, dict):
        for key, item in value.items():
            require(not _CREDENTIAL.search(key + ":"), "INVALID_INPUT")
            _check_private(item)
    elif isinstance(value, list):
        for item in value:
            _check_private(item)
    elif isinstance(value, str):
        require(not _CREDENTIAL.search(value), "INVALID_INPUT", "提交禁止保存链接或凭据")


def _decode_submission(data):
    record = Submission.model_validate_json(data, strict=True)
    require(
        "schema_version" in record.model_fields_set and record.schema_version == SCHEMA_VERSION,
        "CONFLICT",
    )
    require(record.preview.plan_digest == record.plan_digest, "CONFLICT", "提交快照摘要不匹配")
    _check_private(record.idempotency_key)
    _check_private(record.preview.model_dump(mode="json"))
    for target in record.preview.targets:
        _check_private(target.options)
        _check_private(target.asset_plan)
    if record.receipt is not None:
        receipt = record.receipt.copy()
        require(receipt["idempotency_key"] == record.idempotency_key, "CONFLICT")
        require(receipt.pop("job_resource_uri") == "kilidown://jobs/" + receipt["job_id"], "CONFLICT")
        _check_private(receipt)
    return record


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

    @contextmanager
    def submission(self, key: str):
        """Hold the draft lock across validation, freeze, enqueue and receipt replacement."""
        with FileLock(self.root / "basket.lock"):
            path = within(home(), self.root / f"basket.submit.{digest(key)}.json")
            try:
                with path.open("rb") as stream:
                    data = stream.read(MAX_DRAFT_BYTES + 1)
            except FileNotFoundError:
                record = None
            else:
                require(len(data) <= MAX_DRAFT_BYTES, "INVALID_INPUT")
                record = _decode_submission(data)
                require(record.idempotency_key == key, "CONFLICT")

            def persist(value: Submission):
                nonlocal record
                require(value.idempotency_key == key, "CONFLICT")
                if record is not None:
                    require(
                        record.receipt is None and value.plan_digest == record.plan_digest, "CONFLICT"
                    )
                data = value.model_dump_json().encode()
                # Reserve room for Client.receipt before accepting a new snapshot.
                limit = MAX_DRAFT_BYTES if value.receipt is not None else MAX_DRAFT_BYTES - 4096
                require(len(data) <= limit, "INVALID_INPUT", "快照过大，请分篮")
                checked = _decode_submission(data)
                _replace(path, data)
                record = checked
                return record

            yield self._load_locked(), record, persist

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

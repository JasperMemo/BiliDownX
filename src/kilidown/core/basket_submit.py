"""Freeze a server-side D2 preview and reconcile interrupted submissions locally."""

import json
from pathlib import Path

from kilidown.adapters.storage.basket import BasketStore, Submission
from kilidown.core.basket_preview import BasketPreview
from kilidown.core.spawner import FileLock
from kilidown.domain import normalize, require


def _spec(preview, plan_digest):
    inputs = []
    batch = []
    for index, target in enumerate(preview.targets):
        require(target.cid > 0 and normalize(target.ref) == target.ref, "INVALID_INPUT")
        leaf = {"index": index, "ref": target.ref, "cid": target.cid, "collection": target.collection}
        inputs.append(json.dumps(leaf, sort_keys=True))
        options = target.options
        require(Path(options["root"]).drive.upper() != "C:", "PATH_INVALID")
        batch.append({"options": options})
    return {"inputs": inputs, "batch": batch, "plan_digest": plan_digest}


def submit_basket(
    client,
    preview: BasketPreview | None = None,
    *,
    plan_digest: str,
    idempotency_key: str,
):
    """Pass only a trusted preview_basket result. Omit it to retry a durable submission."""
    with BasketStore().submission(idempotency_key) as (basket, record, persist):
        if preview is not None:
            require(type(preview) is BasketPreview, "INVALID_INPUT")
            require(preview.plan_digest == plan_digest, "CONFLICT", "预览摘要不匹配")
        new_submission = record is None
        if new_submission:
            require(preview is not None, "NOT_FOUND")
            require(preview.targets and not preview.unresolved, "INVALID_INPUT", "请先解析全部条目")
            record = Submission(
                idempotency_key=idempotency_key, plan_digest=plan_digest, preview=preview
            )

        with FileLock("auth.lock"), FileLock("presets.lock"):
            record.preview.check_current(client, basket, plan_digest)
            if record.receipt is not None:
                return record.receipt
            spec = _spec(record.preview, plan_digest)
            if new_submission:
                record = persist(record)
            job = client.store.submit(spec, idempotency_key, record.preview.account_generation)

        receipt = client.receipt(job)
        persist(record.model_copy(update={"receipt": receipt}))
        return receipt

import json

import pytest

from kilidown.domain import Failure


@pytest.fixture
def task(store):
    store.submit({"inputs": ["AV1"]})
    return store.claim("worker")


def test_download_failure_retry_and_success(store, task):
    job_id = task["job_id"]
    store.tick(task, "downloading")
    error = Failure("NETWORK_TIMEOUT", "Transfer timed out")
    store.finish(task, "failed", error)
    item = store.status(job_id)["items"][0]
    assert item["stage"] == item["status"] == "failed"
    assert item["error"] == {**error.data(), "failed_stage": "downloading"}

    queued = store.control(job_id, "retry_failed")["items"][0]
    assert queued["stage"] == "accepted" and queued["error"] is None
    store.finish(store.claim("next"), "completed")
    assert store.status(job_id)["items"][0]["error"] is None


def test_interrupted_publication(store, task):
    store.resolved(task, "work", "archive", {})
    for phase in ("staged", "validated", "publishing"):
        store.publish(task, phase, {})
    store.finish(task, "failed", Failure("DISK_FULL"))
    assert store.status(task["job_id"])["items"][0]["error"]["failed_stage"] == "publishing"


def test_legacy_error(store, task):
    legacy = Failure("VERIFY").data()
    with store.tx() as c:
        c.execute(
            "UPDATE job_inputs SET status='failed',stage='failed',error=? WHERE input_id=?",
            (json.dumps(legacy), task["input_id"]),
        )
    assert store.status(task["job_id"])["items"][0]["error"] == legacy


@pytest.mark.parametrize("status", ["failed", "retry_wait", "cancelled", "completed", "skipped"])
def test_explicit_stage_only_on_failure(store, task, status):
    error = Failure("NETWORK_TIMEOUT", retry_after_sec=1)
    data = error.data()
    error.data = lambda: {**data, "failed_stage": "probing"}
    store.finish(task, status, error)
    stored = store.status(task["job_id"])["items"][0]["error"]
    if status == "failed":
        assert stored["failed_stage"] == "probing"
    else:
        assert "failed_stage" not in stored


@pytest.mark.parametrize("secret", ["Cookie: SESSDATA=abc", "token=abc", "https://cdn.invalid/abc"])
def test_sensitive_error_and_stage(store, task, secret):
    store.tick(task, secret)
    error = Failure("ENGINE_FAILED", secret)
    data = error.data()
    error.data = lambda: {**data, "failed_stage": secret, "credentials": secret}
    store.finish(task, "failed", error)
    stored = store.one("SELECT error FROM job_inputs")["error"]
    assert "abc" not in stored
    assert "failed_stage" not in json.loads(stored)

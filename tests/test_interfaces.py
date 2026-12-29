import json
import subprocess
import sys

import pytest


def cli(*args, code=0):
    p = subprocess.run(
        [sys.executable, "-I", "-m", "kilidown", *args], capture_output=True, timeout=30, check=False
    )
    assert p.returncode == code, (p.stdout, p.stderr)
    result = json.loads(p.stdout)
    assert result["ok"] is (code == 0)
    return result


def test_cli():
    result = cli("doctor", "--json")["data"]
    assert (
        result["wal"] == "wal"
        and result["mcp"] == "2.4.1"
        and result["tools"]["yutto"]["version"] == "2.3.1"
    )
    assert ("DPAPI" if sys.platform == "win32" else "Keychain") in result["vault"]
    assert result["tools"]["yt-dlp"]["version"] == "2026.12.12"
    assert len(cli("presets", "list", "--json")["data"]["presets"]) == 4
    assert (
        cli("get", "BV1xx411c7mD", "--preset", "archive_4k", "--dry-run", "--json")["data"]["status"]
        == "dry_run"
    )
    assert cli("get", "invalid", "--json", code=2)["error"]["code"] == "ERR_INVALID_INPUT"
    assert cli("auth", "login", "--import-cdp", "--json", code=2)["error"]["code"] == "ERR_INVALID_INPUT"
    assert (
        cli("batch", "submit", *["AV1"] * 11, "--json", code=2)["error"]["code"] == "ERR_INVALID_INPUT"
    )
    assert cli("jobs", "status", "missing", "--json", code=10)["error"]["code"] == "ERR_NOT_FOUND"


def test_jsonl_and_lookups(store):
    j = store.submit({"inputs": ["AV3"]}, "sample")
    jid = j["job_id"]
    assert cli("jobs", "status", "--idempotency-key", "sample", "--json")["data"]["job_id"] == jid
    store.control(jid, "cancel")
    assert cli("jobs", "watch", jid, "--jsonl", code=130)["event"] == "job.cancelled"
    assert cli("jobs", "status", jid, "--json")["data"]["status"] == "cancelled"


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_real_stdio(mode):
    from mcp import Client, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from kilidown.core.template import home, local_environment

    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-I", "-m", "kilidown", "mcp", "serve"],
        env={**local_environment(), "KILIDOWN_HOME": str(home())},
    )
    async with Client(
        stdio_client(params, errlog=sys.__stderr__), mode=mode, read_timeout_seconds=15
    ) as server:
        tools = (await server.list_tools()).tools
        assert len(tools) == 8 and all(
            t.output_schema and not t.input_schema["additionalProperties"] for t in tools
        )
        assert len((await server.list_resources()).resources) == 1
        assert len((await server.list_resource_templates()).resource_templates) == 4
        assert {p.name for p in (await server.list_prompts()).prompts} == {
            "diagnose_download_failure",
            "archive_and_summarize",
            "batch_course_download",
        }
        response = await server.call_tool("list_presets", {})
        assert not response.is_error and response.structured_content["presets"][1]["quality"] == 120
        assert len(response.content[0].text.encode()) <= 1536
        r = await server.call_tool(
            "download_media", {"input": "BV1xx411c7mD", "preset": "archive_4k", "dry_run": True}
        )
        assert r.structured_content["status"] == "dry_run"
        bad = await server.call_tool("submit_batch_download", {"inputs": ["AV1"] * 11})
        assert bad.is_error
        assert (
            await server.call_tool(
                "download_media", {"input": "AV1", "output_root": str(home()), "dry_run": True}
            )
        ).is_error
        assert (await server.call_tool("get_job_status", {"recent": True})).structured_content[
            "jobs"
        ] == []
        assert (await server.call_tool("get_job_status", {"job_id": "missing"})).is_error
        resource = await server.read_resource("kilidown://presets/archive_4k")
        assert json.loads(resource.contents[0].text)["quality"] == 120


async def test_mcp_wait_timeout(client):
    from mcp import Client

    from kilidown.entrypoints.mcp import build

    server = build(client)
    async with Client(server) as conn:
        seen = []

        async def progress(*args):
            seen.append(args)

        result = await conn.call_tool(
            "download_media",
            {"input": "AV1", "wait_timeout_sec": 1, "idempotency_key": "recover"},
            progress_callback=progress,
        )
        assert result.structured_content["wait_expired"]
        assert result.structured_content["status"] == "queued"
        assert len(seen) == 1
        again = await conn.call_tool("get_job_status", {"idempotency_key": "recover"})
        assert again.structured_content["job_id"] == result.structured_content["job_id"]

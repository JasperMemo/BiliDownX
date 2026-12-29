"""Pure projection of an archive snapshot and verify_library evidence."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Verification:
    """Capture the exact scan scope alongside the report, which only names failures."""

    report: dict
    asset_ids: frozenset[str]
    checked_at: float

    def __post_init__(self):
        failures = set(self.report["invalid_asset_ids"])
        if self.report["checked"] != len(self.asset_ids) or not failures <= self.asset_ids:
            raise ValueError("Verification scope does not match the report")
        if self.report["valid"] != (not failures):
            raise ValueError("Inconsistent verification outcome")
        if {d["asset_id"] for d in self.report["diagnostics"]} != failures:
            raise ValueError("Inconsistent verification diagnostics")


def _key(row):
    lang = row.get("lang") or ""
    if row["kind"] == "subtitle" and lang in ("", "und"):
        lang = "unknown"
    return row["kind"], lang, row["format"]


_FAILURES = {
    "MISSING": "missing_at_path",
    "IO_ERROR": "inaccessible",
    "HASH_MISMATCH": "hash_changed",
    "SIZE_MISMATCH": "size_changed",
    "STREAM_INVALID": "stream_invalid",
    "CHANGED_DURING_SCAN": "unstable",
}


def _observe(row, root_reachable, verification, failures):
    if row is None:
        return "unregistered", None, None
    aid = row["asset_id"]
    checked = verification is not None and aid in verification.asset_ids
    reason = failures.get(aid) if checked else None
    when = verification.checked_at if checked else None
    if root_reachable is not True:
        return "inaccessible" if root_reachable is False else "unverified", reason, when
    if not checked:
        return "unverified", None, None
    if aid in failures:
        return _FAILURES.get(reason, "invalid"), reason, when
    return "verified", None, when


def _action(item, primary_verified, legacy_formats, verified):
    kind, lang, fmt = _key(item)
    if lang == "unknown":
        return "confirm", "UNKNOWN_LANGUAGE"
    if item["state"] == "verified":
        return "skip", "VERIFIED"
    if item["state"] in ("unverified", "inaccessible", "unstable"):
        return "skip", "RECHECK"
    if item["state"] not in ("missing_at_path", "unregistered"):
        return "confirm", "REVIEW_EXISTING"
    if item["primary"] or kind in ("video", "audio"):
        return "confirm", "PRIMARY_REQUIRED"
    if kind not in ("subtitle", "cover", "danmaku", "metadata_json", "nfo"):
        return "confirm", "UNSUPPORTED_KIND"
    if not item["expected"]:
        return "skip", "NOT_REQUESTED"
    if kind == "subtitle" and fmt in legacy_formats:
        return "confirm", "UNKNOWN_LANGUAGE"
    if not primary_verified:
        return "skip", "PRIMARY_UNVERIFIED"
    if kind == "danmaku" and fmt == "ass" and (kind, lang, "xml") in verified:
        item["source_asset_id"] = verified[kind, lang, "xml"]
        return "derive_local", "XML_TO_ASS"
    if item["source_available"] is False:
        return "skip", "SOURCE_UNAVAILABLE"
    if item["source_available"] is not True:
        return "confirm", "SOURCE_UNKNOWN"
    return "fetch_remote", "SOURCE_AVAILABLE"


def plan_assets(
    archive_id: str,
    registered,
    *,
    expected=None,
    root_reachable: bool | None,
    verification: Verification | None = None,
    primary_asset_id: str | None = None,
):
    """Project one archive using ledger rows or Client asset views.

    Expected rows carry kind/lang/format and optional source_available. Omit
    expected for a ledger-only view. Pass primary_asset_id for a transcript
    archive. Supply a fresh scan after reconnecting the archive root.
    """
    wanted = {}
    for target in expected or ():
        if target.get("archive_id", archive_id) == archive_id:
            key = _key(target)
            if key in wanted and wanted[key].get("source_available") != target.get("source_available"):
                raise ValueError("Conflicting source availability")
            wanted[key] = target

    failures = {}
    if verification:
        failures = dict.fromkeys(verification.report["invalid_asset_ids"], "INVALID")
        for diagnostic in verification.report["diagnostics"]:
            aid = diagnostic["asset_id"]
            if diagnostic["archive_id"] == archive_id and aid in failures:
                failures[aid] = diagnostic["reason"]

    entries = {}
    for record in registered:
        if record["archive_id"] != archive_id:
            continue
        row = dict(record)
        key = _key(row)
        if key in entries:
            raise ValueError("Ambiguous registered asset identity")
        entries[key] = row

    items = []
    for key in dict.fromkeys([*entries, *wanted]):
        kind, lang, fmt = key
        row = entries.get(key)
        aid = row["asset_id"] if row else None
        state, reason, when = _observe(row, root_reachable, verification, failures)
        primary = aid == primary_asset_id if primary_asset_id is not None else kind in ("video", "audio")
        items.append(
            {
                "asset_id": aid,
                "kind": kind,
                "lang": lang,
                "format": fmt,
                "primary": primary,
                "expected": key in wanted,
                "state": state,
                "diagnostic": reason,
                "checked_at": when,
                "source_available": wanted.get(key, {}).get("source_available"),
            }
        )

    verified = {_key(i): i["asset_id"] for i in items if i["state"] == "verified"}
    primary = [i for i in items if i["primary"]]
    primary_verified = (
        len(primary) == 1 and primary[0]["state"] == "verified" and primary[0]["lang"] != "unknown"
    )
    legacy_formats = {fmt for kind, lang, fmt in entries if kind == "subtitle" and lang == "unknown"}
    for item in items:
        action, reason = _action(item, primary_verified, legacy_formats, verified)
        item.update(action=action, reason=reason, can_repair=action in ("derive_local", "fetch_remote"))

    # Reuse and hash counts describe the whole scan, never an individual asset.
    scan_summary = None
    if verification:
        fields = ("checked", "hashed", "reused", "probed", "incremental", "deep")
        scan_summary = {k: verification.report[k] for k in fields if k in verification.report}
        scan_summary["checked_at"] = verification.checked_at
    return {
        "archive_id": archive_id,
        "scan_summary": scan_summary,
        "root_reachable": root_reachable,
        "primary_verified": primary_verified,
        "has_manifest": expected is not None,
        "items": items,
        "unregistered": [i for i in items if i["asset_id"] is None],
    }

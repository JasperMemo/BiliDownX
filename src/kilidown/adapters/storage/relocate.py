"""Atomic rebinding against the v2 ledger and its committed publication manifests."""

import json
from contextlib import ExitStack
from pathlib import Path

from kilidown.core.integrity import _stamp
from kilidown.core.relocate import Location, authorized_root, candidate_path, locked_match
from kilidown.domain import digest, require


def _update_manifests(db, archive_id, paths):
    publications = db.execute(
        """SELECT input_id,manifest FROM publications JOIN job_items USING(input_id)
           WHERE archive_id=? AND phase='committed'""",
        (archive_id,),
    ).fetchall()
    for publication in publications:
        plan = json.loads(publication["manifest"])
        changed = False
        for entry in plan["entries"]:
            asset = entry["asset"]
            if asset["asset_id"] in paths:
                asset["abs_path"] = paths[asset["asset_id"]]
                changed = True
        if changed:
            db.execute(
                "UPDATE publications SET manifest=? WHERE input_id=?",
                (json.dumps(plan), publication["input_id"]),
            )


def confirm(store, choices: list[tuple[Location, str]]):
    """Apply explicit selections from one archive. Keep file locks through COMMIT."""
    require(choices)
    archive_id = choices[0][0].archive_id
    paths = {}
    locked = {}
    with ExitStack() as locks:
        # Hash large files outside the writer transaction.
        for plan, name in choices:
            require(plan.archive_id == archive_id and plan.asset_id not in paths)
            require(plan.status in {"matched", "multiple"}, "CONFLICT")
            require(isinstance(name, str))
            expected = dict(plan.matches).get(name)
            require(expected)
            row = store.one("SELECT * FROM downloaded_assets WHERE asset_id=?", (plan.asset_id,))
            require(row and digest(row) == plan.revision, "CONFLICT")
            root = authorized_root(row)
            require(root == plan.root, "PATH_INVALID")
            target = candidate_path(root, name)
            match = locks.enter_context(locked_match(target, row))
            require(match and match[0] == expected, "CONFLICT")
            locked[plan.asset_id] = match
            paths[plan.asset_id] = str(target)

        with store.tx() as db:
            active = db.execute(
                "SELECT 1 FROM job_items WHERE archive_id=? AND active=1", (archive_id,)
            ).fetchone()
            require(not active, "CONFLICT", "Archive in use")
            for plan, name in choices:
                row = db.execute(
                    "SELECT * FROM downloaded_assets WHERE asset_id=?", (plan.asset_id,)
                ).fetchone()
                require(row and digest(dict(row)) == plan.revision, "CONFLICT")
                root = authorized_root(row)
                require(root == plan.root, "PATH_INVALID")
                target = candidate_path(root, name)
                stamp, handle = locked[plan.asset_id]
                require(_stamp(target, handle, row, False) == stamp, "CONFLICT")
                require(not Path(row["abs_path"]).exists(), "CONFLICT")
                occupied = db.execute(
                    "SELECT 1 FROM downloaded_assets WHERE abs_path=?", (str(target),)
                ).fetchone()
                require(not occupied, "CONFLICT", "Target already indexed")
                db.execute(
                    "UPDATE downloaded_assets SET abs_path=? WHERE asset_id=?",
                    (str(target), plan.asset_id),
                )
                db.executemany(
                    "DELETE FROM cache WHERE name=?",
                    [(f"verify:{plan.asset_id}:{mode}",) for mode in (0, 1)],
                )
            _update_manifests(db, archive_id, paths)
    return {"archive_id": archive_id, "asset_ids": list(paths)}

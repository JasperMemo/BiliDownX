"""Short transactions only. Network, file validation and waiting happen outside SQL."""

import json
import math
import random
import re
import sqlite3
import time
import uuid
from collections import Counter
from contextlib import closing, contextmanager

import win32api
import win32con
import win32file

from kilidown.adapters.auth import redact
from kilidown.core.template import home, within
from kilidown.domain import Failure, aggregate_state, digest, require

_WORK_STAGES = (
    "accepted",
    "resolving",
    "expanding",
    "probing",
    "downloading",
    "verifying",
    "transcoding",
    "assets",
    "staging",
    "staged",
    "validated",
    "publishing",
)


def _error_json(c, input_id, status, error):
    if not error:
        return None
    data = error.data()
    payload = {key: data[key] for key in ("code", "message", "retryable", "retry_after_sec")}
    message = payload["message"]
    if redact(message) != message or re.search(
        r"(?i)token|authorization|bearer|password|credential|dedeuserid|\bsid\s*=", message
    ):
        payload["message"] = "[redacted]"
    if status == "failed":
        stage = c.execute("SELECT stage FROM job_inputs WHERE input_id=?", (input_id,)).fetchone()[0]
        explicit = data.get("failed_stage")
        if explicit in _WORK_STAGES:
            stage = explicit
        if stage in _WORK_STAGES:
            payload["failed_stage"] = stage
    return json.dumps(payload)


def uid():
    return uuid.uuid4().hex


def safe_sqlite(version=None):
    v = version or sqlite3.sqlite_version_info
    return v >= (3, 51, 3) or (v[:2] in {(3, 50), (3, 44)} and v[2] >= {(3, 50): 7, (3, 44): 6}[v[:2]])


DDL = """
CREATE TABLE IF NOT EXISTS jobs(
 job_id TEXT PRIMARY KEY,idempotency_key TEXT UNIQUE NOT NULL,request_hash TEXT NOT NULL,
 spec TEXT NOT NULL,generation TEXT NOT NULL,desired_state TEXT DEFAULT 'run',
 status TEXT DEFAULT 'queued',created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS job_inputs(
 input_id TEXT PRIMARY KEY,job_id TEXT REFERENCES jobs NOT NULL,pos INTEGER NOT NULL,source TEXT NOT NULL,
 status TEXT DEFAULT 'queued',stage TEXT DEFAULT 'accepted',lease_owner TEXT,lease_epoch INTEGER DEFAULT 0,
 lease_expires REAL DEFAULT 0,next_retry REAL DEFAULT 0,error TEXT,warnings TEXT DEFAULT '[]',
 UNIQUE(job_id,pos));
CREATE INDEX IF NOT EXISTS ix_claim ON job_inputs(status,next_retry,lease_expires);
CREATE TABLE IF NOT EXISTS job_items(
 input_id TEXT PRIMARY KEY REFERENCES job_inputs,work_key TEXT NOT NULL,archive_id TEXT NOT NULL,
 media TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_work ON job_items(work_key) WHERE active=1;
CREATE TABLE IF NOT EXISTS publications(
 input_id TEXT PRIMARY KEY REFERENCES job_items,phase TEXT NOT NULL,manifest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS downloaded_assets(
 asset_id TEXT PRIMARY KEY,archive_id TEXT NOT NULL,kind TEXT NOT NULL,lang TEXT NOT NULL,
 root_id TEXT NOT NULL,abs_path TEXT UNIQUE COLLATE NOCASE NOT NULL,bytes INTEGER NOT NULL,
 sha256 TEXT NOT NULL,format TEXT NOT NULL,bvid TEXT NOT NULL,cid INTEGER NOT NULL,
 title TEXT NOT NULL,uploader TEXT NOT NULL,preset TEXT NOT NULL,probe TEXT NOT NULL,created REAL NOT NULL,
 UNIQUE(archive_id,kind,lang,format));
CREATE INDEX IF NOT EXISTS ix_media ON downloaded_assets(bvid,cid);
CREATE TABLE IF NOT EXISTS rate_limit_state(
 scope TEXT PRIMARY KEY,hits INTEGER DEFAULT 0,code TEXT,cooldown_until REAL DEFAULT 0,
 probe_owner TEXT,probe_until REAL DEFAULT 0,next_api REAL DEFAULT 0);
INSERT OR IGNORE INTO rate_limit_state(scope) VALUES ('bilibili');
CREATE TABLE IF NOT EXISTS cache(name TEXT PRIMARY KEY,value TEXT,expiry REAL);
CREATE TABLE IF NOT EXISTS transfer_progress(
 input_id TEXT PRIMARY KEY REFERENCES job_inputs,downloaded_bytes INTEGER NOT NULL,
 estimated_bytes INTEGER,engine TEXT,updated REAL NOT NULL);
PRAGMA user_version=2;
"""


def asdict(row):
    return dict(row) if row is not None else None


class Store:
    def __init__(self, path=None):
        require(safe_sqlite(), "SQLITE_UNSAFE", "SQLite WAL requires a patched runtime")
        self.path = path or home() / "kilidown.db"
        within(self.path.parent, self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        require(
            win32file.GetDriveType(self.path.anchor) == win32con.DRIVE_FIXED
            and win32api.GetVolumeInformation(self.path.anchor)[4] == "NTFS",
            "PATH_INVALID",
            "Local NTFS required",
        )
        with closing(self.connect()) as c:
            v = c.execute("PRAGMA user_version").fetchone()[0]
            require(v in (0, 1, 2), "CONFLICT", "Unsupported database version")
            if v < 2:
                c.executescript("BEGIN IMMEDIATE;\n" + DDL + "\nCOMMIT;")

    def connect(self):
        require(safe_sqlite(), "SQLITE_UNSAFE")
        c = sqlite3.connect(self.path, autocommit=True, timeout=0.5)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA busy_timeout=500")
            require(c.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal", "SQLITE_UNSAFE")
            c.execute("PRAGMA synchronous=FULL")
            c.execute("PRAGMA foreign_keys=ON")
            return c
        except BaseException:
            c.close()
            raise

    @contextmanager
    def tx(self):
        for attempt in range(4):
            c = None
            try:
                c = self.connect()
                c.execute("BEGIN IMMEDIATE")
                break
            except sqlite3.OperationalError as e:
                if c:
                    c.close()
                if getattr(e, "sqlite_errorcode", 0) & 255 not in (5, 6):
                    raise
                if attempt == 3:
                    raise Failure("STORAGE_BUSY") from None
                time.sleep(random.uniform(0.02, 0.06) * (attempt + 1))
        with closing(c):
            try:
                yield c
                c.execute("COMMIT")
            except BaseException:
                if c.in_transaction:
                    c.execute("ROLLBACK")
                raise

    def rows(self, sql, args=()):
        with closing(self.connect()) as c:
            return [dict(r) for r in c.execute(sql, args)]

    def one(self, sql, args=()):
        rows = self.rows(sql, args)
        return rows[0] if rows else None

    def submit(self, spec, key=None, generation="guest"):
        key = key or uid()
        signature = digest([generation, spec])
        with self.tx() as c:
            old = c.execute("SELECT * FROM jobs WHERE idempotency_key=?", (key,)).fetchone()
            if old:
                require(old["request_hash"] == signature, "CONFLICT", "Idempotency key already bound")
                jid = old["job_id"]
            else:
                jid = uid()
                c.execute(
                    "INSERT INTO jobs(job_id,idempotency_key,request_hash,spec,generation,created) VALUES(?,?,?,?,?,?)",
                    (jid, key, signature, json.dumps(spec), generation, time.time()),
                )
                c.executemany(
                    "INSERT INTO job_inputs(input_id,job_id,pos,source) VALUES(?,?,?,?)",
                    [(uid(), jid, i, s) for i, s in enumerate(spec["inputs"])],
                )
        return self.status(jid, with_assets=False)

    def recent(self, limit=20):
        return self.rows(
            "SELECT job_id,idempotency_key,status,desired_state,created FROM jobs ORDER BY created DESC LIMIT ?",
            (limit,),
        )

    def status(self, job_id=None, key=None, *, with_assets=True, offset=0, limit=100):
        require(bool(job_id) != bool(key))
        with closing(self.connect()) as c:
            c.execute("BEGIN")
            job = asdict(
                c.execute(
                    "SELECT job_id,idempotency_key,status,desired_state,json_array_length(spec,'$.batch') AS source_count FROM jobs WHERE "
                    + ("job_id" if job_id else "idempotency_key")
                    + "=?",
                    (job_id or key,),
                ).fetchone()
            )
            require(job, "NOT_FOUND")
            items = [
                dict(r)
                for r in c.execute(
                    """SELECT i.input_id AS item_id,i.pos,i.status,i.stage,i.error,i.warnings,
                      i.next_retry,m.media,m.archive_id,d.downloaded_bytes,d.estimated_bytes,d.engine
                      FROM job_inputs i LEFT JOIN job_items m USING(input_id)
                      LEFT JOIN transfer_progress d USING(input_id)
                      WHERE i.job_id=? ORDER BY i.pos""",
                    (job["job_id"],),
                )
            ]
            for index, item in enumerate(items):
                for field in ("media", "error", "warnings"):
                    if item[field]:
                        item[field] = json.loads(item[field])
                if (
                    with_assets
                    and offset <= index < offset + limit
                    and item["archive_id"]
                    and item["status"] in ("completed", "skipped")
                ):
                    item["assets"] = [
                        dict(r)
                        for r in c.execute(
                            "SELECT * FROM downloaded_assets WHERE archive_id=?", (item["archive_id"],)
                        )
                    ]
        job.update(
            items=items,
            accepted_inputs=job.pop("source_count") or len(items),
            counts=dict(Counter(i["status"] for i in items)),
        )
        return job

    @staticmethod
    def aggregate(c, jid):
        states = {r[0] for r in c.execute("SELECT status FROM job_inputs WHERE job_id=?", (jid,))}
        desired = c.execute("SELECT desired_state FROM jobs WHERE job_id=?", (jid,)).fetchone()[0]
        st = aggregate_state(states, desired)
        c.execute("UPDATE jobs SET status=? WHERE job_id=?", (st, jid))

    def control(self, job_id, action, generation=None):
        require(action in ("pause", "resume", "cancel", "retry_failed"))
        with self.tx() as c:
            j = c.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            require(j, "NOT_FOUND")
            if action == "retry_failed":
                if j["status"] in ("failed", "partial_failed", "cancelled"):
                    c.execute(
                        "UPDATE jobs SET desired_state='run',generation=coalesce(?,generation) WHERE job_id=?",
                        (generation, job_id),
                    )
                    c.execute(
                        "UPDATE job_inputs SET status='queued',stage='accepted',error=NULL,next_retry=0 WHERE job_id=? AND status IN ('failed','cancelled')",
                        (job_id,),
                    )
            elif (
                j["status"] in ("paused", "running", "queued", "retry_wait")
                and j["desired_state"] != "cancel"
            ):
                desired = {"resume": "run", "pause": "pause", "cancel": "cancel"}[action]
                target = {"resume": "queued", "pause": "paused", "cancel": "cancelled"}[action]
                c.execute("UPDATE jobs SET desired_state=? WHERE job_id=?", (desired, job_id))
                c.execute(
                    "UPDATE job_inputs SET status=? WHERE job_id=? AND status IN ('queued','paused','retry_wait')",
                    (target, job_id),
                )
            self.aggregate(c, job_id)
        return self.status(job_id, with_assets=False)

    def recover(self):
        """Called only by the process holding the exclusive worker lock."""
        with self.tx() as c:
            for r in c.execute("""SELECT i.*,j.desired_state,p.phase FROM job_inputs i JOIN jobs j USING(job_id)
                          LEFT JOIN publications p USING(input_id) WHERE i.status='running'""").fetchall():
                status = (
                    "queued"
                    if r["phase"] == "publishing"
                    else {"cancel": "cancelled", "pause": "paused", "run": "queued"}[r["desired_state"]]
                )
                c.execute(
                    "UPDATE job_inputs SET status=?,lease_epoch=lease_epoch+1,lease_owner=NULL WHERE input_id=?",
                    (status, r["input_id"]),
                )
                c.execute("UPDATE job_items SET active=0 WHERE input_id=?", (r["input_id"],))
                self.aggregate(c, r["job_id"])

    def claim(self, owner):
        now = time.time()
        with self.tx() as c:
            # Retry delays cannot exceed the circuit maximum, including after sleep or a clock reset.
            c.execute(
                "UPDATE job_inputs SET next_retry=? WHERE status IN ('queued','retry_wait') AND next_retry>?",
                (now + 900, now + 900),
            )
            row = asdict(
                c.execute(
                    """SELECT i.*,j.generation,j.spec,p.phase,p.manifest FROM job_inputs i JOIN jobs j USING(job_id)
              LEFT JOIN publications p USING(input_id)
              WHERE i.status IN ('queued','retry_wait') AND i.next_retry<=? AND
              (j.desired_state='run' OR p.phase='publishing')
              ORDER BY CASE WHEN p.phase='publishing' THEN 0 ELSE 1 END,j.created,i.pos LIMIT 1""",
                    (now,),
                ).fetchone()
            )
            if not row:
                return None
            row["lease_epoch"] += 1
            row["lease_owner"] = owner
            row["spec"] = json.loads(row["spec"])
            c.execute(
                "UPDATE job_inputs SET status='running',stage='resolving',lease_owner=?,lease_epoch=?,lease_expires=? WHERE input_id=?",
                (owner, row["lease_epoch"], now + 120, row["input_id"]),
            )
            self.aggregate(c, row["job_id"])
            return row

    def expand(self, t, children):
        """Atomically replace the sole unresolved input. No partial page is ever schedulable."""
        require(t["source"] == "@expand" and 0 < len(children) <= t["spec"]["max_items"])
        payload = [
            (uid(), t["job_id"], i, json.dumps(child, separators=(",", ":")))
            for i, child in enumerate(children)
        ]
        with self.tx() as c:
            state = self.fence(c, t)
            require(state != "cancel", "CANCELLED")
            require(
                c.execute(
                    "DELETE FROM job_inputs WHERE input_id=? AND source='@expand'", (t["input_id"],)
                ).rowcount,
                "CONFLICT",
            )
            c.executemany("INSERT INTO job_inputs(input_id,job_id,pos,source) VALUES(?,?,?,?)", payload)
            if state == "pause":
                c.execute("UPDATE job_inputs SET status='paused' WHERE job_id=?", (t["job_id"],))
            self.aggregate(c, t["job_id"])

    def pending(self):
        return bool(
            self.one(
                "SELECT 1 FROM job_inputs WHERE status IN ('queued','retry_wait','running') LIMIT 1"
            )
        )

    @staticmethod
    def fence(c, t):
        r = c.execute(
            """SELECT j.desired_state FROM job_inputs i JOIN jobs j USING(job_id)
            WHERE i.input_id=? AND i.lease_owner=? AND i.lease_epoch=? AND i.status='running' AND i.lease_expires>?""",
            (t["input_id"], t["lease_owner"], t["lease_epoch"], time.time()),
        ).fetchone()
        require(r, "CONFLICT", "Expired worker lease")
        return r[0]

    def tick(self, t, stage=None, committing=False, progress=None):
        with self.tx() as c:
            desired = self.fence(c, t)
            require(committing or desired != "cancel", "CANCELLED")
            if progress is not None:
                c.execute(
                    "INSERT OR REPLACE INTO transfer_progress VALUES(?,?,?,?,?)",
                    (t["input_id"], *progress, time.time()),
                )
            c.execute(
                "UPDATE job_inputs SET lease_expires=?,stage=coalesce(?,stage) WHERE input_id=?",
                (time.time() + 120, stage, t["input_id"]),
            )

            return desired

    def resolved(self, t, work_key, archive_id, media):
        with self.tx() as c:
            require(self.fence(c, t) != "cancel", "CANCELLED")
            try:
                c.execute(
                    """INSERT INTO job_items VALUES(?,?,?,?,1) ON CONFLICT(input_id)
                  DO UPDATE SET work_key=excluded.work_key,media=excluded.media,archive_id=excluded.archive_id,active=1""",
                    (t["input_id"], work_key, archive_id, json.dumps(media)),
                )
            except sqlite3.IntegrityError:
                raise Failure("CONFLICT", "Active work already claimed") from None

    def publish(self, t, phase, manifest):
        require(phase in ("staged", "validated", "publishing"))
        with self.tx() as c:
            require(self.fence(c, t) != "cancel", "CANCELLED")
            prior = c.execute(
                "SELECT phase FROM publications WHERE input_id=?", (t["input_id"],)
            ).fetchone()
            if phase != "staged":
                require(
                    prior and prior[0] == {"publishing": "validated", "validated": "staged"}[phase],
                    "CONFLICT",
                )
            else:
                require(not prior or prior[0] != "publishing", "CONFLICT")
            c.execute(
                "INSERT OR REPLACE INTO publications VALUES(?,?,?)",
                (t["input_id"], phase, json.dumps(manifest)),
            )
            c.execute("UPDATE job_inputs SET stage=? WHERE input_id=?", (phase, t["input_id"]))

    def finish(self, t, status, error=None, assets=(), warnings=()):
        with self.tx() as c:
            desired = self.fence(c, t)
            if desired == "cancel" and not assets:
                status = "cancelled"
            if desired == "pause" and status == "retry_wait":
                status = "paused"
            error_json = _error_json(c, t["input_id"], status, error)
            for asset in assets:
                previous = c.execute(
                    "SELECT abs_path FROM downloaded_assets WHERE asset_id=?", (asset["asset_id"],)
                ).fetchone()
                require(not previous or previous[0] == asset["abs_path"], "CONFLICT")
                c.execute(
                    """INSERT INTO downloaded_assets VALUES(:asset_id,:archive_id,:kind,:lang,:root_id,
                 :abs_path,:bytes,:sha256,:format,:bvid,:cid,:title,:uploader,:preset,:probe,:created)
                 ON CONFLICT(asset_id) DO UPDATE SET bytes=excluded.bytes,sha256=excluded.sha256,
                 probe=excluded.probe,created=excluded.created""",
                    asset,
                )
            if assets:
                require(
                    c.execute(
                        "UPDATE publications SET phase='committed' WHERE input_id=? AND phase='publishing'",
                        (t["input_id"],),
                    ).rowcount,
                    "CONFLICT",
                )
            c.execute(
                """UPDATE job_inputs SET status=?,stage=?,error=?,warnings=?,lease_owner=NULL,next_retry=?
             WHERE input_id=?""",
                (
                    status,
                    status,
                    error_json,
                    json.dumps(warnings),
                    time.time() + error.retry_after_sec if status == "retry_wait" else 0,
                    t["input_id"],
                ),
            )
            c.execute("UPDATE job_items SET active=0 WHERE input_id=?", (t["input_id"],))
            self.aggregate(c, t["job_id"])

    def risk(self):
        return self.one("SELECT * FROM rate_limit_state WHERE scope='bilibili'")

    def hit(self, code, now=None):
        now = time.time() if now is None else now
        with self.tx() as c:
            hits = c.execute("SELECT hits FROM rate_limit_state").fetchone()[0] + 1
            delay = [30, 60, 300, 600, 900][min(4, hits - 1)]
            c.execute(
                """UPDATE rate_limit_state SET hits=?,code=?,cooldown_until=max(cooldown_until,?),
                probe_owner=NULL,probe_until=0""",
                (hits, code, now + delay),
            )
        return Failure(code, "Bilibili cooldown", delay)

    def admit(self, owner, now=None):
        now = time.time() if now is None else now
        with self.tx() as c:
            r = c.execute("SELECT * FROM rate_limit_state").fetchone()
            if not r["hits"]:
                return False
            # A backwards wall-clock jump must neither release the circuit nor
            # strand the queue for the whole clock offset. Rebase an impossible
            # future deadline once under the same lock as probe acquisition.
            cooldown = min(r["cooldown_until"], now + 900)
            probe = min(r["probe_until"], now + 45)
            if (cooldown, probe) != (r["cooldown_until"], r["probe_until"]):
                c.execute(
                    "UPDATE rate_limit_state SET cooldown_until=?,probe_until=?", (cooldown, probe)
                )
            wait = max(cooldown, probe) - now
            if wait <= 0:
                c.execute("UPDATE rate_limit_state SET probe_owner=?,probe_until=?", (owner, now + 45))
                return True
        raise Failure(r["code"], "Bilibili cooldown", math.ceil(wait))

    def probe_ok(self, owner):
        with self.tx() as c:
            c.execute(
                """UPDATE rate_limit_state SET probe_owner=NULL,probe_until=0,hits=0,code=NULL,cooldown_until=0
                      WHERE probe_owner=?""",
                (owner,),
            )

    def pace(self):
        # Leaky bucket, cross-process. Never hold a transaction during a wait.
        while True:
            with self.tx() as c:
                now = time.time()
                delay = c.execute("SELECT next_api FROM rate_limit_state").fetchone()[0] - now
                if delay <= 0 or delay > 1.0:
                    c.execute(
                        "UPDATE rate_limit_state SET next_api=?", (now + random.uniform(0.68, 0.86),)
                    )
                    return
            time.sleep(delay + random.uniform(0.001, 0.05))

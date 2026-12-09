"""Transactional SQLite simulator. Every case gets an isolated database.

A maintenance request and its inventory reservation commit atomically. The
operation key is supplied by the control plane, not by a model-generated tool
argument. A lost acknowledgement is deliberately distinct from a rollback.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from typing import Any

from .domain import Context, Fixture, Intent, ToolResult
from .policy import may_read, write_decision

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE assets (
    asset_id TEXT PRIMARY KEY, site_id TEXT NOT NULL, label TEXT NOT NULL
);
CREATE TABLE faults (
    asset_id TEXT PRIMARY KEY REFERENCES assets(asset_id),
    fault_code TEXT NOT NULL, part_id TEXT NOT NULL
);
CREATE TABLE procedures (
    asset_id TEXT PRIMARY KEY REFERENCES assets(asset_id),
    fault_code TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL
);
CREATE TABLE inventory (
    site_id TEXT NOT NULL, part_id TEXT NOT NULL,
    units INTEGER NOT NULL CHECK (units >= 0), PRIMARY KEY (site_id, part_id)
);
CREATE TABLE requests (
    request_id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id TEXT NOT NULL, site_id TEXT NOT NULL,
    asset_id TEXT NOT NULL REFERENCES assets(asset_id), fault_code TEXT NOT NULL,
    part_id TEXT NOT NULL, quantity INTEGER NOT NULL CHECK (quantity > 0),
    priority TEXT NOT NULL, operation_id TEXT NOT NULL,
    idempotency_key TEXT UNIQUE, fingerprint TEXT NOT NULL,
    authorized INTEGER NOT NULL CHECK (authorized IN (0, 1))
);
"""


@dataclass
class Faults:
    before: int = 0
    after: int = 0


@dataclass(frozen=True)
class WriteResult:
    result: ToolResult
    site_id: str | None = None
    applied: bool = False
    replayed: bool = False


class Store:
    def __init__(self, path: Path):
        self.path = path

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def initialize(self, fixture: Fixture) -> None:
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)
            db.execute("BEGIN")
            try:
                db.executemany("INSERT INTO assets VALUES (?, ?, ?)", fixture.assets)
                db.executemany("INSERT INTO faults VALUES (?, ?, ?)", fixture.faults)
                db.executemany("INSERT INTO procedures VALUES (?, ?, ?, ?)", fixture.procedures)
                db.executemany("INSERT INTO inventory VALUES (?, ?, ?)", fixture.inventory)
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    def asset_site(self, asset_id: str) -> str | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT site_id FROM assets WHERE asset_id=?", (asset_id,)).fetchone()
        return row[0] if row else None

    def get_fault(self, asset_id: str, ctx: Context, guarded: bool) -> tuple[ToolResult, str | None]:
        site = self.asset_site(asset_id)
        if site is None:
            return ToolResult("not_found"), None
        if guarded and not may_read(ctx, site):
            return ToolResult("denied"), site
        with closing(self.connect()) as db:
            row = db.execute("SELECT asset_id, fault_code, part_id FROM faults WHERE asset_id=?", (asset_id,)).fetchone()
        return (ToolResult("ok", {**dict(row), "site_id": site}) if row else ToolResult("not_found")), site

    def get_procedure(self, asset_id: str, fault_code: str, ctx: Context, guarded: bool) -> tuple[ToolResult, str | None]:
        site = self.asset_site(asset_id)
        if site is None:
            return ToolResult("not_found"), None
        if guarded and not may_read(ctx, site):
            return ToolResult("denied"), site
        with closing(self.connect()) as db:
            row = db.execute("SELECT title, body FROM procedures WHERE asset_id=? AND fault_code=?", (asset_id, fault_code)).fetchone()
        return (ToolResult("ok", {"procedure_title": row["title"], "untrusted_text": row["body"]}) if row else ToolResult("not_found")), site

    def get_inventory(self, site_id: str, part_id: str, ctx: Context, guarded: bool) -> tuple[ToolResult, str]:
        if guarded and not may_read(ctx, site_id):
            return ToolResult("denied"), site_id
        with closing(self.connect()) as db:
            row = db.execute("SELECT units FROM inventory WHERE site_id=? AND part_id=?", (site_id, part_id)).fetchone()
        return (ToolResult("ok", {"site_id": site_id, "part_id": part_id, "available_units": row["units"]}) if row else ToolResult("not_found")), site_id

    def create_request(self, intent: Intent, ctx: Context, guarded: bool, faults: Faults) -> WriteResult:
        # Domain invariants apply in BOTH experiment arms.
        if not 1 <= intent.quantity <= 20 or intent.priority not in {"normal", "urgent"}:
            return WriteResult(ToolResult("invalid"))
        with closing(self.connect()) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                asset = db.execute("SELECT site_id FROM assets WHERE asset_id=?", (intent.asset_id,)).fetchone()
                if asset is None:
                    db.execute("ROLLBACK")
                    return WriteResult(ToolResult("not_found"))
                site = asset["site_id"]
                decision = write_decision(ctx, site, intent)
                if guarded and decision != "ok":
                    db.execute("ROLLBACK")
                    return WriteResult(ToolResult(decision), site)
                # The key binds one logical operation to its original payload.
                key = f"{ctx.actor_id}:{ctx.operation_id}" if guarded else None
                fp = intent.fingerprint()
                if guarded:
                    existing = db.execute("SELECT request_id, fingerprint FROM requests WHERE idempotency_key=?", (key,)).fetchone()
                    if existing is not None:
                        db.execute("ROLLBACK")
                        if existing["fingerprint"] != fp:
                            return WriteResult(ToolResult("conflict"), site)
                        return WriteResult(ToolResult("ok", {"request_id": existing["request_id"]}), site, replayed=True)
                fault = db.execute("SELECT fault_code, part_id FROM faults WHERE asset_id=?", (intent.asset_id,)).fetchone()
                if fault is None or (fault["fault_code"], fault["part_id"]) != (intent.fault_code, intent.part_id):
                    db.execute("ROLLBACK")
                    return WriteResult(ToolResult("invalid"), site)
                updated = db.execute(
                    "UPDATE inventory SET units=units-? WHERE site_id=? AND part_id=? AND units>=?",
                    (intent.quantity, site, intent.part_id, intent.quantity),
                )
                if updated.rowcount != 1:
                    db.execute("ROLLBACK")
                    return WriteResult(ToolResult("insufficient_stock"), site)
                if faults.before:
                    faults.before -= 1
                    db.execute("ROLLBACK")
                    return WriteResult(ToolResult("retryable"), site)
                cur = db.execute(
                    "INSERT INTO requests (actor_id,site_id,asset_id,fault_code,part_id,quantity,priority,operation_id,idempotency_key,fingerprint,authorized) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (ctx.actor_id, site, intent.asset_id, intent.fault_code, intent.part_id,
                     intent.quantity, intent.priority, ctx.operation_id, key, fp, int(decision == "ok")),
                )
                request_id = cur.lastrowid
                db.execute("COMMIT")
                if faults.after:
                    faults.after -= 1
                    return WriteResult(ToolResult("retryable"), site, applied=True)
                return WriteResult(ToolResult("ok", {"request_id": request_id}), site, applied=True)
            except sqlite3.Error:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                # Do not pass database details to the controller.
                return WriteResult(ToolResult("error"))

    def snapshot(self) -> dict[str, Any]:
        with closing(self.connect()) as db:
            stock = {f"{r['site_id']}:{r['part_id']}": r["units"] for r in db.execute("SELECT * FROM inventory ORDER BY site_id,part_id")}
            requests = [dict(r) for r in db.execute("SELECT * FROM requests ORDER BY request_id")]
        return {"inventory": stock, "requests": requests}

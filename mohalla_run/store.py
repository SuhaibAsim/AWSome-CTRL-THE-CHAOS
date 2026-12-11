"""SQLite persistence (standard library). One connection guarded by a re-entrant lock.

Every state change runs inside Store.tx(), so each API action is atomic.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator, Optional

from .config import Settings
from .reference import Reference, load_reference

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS stock (sku TEXT PRIMARY KEY, quantity REAL NOT NULL);
CREATE TABLE IF NOT EXISTS customers (
  customer_id TEXT PRIMARY KEY,
  display_name TEXT NOT NULL,
  saved_area TEXT,
  synthetic INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS customer_reply_preferences (
  customer_id TEXT PRIMARY KEY,
  language TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inbound_messages (
  message_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  text TEXT NOT NULL,
  received_at TEXT NOT NULL,
  order_id INTEGER,
  result_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inbound_customer ON inbound_messages(customer_id);
CREATE TABLE IF NOT EXISTS payment_claims (
  message_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  media_id TEXT,
  provider TEXT,
  reference TEXT,
  received_at TEXT NOT NULL,
  superseded_by TEXT
);
CREATE TABLE IF NOT EXISTS merchant_payment_records (
  provider TEXT NOT NULL,
  reference TEXT NOT NULL,
  amount_paisa INTEGER NOT NULL CHECK (amount_paisa > 0),
  source TEXT NOT NULL,
  claim_message_id TEXT UNIQUE,
  order_id INTEGER UNIQUE,
  PRIMARY KEY (provider, reference)
);
CREATE TABLE IF NOT EXISTS payment_receipt_reads (
  message_id TEXT PRIMARY KEY,
  provider TEXT,
  reference TEXT,
  amount_paisa INTEGER,
  read_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
  order_id INTEGER PRIMARY KEY AUTOINCREMENT,
  customer_id TEXT NOT NULL,
  status TEXT NOT NULL,
  source_message_id TEXT,
  area TEXT,
  zone_id TEXT,
  house TEXT,
  slot_start TEXT,
  payment_pref TEXT,
  credit_status TEXT NOT NULL DEFAULT 'none',
  delivery_mode TEXT,
  delivery_fee_pkr INTEGER,
  subtotal_pkr INTEGER NOT NULL DEFAULT 0,
  clarifications_json TEXT NOT NULL DEFAULT '[]',
  meta_json TEXT NOT NULL DEFAULT '{}',
  parser TEXT,
  run_id INTEGER,
  seeded INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  confirmed_at TEXT,
  delivered_at TEXT,
  cancelled_at TEXT
);
CREATE TABLE IF NOT EXISTS order_lines (
  line_id INTEGER PRIMARY KEY AUTOINCREMENT,
  order_id INTEGER NOT NULL,
  position INTEGER NOT NULL,
  sku TEXT,
  raw TEXT,
  quantity REAL,
  unit TEXT,
  issue TEXT,
  candidates_json TEXT NOT NULL DEFAULT '[]',
  said_quantity REAL,
  said_unit TEXT,
  unit_price_pkr INTEGER,
  line_total_pkr INTEGER
);
CREATE TABLE IF NOT EXISTS drafts (
  draft_id INTEGER PRIMARY KEY AUTOINCREMENT,
  recipient TEXT NOT NULL,
  recipient_kind TEXT NOT NULL,
  order_id INTEGER,
  run_id INTEGER,
  kind TEXT NOT NULL,
  body TEXT NOT NULL,
  status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  decided_at TEXT,
  sent_at TEXT,
  provider TEXT,
  provider_message_id TEXT,
  note TEXT
);
CREATE TABLE IF NOT EXISTS runs (
  run_id INTEGER PRIMARY KEY AUTOINCREMENT,
  zone_id TEXT NOT NULL,
  slot_start TEXT NOT NULL,
  mode TEXT NOT NULL,
  rider_id TEXT NOT NULL,
  status TEXT NOT NULL,
  households INTEGER NOT NULL,
  separate_total_pkr INTEGER NOT NULL,
  run_cost_pkr INTEGER NOT NULL,
  fee_per_household_pkr INTEGER NOT NULL,
  savings_pkr INTEGER NOT NULL,
  pricing_json TEXT NOT NULL,
  manifest_ref TEXT,
  manifest_mode TEXT,
  approved_at TEXT NOT NULL,
  completed_at TEXT
);
CREATE TABLE IF NOT EXISTS ledger_entries (
  entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
  customer_id TEXT NOT NULL,
  order_id INTEGER,
  kind TEXT NOT NULL,
  amount_pkr INTEGER NOT NULL,
  note TEXT,
  idempotency_key TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  created_by TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  event_id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  kind TEXT NOT NULL,
  summary TEXT NOT NULL,
  detail_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id, status);
CREATE INDEX IF NOT EXISTS idx_orders_group ON orders(status, zone_id, slot_start);
CREATE INDEX IF NOT EXISTS idx_lines_order ON order_lines(order_id);
CREATE INDEX IF NOT EXISTS idx_drafts_status ON drafts(status);
CREATE INDEX IF NOT EXISTS idx_ledger_customer ON ledger_entries(customer_id);
"""

TABLES = ["meta", "stock", "customer_reply_preferences", "customers", "inbound_messages", "orders", "order_lines", "drafts", "runs",
          "payment_claims", "merchant_payment_records", "payment_receipt_reads",
          "ledger_entries", "events"]


class Store:
    def __init__(self, settings: Settings, db_path: Optional[Path] = None,
                 clock: Optional[Callable[[], datetime]] = None, reference: Optional[Reference] = None):
        self.settings = settings
        self.ref = reference or load_reference()
        self.db_path = Path(db_path or settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._depth = 0
        self._clock = clock
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            pass
        self.conn.executescript(SCHEMA)
        self.seed()

    # ------------------------------------------------------------------ time
    def now(self) -> datetime:
        if self._clock:
            return self._clock()
        return datetime.now(self.settings.tz)

    def set_clock(self, clock: Optional[Callable[[], datetime]]) -> None:
        self._clock = clock

    def stamp(self) -> str:
        return self.now().isoformat(timespec="seconds")

    # ------------------------------------------------------------------ transactions
    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self.lock:
            outer = self._depth == 0
            if outer:
                self.conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self.conn
            except BaseException:
                self._depth -= 1
                if outer:
                    self.conn.execute("ROLLBACK")
                raise
            else:
                self._depth -= 1
                if outer:
                    self.conn.execute("COMMIT")

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        with self.lock:
            yield self.conn

    # ------------------------------------------------------------------ seed / reset
    def seed(self) -> None:
        with self.tx() as c:
            for sku, item in self.ref.catalog.items():
                c.execute("INSERT OR IGNORE INTO stock(sku, quantity) VALUES (?, ?)", (sku, item.initial_stock))
            for cust in self.ref.seed_customers:
                c.execute(
                    "INSERT OR IGNORE INTO customers(customer_id, display_name, saved_area, synthetic, created_at)"
                    " VALUES (?, ?, ?, 1, ?)",
                    (cust["customer_id"], cust["display_name"], cust.get("saved_area"), self.stamp()),
                )
            c.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('seeded_at', ?)", (self.stamp(),))
            c.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('data_label', ?)",
                      ("SYNTHETIC DEMO DATA - no real customers, riders or payments",))

    def reset(self) -> None:
        with self.lock:
            for table in TABLES:
                self.conn.execute(f"DROP TABLE IF EXISTS {table}")
            self.conn.executescript(SCHEMA)
            self.seed()

    def log_event(self, kind: str, summary: str, **detail) -> None:
        with self.tx() as c:
            c.execute("INSERT INTO events(at, kind, summary, detail_json) VALUES (?, ?, ?, ?)",
                      (self.stamp(), kind, summary, json.dumps(detail, ensure_ascii=False, default=str)))

    def close(self) -> None:
        with self.lock:
            self.conn.close()

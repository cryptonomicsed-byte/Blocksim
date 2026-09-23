"""
chain_service.py — On-chain state manager for the Proof-of-Simulation chain.

Persists stake balances, firmware registry, and blocks to a local SQLite
database (blocksim.db). Each block stores:
  block_id     INTEGER PRIMARY KEY AUTOINCREMENT
  prev_hash    TEXT — SHA-256 of previous block's canonical representation
  timestamp    REAL — Unix epoch float
  sim_receipts TEXT — JSON array of SimReceipt dicts
  merkle_root  TEXT — SHA-256 Merkle root of receipts in this block
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from app.ase_rewards import mint_ase_reward, get_ledger_stats, AseLedgerStats

# ── DB path ────────────────────────────────────────────────────────────────────

_DB_PATH = os.environ.get("BLOCKSIM_DB", str(Path(__file__).parent.parent / "blocksim.db"))


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _sha256(data: str | bytes) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


# ── Schema init ────────────────────────────────────────────────────────────────

def _init_db(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS stakes (
            agent_id TEXT PRIMARY KEY,
            amount   REAL NOT NULL DEFAULT 0.0
        );

        CREATE TABLE IF NOT EXISTS firmware_registry (
            version        TEXT PRIMARY KEY,
            pcr            TEXT NOT NULL,
            binary_sha256  TEXT NOT NULL,
            registered_at  REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS blocks (
            block_id      INTEGER PRIMARY KEY AUTOINCREMENT,
            prev_hash     TEXT NOT NULL,
            timestamp     REAL NOT NULL,
            sim_receipts  TEXT NOT NULL,
            merkle_root   TEXT NOT NULL
        );
    """)
    conn.commit()


# ── Economics sub-object ───────────────────────────────────────────────────────

class _Economics:
    """Stake and slash logic, backed by the 'stakes' table."""

    def stake(self, agent_id: str, amount: float) -> bool:
        """Add *amount* to *agent_id*'s stake. Returns True on success."""
        if amount <= 0:
            return False
        with _get_conn() as conn:
            _init_db(conn)
            conn.execute(
                """
                INSERT INTO stakes (agent_id, amount) VALUES (?, ?)
                ON CONFLICT(agent_id) DO UPDATE SET amount = amount + excluded.amount
                """,
                (agent_id, amount),
            )
            conn.commit()
        return True

    def get_stake(self, agent_id: str) -> float:
        """Return current stake balance for *agent_id* (0.0 if unknown)."""
        with _get_conn() as conn:
            _init_db(conn)
            row = conn.execute(
                "SELECT amount FROM stakes WHERE agent_id = ?", (agent_id,)
            ).fetchone()
        return float(row["amount"]) if row else 0.0

    def slash(self, agent_id: str, amount: float) -> bool:
        """Reduce *agent_id*'s stake by *amount*. Clamps to zero. Returns True."""
        if amount <= 0:
            return False
        current = self.get_stake(agent_id)
        new_amount = max(0.0, current - amount)
        with _get_conn() as conn:
            _init_db(conn)
            conn.execute(
                "INSERT INTO stakes (agent_id, amount) VALUES (?, ?)"
                " ON CONFLICT(agent_id) DO UPDATE SET amount = ?",
                (agent_id, new_amount, new_amount),
            )
            conn.commit()
        return True


# ── ChainService ───────────────────────────────────────────────────────────────

class ChainService:
    """
    Manages on-chain state for the Proof-of-Simulation chain.

    Usage::

        from app.chain_service import chain_service   # module-level singleton

        chain_service.economics.stake("agent-1", 100.0)
        chain_service.register_firmware("v1.2.3", "pcr_v1.2.3", "<sha256>")
        block = chain_service.get_latest_block()
    """

    def __init__(self, db_path: Optional[str] = None) -> None:
        global _DB_PATH
        if db_path:
            _DB_PATH = db_path
        self.economics = _Economics()
        # Ensure schema exists on construction
        with _get_conn() as conn:
            _init_db(conn)

    # ── Stake helpers (delegate to economics) ─────────────────────────────────

    def stake(self, agent_id: str, amount: float) -> bool:
        return self.economics.stake(agent_id, amount)

    def get_stake(self, agent_id: str) -> float:
        return self.economics.get_stake(agent_id)

    def slash(self, agent_id: str, amount: float) -> bool:
        return self.economics.slash(agent_id, amount)

    # ── Firmware registry ─────────────────────────────────────────────────────

    def register_firmware(self, version: str, pcr: str, binary_sha256: str) -> None:
        """Record firmware version in the registry."""
        with _get_conn() as conn:
            _init_db(conn)
            conn.execute(
                """
                INSERT INTO firmware_registry (version, pcr, binary_sha256, registered_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(version) DO UPDATE
                  SET pcr = excluded.pcr,
                      binary_sha256 = excluded.binary_sha256,
                      registered_at = excluded.registered_at
                """,
                (version, pcr, binary_sha256, time.time()),
            )
            conn.commit()

    def get_firmware(self, version: str) -> Optional[Dict[str, Any]]:
        """Fetch firmware metadata by version. Returns None if not found."""
        with _get_conn() as conn:
            _init_db(conn)
            row = conn.execute(
                "SELECT * FROM firmware_registry WHERE version = ?", (version,)
            ).fetchone()
        return dict(row) if row else None

    # ── Block accessors ───────────────────────────────────────────────────────

    def get_block(self, block_id: int) -> Optional[Dict[str, Any]]:
        """Fetch a block by its integer ID. Returns None if not found."""
        with _get_conn() as conn:
            _init_db(conn)
            row = conn.execute(
                "SELECT * FROM blocks WHERE block_id = ?", (block_id,)
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["sim_receipts"] = json.loads(d["sim_receipts"])
        return d

    def get_latest_block(self) -> Optional[Dict[str, Any]]:
        """Return the most recently finalized block, or None if chain is empty."""
        with _get_conn() as conn:
            _init_db(conn)
            row = conn.execute(
                "SELECT * FROM blocks ORDER BY block_id DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["sim_receipts"] = json.loads(d["sim_receipts"])
        return d

    def _get_latest_block_hash(self) -> str:
        """Return the hash of the latest block (genesis hash if chain is empty)."""
        latest = self.get_latest_block()
        if latest is None:
            return _sha256("genesis")
        canonical = json.dumps(
            {
                "block_id": latest["block_id"],
                "prev_hash": latest["prev_hash"],
                "timestamp": latest["timestamp"],
                "merkle_root": latest["merkle_root"],
            },
            sort_keys=True,
        )
        return _sha256(canonical)

    def write_block(
        self,
        sim_receipts: List[Dict[str, Any]],
        merkle_root: str,
    ) -> Dict[str, Any]:
        """
        Write a new block to the chain and return it.

        Args:
            sim_receipts: List of SimReceipt dicts included in this block.
            merkle_root:  Pre-computed Merkle root of those receipts.
        """
        prev_hash = self._get_latest_block_hash()
        now = time.time()
        receipts_json = json.dumps(sim_receipts)
        with _get_conn() as conn:
            _init_db(conn)
            cursor = conn.execute(
                "INSERT INTO blocks (prev_hash, timestamp, sim_receipts, merkle_root)"
                " VALUES (?, ?, ?, ?)",
                (prev_hash, now, receipts_json, merkle_root),
            )
            block_id = cursor.lastrowid
            conn.commit()
        return {
            "block_id": block_id,
            "prev_hash": prev_hash,
            "timestamp": now,
            "sim_receipts": sim_receipts,
            "merkle_root": merkle_root,
        }

    # ── ASE reward minting ────────────────────────────────────────────────────

    def mint_ase_for_receipt(
        self,
        agent_id: str,
        sim_receipt: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """
        Mint ASE reward for a fully-verified SimReceipt.
        Returns the reward dict or None if not fully verified.
        Requires sim_receipt to contain:
          - gpu_seconds (float > 0)
          - osovm_proof (non-empty str)
          - zangbeto_anchor (str, or omit when ZANGBETO_URL unset)
        """
        reward = mint_ase_reward(_DB_PATH, agent_id, sim_receipt)
        return reward.to_dict() if reward else None

    def ase_ledger_stats(self) -> Dict[str, Any]:
        """Return aggregate ASE mint stats."""
        stats = get_ledger_stats(_DB_PATH)
        return {
            "total_minted": stats.total_minted,
            "total_eshu_fees": stats.total_eshu_fees,
            "total_rewards": stats.total_rewards,
            "agents_rewarded": stats.agents_rewarded,
        }

    # ── Chain stats ───────────────────────────────────────────────────────────

    def chain_height(self) -> int:
        """Return the number of blocks currently on the chain."""
        with _get_conn() as conn:
            _init_db(conn)
            row = conn.execute("SELECT COUNT(*) AS n FROM blocks").fetchone()
        return int(row["n"]) if row else 0


# ── Module-level singleton ─────────────────────────────────────────────────────

chain_service = ChainService()

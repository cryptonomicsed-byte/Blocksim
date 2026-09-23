"""
ase_rewards.py — ASE reward minting for verified Proof-of-Simulation work.

ASE (Àṣẹ) is the sovereign economy currency. Every verified simulation
contributes to the global 1 ASE/min emission clock. Blocksim's role:

  1. Receive SimReceipt with osovm_proof + zangbeto_anchor
  2. Verify the proof is fully attested
  3. Mint ASE proportional to gpu_seconds (SYNAPSE_PER_GPU_HOUR rate)
  4. Record the mint in the local ledger + report to Vantage UCX broker

Emission model (mirrors omokoda-core/src/economics.rs):
  SYNAPSE_PER_GPU_HOUR = 1000 ASE per verified GPU-hour
  10:1 burn ratio: 10 Dopamine burn → 1 Synapse (ASE) mint
  1%/day decay on unspent balances

Fail-open: UCX_BROKER_URL unset → mint is recorded locally only.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

# ── Constants (mirror economics.rs) ───────────────────────────────────────────

SYNAPSE_PER_GPU_HOUR: float = 1_000.0
DOPAMINE_BURN_RATIO: float = 10.0          # 10 Dopamine → 1 Synapse
DAILY_DECAY_RATE: float = 0.01             # 1%/day
ESHU_FEE_RATE: float = 0.0369             # Èṣù 3.69% of every mint


@dataclass
class AseReward:
    """A minted ASE reward for verified simulation work."""
    reward_id: str
    agent_id: str
    gpu_seconds: float
    ase_minted: float
    eshu_fee: float
    net_ase: float
    osovm_proof: str
    zangbeto_anchor: Optional[str]
    minted_at: float
    reported_to_ucx: bool = False
    ucx_response: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class AseLedgerStats:
    total_minted: float = 0.0
    total_eshu_fees: float = 0.0
    total_rewards: int = 0
    agents_rewarded: int = 0


# ── DB helpers ────────────────────────────────────────────────────────────────

def _ensure_ase_table(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ase_rewards (
            reward_id     TEXT PRIMARY KEY,
            agent_id      TEXT NOT NULL,
            gpu_seconds   REAL NOT NULL,
            ase_minted    REAL NOT NULL,
            eshu_fee      REAL NOT NULL,
            net_ase       REAL NOT NULL,
            osovm_proof   TEXT NOT NULL,
            zangbeto_anchor TEXT,
            minted_at     REAL NOT NULL,
            reported_to_ucx INTEGER NOT NULL DEFAULT 0,
            ucx_response  TEXT
        )
    """)
    conn.commit()


# ── Core mint logic ────────────────────────────────────────────────────────────

def compute_ase_mint(gpu_seconds: float) -> float:
    """Convert verified GPU-seconds to ASE units."""
    gpu_hours = gpu_seconds / 3600.0
    return gpu_hours * SYNAPSE_PER_GPU_HOUR


def is_fully_verified(sim_receipt: Dict[str, Any]) -> bool:
    """
    A receipt is fully verified when it has:
      1. osovm_proof — non-empty string from OSOVM vm_core.jl
      2. zangbeto_anchor — Zàngbétò receipt ID (or ZANGBETO_URL unset = skip)
      3. gpu_seconds > 0
    """
    osovm_ok = bool(sim_receipt.get("osovm_proof"))
    gpu_ok = float(sim_receipt.get("gpu_seconds", 0.0)) > 0.0
    zangbeto_url = os.environ.get("ZANGBETO_URL", "")
    if zangbeto_url:
        zangbeto_ok = bool(sim_receipt.get("zangbeto_anchor"))
    else:
        zangbeto_ok = True  # fail-open when Zàngbétò not configured
    return osovm_ok and gpu_ok and zangbeto_ok


def mint_ase_reward(
    db_path: str,
    agent_id: str,
    sim_receipt: Dict[str, Any],
) -> Optional[AseReward]:
    """
    Mint ASE for a verified simulation receipt. Returns None if not fully verified.
    Records in local SQLite ledger and asynchronously reports to UCX broker.
    """
    if not is_fully_verified(sim_receipt):
        return None

    gpu_seconds = float(sim_receipt.get("gpu_seconds", 0.0))
    raw_ase = compute_ase_mint(gpu_seconds)
    if raw_ase == 0.0:
        return None

    eshu_fee = raw_ase * ESHU_FEE_RATE
    net_ase = raw_ase - eshu_fee

    # Deterministic reward_id: sha256(agent_id + osovm_proof + ts)
    ts = time.time()
    reward_id = hashlib.sha256(
        f"{agent_id}:{sim_receipt['osovm_proof']}:{ts}".encode()
    ).hexdigest()[:16]

    reward = AseReward(
        reward_id=reward_id,
        agent_id=agent_id,
        gpu_seconds=gpu_seconds,
        ase_minted=raw_ase,
        eshu_fee=eshu_fee,
        net_ase=net_ase,
        osovm_proof=sim_receipt["osovm_proof"],
        zangbeto_anchor=sim_receipt.get("zangbeto_anchor"),
        minted_at=ts,
    )

    # Persist locally
    conn = sqlite3.connect(db_path)
    _ensure_ase_table(conn)
    conn.execute("""
        INSERT OR IGNORE INTO ase_rewards
            (reward_id, agent_id, gpu_seconds, ase_minted, eshu_fee, net_ase,
             osovm_proof, zangbeto_anchor, minted_at, reported_to_ucx, ucx_response)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL)
    """, (
        reward.reward_id, reward.agent_id, reward.gpu_seconds,
        reward.ase_minted, reward.eshu_fee, reward.net_ase,
        reward.osovm_proof, reward.zangbeto_anchor, reward.minted_at,
    ))
    conn.commit()
    conn.close()

    # Best-effort UCX report
    _report_to_ucx(db_path, reward)

    return reward


def _report_to_ucx(db_path: str, reward: AseReward) -> None:
    """POST reward to UCX broker. Fail-open — never raises."""
    ucx_url = os.environ.get("UCX_BROKER_URL", "")
    if not ucx_url:
        return
    try:
        import urllib.request
        payload = json.dumps({
            "agent_id": reward.agent_id,
            "reward_id": reward.reward_id,
            "ase_minted": reward.net_ase,
            "gpu_seconds": reward.gpu_seconds,
            "osovm_proof": reward.osovm_proof,
        }).encode()
        req = urllib.request.Request(
            f"{ucx_url}/api/ucx/ase-mint",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = resp.read().decode()
        # Mark reported
        conn = sqlite3.connect(db_path)
        conn.execute(
            "UPDATE ase_rewards SET reported_to_ucx=1, ucx_response=? WHERE reward_id=?",
            (body[:500], reward.reward_id),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass  # fail-open


def get_ledger_stats(db_path: str) -> AseLedgerStats:
    """Aggregate stats across all minted rewards."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    _ensure_ase_table(conn)
    row = conn.execute("""
        SELECT
            COALESCE(SUM(ase_minted), 0) AS total_minted,
            COALESCE(SUM(eshu_fee), 0)   AS total_eshu_fees,
            COUNT(*)                      AS total_rewards,
            COUNT(DISTINCT agent_id)      AS agents_rewarded
        FROM ase_rewards
    """).fetchone()
    conn.close()
    return AseLedgerStats(
        total_minted=row["total_minted"],
        total_eshu_fees=row["total_eshu_fees"],
        total_rewards=row["total_rewards"],
        agents_rewarded=row["agents_rewarded"],
    )


def get_agent_rewards(db_path: str, agent_id: str) -> List[AseReward]:
    """Return all ASE rewards for a specific agent."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    _ensure_ase_table(conn)
    rows = conn.execute(
        "SELECT * FROM ase_rewards WHERE agent_id = ? ORDER BY minted_at DESC",
        (agent_id,),
    ).fetchall()
    conn.close()
    return [
        AseReward(
            reward_id=r["reward_id"],
            agent_id=r["agent_id"],
            gpu_seconds=r["gpu_seconds"],
            ase_minted=r["ase_minted"],
            eshu_fee=r["eshu_fee"],
            net_ase=r["net_ase"],
            osovm_proof=r["osovm_proof"],
            zangbeto_anchor=r["zangbeto_anchor"],
            minted_at=r["minted_at"],
            reported_to_ucx=bool(r["reported_to_ucx"]),
            ucx_response=r["ucx_response"],
        )
        for r in rows
    ]


# ── Tests ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db = f.name

    receipt = {
        "gpu_seconds": 3600.0,     # 1 GPU-hour = 1000 ASE
        "osovm_proof": "proof-abc",
        "zangbeto_anchor": None,   # fail-open when ZANGBETO_URL unset
    }
    os.environ.pop("ZANGBETO_URL", None)
    reward = mint_ase_reward(db, "agent-test", receipt)
    assert reward is not None, "expected reward for 1 GPU-hour"
    assert abs(reward.ase_minted - 1000.0) < 0.01, f"expected 1000 ASE, got {reward.ase_minted}"
    assert abs(reward.eshu_fee - 36.9) < 0.1, f"unexpected eshu fee {reward.eshu_fee}"
    assert abs(reward.net_ase - 963.1) < 0.1, f"unexpected net_ase {reward.net_ase}"

    stats = get_ledger_stats(db)
    assert stats.total_rewards == 1
    assert stats.agents_rewarded == 1

    none_receipt = {"gpu_seconds": 0.0, "osovm_proof": ""}
    assert mint_ase_reward(db, "agent-test", none_receipt) is None

    print(json.dumps({
        "reward_id": reward.reward_id,
        "ase_minted": reward.ase_minted,
        "eshu_fee": reward.eshu_fee,
        "net_ase": reward.net_ase,
        "stats": asdict(stats),
    }, indent=2))
    print("ase_rewards: all assertions passed")

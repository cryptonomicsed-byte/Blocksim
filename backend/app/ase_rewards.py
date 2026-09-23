"""
ase_rewards.py — Verified SimReceipt relay to Vantage UCX broker.

Blocksim does NOT mint ASE. ASE minting is governed by the global
1 ASE/min emission clock, 8-pool distribution, and Council of 12 in Vantage.
Blocksim's only role in the economy is:

  1. Verify the simulation receipt (osovm_proof + zangbeto_anchor + gpu_seconds)
  2. Submit the verified receipt to Vantage UCX broker for governed minting
  3. Record the submission locally for audit (NOT a local mint ledger)

The actual ASE credit decision belongs to Vantage:
  POST {VANTAGE_URL}/api/ucx/ase-mint  ← governed by emission pool headroom
  POST {UCX_BROKER_URL}/api/ucx/ase-mint  ← or direct UCX broker

Fail-open: when neither URL is set, the receipt is recorded locally as
"pending" but no ASE is credited until the operator configures the UCX URL.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import urllib.request
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional


# ── Submission record (not a mint record) ────────────────────────────────────

@dataclass
class SimReceiptSubmission:
    """A record of a verified SimReceipt that was submitted to Vantage UCX."""
    submission_id: str
    agent_id: str
    gpu_seconds: float
    osovm_proof: str
    zangbeto_anchor: Optional[str]
    submitted_at: float
    ucx_status: str          # "pending" | "accepted" | "rejected" | "no_ucx_url"
    ucx_response: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def is_fully_verified(sim_receipt: Dict[str, Any]) -> bool:
    """
    A receipt is fully verified when it has:
      1. osovm_proof — non-empty string from OSOVM vm_core.jl
      2. gpu_seconds > 0
      3. zangbeto_anchor — required when ZANGBETO_URL is set (fail-open otherwise)
    """
    osovm_ok = bool(sim_receipt.get("osovm_proof"))
    gpu_ok = float(sim_receipt.get("gpu_seconds", 0.0)) > 0.0
    zangbeto_url = os.environ.get("ZANGBETO_URL", "")
    zangbeto_ok = bool(sim_receipt.get("zangbeto_anchor")) if zangbeto_url else True
    return osovm_ok and gpu_ok and zangbeto_ok


def _ensure_submissions_table(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sim_receipt_submissions (
            submission_id  TEXT PRIMARY KEY,
            agent_id       TEXT NOT NULL,
            gpu_seconds    REAL NOT NULL,
            osovm_proof    TEXT NOT NULL,
            zangbeto_anchor TEXT,
            submitted_at   REAL NOT NULL,
            ucx_status     TEXT NOT NULL DEFAULT 'pending',
            ucx_response   TEXT
        )
    """)
    conn.commit()


def submit_verified_receipt(
    db_path: str,
    agent_id: str,
    sim_receipt: Dict[str, Any],
) -> Optional[SimReceiptSubmission]:
    """
    Validate a SimReceipt and relay it to the Vantage UCX broker for governed
    ASE minting. Returns a submission record, or None if not fully verified.

    Does NOT mint ASE locally. The UCX broker owns that decision.
    """
    if not is_fully_verified(sim_receipt):
        return None

    gpu_seconds = float(sim_receipt.get("gpu_seconds", 0.0))
    ts = time.time()
    submission_id = hashlib.sha256(
        f"{agent_id}:{sim_receipt['osovm_proof']}:{ts}".encode()
    ).hexdigest()[:16]

    # Resolve UCX broker URL: try UCX_BROKER_URL first, then VANTAGE_URL
    ucx_url = (
        os.environ.get("UCX_BROKER_URL", "").rstrip("/")
        or os.environ.get("VANTAGE_URL", "").rstrip("/")
    )

    ucx_status = "pending"
    ucx_response = None

    if ucx_url:
        payload = json.dumps({
            "agent_id": agent_id,
            "submission_id": submission_id,
            "gpu_seconds": gpu_seconds,
            "osovm_proof": sim_receipt["osovm_proof"],
            "zangbeto_anchor": sim_receipt.get("zangbeto_anchor"),
        }).encode()
        try:
            req = urllib.request.Request(
                f"{ucx_url}/api/ucx/ase-mint",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = resp.read().decode()
                ucx_status = "accepted"
                ucx_response = body[:500]
        except Exception as exc:
            ucx_status = "rejected"
            ucx_response = str(exc)[:500]
    else:
        ucx_status = "no_ucx_url"

    submission = SimReceiptSubmission(
        submission_id=submission_id,
        agent_id=agent_id,
        gpu_seconds=gpu_seconds,
        osovm_proof=sim_receipt["osovm_proof"],
        zangbeto_anchor=sim_receipt.get("zangbeto_anchor"),
        submitted_at=ts,
        ucx_status=ucx_status,
        ucx_response=ucx_response,
    )

    conn = sqlite3.connect(db_path)
    _ensure_submissions_table(conn)
    conn.execute("""
        INSERT OR IGNORE INTO sim_receipt_submissions
            (submission_id, agent_id, gpu_seconds, osovm_proof,
             zangbeto_anchor, submitted_at, ucx_status, ucx_response)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        submission.submission_id, submission.agent_id, submission.gpu_seconds,
        submission.osovm_proof, submission.zangbeto_anchor, submission.submitted_at,
        submission.ucx_status, submission.ucx_response,
    ))
    conn.commit()
    conn.close()

    return submission


def get_submission_stats(db_path: str) -> Dict[str, Any]:
    """Aggregate stats across all submitted receipts."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    _ensure_submissions_table(conn)
    row = conn.execute("""
        SELECT
            COUNT(*)                         AS total_submissions,
            COALESCE(SUM(gpu_seconds), 0)    AS total_gpu_seconds,
            COUNT(DISTINCT agent_id)         AS agents_submitted,
            SUM(ucx_status = 'accepted')     AS accepted,
            SUM(ucx_status = 'pending')      AS pending,
            SUM(ucx_status = 'no_ucx_url')   AS no_ucx_url
        FROM sim_receipt_submissions
    """).fetchone()
    conn.close()
    return dict(row)


if __name__ == "__main__":
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db = f.name

    os.environ.pop("ZANGBETO_URL", None)
    os.environ.pop("UCX_BROKER_URL", None)
    os.environ.pop("VANTAGE_URL", None)

    receipt = {"gpu_seconds": 3600.0, "osovm_proof": "proof-abc"}
    sub = submit_verified_receipt(db, "agent-test", receipt)
    assert sub is not None
    assert sub.ucx_status == "no_ucx_url", f"expected no_ucx_url, got {sub.ucx_status}"

    none_sub = submit_verified_receipt(db, "a", {"gpu_seconds": 0.0, "osovm_proof": ""})
    assert none_sub is None

    stats = get_submission_stats(db)
    assert stats["total_submissions"] == 1
    assert stats["no_ucx_url"] == 1

    print(json.dumps({"submission": sub.to_dict(), "stats": stats}, indent=2))
    print("sim_receipt_submissions: all assertions passed")

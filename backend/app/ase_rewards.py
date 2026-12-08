"""
sim_attestation.py (imported as ase_rewards for backward compat)

Blocksim's ONLY role in the economy:
  1. Verify the simulation receipt (Rust Ed25519 over the attestation message,
     plus zangbeto_anchor + gpu_seconds). A non-empty osovm_proof string is not enough.
  2. Record the verified receipt locally for audit

ASE emission is entirely OSOVM's domain (ase_supply.jl):
  - Daily mint cap: 1440 Àṣẹ/day (1/min)
  - Opcode: TOC_MINT (0x54, @tocMint) — mints Synapse from accumulated GPU contribution
  - Àṣẹ distribution governed by Council of 12 (COUNCIL_SIZE=12, opcode 0x31 COUNCIL_APPROVE)
  - Blocksim receipts are evidence in that distribution calculation
  - Blocksim does NOT trigger, relay, or participate in any minting

Dopamine (GPU compute credit, 86B supply) is credited by Vantage UCX from VerifiedGPUWork
  (POST /api/ucx/dopamine/mint). That is not Àṣẹ emission. Distinct legs.

This module records proof that simulations occurred. Nothing more.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from dataclasses import dataclass, asdict
from typing import Any, Dict, Optional

from app.ed25519_verify import canonical_message, parse_osovm_proof, verify_signature


# ── Attestation record ────────────────────────────────────────────────────────

@dataclass
class SimReceiptAttestation:
    """A verified record that a simulation receipt was received and validated."""
    attestation_id: str
    agent_id: str
    gpu_seconds: float
    osovm_proof: str
    zangbeto_anchor: Optional[str]
    attested_at: float
    verification_status: str   # "verified" | "pending_zangbeto"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def is_fully_verified(sim_receipt: Dict[str, Any], agent_id: str) -> bool:
    """
    A receipt is fully verified when:
      1. gpu_seconds > 0
      2. zangbeto_anchor is present when ZANGBETO_URL is set
      3. osovm_proof is an Ed25519 envelope and the Rust gate accepts it

    A non-empty osovm_proof string is not proof. A missing gate fails closed.
    """
    return _verification_failure(sim_receipt, agent_id) is None


def _verification_failure(sim_receipt: Dict[str, Any], agent_id: str) -> Optional[str]:
    try:
        gpu_seconds = float(sim_receipt.get("gpu_seconds", 0.0))
    except (TypeError, ValueError):
        return "bad_gpu_seconds"
    if gpu_seconds <= 0.0:
        return "bad_gpu_seconds"

    zangbeto_url = os.environ.get("ZANGBETO_URL", "")
    anchor = sim_receipt.get("zangbeto_anchor")
    if anchor is not None and not isinstance(anchor, str):
        return "bad_zangbeto_anchor"
    if zangbeto_url and not anchor:
        return "missing_zangbeto_anchor"

    message = canonical_message(
        agent_id,
        gpu_seconds,
        anchor if isinstance(anchor, str) else None,
    )
    if message is None:
        return "bad_message"
    parsed = parse_osovm_proof(sim_receipt.get("osovm_proof"))
    if parsed is None:
        return "bad_proof"
    public_key, signature = parsed
    ok, reason = verify_signature(public_key, signature, message)
    if not ok:
        return reason
    return None


def _ensure_attestations_table(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sim_receipt_attestations (
            attestation_id      TEXT PRIMARY KEY,
            agent_id            TEXT NOT NULL,
            gpu_seconds         REAL NOT NULL,
            osovm_proof         TEXT NOT NULL,
            zangbeto_anchor     TEXT,
            attested_at         REAL NOT NULL,
            verification_status TEXT NOT NULL DEFAULT 'verified'
        )
    """)
    conn.commit()


def submit_verified_receipt(
    db_path: str,
    agent_id: str,
    sim_receipt: Dict[str, Any],
) -> Optional[SimReceiptAttestation]:
    """
    Validate and record a SimReceipt. Returns an attestation record, or None
    if the receipt fails verification.

    Does NOT mint ASE. Does NOT relay to any external service.
    ASE emission is OSOVM's domain (TOC_MINT opcode 0x54, 1440 Àṣẹ/day).
    """
    if not is_fully_verified(sim_receipt, agent_id):
        return None

    gpu_seconds = float(sim_receipt.get("gpu_seconds", 0.0))
    ts = time.time()
    attestation_id = hashlib.sha256(
        f"{agent_id}:{sim_receipt['osovm_proof']}:{ts}".encode()
    ).hexdigest()[:16]

    zangbeto_url = os.environ.get("ZANGBETO_URL", "")
    verification_status = "verified" if zangbeto_url else "pending_zangbeto"

    attestation = SimReceiptAttestation(
        attestation_id=attestation_id,
        agent_id=agent_id,
        gpu_seconds=gpu_seconds,
        osovm_proof=sim_receipt["osovm_proof"],
        zangbeto_anchor=sim_receipt.get("zangbeto_anchor"),
        attested_at=ts,
        verification_status=verification_status,
    )

    conn = sqlite3.connect(db_path)
    _ensure_attestations_table(conn)
    conn.execute("""
        INSERT OR IGNORE INTO sim_receipt_attestations
            (attestation_id, agent_id, gpu_seconds, osovm_proof,
             zangbeto_anchor, attested_at, verification_status)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        attestation.attestation_id, attestation.agent_id, attestation.gpu_seconds,
        attestation.osovm_proof, attestation.zangbeto_anchor, attestation.attested_at,
        attestation.verification_status,
    ))
    conn.commit()
    conn.close()

    return attestation


def get_submission_stats(db_path: str) -> Dict[str, Any]:
    """Aggregate stats across all attested receipts."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    _ensure_attestations_table(conn)
    row = conn.execute("""
        SELECT
            COUNT(*)                              AS total_attestations,
            COALESCE(SUM(gpu_seconds), 0)         AS total_gpu_seconds,
            COUNT(DISTINCT agent_id)              AS agents_attested,
            SUM(verification_status = 'verified') AS verified,
            SUM(verification_status = 'pending_zangbeto') AS pending_zangbeto
        FROM sim_receipt_attestations
    """).fetchone()
    conn.close()
    return dict(row)


if __name__ == "__main__":
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db = f.name

    os.environ.pop("ZANGBETO_URL", None)

    # A bare string used to pass. The Rust gate refuses it.
    none_att = submit_verified_receipt(
        db, "agent-test", {"gpu_seconds": 3600.0, "osovm_proof": "proof-abc"}
    )
    assert none_att is None

    zero_att = submit_verified_receipt(db, "a", {"gpu_seconds": 0.0, "osovm_proof": ""})
    assert zero_att is None

    print("bare osovm_proof string rejected")

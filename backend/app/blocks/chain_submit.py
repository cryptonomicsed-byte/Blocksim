"""
chain_submit.py — Simulation log submission and block finalization.

Public surface
--------------
ChainSubmit
    .submit_sim_log(agent_id, sim_receipt_json) -> dict
    .finalize_block(pending_receipts)           -> dict

chain_submit(inputs, params, dt) -> dict
    Callable matching the block-runner interface used by main.py.

Proof-of-Simulation chain design (mirrors ScarabSwarm/crates/swarm-types):
  - Each SimReceipt is SHA-256 hashed.
  - A Merkle tree is built over sorted receipt hashes.
  - The Merkle root is stored in the block header.
  - The block also stores prev_hash (hash of previous block) for chain linkage.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from typing import Any, Dict, List, Optional

from app.chain_service import chain_service as _cs


# ── Helpers ────────────────────────────────────────────────────────────────────

def _sha256(data: str | bytes) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def _merkle_root(leaf_hashes: List[str]) -> str:
    """
    Build a SHA-256 Merkle root from a list of hex leaf hashes.

    Leaves are sorted for canonical ordering so the root is deterministic
    regardless of submission order (matching ScarabSwarm's merkle_root()).
    Empty list → SHA-256("empty").
    """
    if not leaf_hashes:
        return _sha256("empty")

    level = [bytes.fromhex(h) if len(h) == 64 else _sha256(h).encode()
             for h in sorted(leaf_hashes)]

    while len(level) > 1:
        next_level = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else level[i]
            next_level.append(hashlib.sha256(left + right).digest())
        level = next_level

    return level[0].hex()


def _receipt_leaf_hash(receipt: Dict[str, Any]) -> str:
    """Canonical SHA-256 of a receipt dict (sorted keys, UTF-8)."""
    canonical = json.dumps(receipt, sort_keys=True, ensure_ascii=False)
    return _sha256(canonical)


# ── ChainSubmit ────────────────────────────────────────────────────────────────

class ChainSubmit:
    """
    Handles simulation log submission and block finalization.

    Attributes
    ----------
    pending : list[dict]
        Receipts queued since the last finalized block.
    """

    def __init__(self) -> None:
        self.pending: List[Dict[str, Any]] = []

    # ── Public API ─────────────────────────────────────────────────────────────

    def submit_sim_log(
        self,
        agent_id: str,
        sim_receipt_json: str | Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Validate a simulation receipt and add it to the pending pool.

        Parameters
        ----------
        agent_id:
            The agent submitting the log.  Must have a positive stake.
        sim_receipt_json:
            Either a JSON string or a dict representing the SimReceipt.

        Returns
        -------
        dict with keys:
            status        "accepted" | "rejected"
            receipt_id    str
            leaf_hash     str (SHA-256 of the receipt)
            reason        str (only present on rejection)
        """
        # -- Parse ---------------------------------------------------------
        if isinstance(sim_receipt_json, str):
            try:
                receipt = json.loads(sim_receipt_json)
            except json.JSONDecodeError as exc:
                return {"status": "rejected", "reason": f"invalid JSON: {exc}",
                        "receipt_id": "", "leaf_hash": ""}
        else:
            receipt = dict(sim_receipt_json)

        # -- Validate ------------------------------------------------------
        rejection = self._validate(agent_id, receipt)
        if rejection:
            return {"status": "rejected", "reason": rejection,
                    "receipt_id": receipt.get("receipt_id", ""), "leaf_hash": ""}

        # -- Stamp receipt_id if missing -----------------------------------
        if not receipt.get("receipt_id"):
            receipt["receipt_id"] = f"sr-{uuid.uuid4().hex[:16]}"

        receipt.setdefault("agent_id", agent_id)
        receipt.setdefault("submitted_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

        leaf = _receipt_leaf_hash(receipt)
        self.pending.append(receipt)

        return {
            "status": "accepted",
            "receipt_id": receipt["receipt_id"],
            "leaf_hash": leaf,
            "pending_count": len(self.pending),
        }

    def finalize_block(
        self,
        pending_receipts: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Compute a Merkle root over *pending_receipts*, write a block to the
        chain, and clear the pending pool.

        Parameters
        ----------
        pending_receipts:
            Override the instance's internal pending list.  If None, uses
            ``self.pending``.

        Returns
        -------
        dict with the finalized block fields plus:
            receipt_count  int
            leaf_hashes    list[str]
        """
        receipts = pending_receipts if pending_receipts is not None else self.pending

        if not receipts:
            return {
                "status": "empty",
                "message": "No pending receipts to finalize",
                "receipt_count": 0,
            }

        leaf_hashes = [_receipt_leaf_hash(r) for r in receipts]
        root = _merkle_root(leaf_hashes)

        block = _cs.write_block(sim_receipts=receipts, merkle_root=root)

        # Clear internal pending pool only when using it
        if pending_receipts is None:
            self.pending.clear()

        return {
            "status": "finalized",
            "block_id": block["block_id"],
            "prev_hash": block["prev_hash"],
            "merkle_root": root,
            "receipt_count": len(receipts),
            "leaf_hashes": leaf_hashes,
            "timestamp": block["timestamp"],
        }

    # ── Internal validation ────────────────────────────────────────────────────

    @staticmethod
    def _validate(agent_id: str, receipt: Dict[str, Any]) -> Optional[str]:
        """
        Return an error string if the receipt fails validation, else None.

        Rules
        -----
        1. agent_id must be a non-empty string.
        2. agent_id must have a positive stake.
        3. receipt must be a dict.
        4. receipt must contain at least one of: trajectory_hash, merkle_root,
           proof_of_sim, sim_log.  (Permissive: accepts both ScarabSwarm
           SimReceipt format and plain sim_log dicts.)
        """
        if not agent_id or not isinstance(agent_id, str):
            return "agent_id must be a non-empty string"

        stake = _cs.get_stake(agent_id)
        if stake <= 0:
            return f"agent '{agent_id}' has no stake (balance={stake})"

        if not isinstance(receipt, dict):
            return "receipt must be a JSON object"

        proof_fields = {"trajectory_hash", "merkle_root", "proof_of_sim", "sim_log"}
        if not proof_fields.intersection(receipt.keys()):
            return (
                "receipt must contain at least one proof field: "
                + ", ".join(sorted(proof_fields))
            )

        return None


# ── Module-level singleton ─────────────────────────────────────────────────────

_chain_submit_instance = ChainSubmit()


# ── Block-runner callable ──────────────────────────────────────────────────────

def chain_submit(
    inputs: Dict[str, Any],
    params: Dict[str, Any],
    dt: float = 0.0,
) -> Dict[str, Any]:
    """
    Block-runner interface called by ``main.py``.

    Parameters (from main.py)
    -------------------------
    inputs:
        {"sim_log": <dict>}
    params:
        {
          "device_id":        str,
          "wallet_id":        str,   # used as agent_id
          "stake_amount":     float,
          "firmware_version": str,
        }
    dt:
        Simulation time-step (unused here; kept for API compatibility).

    Flow
    ----
    1. Auto-stake the agent if they have no stake (first submission convenience).
    2. Register the firmware version if not already known.
    3. Submit the sim log to the pending pool.
    4. Auto-finalize into a block immediately (single-receipt block).
    5. Return a summary dict.
    """
    agent_id = params.get("wallet_id", "unknown")
    device_id = params.get("device_id", "unknown")
    stake_amount = float(params.get("stake_amount", 10.0))
    firmware_version = params.get("firmware_version", "unknown")
    sim_log = inputs.get("sim_log", {})

    # -- 1. Ensure stake exists -------------------------------------------
    if _cs.get_stake(agent_id) <= 0:
        _cs.stake(agent_id, stake_amount)

    # -- 2. Register firmware if needed -----------------------------------
    if not _cs.get_firmware(firmware_version):
        _cs.register_firmware(
            version=firmware_version,
            pcr=f"pcr_{firmware_version}",
            binary_sha256=_sha256(firmware_version),
        )

    # -- 3. Build a receipt from the sim_log ------------------------------
    receipt = {
        "receipt_id": f"sr-{uuid.uuid4().hex[:16]}",
        "agent_id": agent_id,
        "device_id": device_id,
        "firmware_version": firmware_version,
        "sim_log": sim_log,
        # Provide a trajectory_hash so the validator accepts it
        "trajectory_hash": _sha256(json.dumps(sim_log, sort_keys=True)),
        "submitted_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    # -- 4. Submit + finalize in one shot ---------------------------------
    submit_result = _chain_submit_instance.submit_sim_log(agent_id, receipt)
    if submit_result["status"] == "rejected":
        return {
            "status": "rejected",
            "reason": submit_result.get("reason", "unknown"),
            "agent_id": agent_id,
        }

    finalize_result = _chain_submit_instance.finalize_block()

    # -- 5. Return summary ------------------------------------------------
    return {
        "status": "ok",
        "agent_id": agent_id,
        "device_id": device_id,
        "receipt_id": submit_result["receipt_id"],
        "trajectory_hash": receipt["trajectory_hash"],
        "block_id": finalize_result.get("block_id"),
        "merkle_root": finalize_result.get("merkle_root"),
        "chain_height": _cs.chain_height(),
    }

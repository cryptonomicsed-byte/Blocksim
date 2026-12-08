"""Call the Rust Ed25519 gate. Python does not verify signatures itself.

The signed message binds the fields the old string check looked at.
It is not a receipt schema. R-Blocksim-02 still chooses that schema.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
from pathlib import Path
from typing import Optional, Tuple

MESSAGE_PREFIX = "blocksim-attest-v1"


def canonical_gpu_seconds(value: object) -> Optional[str]:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return format(number, ".6f")


def _unsafe_field(value: str) -> bool:
    return "\n" in value or "\r" in value


def canonical_message(
    agent_id: str,
    gpu_seconds: object,
    zangbeto_anchor: Optional[str],
) -> Optional[str]:
    """Stable UTF-8 message. None when the fields cannot be signed safely."""
    if not isinstance(agent_id, str) or agent_id == "" or _unsafe_field(agent_id):
        return None
    gpu = canonical_gpu_seconds(gpu_seconds)
    if gpu is None:
        return None
    anchor = "" if zangbeto_anchor is None else zangbeto_anchor
    if not isinstance(anchor, str) or _unsafe_field(anchor):
        return None
    return (
        f"{MESSAGE_PREFIX}\n"
        f"agent_id={agent_id}\n"
        f"gpu_seconds={gpu}\n"
        f"zangbeto_anchor={anchor}\n"
    )


def parse_osovm_proof(osovm_proof: object) -> Optional[Tuple[str, str]]:
    """osovm_proof is a JSON string with executor_pubkey and signature."""
    if not isinstance(osovm_proof, str) or not osovm_proof.strip():
        return None
    try:
        parsed = json.loads(osovm_proof)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    public_key = parsed.get("executor_pubkey")
    signature = parsed.get("signature")
    if not isinstance(public_key, str) or not isinstance(signature, str):
        return None
    if public_key == "" or signature == "":
        return None
    return public_key, signature


def find_binary() -> Optional[str]:
    """BLOCKSIM_VERIFY_BIN wins. Otherwise the crate's release, then debug, binary."""
    override = os.environ.get("BLOCKSIM_VERIFY_BIN")
    if override is not None:
        if override and os.path.isfile(override) and os.access(override, os.X_OK):
            return override
        return None
    repo = Path(__file__).resolve().parents[2]
    for relative in (
        "verify-gate/target/release/blocksim-verify",
        "verify-gate/target/debug/blocksim-verify",
    ):
        path = repo / relative
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def verify_signature(public_key_hex: str, signature_hex: str, message_utf8: str) -> Tuple[bool, str]:
    """Fail closed. A missing or broken gate is not a pass."""
    binary = find_binary()
    if binary is None:
        return False, "missing_verifier"
    payload = json.dumps(
        {
            "public_key_hex": public_key_hex,
            "signature_hex": signature_hex,
            "message_utf8": message_utf8,
        },
        separators=(",", ":"),
    )
    try:
        completed = subprocess.run(
            [binary],
            input=payload.encode("utf-8"),
            capture_output=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, "verifier_error"
    try:
        body = json.loads(completed.stdout.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return False, "verifier_error"
    if completed.returncode == 0 and body.get("ok") is True:
        return True, "ok"
    reason = body.get("reason")
    if not isinstance(reason, str) or reason == "":
        return False, "verify_failed"
    return False, reason

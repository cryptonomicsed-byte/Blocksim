"""The old non-empty osovm_proof string must fail. A real Ed25519 envelope must pass."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from app.ase_rewards import submit_verified_receipt
from app.ed25519_verify import canonical_message, verify_signature

ROOT = Path(__file__).resolve().parents[1]
VECTOR = json.loads((ROOT / "tests" / "vectors" / "attest-v1.json").read_text())


def _proof() -> str:
    return json.dumps(
        {
            "executor_pubkey": VECTOR["public_key_hex"],
            "signature": VECTOR["signature_hex"],
        },
        separators=(",", ":"),
    )


class CanonicalMessageTests(unittest.TestCase):
    def test_message_matches_vector(self) -> None:
        message = canonical_message("agent-test", 3600.0, "")
        self.assertEqual(message, VECTOR["message_utf8"])

    def test_newline_in_agent_id_is_rejected(self) -> None:
        self.assertIsNone(canonical_message("bad\nid", 1.0, None))


class AttestationGateTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ.pop("ZANGBETO_URL", None)
        if os.environ.get("BS_TEST_BIN"):
            os.environ["BLOCKSIM_VERIFY_BIN"] = os.environ["BS_TEST_BIN"]
        else:
            os.environ.pop("BLOCKSIM_VERIFY_BIN", None)

    def test_bare_string_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            att = submit_verified_receipt(
                str(Path(tmp) / "t.db"),
                "agent-test",
                {"gpu_seconds": 3600.0, "osovm_proof": "proof-abc"},
            )
        self.assertIsNone(att)

    def test_valid_envelope_is_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            att = submit_verified_receipt(
                str(Path(tmp) / "t.db"),
                "agent-test",
                {"gpu_seconds": 3600.0, "osovm_proof": _proof(), "zangbeto_anchor": ""},
            )
        self.assertIsNotNone(att)
        assert att is not None
        self.assertEqual(att.verification_status, "pending_zangbeto")
        self.assertEqual(att.agent_id, "agent-test")
        self.assertEqual(att.gpu_seconds, 3600.0)

    def test_signature_does_not_cover_a_different_gpu_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            att = submit_verified_receipt(
                str(Path(tmp) / "t.db"),
                "agent-test",
                {"gpu_seconds": 10.0, "osovm_proof": _proof()},
            )
        self.assertIsNone(att)

    def test_missing_gate_fails_closed(self) -> None:
        os.environ["BLOCKSIM_VERIFY_BIN"] = "/tmp/blocksim-verify-missing"
        ok, reason = verify_signature(
            VECTOR["public_key_hex"],
            VECTOR["signature_hex"],
            VECTOR["message_utf8"],
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "missing_verifier")

    def test_cli_accepts_the_vector(self) -> None:
        ok, reason = verify_signature(
            VECTOR["public_key_hex"],
            VECTOR["signature_hex"],
            VECTOR["message_utf8"],
        )
        self.assertTrue(ok, reason)

    def test_anchor_required_when_zangbeto_url_is_set(self) -> None:
        os.environ["ZANGBETO_URL"] = "http://127.0.0.1:9"
        with tempfile.TemporaryDirectory() as tmp:
            att = submit_verified_receipt(
                str(Path(tmp) / "t.db"),
                "agent-test",
                {"gpu_seconds": 3600.0, "osovm_proof": _proof()},
            )
        self.assertIsNone(att)


if __name__ == "__main__":
    unittest.main()

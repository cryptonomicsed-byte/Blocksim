# BlockSim

Proof-of-Simulation (PoSim) chain submission API.

Operators stake tokens, run determinism-verified simulations on attested firmware, submit cryptographically signed logs, and earn rewards. Anomalous or fraudulent submissions lose stake.

## Architecture

```
Operator → run simulation (MuJoCo / OSOVM VeilSim)
        → sign result with BIPỌ̀N39 identity (Ed25519)
        → POST /api/chain/submit_log
              ↓
        BlockSim verifies:
          1. Device registered (firmware attested)
          2. Stake sufficient
          3. Ed25519 attestation (Rust gate; a non-empty string is not enough)
              ↓
        Attestation recorded. Blocksim does not mint.
```

## API

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/chain/stake` | POST | Stake tokens to participate |
| `/api/chain/deploy_firmware` | POST | Register firmware version + SHA-256 hash |
| `/api/chain/submit_log` | POST | Submit signed sim log for verification + reward |

## Verification Envelope

Operators sign results with their Ed25519 key. For `POST /api/chain/receipt/submit`, `osovm_proof` is a JSON string `{"executor_pubkey","signature"}`. The server builds the signed bytes (`blocksim-attest-v1`) from `agent_id`, `gpu_seconds`, and `zangbeto_anchor`, and `verify-gate` checks them. A missing checker is a refusal.

See `tools/verification_envelope.py` for the field names and `docs/R-BLOCKSIM-01.md` for the migration plan.

## Determinism

BlockSim requires bit-identical simulation results across architectures.
MuJoCo 3.3.7 determinism confirmed across:

| Architecture | OS | Status |
|---|---|---|
| x86_64 | macOS 14.8.5 | ✅ |
| x86_64 | Ubuntu Linux | ✅ |
| ARM64 (aarch64) | Android/Termux | ✅ |

Hash: `5d731393877eaa77ab054ee43f6cd2edaf99ac29c17eda004737abf2968b20f6`

## Run

```bash
docker-compose up
# API at http://localhost:8000
# Docs at http://localhost:8000/docs
```

## Status

The HTTP service, SQLite log, and Rust Ed25519 gate are in the repo. Stake and rewards are still Python; the move to Ṣàngó Move is the plan in `docs/R-BLOCKSIM-01.md` and is not done. Receipt schema (CanonicalReceipt or ActionReceipt) is a separate open item and is unchanged.

## Related

- [OSOVM](https://github.com/cryptonomicsed-byte/OSOVM) — VeilSim execution engine
- [BIPỌ̀N39](https://github.com/cryptonomicsed-byte/BIPON39) — Identity + Ed25519 keys
- [AIO](https://github.com/cryptonomicsed-byte/AIO) — Work economy, escrow, staking/slashing

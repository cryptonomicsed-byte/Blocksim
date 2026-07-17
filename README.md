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
          3. Sim log passes anomaly detection
              ↓
        Reward minted → operator wallet
```

## API

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/chain/stake` | POST | Stake tokens to participate |
| `/api/chain/deploy_firmware` | POST | Register firmware version + SHA-256 hash |
| `/api/chain/submit_log` | POST | Submit signed sim log for verification + reward |

## Verification Envelope

Operators sign results with their Ed25519 key. The envelope proves:
- Who ran it (`executor_pubkey`)
- What firmware (`firmware_version`, attested on-chain)
- What result (`raw_response`)
- When (`utc_timestamp`)
- Cryptographic proof (`signature`)

See `tools/verification_envelope.py` for the signing template.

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

API contract complete. Core modules (`chain_service`, `chain_submit`) are the next implementation phase.

## Related

- [OSOVM](https://github.com/cryptonomicsed-byte/OSOVM) — VeilSim execution engine
- [BIPỌ̀N39](https://github.com/cryptonomicsed-byte/BIPON39) — Identity + Ed25519 keys
- [AIO](https://github.com/cryptonomicsed-byte/AIO) — Work economy, escrow, staking/slashing

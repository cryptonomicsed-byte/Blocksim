# R-Blocksim-01

Core-language migration plan for Blocksim, plus the one code change this row already names.

Checked against Eco Control Center main `453ee7b8` and GitHub main `03a587a`. This pull request does not tick the checklist row.

## Where things sit

| Work | Power | Today | This pull request | Later, after review |
|---|---|---|---|---|
| Stake and rewards | Ṣàngó Move | Python, SQLite | Unchanged | Move package. Python stays the HTTP shell |
| Attestation check | Èṣù Rust | Any non-empty `osovm_proof` string passed | Rust Ed25519 verify, fail closed | Stays Rust |
| API and local audit log | Ògún Python | FastAPI | Calls the Rust gate | Stays Python |
| Receipt schema | Not chosen | Blocksim's own SHA-256 shapes | Untouched | R-Blocksim-02 |

## Rules this follows

- Blocksim records a checked attestation. It does not mint Àṣẹ. Minting stays with OSOVM (`TOC_MINT`, opcode `0x54`).
- The Rust gate only checks a signature. Stake, slash, and rewards do not move into Rust.
- No payment, no chain write, and no merge in this change.
- R-Blocksim-02 stays open. This plan does not pick CanonicalReceipt or ActionReceipt.

## What the check does now

`POST /api/chain/receipt/submit` used to treat any non-empty `osovm_proof` string as proof. That string check is gone.

`osovm_proof` must be a JSON string with the two fields already named in `tools/verification_envelope.py`:

```json
{"executor_pubkey":"<64 hex chars>","signature":"<128 hex chars>"}
```

The server, not the caller, builds the signed message from the attestation fields:

```text
blocksim-attest-v1
agent_id=<agent id>
gpu_seconds=<six decimal places>
zangbeto_anchor=<anchor, or empty>
```

`verify-gate` (`blocksim-verify`) checks that Ed25519 signature. If the binary is missing, the signature is wrong, `gpu_seconds` is not above zero, or `ZANGBETO_URL` is set and the anchor is empty, the receipt is refused. A bare string such as `"proof-abc"` is refused.

This message is the attestation binding only. It is not the receipt schema from row 02.

## Still open, and not done here

1. Move stake and rewards into Ṣàngó Move after this plan is approved. Until then, `/api/chain/stake` still lets a caller add any positive amount, `submit_log` still auto-stakes, and `deploy_firmware` still does not check `deployer_key`.
2. Bino names the receipt type for R-Blocksim-02: CanonicalReceipt or ActionReceipt, and the schema path.
3. The compose file still builds a `frontend` folder that is not in the repo. Compiled `.pyc` files are still in git history on main.

## Tests

- `cargo test --manifest-path verify-gate/Cargo.toml --locked`
- `pytest -q` (the attestation tests call the built `blocksim-verify` binary)

## License

The repo has no `LICENSE` file. The new gate is BSD-3-Clause, the same license as `ed25519-dalek`, which is the only new dependency.

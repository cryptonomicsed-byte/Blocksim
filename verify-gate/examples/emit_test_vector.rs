//! Print one attestation test vector signed by the RFC 8032 TEST 1 seed.
//! That seed is a published test vector, not a Blocksim operator key.

use ed25519_dalek::{Signer, SigningKey};

fn decode_hex(input: &str) -> Vec<u8> {
    (0..input.len())
        .step_by(2)
        .map(|index| u8::from_str_radix(&input[index..index + 2], 16).unwrap())
        .collect()
}

fn main() {
    let seed = decode_hex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60");
    let seed: [u8; 32] = seed.as_slice().try_into().unwrap();
    let signing_key = SigningKey::from_bytes(&seed);
    let message = "blocksim-attest-v1\nagent_id=agent-test\ngpu_seconds=3600.000000\nzangbeto_anchor=\n";
    let signature = signing_key.sign(message.as_bytes());
    let public_key = signing_key.verifying_key().to_bytes();
    let body = serde_json::json!({
        "note": "RFC 8032 TEST 1 seed. Not a production key.",
        "agent_id": "agent-test",
        "gpu_seconds": 3600.0,
        "zangbeto_anchor": "",
        "message_utf8": message,
        "public_key_hex": hex_encode(&public_key),
        "signature_hex": hex_encode(&signature.to_bytes()),
    });
    println!("{body}");
}

fn hex_encode(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

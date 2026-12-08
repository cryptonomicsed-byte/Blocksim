//! One-shot Ed25519 check.
//!
//! Stdin: {"public_key_hex","signature_hex","message_utf8"}
//! Stdout: {"ok":true} or {"ok":false,"reason":"..."}
//! Exit 0 when the signature verifies, 1 when it does not, 2 when the input is unusable.

use blocksim_verify::{decode_hex, verify, VerifyError, PUBLIC_KEY_LEN, SIGNATURE_LEN};
use std::io::Read;
use std::process::ExitCode;

fn main() -> ExitCode {
    let mut input = String::new();
    if std::io::stdin().read_to_string(&mut input).is_err() {
        return reject(2, "bad_json");
    }
    let value: serde_json::Value = match serde_json::from_str(&input) {
        Ok(value) => value,
        Err(_) => return reject(2, "bad_json"),
    };
    let Some(public_key_hex) = value.get("public_key_hex").and_then(|v| v.as_str()) else {
        return reject(2, "missing_field");
    };
    let Some(signature_hex) = value.get("signature_hex").and_then(|v| v.as_str()) else {
        return reject(2, "missing_field");
    };
    let Some(message) = value.get("message_utf8").and_then(|v| v.as_str()) else {
        return reject(2, "missing_field");
    };

    let public_key = match decode_hex(public_key_hex) {
        Ok(bytes) if bytes.len() == PUBLIC_KEY_LEN => bytes,
        _ => return reject(2, "bad_public_key"),
    };
    let signature = match decode_hex(signature_hex) {
        Ok(bytes) if bytes.len() == SIGNATURE_LEN => bytes,
        _ => return reject(2, "bad_signature"),
    };

    match verify(&public_key, &signature, message.as_bytes()) {
        Ok(()) => {
            println!(r#"{{"ok":true}}"#);
            ExitCode::SUCCESS
        }
        Err(VerifyError::BadPublicKey) => reject(2, "bad_public_key"),
        Err(VerifyError::BadSignature) => reject(2, "bad_signature"),
        Err(VerifyError::VerifyFailed) => reject(1, "verify_failed"),
    }
}

fn reject(code: u8, reason: &str) -> ExitCode {
    println!(
        "{}",
        serde_json::json!({ "ok": false, "reason": reason })
    );
    ExitCode::from(code)
}

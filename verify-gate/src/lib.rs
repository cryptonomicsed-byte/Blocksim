//! Ed25519 verify only. This crate does not stake, mint, or choose a receipt schema.

use ed25519_dalek::{Signature, Verifier, VerifyingKey};

pub const PUBLIC_KEY_LEN: usize = 32;
pub const SIGNATURE_LEN: usize = 64;

#[derive(Debug, PartialEq, Eq)]
pub enum VerifyError {
    BadPublicKey,
    BadSignature,
    VerifyFailed,
}

pub fn verify(public_key: &[u8], signature: &[u8], message: &[u8]) -> Result<(), VerifyError> {
    let key_bytes: &[u8; PUBLIC_KEY_LEN] = public_key
        .try_into()
        .map_err(|_| VerifyError::BadPublicKey)?;
    let verifying_key =
        VerifyingKey::from_bytes(key_bytes).map_err(|_| VerifyError::BadPublicKey)?;
    let signature = Signature::from_slice(signature).map_err(|_| VerifyError::BadSignature)?;
    verifying_key
        .verify(message, &signature)
        .map_err(|_| VerifyError::VerifyFailed)
}

pub fn decode_hex(input: &str) -> Result<Vec<u8>, ()> {
    let hex = input.strip_prefix("0x").unwrap_or(input);
    if hex.is_empty() || hex.len() % 2 != 0 {
        return Err(());
    }
    (0..hex.len())
        .step_by(2)
        .map(|index| u8::from_str_radix(&hex[index..index + 2], 16).map_err(|_| ()))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use ed25519_dalek::SigningKey;

    /// RFC 8032 §7.1 TEST 1. Public test vector, not a live key.
    const RFC8032_SEED: &str =
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60";
    const RFC8032_PUBLIC: &str =
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a";
    const RFC8032_SIGNATURE: &str =
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b";

    fn rfc_key() -> SigningKey {
        let seed = decode_hex(RFC8032_SEED).unwrap();
        let seed: [u8; 32] = seed.as_slice().try_into().unwrap();
        SigningKey::from_bytes(&seed)
    }

    #[test]
    fn rfc8032_test1_empty_message() {
        let public_key = decode_hex(RFC8032_PUBLIC).unwrap();
        let signature = decode_hex(RFC8032_SIGNATURE).unwrap();
        assert_eq!(verify(&public_key, &signature, b""), Ok(()));
        assert_eq!(
            rfc_key().verifying_key().to_bytes().as_slice(),
            public_key.as_slice()
        );
    }

    #[test]
    fn rejects_a_flipped_signature_bit() {
        let public_key = decode_hex(RFC8032_PUBLIC).unwrap();
        let mut signature = decode_hex(RFC8032_SIGNATURE).unwrap();
        signature[0] ^= 0x01;
        assert_eq!(
            verify(&public_key, &signature, b""),
            Err(VerifyError::VerifyFailed)
        );
    }

    #[test]
    fn rejects_truncated_key() {
        assert_eq!(
            verify(&[0u8; 31], &[0u8; 64], b"blocksim"),
            Err(VerifyError::BadPublicKey)
        );
    }

    #[test]
    fn attestation_vector_verifies() {
        let raw = include_str!("../../tests/vectors/attest-v1.json");
        let value: serde_json::Value = serde_json::from_str(raw).unwrap();
        let public_key = decode_hex(value["public_key_hex"].as_str().unwrap()).unwrap();
        let signature = decode_hex(value["signature_hex"].as_str().unwrap()).unwrap();
        let message = value["message_utf8"].as_str().unwrap();
        assert_eq!(verify(&public_key, &signature, message.as_bytes()), Ok(()));
        let mut flipped = signature.clone();
        flipped[0] ^= 0x01;
        assert_eq!(
            verify(&public_key, &flipped, message.as_bytes()),
            Err(VerifyError::VerifyFailed)
        );
    }
}

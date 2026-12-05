//! The per-launch API token (Spec 126.14).
//!
//! The shell makes one random token each launch, gives it to the backend it spawns as
//! `CELLXPLORER_API_TOKEN` and to its own window through the `backend_api_token` command. The
//! backend refuses `/api` requests without it, so a program on the same computer (or an AI client
//! with a shell) cannot use the window's routes: approvals, settings and the library API.

/// 32 random bytes as 64 lowercase hex characters.
pub(crate) fn generate() -> Result<String, String> {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).map_err(|error| format!("The operating system gave no random bytes: {error}"))?;
    Ok(hex(&bytes))
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

pub(crate) struct BackendToken(pub(crate) String);

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_token_is_64_hex_characters() {
        let token = generate().expect("random bytes");
        assert_eq!(token.len(), 64);
        assert!(token.chars().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase()));
    }

    #[test]
    fn every_launch_gets_a_different_token() {
        let tokens: std::collections::HashSet<String> = (0..16).map(|_| generate().expect("random bytes")).collect();
        assert_eq!(tokens.len(), 16);
    }

    #[test]
    fn hex_is_lowercase_and_zero_padded() {
        assert_eq!(hex(&[0, 15, 16, 255]), "000f10ff");
    }
}

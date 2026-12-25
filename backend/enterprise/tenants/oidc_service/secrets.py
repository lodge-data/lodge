"""OIDC client-secret encryption helpers."""

from backend.core.connectors.security.crypto import decrypt_string, encrypt_string

encrypt_client_secret = encrypt_string
decrypt_client_secret = decrypt_string

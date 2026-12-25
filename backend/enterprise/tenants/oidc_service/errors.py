"""Tenant OIDC rollback exceptions."""


class RevisionNotFoundError(Exception):
    """Revision id missing or not bound to the requested tenant."""


class RevisionDecryptError(Exception):
    """Revision snapshot ciphertext cannot be decrypted with the current key."""

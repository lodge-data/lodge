"""Domain proofs that AI-agent directories fetch to confirm who owns this deployment.

Each value comes from the directory when the listing is made and is public by
design: the directory reads it from a ``/.well-known/`` URL. An empty value
serves 404, so a deployment that is not listed anywhere answers nothing.
"""

from pydantic import BaseModel, field_validator

_MAX_PROOF_LENGTH = 4096  # the MCP registry refuses a longer proof document


class DirectoryListingSettings(BaseModel):
    # The official MCP registry's HTTP namespace proof, the whole record:
    # ``v=MCPv1; k=ed25519; p=<base64 public key>``.
    mcp_registry_auth_proof: str = ""
    # The token the OpenAI developer platform shows for domain verification.
    openai_apps_challenge: str = ""
    # The ``glama_claim_...`` value Glama issues to claim this server.
    glama_claim: str = ""

    @field_validator("mcp_registry_auth_proof", "openai_apps_challenge", "glama_claim")
    @classmethod
    def _validate_proof(cls, value: str) -> str:
        value = value.strip()
        if len(value) > _MAX_PROOF_LENGTH or any(ch in value for ch in "\r\n"):
            raise ValueError("a directory proof must be one line of at most 4096 characters")
        return value


__all__ = ["DirectoryListingSettings"]

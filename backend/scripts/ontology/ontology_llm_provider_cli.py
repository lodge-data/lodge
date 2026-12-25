"""Shared provider selection for ontology LLM CLIs.

Every bulk-LLM CLI (extraction, adjudication, gold bootstrap) accepts
the same provider surface: ``chatgpt-codex`` reuses the local Codex CLI
login; ``openai-compatible`` reaches any OpenAI-style endpoint, which
covers OpenAI, gateways, and vLLM-served in-house models.
"""

from __future__ import annotations

import argparse
import os
from types import SimpleNamespace
from typing import Any

from backend.core.llm.client import make_sync_chat_client


def add_provider_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--provider",
        choices=("chatgpt-codex", "openai-compatible"),
        required=True,
    )
    parser.add_argument("--model", required=True)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--timeout", type=float, default=300.0)


def make_chat_client(args: argparse.Namespace) -> Any:
    if args.provider == "chatgpt-codex":
        agent = SimpleNamespace(provider="chatgpt_codex", api_key=None, base_url=None)
        return make_sync_chat_client(agent, timeout=args.timeout)
    api_key = os.environ.get(args.api_key_env, "")
    if not api_key:
        raise SystemExit(
            f"--provider openai-compatible needs the {args.api_key_env} env var"
        )
    agent = SimpleNamespace(provider=None, api_key=api_key, base_url=args.base_url)
    return make_sync_chat_client(agent, timeout=args.timeout)


__all__ = ["add_provider_args", "make_chat_client"]

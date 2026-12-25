"""Exact operator prompts for the frontier automation acceptance suite."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AutomationAcceptancePrompt:
    prompt_id: str
    text: str
    requires_market_stream: bool
    requires_stream_analytics: bool
    project_event_driven: bool = False


EXACT_AUTOMATION_ACCEPTANCE_PROMPTS: tuple[AutomationAcceptancePrompt, ...] = (
    AutomationAcceptancePrompt(
        prompt_id="live_btc_sol_pltr_hype_monitor",
        text=(
            "Set up a live monitor for BTC, SOL, PLTR, and HYPE that keeps a running "
            "price table, flags sharp moves, and shows me the latest anomalies in a "
            "separate review table."
        ),
        requires_market_stream=True,
        requires_stream_analytics=True,
    ),
    AutomationAcceptancePrompt(
        prompt_id="public_equity_market_pulse",
        text=(
            "Build me a live market pulse for PLTR, HIMS, PFE, MRK, and AMGN, "
            "then alert me when price movement looks unusual compared with "
            "recent volatility."
        ),
        requires_market_stream=True,
        requires_stream_analytics=True,
    ),
    AutomationAcceptancePrompt(
        prompt_id="live_crypto_dashboard_ready_table",
        text=(
            "Create a pipeline that watches live crypto prices and keeps an updated "
            "dashboard-ready table with current price, percent move, volatility, stale "
            "feed warnings, and source health."
        ),
        requires_market_stream=True,
        requires_stream_analytics=True,
    ),
    AutomationAcceptancePrompt(
        prompt_id="coinbase_btc_sol_volatility",
        text=(
            "Make a workflow that listens to Coinbase market data for Bitcoin and "
            "Solana, normalizes the stream, calculates one-minute rolling volatility, "
            "and writes only the clean analytics outputs."
        ),
        requires_market_stream=True,
        requires_stream_analytics=True,
    ),
    AutomationAcceptancePrompt(
        prompt_id="public_equity_risk_feed",
        text=(
            "I want a live risk feed for PLTR, HIMS, PFE, MRK, and AMGN. Pull "
            "real market data, compute momentum and drawdown signals, and give "
            "me a concise table of what changed most recently."
        ),
        requires_market_stream=True,
        requires_stream_analytics=True,
    ),
    AutomationAcceptancePrompt(
        prompt_id="durable_btc_sol_price_pipeline",
        text=(
            "Build a durable live price pipeline for BTC and SOL. It should survive "
            "repeated runs, avoid duplicate materializations, and let me inspect the "
            "raw feed, normalized output, and analytics output."
        ),
        requires_market_stream=True,
        requires_stream_analytics=True,
    ),
    AutomationAcceptancePrompt(
        prompt_id="crypto_vs_pltr_divergence",
        text=(
            "Create a workflow that compares live crypto movement against PLTR’s latest "
            "market data and tells me when the assets diverge meaningfully."
        ),
        requires_market_stream=True,
        requires_stream_analytics=True,
    ),
    AutomationAcceptancePrompt(
        prompt_id="draft_btc_sol_hype_monitor",
        text=(
            "Set up a live monitor for BTC, SOL, and HYPE. I want the agent to run it "
            "in draft mode first, inspect the outputs, fix any broken settings, and "
            "only then leave it ready for approval."
        ),
        requires_market_stream=True,
        requires_stream_analytics=False,
    ),
    AutomationAcceptancePrompt(
        prompt_id="live_tick_spreadsheet_table",
        text=(
            "Build a pipeline that turns live tick data into a clean "
            "spreadsheet-style table I can open here, with no truncated preview rows "
            "and clear source timestamps."
        ),
        requires_market_stream=True,
        requires_stream_analytics=False,
    ),
    AutomationAcceptancePrompt(
        prompt_id="volatile_asset_surveillance",
        text=(
            "Create a market surveillance workflow for volatile assets. It should "
            "detect stale feeds, missing symbols, duplicate rows, sudden jumps, and "
            "unusually quiet periods."
        ),
        requires_market_stream=True,
        requires_stream_analytics=True,
    ),
    AutomationAcceptancePrompt(
        prompt_id="equity_competitor_watchlist_daily_brief",
        text=(
            "Make a live competitor watchlist for PLTR, HIMS, PFE, MRK, and AMGN "
            "that tracks market movement, recent documents in this project, and "
            "any related entities in the graph, then produces a ranked daily brief."
        ),
        requires_market_stream=True,
        requires_stream_analytics=True,
    ),
    AutomationAcceptancePrompt(
        prompt_id="project_evidence_to_ticker_monitoring",
        text=(
            "Build a workflow that starts from the project evidence and finds which "
            "companies, filings, source documents, and market tickers like PLTR, "
            "HIMS, PFE, MRK, and AMGN are connected, then creates a monitoring "
            "table for the most important ones."
        ),
        requires_market_stream=True,
        requires_stream_analytics=False,
    ),
    AutomationAcceptancePrompt(
        prompt_id="project_operations_monitor",
        text=(
            "Build a live operations monitor for this project: recent connector runs, "
            "failed pipeline nodes, stale pipelines, missing outputs, and anything "
            "that needs operator review."
        ),
        requires_market_stream=False,
        requires_stream_analytics=True,
        project_event_driven=True,
    ),
)


EXACT_AUTOMATION_PROMPTS: tuple[str, ...] = tuple(
    item.text for item in EXACT_AUTOMATION_ACCEPTANCE_PROMPTS
)


__all__ = [
    "AutomationAcceptancePrompt",
    "EXACT_AUTOMATION_ACCEPTANCE_PROMPTS",
    "EXACT_AUTOMATION_PROMPTS",
]

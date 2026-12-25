"""Meta Marketing API client for reading and managing ad accounts."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from datetime import date, timedelta
from typing import Any

from backend.core.connectors.providers.rest_api import (
    ProviderApi,
    ProviderClient,
    TokenReader,
)

# Meta retires each Marketing API version about a year after its release.
GRAPH_API_VERSION = "v27.0"
DEFAULT_INSIGHTS_LOOKBACK_DAYS = 30
MAX_INSIGHTS_LOOKBACK_DAYS = 365
PAGE_SIZE = 100
MAX_PAGES = 200

_AD_ACCOUNT_RE = re.compile(r"^(?:act_)?([0-9]{1,32})\Z")
_NUMERIC_ID_RE = re.compile(r"^[0-9]{1,32}\Z")


def normalize_ad_account_id(value: Any) -> str:
    """Validate and normalize a Meta Ad Account ID to ``act_<digits>``."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("ad_account_id must be a Meta Ad Account ID (e.g. act_123456789).")
    match = _AD_ACCOUNT_RE.fullmatch(str(value).strip())
    if not match:
        raise ValueError("ad_account_id must be digits with an optional 'act_' prefix.")
    return f"act_{match.group(1)}"


def validate_meta_id(value: Any, field: str) -> str:
    """Validate a Meta object ID (campaign, ad set, ad, or creative)."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{field} must be a Meta numeric ID.")
    text = str(value).strip()
    if not _NUMERIC_ID_RE.fullmatch(text):
        raise ValueError(f"{field} must be a Meta numeric ID.")
    return text


def _error_detail(body: Any) -> str:
    if not isinstance(body, dict):
        return ""
    err = body.get("error")
    if isinstance(err, dict):
        parts = []
        if err.get("message"):
            parts.append(str(err["message"]))
        if err.get("error_user_msg"):
            parts.append(str(err["error_user_msg"]))
        if err.get("code") is not None:
            parts.append(f"code={err['code']}")
        return "; ".join(parts)
    if err:
        return str(err)
    return ""


def _body_request_id(body: Any) -> str | None:
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        trace = body["error"].get("fbtrace_id")
        return str(trace) if trace else None
    return None


META_ADS = ProviderApi(
    connector_type="meta_ads",
    display_name="Meta Ads",
    origin="https://graph.facebook.com",
    request_id_headers=("x-fb-trace-id", "x-fb-rev"),
    error_detail=_error_detail,
    body_request_id=_body_request_id,
)

CAMPAIGN_FIELDS = (
    "id,name,status,effective_status,objective,buying_type,"
    "daily_budget,lifetime_budget,budget_remaining,start_time,stop_time,"
    "created_time,updated_time"
)
AD_SET_FIELDS = (
    "id,name,campaign_id,status,effective_status,daily_budget,lifetime_budget,"
    "budget_remaining,bid_amount,bid_strategy,billing_event,optimization_goal,"
    "targeting,start_time,end_time,created_time,updated_time"
)
AD_FIELDS = (
    "id,name,campaign_id,adset_id,status,effective_status,"
    "creative{id,name,title,body,object_story_id},tracking_specs,"
    "created_time,updated_time"
)
INSIGHTS_FIELDS = (
    "date_start,date_stop,campaign_id,campaign_name,adset_id,adset_name,"
    "ad_id,ad_name,impressions,reach,frequency,clicks,unique_clicks,ctr,"
    "cpc,cpm,spend,actions,action_values,purchase_roas"
)

OBJECTS: dict[str, tuple[str, str]] = {
    "campaigns": ("Campaigns", "campaigns"),
    "ad_sets": ("Ad Sets", "adsets"),
    "ads": ("Ads", "ads"),
    "daily_insights": ("Daily Insights", "insights"),
}
DEFAULT_OBJECTS = ["campaigns", "ad_sets", "ads", "daily_insights"]

_PURCHASE_ACTIONS = ("omni_purchase", "purchase", "offsite_conversion.fb_pixel_purchase")
_ATC_ACTIONS = ("omni_add_to_cart", "add_to_cart", "offsite_conversion.fb_pixel_add_to_cart")
_CHECKOUT_ACTIONS = (
    "omni_initiated_checkout",
    "initiate_checkout",
    "offsite_conversion.fb_pixel_initiate_checkout",
)


def _float_or_none(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _pick_action_metric(items: Any, action_types: tuple[str, ...]) -> float:
    if not isinstance(items, list):
        return 0.0
    by_type: dict[str, float] = {}
    for entry in items:
        if isinstance(entry, dict) and entry.get("action_type"):
            val = _float_or_none(entry.get("value"))
            if val is not None:
                by_type[str(entry["action_type"])] = val
    for action_type in action_types:
        if action_type in by_type:
            return by_type[action_type]
    return 0.0


def _flatten_insight(row: dict[str, Any]) -> dict[str, Any]:
    """Attach deterministic ID and flat conversion columns alongside raw arrays."""
    ad_id = str(row.get("ad_id") or row.get("adset_id") or row.get("campaign_id") or "account")
    date_start = str(row.get("date_start") or "")
    spend = _float_or_none(row.get("spend")) or 0.0
    purchases = _pick_action_metric(row.get("actions"), _PURCHASE_ACTIONS)
    purchase_value = _pick_action_metric(row.get("action_values"), _PURCHASE_ACTIONS)
    add_to_cart = _pick_action_metric(row.get("actions"), _ATC_ACTIONS)
    initiate_checkout = _pick_action_metric(row.get("actions"), _CHECKOUT_ACTIONS)
    roas = _pick_action_metric(row.get("purchase_roas"), _PURCHASE_ACTIONS)
    if roas == 0.0 and spend > 0 and purchase_value > 0:
        roas = round(purchase_value / spend, 4)
    return {
        **row,
        "id": f"{ad_id}:{date_start}",
        "spend": spend,
        "impressions": int(float(row.get("impressions") or 0)),
        "clicks": int(float(row.get("clicks") or 0)),
        "ctr": _float_or_none(row.get("ctr")),
        "cpc": _float_or_none(row.get("cpc")),
        "cpm": _float_or_none(row.get("cpm")),
        "purchases": purchases,
        "purchase_value": purchase_value,
        "add_to_cart": add_to_cart,
        "initiate_checkout": initiate_checkout,
        "roas": roas,
    }


class MetaAdsClient(ProviderClient):
    """Meta Marketing API client scoped to one ad account."""

    def __init__(
        self,
        api: ProviderApi,
        token: TokenReader,
        *,
        ad_account_id: str,
        insights_lookback_days: int = DEFAULT_INSIGHTS_LOOKBACK_DAYS,
        **kwargs: Any,
    ) -> None:
        super().__init__(api, token, **kwargs)
        self.ad_account_id = normalize_ad_account_id(ad_account_id)
        self.insights_lookback_days = insights_lookback_days

    def account_info(self) -> dict[str, Any]:
        data = self.read(
            "GET",
            f"/{GRAPH_API_VERSION}/{self.ad_account_id}",
            params={"fields": "id,name,account_status,currency,timezone_name"},
        )
        if not isinstance(data, dict) or not data.get("id"):
            raise META_ADS.fail("Meta Ads did not identify the ad account.", response=data)
        return data

    def get_object(self, object_id: str, *, fields: str) -> dict[str, Any]:
        safe_id = validate_meta_id(object_id, "id")
        data = self.read("GET", f"/{GRAPH_API_VERSION}/{safe_id}", params={"fields": fields})
        if not isinstance(data, dict) or not data.get("id"):
            raise META_ADS.fail("Meta Ads returned a malformed object.", response=data)
        return data

    def _stream_params(self, object_type: str) -> tuple[str, dict[str, Any]]:
        edge = OBJECTS[object_type][1]
        path = f"/{GRAPH_API_VERSION}/{self.ad_account_id}/{edge}"
        if object_type == "campaigns":
            return path, {"fields": CAMPAIGN_FIELDS, "limit": PAGE_SIZE}
        if object_type == "ad_sets":
            return path, {"fields": AD_SET_FIELDS, "limit": PAGE_SIZE}
        if object_type == "ads":
            return path, {"fields": AD_FIELDS, "limit": PAGE_SIZE}
        if object_type == "daily_insights":
            today = date.today()
            since = today - timedelta(days=max(self.insights_lookback_days - 1, 0))
            return path, {
                "fields": INSIGHTS_FIELDS,
                "level": "ad",
                "time_increment": 1,
                "time_range": json.dumps({"since": since.isoformat(), "until": today.isoformat()}),
                "limit": PAGE_SIZE,
            }
        raise ValueError(f"Unsupported Meta Ads stream: {object_type}")

    async def pages(self, object_type: str) -> AsyncIterator[list[dict[str, Any]]]:
        path, base_params = self._stream_params(object_type)
        after: str | None = None
        seen_cursors: set[str] = set()
        for _ in range(MAX_PAGES):
            params = dict(base_params)
            if after is not None:
                params["after"] = after
            body = await asyncio.to_thread(self.read, "GET", path, params=params)
            if not isinstance(body, dict) or not isinstance(body.get("data"), list):
                raise META_ADS.fail(
                    f"Meta Ads returned malformed {object_type} data.", response=body
                )
            rows = [
                _flatten_insight(item) if object_type == "daily_insights" else item
                for item in body["data"]
                if isinstance(item, dict)
            ]
            if rows:
                yield rows
            paging = body.get("paging")
            cursors = paging.get("cursors") if isinstance(paging, dict) else None
            next_after = cursors.get("after") if isinstance(cursors, dict) else None
            has_next = isinstance(paging, dict) and bool(paging.get("next"))
            if not has_next or not isinstance(next_after, str) or not next_after:
                return
            if next_after in seen_cursors:
                raise META_ADS.fail("Meta Ads repeated a pagination cursor; sync aborted.")
            seen_cursors.add(next_after)
            after = next_after
        raise META_ADS.fail(f"Meta Ads exceeded {MAX_PAGES} pages for {object_type}.")

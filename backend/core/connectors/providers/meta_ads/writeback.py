"""Meta Ads campaigns, ad sets, ads, and ad creatives as a registered writer.

Every write enforces strict numeric ID validation, positive integer budgets in
minor currency units (cents), and safe default ``PAUSED`` status on create so
no campaign or ad starts spending automatically before human review.
"""

from __future__ import annotations

from typing import Any

from backend.core.connectors.providers.meta_ads.client import (
    GRAPH_API_VERSION,
    META_ADS,
    MetaAdsClient,
    normalize_ad_account_id,
)
from backend.core.connectors.providers.meta_ads.schema import (
    META_ADS_RECORD_TYPES,
    budget,
    meta_id,
    nonempty_text,
    parse_json_or_obj,
    status_value,
    validate_meta_record,
)
from backend.core.connectors.providers.rest_api import (
    ProviderApiError,
    refuse,
    require_version,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    record_digest,
    register_writer,
    write_action,
)
from backend.core.connectors.writers.connection import write_connection


def _write_error(exc: ProviderApiError) -> ConnectorWriteError:
    err = exc.write_error()
    err.provider_details["definitely_not_sent"] = bool(
        exc.status_code is not None and 400 <= exc.status_code < 500 and exc.status_code != 408
    )
    return err


def _build_client(context: WriteContext, action: str) -> MetaAdsClient:
    conn = write_connection(context, "meta_ads", action)
    try:
        account_id = normalize_ad_account_id(conn.config.get("ad_account_id"))
    except ValueError as exc:
        raise refuse(str(exc)) from exc
    token = conn.secrets.get("access_token")
    if not isinstance(token, str) or not token.strip():
        raise ConnectorWriteError(
            "Reconnect Meta Ads: the connection has no access token.",
            status_code=401,
            provider_details={"definitely_not_sent": True},
        )
    return MetaAdsClient(
        META_ADS,
        lambda _action: token.strip(),
        ad_account_id=account_id,
        connector_id=context.connector_id,
        project_id=context.project_id,
        tenant_id=context.tenant_id,
        session_factory=context.session_factory,
    )


def _confirmed_id(data: Any, what: str, *, status: str | None = None) -> dict[str, Any]:
    if not isinstance(data, dict) or data.get("id") in (None, ""):
        raise ConnectorWriteError(f"Meta Ads did not confirm the {what} id.", response=data)
    result: dict[str, Any] = {"id": str(data["id"])}
    if status is not None:
        result["status"] = status
    return result


def _targeting_as_approved(value: Any) -> dict[str, Any]:
    """Keep Meta from widening a new ad set beyond the audience that was approved.

    Meta turns Advantage+ audience on for a new ad set that does not say otherwise.
    """
    targeting = dict(parse_json_or_obj(value, "targeting", dict))
    automation = dict(targeting.get("targeting_automation") or {})
    automation.setdefault("advantage_audience", 0)
    targeting["targeting_automation"] = automation
    return targeting


class MetaAdsWriter:
    connector_type = "meta_ads"
    requires_dispatch_fence = True
    record_types = META_ADS_RECORD_TYPES

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        validate_meta_record(record_type, operation, record)

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str,
    ) -> str:
        if operation == "create":
            return target_key
        object_id = str(record.get("id") or target_key)
        return (
            f"meta_ads:{record_type}:{operation}:{object_id}:{record_digest(record)}:{request_key}"
        )

    def account_identity(self, context: WriteContext) -> str:
        conn = write_connection(context, "meta_ads", "read")
        try:
            account_id = normalize_ad_account_id(conn.config.get("ad_account_id"))
        except ValueError as exc:
            raise refuse(str(exc)) from exc
        return f"meta_ads:{account_id}"

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        del request_id
        action = write_action("meta_ads", record_type, operation)
        client = _build_client(context, action)
        try:
            if record_type == "Campaign":
                return self._write_campaign(client, context, action, operation, record)
            if record_type == "AdSet":
                return self._write_ad_set(client, context, action, operation, record)
            if record_type == "Ad":
                return self._write_ad(client, context, action, operation, record)
            if record_type == "AdCreative":
                return self._write_creative(client, context, action, record)
            raise refuse(f"Meta Ads does not support record type {record_type}.")
        except ProviderApiError as exc:
            raise _write_error(exc) from exc
        finally:
            client.close()

    @staticmethod
    def _write_campaign(
        client: MetaAdsClient,
        context: WriteContext,
        action: str,
        operation: str,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        if operation == "create":
            payload: dict[str, Any] = {
                "name": nonempty_text(record, "name", required=True),
                "objective": nonempty_text(record, "objective", required=True),
                "status": status_value(record.get("status"), default="PAUSED"),
                "special_ad_categories": (
                    parse_json_or_obj(
                        record["special_ad_categories"], "special_ad_categories", list
                    )
                    if record.get("special_ad_categories") is not None
                    else []
                ),
            }
            for field in ("daily_budget", "lifetime_budget"):
                if record.get(field) is not None:
                    payload[field] = budget(record[field], field)
            if "daily_budget" not in payload and "lifetime_budget" not in payload:
                # Meta requires this choice when the budgets are on the ad sets.
                # False keeps each ad set to the budget that was approved.
                payload["is_adset_budget_sharing_enabled"] = False
            if record.get("bid_strategy") is not None:
                payload["bid_strategy"] = nonempty_text(record, "bid_strategy", required=True)
            data = client.write(
                "POST",
                f"/{GRAPH_API_VERSION}/{client.ad_account_id}/campaigns",
                action=action,
                before_write=context.before_write,
                body=payload,
            )
            return _confirmed_id(data, "campaign", status=payload["status"])
        object_id = meta_id(record["id"], "id")
        if record.get("updated_time"):
            current = client.get_object(
                object_id, fields="id,name,status,daily_budget,updated_time"
            )
            require_version(META_ADS, current, str(record["updated_time"]), "updated_time")
        payload = {}
        if "name" in record:
            payload["name"] = nonempty_text(record, "name", required=True)
        if "status" in record:
            payload["status"] = status_value(record["status"])
        for field in ("daily_budget", "lifetime_budget"):
            if record.get(field) is not None:
                payload[field] = budget(record[field], field)
        if record.get("bid_strategy") is not None:
            payload["bid_strategy"] = nonempty_text(record, "bid_strategy", required=True)
        client.write(
            "POST",
            f"/{GRAPH_API_VERSION}/{object_id}",
            action=action,
            before_write=context.before_write,
            body=payload,
        )
        return {"id": object_id, "status": payload.get("status") or "UPDATED"}

    @staticmethod
    def _write_ad_set(
        client: MetaAdsClient,
        context: WriteContext,
        action: str,
        operation: str,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        if operation == "create":
            payload: dict[str, Any] = {
                "name": nonempty_text(record, "name", required=True),
                "campaign_id": meta_id(record["campaign_id"], "campaign_id"),
                "optimization_goal": nonempty_text(record, "optimization_goal", required=True),
                "billing_event": nonempty_text(record, "billing_event", required=True),
                "targeting": _targeting_as_approved(record["targeting"]),
                "status": status_value(record.get("status"), default="PAUSED"),
            }
            for field in ("daily_budget", "lifetime_budget", "bid_amount"):
                if record.get(field) is not None:
                    payload[field] = budget(record[field], field)
            for field in ("bid_strategy", "start_time", "end_time"):
                if record.get(field) is not None:
                    payload[field] = nonempty_text(record, field, required=True)
            if record.get("promoted_object") is not None:
                payload["promoted_object"] = parse_json_or_obj(
                    record["promoted_object"], "promoted_object", dict
                )
            data = client.write(
                "POST",
                f"/{GRAPH_API_VERSION}/{client.ad_account_id}/adsets",
                action=action,
                before_write=context.before_write,
                body=payload,
            )
            return _confirmed_id(data, "ad set", status=payload["status"])
        object_id = meta_id(record["id"], "id")
        if record.get("updated_time"):
            current = client.get_object(
                object_id, fields="id,name,status,daily_budget,updated_time"
            )
            require_version(META_ADS, current, str(record["updated_time"]), "updated_time")
        payload = {}
        if "name" in record:
            payload["name"] = nonempty_text(record, "name", required=True)
        if "status" in record:
            payload["status"] = status_value(record["status"])
        for field in ("daily_budget", "lifetime_budget", "bid_amount"):
            if record.get(field) is not None:
                payload[field] = budget(record[field], field)
        for field in ("bid_strategy", "end_time"):
            if record.get(field) is not None:
                payload[field] = nonempty_text(record, field, required=True)
        if "targeting" in record:
            payload["targeting"] = parse_json_or_obj(record["targeting"], "targeting", dict)
        client.write(
            "POST",
            f"/{GRAPH_API_VERSION}/{object_id}",
            action=action,
            before_write=context.before_write,
            body=payload,
        )
        return {"id": object_id, "status": payload.get("status") or "UPDATED"}

    @staticmethod
    def _write_ad(
        client: MetaAdsClient,
        context: WriteContext,
        action: str,
        operation: str,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        if operation == "create":
            payload: dict[str, Any] = {
                "name": nonempty_text(record, "name", required=True),
                "adset_id": meta_id(record["adset_id"], "adset_id"),
                "creative": {"creative_id": meta_id(record["creative_id"], "creative_id")},
                "status": status_value(record.get("status"), default="PAUSED"),
            }
            if record.get("tracking_specs") is not None:
                payload["tracking_specs"] = parse_json_or_obj(
                    record["tracking_specs"], "tracking_specs", list
                )
            data = client.write(
                "POST",
                f"/{GRAPH_API_VERSION}/{client.ad_account_id}/ads",
                action=action,
                before_write=context.before_write,
                body=payload,
            )
            return _confirmed_id(data, "ad", status=payload["status"])
        object_id = meta_id(record["id"], "id")
        if record.get("updated_time"):
            current = client.get_object(object_id, fields="id,name,status,updated_time")
            require_version(META_ADS, current, str(record["updated_time"]), "updated_time")
        payload = {}
        if "name" in record:
            payload["name"] = nonempty_text(record, "name", required=True)
        if "status" in record:
            payload["status"] = status_value(record["status"])
        if "creative_id" in record:
            payload["creative"] = {"creative_id": meta_id(record["creative_id"], "creative_id")}
        client.write(
            "POST",
            f"/{GRAPH_API_VERSION}/{object_id}",
            action=action,
            before_write=context.before_write,
            body=payload,
        )
        return {"id": object_id, "status": payload.get("status") or "UPDATED"}

    @staticmethod
    def _write_creative(
        client: MetaAdsClient,
        context: WriteContext,
        action: str,
        record: dict[str, Any],
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": nonempty_text(record, "name", required=True)}
        if record.get("object_story_id") is not None:
            payload["object_story_id"] = nonempty_text(record, "object_story_id", required=True)
        if record.get("object_story_spec") is not None:
            payload["object_story_spec"] = parse_json_or_obj(
                record["object_story_spec"], "object_story_spec", dict
            )
        data = client.write(
            "POST",
            f"/{GRAPH_API_VERSION}/{client.ad_account_id}/adcreatives",
            action=action,
            before_write=context.before_write,
            body=payload,
        )
        return _confirmed_id(data, "ad creative")


register_writer(MetaAdsWriter())

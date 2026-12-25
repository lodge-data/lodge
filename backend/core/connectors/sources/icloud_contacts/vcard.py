"""vCard parsing and contact row projection for iCloud Contacts."""

from __future__ import annotations

import hashlib
import json
import quopri
import re
from datetime import datetime, timezone
from typing import Any

from backend.core.connectors.sources.icloud_contacts.config import _VCardLine


def _vcard_to_contact_row(
    vcard: str,
    *,
    href: str,
    etag: str | None,
    addressbook_url: str,
) -> dict[str, Any]:
    lines = _parse_vcard_lines(vcard)
    props: dict[str, list[_VCardLine]] = {}
    for line in lines:
        props.setdefault(line.name, []).append(line)

    uid = _first_prop(props, "UID")
    contact_id = uid or hashlib.sha256(href.encode("utf-8")).hexdigest()
    name_parts = _parse_structured_name(_first_raw_prop(props, "N"))
    full_name = _first_prop(props, "FN") or _join_name_parts(name_parts)
    emails = _typed_values(props.get("EMAIL", []))
    phones = _typed_values(props.get("TEL", []))
    urls = _typed_values(props.get("URL", []))
    addresses = _addresses(props.get("ADR", []))
    organization = _organization(_first_raw_prop(props, "ORG"))
    photo_hash = _photo_hash(props.get("PHOTO", []))

    row: dict[str, Any] = {
        "contact_id": contact_id,
        "uid": uid,
        "full_name": full_name,
        "given_name": name_parts["given_name"],
        "family_name": name_parts["family_name"],
        "additional_names": name_parts["additional_names"],
        "name_prefixes": name_parts["prefixes"],
        "name_suffixes": name_parts["suffixes"],
        "nickname": _first_prop(props, "NICKNAME"),
        "organization": organization,
        "job_title": _first_prop(props, "TITLE"),
        "role": _first_prop(props, "ROLE"),
        "primary_email": emails[0]["value"] if emails else None,
        "email_addresses": _format_typed_values(emails),
        "emails_json": _json_text(emails),
        "primary_phone": phones[0]["value"] if phones else None,
        "phone_numbers": _format_typed_values(phones),
        "phones_json": _json_text(phones),
        "primary_address": addresses[0]["formatted"] if addresses else None,
        "addresses": " | ".join(address["formatted"] for address in addresses),
        "addresses_json": _json_text(addresses),
        "urls": _format_typed_values(urls),
        "urls_json": _json_text(urls),
        "birthday": _first_prop(props, "BDAY"),
        "anniversary": _first_prop(props, "ANNIVERSARY"),
        "notes": _first_prop(props, "NOTE"),
        "revision": _first_prop(props, "REV"),
        "source_updated_at": _first_prop(props, "REV"),
        "etag": etag,
        "card_href": href,
        "addressbook_url": addressbook_url,
        "raw_vcard_sha256": hashlib.sha256(vcard.encode("utf-8")).hexdigest(),
        "has_photo": photo_hash is not None,
        "photo_sha256": photo_hash,
        "synced_at": datetime.now(timezone.utc).isoformat(),
    }
    row["_lodge_document_title"] = (
        full_name or row["primary_email"] or f"iCloud contact {contact_id}"
    )
    row["_lodge_document_text"] = _contact_document_text(row)
    return row


def _parse_vcard_lines(vcard: str) -> list[_VCardLine]:
    raw_lines = vcard.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    unfolded: list[str] = []
    for raw_line in raw_lines:
        if not raw_line:
            continue
        if raw_line[0] in {" ", "\t"} and unfolded:
            unfolded[-1] += raw_line[1:]
        else:
            unfolded.append(raw_line)

    parsed: list[_VCardLine] = []
    for raw_line in unfolded:
        if ":" not in raw_line:
            continue
        name_part, value = raw_line.split(":", 1)
        name_tokens = name_part.split(";")
        raw_name = name_tokens[0]
        group = ""
        if "." in raw_name:
            group, raw_name = raw_name.rsplit(".", 1)
        name = raw_name.strip().upper()
        if name in {"BEGIN", "END", "VERSION"}:
            continue
        params = _parse_vcard_params(name_tokens[1:])
        parsed.append(
            _VCardLine(
                group=group,
                name=name,
                params=params,
                value=_decode_vcard_value(value, params),
            )
        )
    return parsed


def _parse_vcard_params(tokens: list[str]) -> dict[str, list[str]]:
    params: dict[str, list[str]] = {}
    for token in tokens:
        if not token:
            continue
        if "=" in token:
            key, raw_value = token.split("=", 1)
        else:
            key, raw_value = "TYPE", token
        values = [
            item.strip().strip('"') for item in raw_value.split(",") if item.strip().strip('"')
        ]
        params.setdefault(key.strip().upper(), []).extend(values)
    return params


def _decode_vcard_value(value: str, params: dict[str, list[str]]) -> str:
    encodings = {item.upper() for item in params.get("ENCODING", [])}
    if "QUOTED-PRINTABLE" in encodings:
        charset = (params.get("CHARSET") or ["utf-8"])[0]
        try:
            value = quopri.decodestring(value).decode(charset, errors="replace")
        except LookupError:
            value = quopri.decodestring(value).decode("utf-8", errors="replace")
    return value.strip()


def _unescape_vcard_text(value: str) -> str:
    result: list[str] = []
    escaped = False
    for char in value:
        if escaped:
            if char in {"n", "N"}:
                result.append("\n")
            else:
                result.append(char)
            escaped = False
            continue
        if char == "\\":
            escaped = True
        else:
            result.append(char)
    if escaped:
        result.append("\\")
    return "".join(result).strip()


def _first_prop(props: dict[str, list[_VCardLine]], name: str) -> str | None:
    values = [line.value.strip() for line in props.get(name, []) if line.value.strip()]
    return _unescape_vcard_text(values[0]) if values else None


def _first_raw_prop(props: dict[str, list[_VCardLine]], name: str) -> str | None:
    values = [line.value.strip() for line in props.get(name, []) if line.value.strip()]
    return values[0] if values else None


def _split_vcard_list(value: str, separator: str) -> list[str]:
    if not value:
        return []
    parts: list[str] = []
    current: list[str] = []
    escaped = False
    for char in value:
        if escaped:
            current.append("\\" + char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == separator:
            parts.append(_unescape_vcard_text("".join(current)))
            current = []
        else:
            current.append(char)
    if escaped:
        current.append("\\")
    parts.append(_unescape_vcard_text("".join(current)))
    return parts


def _parse_structured_name(value: str | None) -> dict[str, str | None]:
    parts = _split_vcard_list(value or "", ";")
    padded = parts + [""] * (5 - len(parts))
    return {
        "family_name": padded[0] or None,
        "given_name": padded[1] or None,
        "additional_names": padded[2] or None,
        "prefixes": padded[3] or None,
        "suffixes": padded[4] or None,
    }


def _join_name_parts(parts: dict[str, str | None]) -> str | None:
    tokens = [
        parts["prefixes"],
        parts["given_name"],
        parts["additional_names"],
        parts["family_name"],
        parts["suffixes"],
    ]
    joined = " ".join(str(token) for token in tokens if token)
    return joined or None


def _organization(value: str | None) -> str | None:
    parts = [part for part in _split_vcard_list(value or "", ";") if part]
    return " / ".join(parts) if parts else None


def _types_for(line: _VCardLine) -> list[str]:
    values: list[str] = []
    for key in ("TYPE", "X-ABLABEL"):
        values.extend(line.params.get(key, []))
    return sorted({value for value in values if value})


def _typed_values(lines: list[_VCardLine]) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    for line in lines:
        if not line.value:
            continue
        values.append({"value": _unescape_vcard_text(line.value), "types": _types_for(line)})
    return values


def _addresses(lines: list[_VCardLine]) -> list[dict[str, Any]]:
    addresses: list[dict[str, Any]] = []
    keys = [
        "po_box",
        "extended",
        "street",
        "city",
        "region",
        "postal_code",
        "country",
    ]
    for line in lines:
        parts = _split_vcard_list(line.value, ";")
        padded = parts + [""] * (len(keys) - len(parts))
        address: dict[str, Any] = {key: padded[idx] or None for idx, key in enumerate(keys)}
        formatted_parts = [
            address["street"],
            address["city"],
            address["region"],
            address["postal_code"],
            address["country"],
        ]
        formatted = ", ".join(str(part) for part in formatted_parts if part)
        if not formatted:
            continue
        address["formatted"] = formatted
        address["types"] = _types_for(line)
        addresses.append(address)
    return addresses


def _format_typed_values(values: list[dict[str, Any]]) -> str | None:
    if not values:
        return None
    labels: list[str] = []
    for item in values:
        value = str(item.get("value") or "")
        types = item.get("types") or []
        if types:
            labels.append(f"{value} ({', '.join(str(t) for t in types)})")
        else:
            labels.append(value)
    return ", ".join(labels)


def _json_text(value: Any) -> str | None:
    if not value:
        return None
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _photo_hash(lines: list[_VCardLine]) -> str | None:
    for line in lines:
        value = re.sub(r"\s+", "", line.value)
        if not value:
            continue
        return hashlib.sha256(value.encode("utf-8")).hexdigest()
    return None


def _contact_document_text(row: dict[str, Any]) -> str:
    lines = [
        ("Name", row.get("full_name")),
        ("Organization", row.get("organization")),
        ("Title", row.get("job_title")),
        ("Email", row.get("email_addresses")),
        ("Phone", row.get("phone_numbers")),
        ("Address", row.get("addresses")),
        ("URLs", row.get("urls")),
        ("Notes", row.get("notes")),
    ]
    return "\n".join(f"{label}: {value}" for label, value in lines if value)


def _contact_preview_subtitle(contact: dict[str, Any]) -> str:
    parts = [
        contact.get("organization"),
        contact.get("job_title"),
        contact.get("primary_email"),
        contact.get("primary_phone"),
    ]
    return " · ".join(str(part) for part in parts if part) or "iCloud contact"

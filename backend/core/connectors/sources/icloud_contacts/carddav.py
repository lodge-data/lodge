"""CardDAV XML request and response helpers for iCloud Contacts."""

from __future__ import annotations

from urllib.parse import urljoin

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from backend.core.connectors.sources.icloud_contacts.config import (
    _CARD_NS,
    _CS_NS,
    _DAV_NS,
    ICloudContactsConfigError,
    _AddressBook,
    _CardDavContact,
    _normalize_https_url,
)

_CURRENT_USER_PRINCIPAL_BODY = """<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:">
  <d:prop>
    <d:current-user-principal />
  </d:prop>
</d:propfind>
"""

_ADDRESSBOOK_HOME_BODY = """<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:" xmlns:card="urn:ietf:params:xml:ns:carddav">
  <d:prop>
    <card:addressbook-home-set />
  </d:prop>
</d:propfind>
"""

_LIST_ADDRESSBOOKS_BODY = """<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:" xmlns:card="urn:ietf:params:xml:ns:carddav">
  <d:prop>
    <d:displayname />
    <d:resourcetype />
    <cs:getctag xmlns:cs="http://calendarserver.org/ns/" />
  </d:prop>
</d:propfind>
"""

_ADDRESSBOOK_QUERY_BODY = """<?xml version="1.0" encoding="utf-8"?>
<card:addressbook-query xmlns:d="DAV:" xmlns:card="urn:ietf:params:xml:ns:carddav">
  <d:prop>
    <d:getetag />
    <card:address-data />
  </d:prop>
</card:addressbook-query>
"""


def _parse_xml(text: str) -> ElementTree.Element:
    upper = text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise ICloudContactsConfigError("CardDAV XML responses must not contain DTDs")
    try:
        return ElementTree.fromstring(text)
    except DefusedXmlException as exc:
        raise ICloudContactsConfigError(
            "CardDAV XML response contained unsafe XML constructs"
        ) from exc
    except ElementTree.ParseError as exc:
        raise ICloudContactsConfigError("CardDAV XML response was not valid XML") from exc


def _xml_text_at(root: ElementTree.Element, path: str) -> str:
    node = root.find(path)
    return (node.text or "").strip() if node is not None else ""


def _child_text(root: ElementTree.Element, namespace: str, name: str) -> str:
    node = root.find(f"{{{namespace}}}{name}")
    return (node.text or "").strip() if node is not None else ""


def _addressbooks_from_multistatus(
    root: ElementTree.Element,
    *,
    base_url: str,
) -> list[_AddressBook]:
    books: list[_AddressBook] = []
    for response in root.findall(f".//{{{_DAV_NS}}}response"):
        resourcetype = response.find(f".//{{{_DAV_NS}}}resourcetype")
        if resourcetype is None or resourcetype.find(f"{{{_CARD_NS}}}addressbook") is None:
            continue
        href = _child_text(response, _DAV_NS, "href")
        if not href:
            continue
        display_name = _xml_text_at(response, f".//{{{_DAV_NS}}}displayname") or "Contacts"
        ctag = _xml_text_at(response, f".//{{{_CS_NS}}}getctag") or None
        books.append(
            _AddressBook(
                url=_normalize_https_url(urljoin(base_url, href), field_name="addressbook href"),
                display_name=display_name,
                ctag=ctag,
            )
        )
    return books


def _select_addressbook(books: list[_AddressBook], desired_name: str | None) -> _AddressBook:
    if desired_name:
        normalized = desired_name.casefold()
        for book in books:
            if book.display_name.casefold() == normalized:
                return book
        raise ICloudContactsConfigError(f"No CardDAV address book named {desired_name!r}")
    for book in books:
        if "contact" in book.display_name.casefold() or "contacts" in book.url.casefold():
            return book
    return books[0]


def _contacts_from_multistatus(root: ElementTree.Element) -> list[_CardDavContact]:
    contacts: list[_CardDavContact] = []
    for response in root.findall(f".//{{{_DAV_NS}}}response"):
        href = _child_text(response, _DAV_NS, "href")
        address_data = _xml_text_at(response, f".//{{{_CARD_NS}}}address-data")
        if not href or not address_data.strip():
            continue
        etag = _xml_text_at(response, f".//{{{_DAV_NS}}}getetag") or None
        contacts.append(_CardDavContact(href=href, etag=etag, vcard=address_data))
    return contacts

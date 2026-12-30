"""Which entity types an app's source is found to read, and when the answer is "any"."""

from __future__ import annotations

import json

import pytest

from backend.modules.public_apps.read_types import types_read, unlimited_warning
from backend.modules.public_apps.tiles import InvalidTileManifest

_TYPES = {"person", "job", "story", "team"}
_LINKS = {"works_at": {"person", "team"}, "mentions": {"story", "*"}}


def _limit(*sources: str, **extra: str):
    files = {f"src/file{index}.tsx": source for index, source in enumerate(sources)}
    return types_read({**files, **extra}, project_types=_TYPES, links=_LINKS)


def test_types_written_at_the_read_are_the_only_ones_released() -> None:
    limit = _limit(
        """
        import { listEntities, lodgeRef } from '@lodge/sdk';
        // person is never read
        const p = await listEntities({ entityType: 'job', limit: 100 });
        const note = "Don't show a person";
        """
    )
    assert limit.types == ("job",)
    assert unlimited_warning(limit) is None


def test_a_helper_called_only_with_type_names_is_followed() -> None:
    limit = _limit(
        """
        import { listEntities } from '@lodge/sdk';
        export async function readAll(entityType: string): Promise<Row[]> {
          const page: Page = await listEntities({ entityType, offset, limit: 100 });
          return page.items;
        }
        """,
        """
        import { readAll } from './file0';
        readAll('job'); readAll<Story>("story");
        const label = 'person';
        """,
    )
    assert limit.types == ("job", "story")


def test_a_name_that_travels_through_a_variable_releases_the_types_written_in_the_code() -> None:
    limit = _limit(
        """
        import { listEntities } from '@lodge/sdk';
        const KINDS = ['job', 'story'];
        for (const kind of KINDS) await listEntities({ entityType: kind });
        """
    )
    assert limit.types == ("job", "story")


def test_options_rebuilt_for_each_page_are_followed() -> None:
    limit = _limit(
        """
        import {listEntities} from '@lodge/sdk'
        let params:any={entityType:'job',limit:50}
        for(;;){ const r=await listEntities(params); params={...params,offset:r.nextOffset} }
        """
    )
    assert limit.types == ("job",)


def test_links_release_the_types_at_their_ends() -> None:
    limit = _limit(
        """
        import { listEntities, getEntitiesRelationships } from '@lodge/sdk';
        const people = await listEntities({ entityType: "person" });
        await getEntitiesRelationships(ids, { relationshipType: "works_at" });
        """
    )
    assert limit.types == ("person", "team")


def test_an_app_that_reads_nothing_releases_nothing() -> None:
    assert _limit("export default function App() { return 'hello'; }").types == ()


@pytest.mark.parametrize(
    ("source", "why"),
    [
        (
            "import { EmbeddedNetworkPane } from '@lodge/network'; "
            "import { listEntities } from '@lodge/sdk'; listEntities({ entityType: 'job' });",
            "EmbeddedNetworkPane",
        ),
        ("import { getEntityFacets } from '@lodge/sdk'; getEntityFacets();", "getEntityFacets"),
        ("import * as lodge from '@lodge/sdk'; lodge.listEntities({});", "imports all"),
        ("import { listEntities } from '@lodge/sdk'; listEntities({ limit: 5 });", "without"),
        (
            "import { listEntities } from '@lodge/sdk'; listEntities({ ...options });",
            "spreads options",
        ),
        (
            "import { listEntities as read } from '@lodge/sdk'; read({ entityType: 'job' });",
            "renames listEntities",
        ),
        (
            "import { listEntities } from '@lodge/sdk'; const read = listEntities;",
            "passes listEntities around",
        ),
        (
            "import { listEntities } from '@lodge/sdk'; "
            "listEntities({ entityType: `career_${kind}` });",
            "while running",
        ),
        (
            "import { listEntities, listRelationships } from '@lodge/sdk'; "
            "listEntities({ entityType: 'job' }); listRelationships({ limit: 50 });",
            "without naming which links",
        ),
        (
            "import { listEntities, listRelationships } from '@lodge/sdk'; "
            "listEntities({ entityType: 'job' }); "
            "listRelationships({ relationshipType: 'mentions' });",
            "any type",
        ),
        (
            "import { getEntity } from '@lodge/sdk'; "
            "const { relationships } = await getEntity(id);",
            "linked to a record",
        ),
        ("fetch('/api/ontology/entities?project_id=current')", "without the SDK"),
    ],
)
def test_reads_no_list_of_types_describes_keep_the_link_open_and_say_why(
    source: str, why: str
) -> None:
    limit = _limit(source)
    assert limit.types is None
    assert why in (limit.reason or "")
    assert "every record in the project" in (unlimited_warning(limit) or "")


def test_the_manifest_decides_when_it_declares_the_reads() -> None:
    manifest = {"lodge.app.json": json.dumps({"reads": ["story", "job", "story"]})}
    limit = _limit("import * as lodge from '@lodge/sdk';", **manifest)
    assert limit.types == ("job", "story")


@pytest.mark.parametrize("reads", ["job", [1], [""], {"job": True}])
def test_an_unusable_declaration_is_refused(reads: object) -> None:
    with pytest.raises(InvalidTileManifest, match="reads"):
        _limit("", **{"lodge.app.json": json.dumps({"reads": reads})})

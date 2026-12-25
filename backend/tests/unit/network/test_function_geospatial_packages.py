"""Functions can use shapely, pyproj and scipy without a package approval."""

from __future__ import annotations

import uuid

import pytest

from backend.core.agent.workflow_automation.function_source_policy import (
    function_package_catalog,
    is_default_approved_package,
)
from backend.models.automation import Function
from backend.modules.managed_pipelines.function_packages import needs_environment
from backend.modules.managed_pipelines.function_policy import _allowed_import_roots
from backend.modules.managed_pipelines.function_subprocess import _execute_function_subprocess

pytestmark = pytest.mark.unit

GEOSPATIAL_PACKAGES = ("pyproj", "scipy", "shapely")

# A 100 m square near Dinwiddie County, VA, projected to UTM zone 18N, then
# buffered by a 30 m setback. scipy integrates a 1 m wide strip as a check that
# its compiled extensions load inside the runner.
SOURCE = """
from pyproj import Transformer
from scipy.integrate import quad
from shapely.geometry import Polygon
from shapely.ops import transform


def run(context):
    to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32618", always_xy=True).transform
    lon, lat = -77.56, 37.15
    origin_x, origin_y = to_utm(lon, lat)
    square = Polygon([
        (origin_x, origin_y),
        (origin_x + 100, origin_y),
        (origin_x + 100, origin_y + 100),
        (origin_x, origin_y + 100),
    ])
    strip, _ = quad(lambda x: 1.0, 0.0, 100.0)
    return {
        "outputs": [],
        "result": {
            "square_m2": round(square.area, 3),
            "setback_m2": round(square.buffer(30).area - square.area, 1),
            "strip_m2": strip,
            "utm_easting_band": int(origin_x // 100000),
        },
    }
"""


@pytest.mark.parametrize("package", GEOSPATIAL_PACKAGES)
def test_geospatial_package_needs_no_approval(package: str) -> None:
    assert is_default_approved_package(package) is True
    assert needs_environment([package]) is False
    assert package in _allowed_import_roots([])


def test_pinned_geospatial_package_still_needs_approval() -> None:
    assert is_default_approved_package("shapely==2.0.1") is False


def test_catalog_lists_geospatial_packages_as_default() -> None:
    catalog = function_package_catalog()
    default_names = {item["package_name"] for item in catalog["default_approved"]}
    requestable_names = {item["package_name"] for item in catalog["requestable"]}

    assert set(GEOSPATIAL_PACKAGES) <= default_names
    assert default_names.isdisjoint(requestable_names)


def test_function_runs_geospatial_code_without_declared_packages() -> None:
    function = Function(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        name="Site geometry",
        source_code=SOURCE,
    )

    manifest = _execute_function_subprocess(function, {"inputs": []}, _allowed_import_roots([]))

    result = manifest["result"]
    assert result["square_m2"] == pytest.approx(10000.0, abs=0.01)
    # A 30 m round-cornered setback adds 4 * 100 * 30 plus a 30 m circle.
    assert result["setback_m2"] == pytest.approx(12000 + 3.14159 * 900, rel=0.002)
    assert result["strip_m2"] == pytest.approx(100.0)
    assert result["utm_easting_band"] == 2

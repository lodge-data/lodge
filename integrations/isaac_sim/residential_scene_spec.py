"""Deterministic specification for the Isaac residential discovery benchmark."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import NAMESPACE_URL, uuid5

BENCHMARK_ID = "isaac-residential-discovery-v1"
ASSET_ROOT_SUFFIX = "/Isaac/SimReady/Residential"
REFRIGERATOR_SHELF_CENTER_Z_M = 1.15
STRUCTURAL_CANDIDATE_CLASSES = frozenset({"physical_room"})
SEMANTIC_CLASS_FAMILIES = {
    "refrigerator": "appliance",
    "oven": "appliance",
    "dishwasher": "appliance",
    "appliance": "appliance",
    "cabinet": "work_furniture",
    "island": "work_furniture",
    "work_furniture": "work_furniture",
    "cup": "movable_container",
    "movable_container": "movable_container",
}


@dataclass(frozen=True)
class EntitySpec:
    key: str
    semantic_class: str
    asset_path: str
    position_m: tuple[float, float, float]
    rotation_z_degrees: float = 0.0
    uniform_scale: float = 1.0
    minimum_rigid_bodies: int = 1
    minimum_joints: int = 0
    anchored: bool = True

    @property
    def entity_id(self) -> str:
        return str(uuid5(NAMESPACE_URL, f"{BENCHMARK_ID}:{self.key}"))

    @property
    def prim_path(self) -> str:
        return f"/World/Entities/{self.key}"


ENTITY_SPECS = (
    EntitySpec(
        key="refrigerator",
        semantic_class="refrigerator",
        asset_path=("Kitchen/Appliances/Refrigerator_A01/sm_rc_appliance_refrigerator_a01_01.usd"),
        position_m=(-2.25, -2.05, 0.0),
        rotation_z_degrees=180.0,
        minimum_rigid_bodies=5,
        minimum_joints=4,
    ),
    EntitySpec(
        key="oven",
        semantic_class="oven",
        asset_path="Kitchen/Appliances/Oven_A01/sm_rc_appliance_oven_a01_01.usd",
        position_m=(-0.92, -2.05, 0.0),
        rotation_z_degrees=180.0,
        minimum_rigid_bodies=5,
        minimum_joints=4,
    ),
    EntitySpec(
        key="dishwasher",
        semantic_class="dishwasher",
        asset_path=("Kitchen/Appliances/Dishwasher_A01/sm_appliance_dishwasher_a01_01.usd"),
        position_m=(-0.16, -2.1, 0.0),
        rotation_z_degrees=180.0,
        minimum_rigid_bodies=6,
        minimum_joints=5,
    ),
    EntitySpec(
        key="cabinet",
        semantic_class="cabinet",
        asset_path="Kitchen/Cabinets/Cabinet_B01/sm_fixture_cabinet_b01_01.usd",
        position_m=(0.58, -2.1, 0.0),
        rotation_z_degrees=180.0,
        minimum_rigid_bodies=3,
        minimum_joints=2,
    ),
    EntitySpec(
        key="island",
        semantic_class="island",
        asset_path="Kitchen/Counters/Island_A01/sm_fixture_island_a01_01.usd",
        position_m=(0.35, 0.0, 0.0),
    ),
    EntitySpec(
        key="work_cup",
        semantic_class="cup",
        asset_path=("Kitchen/Dishware/Coffee_Cup_A01/sm_food_beverage_coffeeCup_a01_01.usd"),
        position_m=(0.35, 0.0, 1.18),
        minimum_rigid_bodies=2,
        minimum_joints=1,
        anchored=False,
    ),
    EntitySpec(
        key="counter_cup",
        semantic_class="cup",
        asset_path=("Kitchen/Dishware/Coffee_Cup_A01/sm_food_beverage_coffeeCup_a01_01.usd"),
        position_m=(0.58, -2.1, 1.14),
        minimum_rigid_bodies=2,
        minimum_joints=1,
        anchored=False,
    ),
    EntitySpec(
        key="fridge_cup",
        semantic_class="cup",
        asset_path=("Kitchen/Dishware/Coffee_Cup_A01/sm_food_beverage_coffeeCup_a01_01.usd"),
        position_m=(-2.3, -2.05, 1.19),
        uniform_scale=0.6,
        minimum_rigid_bodies=2,
        minimum_joints=1,
        anchored=False,
    ),
)


ROOM_SIZE_M = (6.0, 5.2, 2.8)
SURFACE_THICKNESS_M = 0.08


def validate_scene_spec() -> None:
    keys = [spec.key for spec in ENTITY_SPECS]
    entity_ids = [spec.entity_id for spec in ENTITY_SPECS]
    prim_paths = [spec.prim_path for spec in ENTITY_SPECS]
    if len(keys) != len(set(keys)):
        raise ValueError("benchmark entity keys must be unique")
    if len(entity_ids) != len(set(entity_ids)):
        raise ValueError("benchmark entity IDs must be unique")
    if len(prim_paths) != len(set(prim_paths)):
        raise ValueError("benchmark prim paths must be unique")
    for spec in ENTITY_SPECS:
        if spec.asset_path.startswith("/") or ".." in spec.asset_path.split("/"):
            raise ValueError(f"asset path must be relative and bounded: {spec.asset_path}")
        if spec.minimum_rigid_bodies < 1 or spec.minimum_joints < 0:
            raise ValueError(f"invalid physics requirements for {spec.key}")
        if not 0.1 <= spec.uniform_scale <= 10.0:
            raise ValueError(f"invalid physical scale for {spec.key}")


validate_scene_spec()

"""
Materials database and acoustic calculation functions.

Provides material absorption coefficients and room acoustics calculations
including RT60 prediction using Sabine formula.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Union

import numpy as np
from pydantic import BaseModel

# -------------------------
# Hardcoded Materials Database
# -------------------------
MATERIALS_DATABASE = {
    "concrete": {
        "name": "Concrete",
        "absorption_125": 0.01, "absorption_250": 0.01, "absorption_500": 0.02,
        "absorption_1000": 0.02, "absorption_2000": 0.02, "absorption_4000": 0.03,
        "category": "wall"
    },
    "painted_concrete": {
        "name": "Painted Concrete",
        "absorption_125": 0.10, "absorption_250": 0.05, "absorption_500": 0.06,
        "absorption_1000": 0.07, "absorption_2000": 0.09, "absorption_4000": 0.08,
        "category": "wall"
    },
    "carpet_thin": {
        "name": "Thin Carpet",
        "absorption_125": 0.08, "absorption_250": 0.24, "absorption_500": 0.57,
        "absorption_1000": 0.69, "absorption_2000": 0.71, "absorption_4000": 0.73,
        "category": "floor"
    },
    "carpet_thick": {
        "name": "Thick Carpet",
        "absorption_125": 0.15, "absorption_250": 0.37, "absorption_500": 0.65,
        "absorption_1000": 0.75, "absorption_2000": 0.80, "absorption_4000": 0.85,
        "category": "floor"
    },
    "hardwood_floor": {
        "name": "Hardwood Floor",
        "absorption_125": 0.15, "absorption_250": 0.11, "absorption_500": 0.10,
        "absorption_1000": 0.07, "absorption_2000": 0.06, "absorption_4000": 0.07,
        "category": "floor"
    },
    "wood": {
        "name": "Wood Floor",
        "absorption_125": 0.15, "absorption_250": 0.11, "absorption_500": 0.10,
        "absorption_1000": 0.07, "absorption_2000": 0.06, "absorption_4000": 0.07,
        "category": "floor"
    },
    "tile": {
        "name": "Ceramic Tile",
        "absorption_125": 0.01, "absorption_250": 0.01, "absorption_500": 0.02,
        "absorption_1000": 0.02, "absorption_2000": 0.02, "absorption_4000": 0.02,
        "category": "floor"
    },
    "gypsum_board": {
        "name": "Gypsum Board",
        "absorption_125": 0.29, "absorption_250": 0.10, "absorption_500": 0.05,
        "absorption_1000": 0.04, "absorption_2000": 0.07, "absorption_4000": 0.09,
        "category": "wall"
    },
    "brick": {
        "name": "Brick Wall",
        "absorption_125": 0.03, "absorption_250": 0.03, "absorption_500": 0.03,
        "absorption_1000": 0.04, "absorption_2000": 0.05, "absorption_4000": 0.07,
        "category": "wall"
    },
    "glass_window": {
        "name": "Glass Window",
        "absorption_125": 0.35, "absorption_250": 0.25, "absorption_500": 0.18,
        "absorption_1000": 0.12, "absorption_2000": 0.07, "absorption_4000": 0.04,
        "category": "wall"
    },
    "curtain_light": {
        "name": "Light Curtains",
        "absorption_125": 0.03, "absorption_250": 0.04, "absorption_500": 0.11,
        "absorption_1000": 0.17, "absorption_2000": 0.24, "absorption_4000": 0.35,
        "category": "wall"
    },
    "curtains_heavy": {
        "name": "Heavy Curtains",
        "absorption_125": 0.14, "absorption_250": 0.35, "absorption_500": 0.55,
        "absorption_1000": 0.72, "absorption_2000": 0.70, "absorption_4000": 0.65,
        "category": "wall"
    },
    "acoustic_ceiling": {
        "name": "Acoustic Ceiling Tiles",
        "absorption_125": 0.20, "absorption_250": 0.40, "absorption_500": 0.70,
        "absorption_1000": 0.80, "absorption_2000": 0.85, "absorption_4000": 0.80,
        "category": "ceiling"
    },
    "acoustic_panel": {
        "name": "Acoustic Panel",
        "absorption_125": 0.25, "absorption_250": 0.50, "absorption_500": 0.80,
        "absorption_1000": 0.90, "absorption_2000": 0.88, "absorption_4000": 0.82,
        "category": "ceiling"
    },
    "plaster": {
        "name": "Plaster",
        "absorption_125": 0.01, "absorption_250": 0.02, "absorption_500": 0.02,
        "absorption_1000": 0.03, "absorption_2000": 0.04, "absorption_4000": 0.05,
        "category": "wall"
    },
    "wood_paneling": {
        "name": "Wood Paneling",
        "absorption_125": 0.30, "absorption_250": 0.25, "absorption_500": 0.20,
        "absorption_1000": 0.17, "absorption_2000": 0.15, "absorption_4000": 0.10,
        "category": "wall"
    },
    "upholstered_furniture": {
        "name": "Upholstered Furniture",
        "absorption_125": 0.20, "absorption_250": 0.30, "absorption_500": 0.45,
        "absorption_1000": 0.55, "absorption_2000": 0.60, "absorption_4000": 0.60,
        "category": "furniture"
    },
    "leather_sofa": {
        "name": "Leather Sofa",
        "absorption_125": 0.10, "absorption_250": 0.15, "absorption_500": 0.25,
        "absorption_1000": 0.35, "absorption_2000": 0.40, "absorption_4000": 0.40,
        "category": "furniture"
    },
    "bookshelf_filled": {
        "name": "Bookshelf",
        "absorption_125": 0.10, "absorption_250": 0.15, "absorption_500": 0.30,
        "absorption_1000": 0.40, "absorption_2000": 0.45, "absorption_4000": 0.40,
        "category": "furniture"
    },
}


# -------------------------
# Data Models
# -------------------------
class Material(BaseModel):
    name: str
    absorption_125: float = 0.1
    absorption_250: float = 0.1
    absorption_500: float = 0.1
    absorption_1000: float = 0.1
    absorption_2000: float = 0.1
    absorption_4000: float = 0.1
    category: Optional[str] = "general"


class SmartphonePosition(BaseModel):
    x: float
    y: float
    z: float
    orientation_deg: Optional[float] = 0


class CustomWall(BaseModel):
    name: str
    vertices: List[List[float]]
    material: Union[str, Material]
    is_ceiling: bool = False
    is_floor: bool = False


class RoomSurfaces(BaseModel):
    floor: Union[str, Material]
    ceiling: Union[str, Material]
    wall_north: Union[str, Material]
    wall_south: Union[str, Material]
    wall_east: Union[str, Material]
    wall_west: Union[str, Material]


class FurnitureItem(BaseModel):
    name: str
    position: List[float]
    dimensions: List[float]
    material: Union[str, Material]
    is_porous: bool = False


class RoomMeasurement(BaseModel):
    room_shape: str = "rectangular"
    length: Optional[float] = None
    width: Optional[float] = None
    height: Optional[float] = None
    surfaces: Optional[RoomSurfaces] = None
    custom_walls: Optional[List[CustomWall]] = None
    floor_vertices: Optional[List[List[float]]] = None
    floor_material: Union[str, Material, None] = None
    ceiling_height: Optional[float] = None
    ceiling_material: Union[str, Material, None] = None
    furniture: List[FurnitureItem] = []
    speaker_positions: List[SmartphonePosition]
    mic_positions: List[SmartphonePosition]
    measurement_type: str = "clap"
    sweep_start_freq: Optional[float] = 20.0
    sweep_end_freq: Optional[float] = 20000.0
    sweep_duration: Optional[float] = 3.0
    temperature_celsius: float = 20.0
    audio_channel_mapping: Optional[List[int]] = None


# -------------------------
# Material Helper Functions
# -------------------------
def get_material_from_db(material_name: str) -> Material:
    """Get material from hardcoded database"""
    material_key = material_name.lower().replace(" ", "_")

    if material_key in MATERIALS_DATABASE:
        mat_data = MATERIALS_DATABASE[material_key]
        return Material(**mat_data)

    # Fallback to default material
    return Material(
        name=material_name,
        absorption_125=0.1,
        absorption_250=0.1,
        absorption_500=0.1,
        absorption_1000=0.1,
        absorption_2000=0.1,
        absorption_4000=0.1
    )


def resolve_material(material_input: Union[str, Material]) -> Material:
    """Resolve material - fetch from DB if string, return as-is if Material object"""
    if isinstance(material_input, str):
        return get_material_from_db(material_input)
    return material_input


def resolve_room_materials(room: RoomMeasurement) -> RoomMeasurement:
    """Resolve all material references in a room to Material objects"""

    if room.room_shape == "rectangular" and room.surfaces:
        room.surfaces.floor = resolve_material(room.surfaces.floor)
        room.surfaces.ceiling = resolve_material(room.surfaces.ceiling)
        room.surfaces.wall_north = resolve_material(room.surfaces.wall_north)
        room.surfaces.wall_south = resolve_material(room.surfaces.wall_south)
        room.surfaces.wall_east = resolve_material(room.surfaces.wall_east)
        room.surfaces.wall_west = resolve_material(room.surfaces.wall_west)

    if room.room_shape == "custom":
        if room.floor_material:
            room.floor_material = resolve_material(room.floor_material)
        if room.ceiling_material:
            room.ceiling_material = resolve_material(room.ceiling_material)
        if room.custom_walls:
            for wall in room.custom_walls:
                wall.material = resolve_material(wall.material)

    for item in room.furniture:
        item.material = resolve_material(item.material)

    return room


def get_all_materials(category: Optional[str] = None) -> list:
    """Get list of available materials, optionally filtered by category"""
    materials = []
    for key, mat in MATERIALS_DATABASE.items():
        if category and mat.get("category") != category:
            continue
        materials.append({
            "id": key,
            **mat
        })
    return materials


# -------------------------
# Acoustic Calculation Functions
# -------------------------
def polygon_area(vertices: List[List[float]]) -> float:
    """Calculate area of a polygon using shoelace formula"""
    if len(vertices) < 3:
        return 0.0

    n = len(vertices)
    area = 0.0
    for i in range(n):
        j = (i + 1) % n
        area += vertices[i][0] * vertices[j][1]
        area -= vertices[j][0] * vertices[i][1]
    return abs(area) / 2.0


def wall_area_3d(vertices: List[List[float]]) -> float:
    """Calculate area of a wall in 3D space"""
    if len(vertices) < 3:
        return 0.0

    if len(vertices) == 4:
        v1 = np.array(vertices[1]) - np.array(vertices[0])
        v2 = np.array(vertices[3]) - np.array(vertices[0])
        cross = np.cross(v1, v2)
        return float(np.linalg.norm(cross))

    total_area = 0.0
    v0 = np.array(vertices[0])
    for i in range(1, len(vertices) - 1):
        v1 = np.array(vertices[i]) - v0
        v2 = np.array(vertices[i + 1]) - v0
        cross = np.cross(v1, v2)
        total_area += np.linalg.norm(cross) / 2.0

    return total_area


def calculate_room_volume(room: RoomMeasurement) -> float:
    """Calculate room volume"""
    if room.room_shape == "rectangular":
        return room.length * room.width * room.height
    else:
        if room.floor_vertices and room.ceiling_height:
            floor_area = polygon_area(room.floor_vertices)
            return floor_area * room.ceiling_height
        return 0.0


def calculate_surface_areas(room: RoomMeasurement) -> Dict[str, float]:
    """Calculate area of each surface"""
    if room.room_shape == "rectangular":
        return {
            "floor": room.length * room.width,
            "ceiling": room.length * room.width,
            "wall_north": room.length * room.height,
            "wall_south": room.length * room.height,
            "wall_east": room.width * room.height,
            "wall_west": room.width * room.height
        }
    else:
        areas = {}

        if room.floor_vertices:
            floor_area = polygon_area(room.floor_vertices)
            areas["floor"] = floor_area
            areas["ceiling"] = floor_area

        if room.custom_walls:
            for i, wall in enumerate(room.custom_walls):
                if not wall.is_floor and not wall.is_ceiling:
                    areas[f"wall_{i}_{wall.name}"] = wall_area_3d(wall.vertices)

        return areas


def get_absorption_coefficient(material: Material, frequency: int) -> float:
    """Get absorption coefficient for specific frequency"""
    freq_map = {
        125: material.absorption_125,
        250: material.absorption_250,
        500: material.absorption_500,
        1000: material.absorption_1000,
        2000: material.absorption_2000,
        4000: material.absorption_4000
    }
    return freq_map.get(frequency, 0.1)


def calculate_total_absorption(room: RoomMeasurement, frequency: int) -> float:
    """Calculate total absorption in Sabins"""
    areas = calculate_surface_areas(room)
    total_absorption = 0.0

    if room.room_shape == "rectangular":
        total_absorption += areas["floor"] * get_absorption_coefficient(room.surfaces.floor, frequency)
        total_absorption += areas["ceiling"] * get_absorption_coefficient(room.surfaces.ceiling, frequency)
        total_absorption += areas["wall_north"] * get_absorption_coefficient(room.surfaces.wall_north, frequency)
        total_absorption += areas["wall_south"] * get_absorption_coefficient(room.surfaces.wall_south, frequency)
        total_absorption += areas["wall_east"] * get_absorption_coefficient(room.surfaces.wall_east, frequency)
        total_absorption += areas["wall_west"] * get_absorption_coefficient(room.surfaces.wall_west, frequency)
    else:
        if room.floor_vertices and room.floor_material:
            total_absorption += areas["floor"] * get_absorption_coefficient(room.floor_material, frequency)

        if room.ceiling_material:
            total_absorption += areas["ceiling"] * get_absorption_coefficient(room.ceiling_material, frequency)

        if room.custom_walls:
            for i, wall in enumerate(room.custom_walls):
                if not wall.is_floor and not wall.is_ceiling:
                    wall_area = areas.get(f"wall_{i}_{wall.name}", 0)
                    total_absorption += wall_area * get_absorption_coefficient(wall.material, frequency)

    # Furniture absorption
    for item in room.furniture:
        if item.is_porous:
            surface_area = 2 * (
                    item.dimensions[0] * item.dimensions[1] +
                    item.dimensions[1] * item.dimensions[2] +
                    item.dimensions[0] * item.dimensions[2]
            )
        else:
            surface_area = 0.7 * 2 * (
                    item.dimensions[0] * item.dimensions[1] +
                    item.dimensions[1] * item.dimensions[2] +
                    item.dimensions[0] * item.dimensions[2]
            )

        absorption = surface_area * get_absorption_coefficient(item.material, frequency)
        total_absorption += absorption

    return total_absorption


def predict_rt60_sabine(room: RoomMeasurement, frequency: int) -> Optional[float]:
    """Predict RT60 using Sabine formula"""
    volume = calculate_room_volume(room)
    total_absorption = calculate_total_absorption(room, frequency)

    if total_absorption <= 0 or volume <= 0:
        return None

    rt60 = 0.161 * volume / total_absorption
    return rt60


def get_speed_of_sound(temperature_celsius: float) -> float:
    """Calculate speed of sound based on temperature"""
    return 331.3 + 0.606 * temperature_celsius


def calculate_distance(pos1: SmartphonePosition, pos2: SmartphonePosition) -> float:
    """Calculate 3D distance"""
    dx = pos1.x - pos2.x
    dy = pos1.y - pos2.y
    dz = pos1.z - pos2.z
    return float(np.sqrt(dx ** 2 + dy ** 2 + dz ** 2))


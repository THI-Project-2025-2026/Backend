"""
Frontend JSON conversion utilities.

Converts frontend room JSON format to acoustic measurement format.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict


# Furniture type to material mapping
FURNITURE_TYPE_MAP = {
    "table": "wood_paneling",
    "chair": "upholstered_furniture",
    "sofa": "upholstered_furniture",
    "bed": "upholstered_furniture",
    "desk": "wood_paneling",
    "shelf": "bookshelf_filled"
}


def convert_frontend_room_to_acoustic(frontend_json: Dict[str, Any]) -> Dict[str, Any]:
    """Convert frontend room JSON to acoustic measurement format"""

    # Extract room data from nested structure
    if "message" in frontend_json:
        room_data = frontend_json["message"]["data"]["room"]
    elif "data" in frontend_json and "room_model" in frontend_json.get("data", {}):
        room_data = frontend_json["data"]["room_model"]
    else:
        room_data = frontend_json

    rooms = room_data.get("rooms", [])
    if not rooms:
        raise ValueError("No rooms found in JSON")

    room = rooms[0]
    dims = room.get("dimensions", {})
    walls = room.get("walls", [])
    furniture_list = room.get("furniture", [])

    # Get materials
    materials = room_data.get("materials", {})
    wall_material = materials.get("wall", {}).get("material_id", "painted_concrete")
    floor_material = materials.get("floor", {}).get("material_id", "hardwood_floor")
    ceiling_material = materials.get("ceiling", {}).get("material_id", "acoustic_ceiling")

    # Extract sources and microphones
    sources = room_data.get("sources", [])
    microphones = room_data.get("microphones", [])

    speaker_positions = []
    for source in sources:
        pos = source.get("position_m", [0, 0, 1.2])
        speaker_positions.append({
            "x": pos[0],
            "y": pos[1],
            "z": pos[2]
        })

    mic_positions = []
    for mic in microphones:
        pos = mic.get("position_m", [2, 2, 1.5])
        mic_positions.append({
            "x": pos[0],
            "y": pos[1],
            "z": pos[2]
        })

    # Default positions if none provided
    if not speaker_positions:
        speaker_positions = [{"x": 0, "y": 0, "z": 1.2}]
    if not mic_positions:
        mic_positions = [{"x": 2, "y": 2, "z": 1.5}]

    # Check if rectangular (4 walls)
    is_rectangular = len(walls) == 4

    if is_rectangular:
        # Rectangular room
        converted = {
            "room_shape": "rectangular",
            "length": dims.get("width", 5.0),
            "width": dims.get("depth", 4.0),
            "height": dims.get("height", 2.5),
            "surfaces": {
                "floor": floor_material,
                "ceiling": ceiling_material,
                "wall_north": wall_material,
                "wall_south": wall_material,
                "wall_east": wall_material,
                "wall_west": wall_material
            },
            "furniture": [],
            "speaker_positions": speaker_positions,
            "mic_positions": mic_positions,
            "measurement_type": "clap",
            "temperature_celsius": 20.0
        }
    else:
        # Custom shape
        floor_vertices = []
        custom_walls = []

        for i, wall in enumerate(walls):
            start = wall.get("start", {})
            floor_vertices.append([
                start.get("x", 0),
                start.get("z", 0),
                0
            ])

            end_point = wall.get("end", {})
            wall_height = wall.get("height", 2.5)

            custom_walls.append({
                "name": f"Wall_{i + 1}",
                "vertices": [
                    [start.get("x", 0), start.get("z", 0), 0],
                    [end_point.get("x", 0), end_point.get("z", 0), 0],
                    [end_point.get("x", 0), end_point.get("z", 0), wall_height],
                    [start.get("x", 0), start.get("z", 0), wall_height]
                ],
                "material": wall_material
            })

        converted = {
            "room_shape": "custom",
            "floor_vertices": floor_vertices,
            "floor_material": floor_material,
            "ceiling_height": dims.get("height", 2.5),
            "ceiling_material": ceiling_material,
            "custom_walls": custom_walls,
            "furniture": [],
            "speaker_positions": speaker_positions,
            "mic_positions": mic_positions,
            "measurement_type": "clap",
            "temperature_celsius": 20.0
        }

    # Convert furniture
    for furn in furniture_list:
        pos = furn.get("position", {})
        dims_f = furn.get("dimensions", {})
        furn_type = furn.get("type", "table")

        converted["furniture"].append({
            "name": furn.get("id", f"{furn_type}_{uuid.uuid4()}"),
            "position": [
                pos.get("x", 0),
                pos.get("z", 0),
                pos.get("y", 0)
            ],
            "dimensions": [
                dims_f.get("width", 1.0),
                dims_f.get("depth", 1.0),
                dims_f.get("height", 0.75)
            ],
            "material": FURNITURE_TYPE_MAP.get(furn_type, "wood_paneling"),
            "is_porous": furn_type in ["chair", "sofa", "bed"]
        })

    return converted


from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import numpy as np
import soundfile as sf
from scipy.signal import butter, sosfilt
from typing import List, Optional, Dict, Union
import json
from motor.motor_asyncio import AsyncIOMotorClient
from contextlib import asynccontextmanager
import os
from datetime import datetime

# -------------------------
# MongoDB Configuration
# -------------------------
MONGODB_URL = os.getenv("MONGODB_URL", "mongodb://localhost:27017")
DATABASE_NAME = os.getenv("MONGODB_DB_NAME", "acoustic_materials_db")
MATERIALS_COLLECTION = "materials"
ROOMS_COLLECTION = "rooms"
SIMULATION_SERVICE_URL = os.getenv("SIMULATION_SERVICE_URL", "http://simulation-service:8005")

# Global database client
db_client = None
materials_collection = None
rooms_collection = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Connect to MongoDB
    global db_client, materials_collection, rooms_collection
    db_client = AsyncIOMotorClient(MONGODB_URL)
    db = db_client[DATABASE_NAME]
    materials_collection = db[MATERIALS_COLLECTION]
    rooms_collection = db[ROOMS_COLLECTION]

    # Initialize database with default materials if empty
    try:
        count = materials_collection.count_documents({})
        print(f"Materials count: {count}")
    except Exception as e:
        print("MongoDB not ready:", e)
    if count == 0:
        await initialize_material_database()

    yield

    # Shutdown: Close MongoDB connection
    db_client.close()


app = FastAPI(
    title="Advanced Room Acoustics Analyzer with Materials Database",
    version="1.0.0",
    lifespan=lifespan
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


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
    category: Optional[str] = "general"  # floor, wall, ceiling, furniture
    description: Optional[str] = ""


class MaterialReference(BaseModel):
    """Reference to a material by name (fetched from database)"""
    material_name: str


class RoomSurfaces(BaseModel):
    """All 6 planes of the room - can use material names or full Material objects"""
    floor: Union[str, Material]  # Can be material name or Material object
    ceiling: Union[str, Material]
    wall_north: Union[str, Material]
    wall_south: Union[str, Material]
    wall_east: Union[str, Material]
    wall_west: Union[str, Material]


class FurnitureItem(BaseModel):
    name: str
    position: List[float]  # [x, y, z]
    dimensions: List[float]  # [length, width, height]
    material: Material
    is_porous: bool = False  # sofas, curtains absorb more


class SmartphonePosition(BaseModel):
    x: float
    y: float
    z: float
    orientation_deg: Optional[float] = 0


class CustomWall(BaseModel):
    """Define a wall segment for non-rectangular rooms"""
    name: str
    vertices: List[List[float]]  # List of [x, y, z] coordinates defining the wall polygon
    material: Material
    is_ceiling: bool = False
    is_floor: bool = False


class RoomMeasurement(BaseModel):
    # Room type
    room_shape: str = "rectangular"  # "rectangular" or "custom"

    # For rectangular rooms
    length: Optional[float] = None  # X direction
    width: Optional[float] = None  # Y direction
    height: Optional[float] = None  # Z direction
    surfaces: Optional[RoomSurfaces] = None

    # For custom-shaped rooms
    custom_walls: Optional[List[CustomWall]] = None
    floor_vertices: Optional[List[List[float]]] = None  # Floor polygon vertices
    floor_material: Union[str, Material, None] = None  # Can be material name
    ceiling_height: Optional[float] = None
    ceiling_material: Union[str, Material, None] = None  # Can be material name

    # Furniture and objects (works for both room types)
    furniture: List[FurnitureItem] = []

    # Multiple measurement positions (support arrays)
    speaker_positions: List[SmartphonePosition]  # Can have multiple sources
    mic_positions: List[SmartphonePosition]  # Can have multiple mics

    # Measurement info
    measurement_type: str = "clap"  # "clap", "sine_sweep", "log_sweep", "mls", "noise_burst"
    temperature_celsius: float = 20.0  # affects speed of sound

    # For sweep measurements
    sweep_start_freq: Optional[float] = 20.0  # Hz
    sweep_end_freq: Optional[float] = 20000.0  # Hz
    sweep_duration: Optional[float] = 3.0  # seconds

    # Multi-channel configuration
    audio_channel_mapping: Optional[List[int]] = None  # Which channel corresponds to which mic


class AcousticMetrics(BaseModel):
    RT60: Optional[float]
    RT60_bands: Dict[int, Optional[float]]
    RT60_predicted: Optional[float]  # Sabine/Eyring prediction
    C50: float
    C80: float
    G: float
    D50: float
    EDT: Optional[float]
    distance_m: float
    direct_sound_delay_ms: Optional[float]
    total_absorption_sabins: Optional[float]
    source_index: int
    mic_index: int


# -------------------------
# Room Management Models
# -------------------------
class RoomCreate(BaseModel):
    name: str
    dimensions: List[float] = Field(..., min_length=3, max_length=3, description="[length, width, height]")
    description: Optional[str] = None
    room_data: Optional[Dict] = None  # Full acoustic room data


class RoomResponse(BaseModel):
    id: str
    name: str
    dimensions: List[float]
    description: Optional[str] = None
    created_at: str
    updated_at: str
    room_data: Optional[Dict] = None


# -------------------------
# MongoDB Material Database Functions
# -------------------------
async def initialize_material_database():
    """Initialize MongoDB with default materials from MATERIAL_DATABASE"""
    materials_to_insert = []

    for key, material in MATERIAL_DATABASE.items():
        material_dict = material.dict()
        material_dict["_id"] = key  # Use key as unique identifier
        materials_to_insert.append(material_dict)

    await materials_collection.insert_many(materials_to_insert)
    print(f"Initialized material database with {len(materials_to_insert)} materials")


async def get_material_from_db(material_name: str) -> Material:
    """Fetch material from MongoDB by name"""
    # Try exact match by _id
    material_doc = await materials_collection.find_one({"_id": material_name})

    # Try case-insensitive search by name field
    if not material_doc:
        material_doc = await materials_collection.find_one(
            {"name": {"$regex": f"^{material_name}$", "$options": "i"}}
        )

    if not material_doc:
        raise HTTPException(
            status_code=404,
            detail=f"Material '{material_name}' not found in database. Use /materials endpoint to see available materials."
        )

    # Remove MongoDB _id field before converting to Material
    material_doc.pop("_id", None)

    return Material(**material_doc)


async def resolve_material(material_input: Union[str, Material]) -> Material:
    """Resolve material - fetch from DB if string, return as-is if Material object"""
    if isinstance(material_input, str):
        return await get_material_from_db(material_input)
    return material_input


async def resolve_room_materials(room: RoomMeasurement) -> RoomMeasurement:
    """Resolve all material references in a room to Material objects"""

    if room.room_shape == "rectangular" and room.surfaces:
        # Resolve rectangular room surfaces
        room.surfaces.floor = await resolve_material(room.surfaces.floor)
        room.surfaces.ceiling = await resolve_material(room.surfaces.ceiling)
        room.surfaces.wall_north = await resolve_material(room.surfaces.wall_north)
        room.surfaces.wall_south = await resolve_material(room.surfaces.wall_south)
        room.surfaces.wall_east = await resolve_material(room.surfaces.wall_east)
        room.surfaces.wall_west = await resolve_material(room.surfaces.wall_west)

    if room.room_shape == "custom":
        # Resolve custom room materials
        if room.floor_material:
            room.floor_material = await resolve_material(room.floor_material)
        if room.ceiling_material:
            room.ceiling_material = await resolve_material(room.ceiling_material)
        if room.custom_walls:
            for wall in room.custom_walls:
                wall.material = await resolve_material(wall.material)

    # Resolve furniture materials
    for item in room.furniture:
        item.material = await resolve_material(item.material)

    return room


# -------------------------
# Material Database (Now used for initialization only)
# -------------------------
MATERIAL_DATABASE = {
    "concrete": Material(
        name="Concrete",
        absorption_125=0.01, absorption_250=0.01, absorption_500=0.02,
        absorption_1000=0.02, absorption_2000=0.02, absorption_4000=0.03,
        category="wall", description="Bare concrete surface"
    ),
    "painted_concrete": Material(
        name="Painted Concrete",
        absorption_125=0.10, absorption_250=0.05, absorption_500=0.06,
        absorption_1000=0.07, absorption_2000=0.09, absorption_4000=0.08,
        category="wall", description="Concrete with paint finish"
    ),
    "carpet_thin": Material(
        name="Thin Carpet on Concrete",
        absorption_125=0.08, absorption_250=0.24, absorption_500=0.57,
        absorption_1000=0.69, absorption_2000=0.71, absorption_4000=0.73,
        category="floor", description="Thin carpet with no underlay"
    ),
    "carpet_thick": Material(
        name="Thick Carpet with Underlay",
        absorption_125=0.15, absorption_250=0.37, absorption_500=0.65,
        absorption_1000=0.75, absorption_2000=0.80, absorption_4000=0.85,
        category="floor", description="Thick carpet with foam underlay"
    ),
    "hardwood_floor": Material(
        name="Hardwood Floor",
        absorption_125=0.15, absorption_250=0.11, absorption_500=0.10,
        absorption_1000=0.07, absorption_2000=0.06, absorption_4000=0.07,
        category="floor", description="Sealed hardwood flooring"
    ),
    "tile": Material(
        name="Ceramic Tile",
        absorption_125=0.01, absorption_250=0.01, absorption_500=0.02,
        absorption_1000=0.02, absorption_2000=0.02, absorption_4000=0.02,
        category="floor", description="Glazed ceramic tile"
    ),
    "gypsum_board": Material(
        name="Gypsum Board",
        absorption_125=0.29, absorption_250=0.10, absorption_500=0.05,
        absorption_1000=0.04, absorption_2000=0.07, absorption_4000=0.09,
        category="wall", description="Standard drywall (gypsum board)"
    ),
    "brick": Material(
        name="Brick Wall",
        absorption_125=0.03, absorption_250=0.03, absorption_500=0.03,
        absorption_1000=0.04, absorption_2000=0.05, absorption_4000=0.07,
        category="wall", description="Unpainted brick"
    ),
    "glass_window": Material(
        name="Glass Window",
        absorption_125=0.35, absorption_250=0.25, absorption_500=0.18,
        absorption_1000=0.12, absorption_2000=0.07, absorption_4000=0.04,
        category="wall", description="Standard glass window"
    ),
    "curtains_light": Material(
        name="Light Curtains",
        absorption_125=0.03, absorption_250=0.04, absorption_500=0.11,
        absorption_1000=0.17, absorption_2000=0.24, absorption_4000=0.35,
        category="furniture", description="Light fabric curtains"
    ),
    "curtains_heavy": Material(
        name="Heavy Curtains",
        absorption_125=0.14, absorption_250=0.35, absorption_500=0.55,
        absorption_1000=0.72, absorption_2000=0.70, absorption_4000=0.65,
        category="furniture", description="Heavy velvet or thick fabric curtains"
    ),
    "acoustic_ceiling": Material(
        name="Acoustic Ceiling Tiles",
        absorption_125=0.20, absorption_250=0.40, absorption_500=0.70,
        absorption_1000=0.80, absorption_2000=0.85, absorption_4000=0.80,
        category="ceiling", description="Mineral fiber acoustic tiles"
    ),
    "plaster": Material(
        name="Plaster on Brick",
        absorption_125=0.01, absorption_250=0.02, absorption_500=0.02,
        absorption_1000=0.03, absorption_2000=0.04, absorption_4000=0.05,
        category="wall", description="Smooth plaster finish"
    ),
    "wood_paneling": Material(
        name="Wood Paneling",
        absorption_125=0.30, absorption_250=0.25, absorption_500=0.20,
        absorption_1000=0.17, absorption_2000=0.15, absorption_4000=0.10,
        category="wall", description="Wood paneling on walls"
    ),
    "upholstered_furniture": Material(
        name="Upholstered Furniture",
        absorption_125=0.20, absorption_250=0.30, absorption_500=0.45,
        absorption_1000=0.55, absorption_2000=0.60, absorption_4000=0.60,
        category="furniture", description="Fabric-covered sofas and chairs"
    ),
    "leather_sofa": Material(
        name="Leather Sofa",
        absorption_125=0.10, absorption_250=0.15, absorption_500=0.25,
        absorption_1000=0.35, absorption_2000=0.40, absorption_4000=0.40,
        category="furniture", description="Leather upholstered furniture"
    ),
    "bookshelf_filled": Material(
        name="Bookshelf Filled",
        absorption_125=0.10, absorption_250=0.15, absorption_500=0.30,
        absorption_1000=0.40, absorption_2000=0.45, absorption_4000=0.40,
        category="furniture", description="Bookshelf filled with books"
    ),
}


# -------------------------
# Acoustic Prediction Functions
# -------------------------
def polygon_area(vertices: List[List[float]]) -> float:
    """Calculate area of a polygon using shoelace formula (2D projection)"""
    if len(vertices) < 3:
        return 0.0

    # Use x,y coordinates (ignore z for area calculation)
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

    # For rectangular walls (4 vertices), use simple calculation
    if len(vertices) == 4:
        # Calculate two adjacent edge vectors
        v1 = np.array(vertices[1]) - np.array(vertices[0])
        v2 = np.array(vertices[3]) - np.array(vertices[0])
        # Area is magnitude of cross product
        cross = np.cross(v1, v2)
        return np.linalg.norm(cross)

    # For complex polygons, use triangulation
    total_area = 0.0
    v0 = np.array(vertices[0])
    for i in range(1, len(vertices) - 1):
        v1 = np.array(vertices[i]) - v0
        v2 = np.array(vertices[i + 1]) - v0
        cross = np.cross(v1, v2)
        total_area += np.linalg.norm(cross) / 2.0

    return total_area


def calculate_custom_room_volume(floor_vertices: List[List[float]], ceiling_height: float) -> float:
    """Calculate volume of custom-shaped room"""
    floor_area = polygon_area(floor_vertices)
    return floor_area * ceiling_height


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


def calculate_surface_areas(room: RoomMeasurement) -> Dict[str, float]:
    """Calculate area of each surface - works for both rectangular and custom rooms"""
    if room.room_shape == "rectangular":
        return {
            "floor": room.length * room.width,
            "ceiling": room.length * room.width,
            "wall_north": room.length * room.height,
            "wall_south": room.length * room.height,
            "wall_east": room.width * room.height,
            "wall_west": room.width * room.height
        }
    else:  # custom shape
        areas = {}

        # Calculate floor and ceiling areas
        if room.floor_vertices:
            floor_area = polygon_area(room.floor_vertices)
            areas["floor"] = floor_area
            areas["ceiling"] = floor_area

        # Calculate wall areas
        if room.custom_walls:
            for i, wall in enumerate(room.custom_walls):
                if not wall.is_floor and not wall.is_ceiling:
                    areas[f"wall_{i}_{wall.name}"] = wall_area_3d(wall.vertices)

        return areas


def calculate_room_volume(room: RoomMeasurement) -> float:
    """Calculate room volume for both rectangular and custom shapes"""
    if room.room_shape == "rectangular":
        return room.length * room.width * room.height
    else:
        if room.floor_vertices and room.ceiling_height:
            return calculate_custom_room_volume(room.floor_vertices, room.ceiling_height)
        return 0.0


def calculate_total_surface_area(room: RoomMeasurement) -> float:
    """Calculate total surface area"""
    areas = calculate_surface_areas(room)
    return sum(areas.values())


def calculate_total_absorption(room: RoomMeasurement, frequency: int) -> float:
    """Calculate total absorption in Sabins for a given frequency - works for all room shapes"""
    areas = calculate_surface_areas(room)

    total_absorption = 0.0

    if room.room_shape == "rectangular":
        # Surface absorption for rectangular room
        total_absorption += areas["floor"] * get_absorption_coefficient(room.surfaces.floor, frequency)
        total_absorption += areas["ceiling"] * get_absorption_coefficient(room.surfaces.ceiling, frequency)
        total_absorption += areas["wall_north"] * get_absorption_coefficient(room.surfaces.wall_north, frequency)
        total_absorption += areas["wall_south"] * get_absorption_coefficient(room.surfaces.wall_south, frequency)
        total_absorption += areas["wall_east"] * get_absorption_coefficient(room.surfaces.wall_east, frequency)
        total_absorption += areas["wall_west"] * get_absorption_coefficient(room.surfaces.wall_west, frequency)
    else:
        # Surface absorption for custom room
        if room.floor_vertices and room.floor_material:
            total_absorption += areas["floor"] * get_absorption_coefficient(room.floor_material, frequency)

        if room.ceiling_material:
            total_absorption += areas["ceiling"] * get_absorption_coefficient(room.ceiling_material, frequency)

        if room.custom_walls:
            for i, wall in enumerate(room.custom_walls):
                if not wall.is_floor and not wall.is_ceiling:
                    wall_area = areas.get(f"wall_{i}_{wall.name}", 0)
                    total_absorption += wall_area * get_absorption_coefficient(wall.material, frequency)

    # Furniture absorption (same for both room types)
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


def predict_rt60_sabine(room: RoomMeasurement, frequency: int) -> float:
    """Predict RT60 using Sabine formula - works for all room shapes"""
    volume = calculate_room_volume(room)
    total_absorption = calculate_total_absorption(room, frequency)

    if total_absorption <= 0 or volume <= 0:
        return None

    rt60 = 0.161 * volume / total_absorption
    return rt60


def predict_rt60_eyring(room: RoomMeasurement, frequency: int) -> float:
    """Predict RT60 using Eyring formula - works for all room shapes"""
    volume = calculate_room_volume(room)
    total_surface_area = calculate_total_surface_area(room)

    if total_surface_area <= 0 or volume <= 0:
        return None

    total_absorption = calculate_total_absorption(room, frequency)
    avg_absorption = total_absorption / total_surface_area

    if avg_absorption <= 0 or avg_absorption >= 1:
        return None

    rt60 = 0.161 * volume / (-total_surface_area * np.log(1 - avg_absorption))
    return rt60


def get_speed_of_sound(temperature_celsius: float) -> float:
    """Calculate speed of sound based on temperature"""
    # c = 331.3 + 0.606 * T (m/s)
    return 331.3 + 0.606 * temperature_celsius


# -------------------------
# Signal Processing Functions
# -------------------------
def generate_log_sweep(start_freq: float, end_freq: float, duration: float, fs: int) -> np.ndarray:
    """Generate logarithmic sine sweep (exponential chirp)"""
    t = np.arange(0, duration, 1 / fs)

    # Logarithmic sweep formula
    k = duration * start_freq / np.log(end_freq / start_freq)
    l = duration / np.log(end_freq / start_freq)

    phase = 2 * np.pi * k * (np.exp(t / l) - 1)
    sweep = np.sin(phase)

    # Apply fade in/out to avoid clicks
    fade_samples = int(0.01 * fs)  # 10ms fade
    fade_in = np.linspace(0, 1, fade_samples)
    fade_out = np.linspace(1, 0, fade_samples)

    sweep[:fade_samples] *= fade_in
    sweep[-fade_samples:] *= fade_out

    return sweep


def generate_inverse_filter(sweep: np.ndarray, fs: int) -> np.ndarray:
    """Generate inverse filter for deconvolution of log sweep"""
    # Time-reverse and amplitude-compensate
    inverse = sweep[::-1]

    # Amplitude envelope compensation for log sweep
    n = len(inverse)
    t = np.arange(n) / fs
    # Exponential amplitude decay compensation
    envelope = np.exp(-t * 6 / (len(inverse) / fs))
    inverse = inverse * envelope

    # Normalize
    inverse = inverse / np.max(np.abs(inverse))

    return inverse


def extract_ir_from_sweep(recorded: np.ndarray, sweep_params: dict, fs: int) -> tuple:
    """Extract impulse response from recorded sweep using deconvolution"""

    # Generate the original sweep that was played
    original_sweep = generate_log_sweep(
        sweep_params['start_freq'],
        sweep_params['end_freq'],
        sweep_params['duration'],
        fs
    )

    # Generate inverse filter
    inverse_filter = generate_inverse_filter(original_sweep, fs)

    # Deconvolve: convolve recording with inverse filter
    ir = np.convolve(recorded, inverse_filter, mode='same')

    # Find peak (direct sound arrival)
    peak_idx = np.argmax(np.abs(ir))

    # Extract IR starting from peak
    # Keep 2 seconds after peak or until end
    ir_length = min(int(2 * fs), len(ir) - peak_idx)
    ir_extracted = ir[peak_idx:peak_idx + ir_length]

    # Normalize
    ir_extracted = ir_extracted / np.max(np.abs(ir_extracted))

    # Calculate delay
    direct_delay = peak_idx / fs

    return ir_extracted, direct_delay


def detect_impulse_start(data: np.ndarray, fs: int, threshold_db: float = -20):
    """Detect the direct sound arrival"""
    envelope = np.abs(data)

    window_size = int(0.001 * fs)
    if window_size % 2 == 0:
        window_size += 1

    from scipy.ndimage import uniform_filter1d
    envelope_smooth = uniform_filter1d(envelope, size=window_size)

    max_val = np.max(envelope_smooth)
    threshold = max_val * 10 ** (threshold_db / 20)

    onset_idx = np.where(envelope_smooth > threshold)[0]
    if len(onset_idx) > 0:
        return onset_idx[0]
    return 0


def extract_ir_from_clap(data: np.ndarray, fs: int):
    """Extract impulse response from clap"""
    onset = detect_impulse_start(data, fs, threshold_db=-30)
    ir_length = min(int(3 * fs), len(data) - onset)
    ir = data[onset:onset + ir_length]
    ir = ir / np.max(np.abs(ir))
    return ir, onset / fs


def extract_ir_from_mls(recorded: np.ndarray, mls_sequence: np.ndarray, fs: int) -> tuple:
    """Extract IR from Maximum Length Sequence using correlation"""
    # Cross-correlation
    correlation = np.correlate(recorded, mls_sequence, mode='same')

    # Find peak
    peak_idx = np.argmax(np.abs(correlation))

    # Extract IR
    ir_length = min(int(2 * fs), len(correlation) - peak_idx)
    ir = correlation[peak_idx:peak_idx + ir_length]

    # Normalize
    ir = ir / np.max(np.abs(ir))

    direct_delay = peak_idx / fs

    return ir, direct_delay


def compute_rt60(rir: np.ndarray, fs: int):
    """Compute RT60 using Schroeder integration"""
    energy = np.cumsum(rir[::-1] ** 2)[::-1]
    energy = np.maximum(energy, 1e-10)
    energy_db = 10 * np.log10(energy / energy[0])

    idx = np.where((energy_db <= -5) & (energy_db >= -35))[0]

    if len(idx) < 10:
        return None

    t = np.arange(len(rir)) / fs
    coeffs = np.polyfit(t[idx], energy_db[idx], 1)
    slope = coeffs[0]

    if slope >= 0:
        return None

    rt60 = -60 / slope
    return rt60


def compute_edt(rir: np.ndarray, fs: int):
    """Early Decay Time (0 to -10dB)"""
    energy = np.cumsum(rir[::-1] ** 2)[::-1]
    energy = np.maximum(energy, 1e-10)
    energy_db = 10 * np.log10(energy / energy[0])

    idx = np.where((energy_db <= 0) & (energy_db >= -10))[0]

    if len(idx) < 5:
        return None

    t = np.arange(len(rir)) / fs
    coeffs = np.polyfit(t[idx], energy_db[idx], 1)
    slope = coeffs[0]

    if slope >= 0:
        return None

    edt = -60 / slope
    return edt


def compute_rt60_bands(rir: np.ndarray, fs: int, bands: Optional[List[int]] = None):
    """Compute RT60 for octave bands"""
    if bands is None:
        bands = [125, 250, 500, 1000, 2000, 4000]

    rt60_bands = {}
    for f in bands:
        low = f / np.sqrt(2)
        high = f * np.sqrt(2)

        if high >= fs / 2:
            continue

        sos = butter(4, [low, high], btype='bandpass', fs=fs, output='sos')
        filtered = sosfilt(sos, rir)
        rt60_bands[f] = compute_rt60(filtered, fs)

    return rt60_bands


def compute_c50_c80(rir: np.ndarray, fs: int):
    """Clarity indices"""
    early_50 = np.sum(rir[:int(0.05 * fs)] ** 2)
    early_80 = np.sum(rir[:int(0.08 * fs)] ** 2)
    total = np.sum(rir ** 2)

    late_50 = total - early_50
    late_80 = total - early_80

    if late_50 <= 0:
        c50 = float('inf')
    else:
        c50 = 10 * np.log10(early_50 / late_50)

    if late_80 <= 0:
        c80 = float('inf')
    else:
        c80 = 10 * np.log10(early_80 / late_80)

    return c50, c80


def compute_g(rir: np.ndarray):
    """Strength factor"""
    total_energy = np.sum(rir ** 2)
    if total_energy <= 0:
        return -float('inf')
    return 10 * np.log10(total_energy)


def compute_d50(rir: np.ndarray, fs: int):
    """Definition"""
    early = np.sum(rir[:int(0.05 * fs)] ** 2)
    total = np.sum(rir ** 2)

    if total <= 0:
        return 0

    return early / total


def calculate_distance(pos1: SmartphonePosition, pos2: SmartphonePosition):
    """Calculate 3D Euclidean distance"""
    dx = pos1.x - pos2.x
    dy = pos1.y - pos2.y
    dz = pos1.z - pos2.z
    return np.sqrt(dx ** 2 + dy ** 2 + dz ** 2)


# -------------------------
# Main Analysis Function
# -------------------------
async def analyze_recording(
        data: np.ndarray,
        fs: int,
        room: RoomMeasurement
):
    """Analyze real recording with materials and furniture - supports multiple sources/mics"""

    # Handle multi-channel audio
    if data.ndim == 1:
        # Single channel - expand to (samples, 1)
        data = data.reshape(-1, 1)

    num_channels = data.shape[1]
    num_mics = len(room.mic_positions)
    num_sources = len(room.speaker_positions)

    # Validate channel mapping
    if room.audio_channel_mapping:
        if len(room.audio_channel_mapping) != num_channels:
            raise ValueError(f"Channel mapping length ({len(room.audio_channel_mapping)}) "
                             f"doesn't match audio channels ({num_channels})")
        channel_to_mic = room.audio_channel_mapping
    else:
        # Default: assume channels correspond to mics in order
        if num_channels != num_mics:
            # If mismatch, use first channel for all mics (backwards compatibility)
            channel_to_mic = [0] * num_mics
        else:
            channel_to_mic = list(range(num_mics))

    # Speed of sound adjusted for temperature
    sound_speed = get_speed_of_sound(room.temperature_celsius)

    # Predicted RT60 based on materials (room-wide, not position dependent)
    total_absorption_1k = calculate_total_absorption(room, 1000)
    volume = calculate_room_volume(room)
    total_surface_area = calculate_total_surface_area(room)

    if total_surface_area > 0:
        avg_absorption = total_absorption_1k / total_surface_area
    else:
        avg_absorption = 0

    if avg_absorption > 0.2:
        rt60_predicted = predict_rt60_eyring(room, 1000)
        prediction_method = "Eyring"
    else:
        rt60_predicted = predict_rt60_sabine(room, 1000)
        prediction_method = "Sabine"

    # Predicted RT60 per band
    rt60_bands_predicted = {}
    for freq in [125, 250, 500, 1000, 2000, 4000]:
        if avg_absorption > 0.2:
            rt60_bands_predicted[freq] = predict_rt60_eyring(room, freq)
        else:
            rt60_bands_predicted[freq] = predict_rt60_sabine(room, freq)

    # Analyze each source-microphone pair
    all_metrics = []

    for source_idx, speaker_pos in enumerate(room.speaker_positions):
        for mic_idx, mic_pos in enumerate(room.mic_positions):
            # Get the appropriate audio channel
            channel_idx = channel_to_mic[mic_idx]
            if channel_idx >= num_channels:
                continue

            channel_data = data[:, channel_idx]

            # Extract impulse response based on measurement type
            if room.measurement_type == "clap" or room.measurement_type == "noise_burst":
                ir, direct_delay = extract_ir_from_clap(channel_data, fs)
            elif room.measurement_type == "sine_sweep" or room.measurement_type == "log_sweep":
                sweep_params = {
                    'start_freq': room.sweep_start_freq or 20.0,
                    'end_freq': room.sweep_end_freq or 20000.0,
                    'duration': room.sweep_duration or 3.0
                }
                ir, direct_delay = extract_ir_from_sweep(channel_data, sweep_params, fs)
            elif room.measurement_type == "mls":
                # For MLS, user would need to provide the sequence
                # For now, fall back to clap detection
                ir, direct_delay = extract_ir_from_clap(channel_data, fs)
            else:
                # Unknown type, use full recording
                ir = channel_data
                direct_delay = 0

            # Calculate geometric distance
            distance = calculate_distance(speaker_pos, mic_pos)

            # Expected vs actual delay
            expected_delay_ms = (distance / sound_speed) * 1000
            actual_delay_ms = direct_delay * 1000 if direct_delay > 0 else None

            # Measured acoustic metrics
            rt60_measured = compute_rt60(ir, fs)
            rt60_bands_measured = compute_rt60_bands(ir, fs)
            c50, c80 = compute_c50_c80(ir, fs)
            g = compute_g(ir)
            d50 = compute_d50(ir, fs)
            edt = compute_edt(ir, fs)

            # Compile results for this pair
            metrics = AcousticMetrics(
                RT60=rt60_measured,
                RT60_bands=rt60_bands_measured,
                RT60_predicted=rt60_predicted,
                C50=c50,
                C80=c80,
                G=g,
                D50=d50,
                EDT=edt,
                distance_m=distance,
                direct_sound_delay_ms=actual_delay_ms,
                total_absorption_sabins=total_absorption_1k,
                source_index=source_idx,
                mic_index=mic_idx
            )

            all_metrics.append({
                "source_index": source_idx,
                "mic_index": mic_idx,
                "source_position": {"x": speaker_pos.x, "y": speaker_pos.y, "z": speaker_pos.z},
                "mic_position": {"x": mic_pos.x, "y": mic_pos.y, "z": mic_pos.z},
                "audio_channel": channel_idx,
                "metrics": metrics.dict(),
                "interpretation": interpret_metrics_with_prediction(
                    metrics, room, rt60_predicted, rt60_bands_predicted, prediction_method
                )
            })

    # Material summary
    if room.room_shape == "rectangular":
        material_summary = {
            "room_shape": "rectangular",
            "floor": room.surfaces.floor.name,
            "ceiling": room.surfaces.ceiling.name,
            "walls": [
                room.surfaces.wall_north.name,
                room.surfaces.wall_south.name,
                room.surfaces.wall_east.name,
                room.surfaces.wall_west.name
            ],
            "furniture_count": len(room.furniture)
        }
    else:
        material_summary = {
            "room_shape": "custom",
            "floor": room.floor_material.name if room.floor_material else "Unknown",
            "ceiling": room.ceiling_material.name if room.ceiling_material else "Unknown",
            "walls": [wall.name for wall in room.custom_walls] if room.custom_walls else [],
            "furniture_count": len(room.furniture),
            "num_wall_segments": len(room.custom_walls) if room.custom_walls else 0
        }

    # Overall statistics if multiple measurements
    if len(all_metrics) > 1:
        rt60_values = [m["metrics"]["RT60"] for m in all_metrics if m["metrics"]["RT60"]]
        overall_stats = {
            "num_source_mic_pairs": len(all_metrics),
            "avg_rt60": np.mean(rt60_values) if rt60_values else None,
            "std_rt60": np.std(rt60_values) if rt60_values else None,
            "min_rt60": np.min(rt60_values) if rt60_values else None,
            "max_rt60": np.max(rt60_values) if rt60_values else None,
            "spatial_variation": "High" if (rt60_values and np.std(rt60_values) > 0.1) else "Low"
        }
    else:
        overall_stats = None

    return {
        "measurements": all_metrics,
        "overall_statistics": overall_stats,
        "predicted_rt60_bands": rt60_bands_predicted,
        "prediction_method": prediction_method,
        "room_info": {
            "shape": room.room_shape,
            "dimensions": f"{room.length}m × {room.width}m × {room.height}m" if room.room_shape == "rectangular" else "Custom shape",
            "volume_m3": volume,
            "total_surface_area_m2": total_surface_area,
            "num_sources": num_sources,
            "num_microphones": num_mics,
            "num_audio_channels": num_channels,
            "sound_speed_mps": sound_speed,
            "materials": material_summary
        }
    }


def interpret_metrics_with_prediction(
        metrics: AcousticMetrics,
        room: RoomMeasurement,
        rt60_predicted: float,
        rt60_bands_predicted: dict,
        prediction_method: str
):
    """Interpret metrics with material-based predictions"""
    interpretation = {}

    # RT60 comparison
    if metrics.RT60 and rt60_predicted:
        diff_percent = abs(metrics.RT60 - rt60_predicted) / rt60_predicted * 100
        interpretation["rt60_comparison"] = {
            "measured": round(metrics.RT60, 2),
            "predicted": round(rt60_predicted, 2),
            "difference_percent": round(diff_percent, 1),
            "method": prediction_method
        }

        if diff_percent < 15:
            interpretation["prediction_accuracy"] = "Excellent match"
        elif diff_percent < 30:
            interpretation["prediction_accuracy"] = "Good match"
        else:
            interpretation["prediction_accuracy"] = "Poor match - check materials or room irregularities"

    # Reverberation interpretation
    if metrics.RT60:
        if metrics.RT60 < 0.3:
            interpretation["reverberation"] = "Very dry (excessive absorption)"
        elif metrics.RT60 < 0.6:
            interpretation["reverberation"] = "Dry (good for speech/recording)"
        elif metrics.RT60 < 1.0:
            interpretation["reverberation"] = "Moderate (comfortable)"
        elif metrics.RT60 < 1.5:
            interpretation["reverberation"] = "Reverberant (good for music)"
        else:
            interpretation["reverberation"] = "Very reverberant (may need treatment)"

    # Speech clarity
    if metrics.C50 > 2:
        interpretation["speech_clarity"] = "Excellent"
    elif metrics.C50 > 0:
        interpretation["speech_clarity"] = "Good"
    elif metrics.C50 > -2:
        interpretation["speech_clarity"] = "Fair"
    else:
        interpretation["speech_clarity"] = "Poor"

    # Material recommendations
    recommendations = []
    if metrics.RT60 and metrics.RT60 > 1.0:
        recommendations.append("Consider adding absorptive materials (carpets, curtains, acoustic panels)")
    if metrics.RT60 and metrics.RT60 < 0.4:
        recommendations.append("Room may be over-dampened - consider reflective surfaces")
    if metrics.C50 < 0:
        recommendations.append("Speech clarity is poor - add early reflection control")

    interpretation["recommendations"] = recommendations

    return interpretation


# -------------------------
# API Endpoints - Root & Health
# -------------------------
@app.get("/")
async def root():
    return {
        "message": "Advanced Room Acoustics Analyzer",
        "service": "Room Acoustics Analysis Service",
        "status": "running",
        "version": "1.0.0"
    }


@app.get("/health")
async def health():
    # Check MongoDB connection
    try:
        await db_client.admin.command('ping')
        db_status = "connected"
    except:
        db_status = "disconnected"

    return {
        "status": "healthy",
        "database": db_status,
        "service": "acoustic_analyzer"
    }


# -------------------------
# Room Management Endpoints
# -------------------------
@app.get("/rooms", response_model=List[RoomResponse])
async def list_rooms(
        skip: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=200)
):
    """List all stored rooms with their acoustic configurations"""
    cursor = rooms_collection.find().skip(skip).limit(limit)
    rooms = await cursor.to_list(length=limit)

    result = []
    for room in rooms:
        result.append(RoomResponse(
            id=str(room["_id"]),
            name=room["name"],
            dimensions=room["dimensions"],
            description=room.get("description"),
            created_at=room.get("created_at", ""),
            updated_at=room.get("updated_at", ""),
            room_data=room.get("room_data")
        ))

    return result


@app.get("/rooms/{room_id}", response_model=RoomResponse)
async def get_room(room_id: str):
    """Get a specific room by ID"""
    from bson import ObjectId

    try:
        room = await rooms_collection.find_one({"_id": ObjectId(room_id)})
    except:
        raise HTTPException(status_code=400, detail="Invalid room ID format")

    if not room:
        raise HTTPException(status_code=404, detail="Room not found")

    return RoomResponse(
        id=str(room["_id"]),
        name=room["name"],
        dimensions=room["dimensions"],
        description=room.get("description"),
        created_at=room.get("created_at", ""),
        updated_at=room.get("updated_at", ""),
        room_data=room.get("room_data")
    )


@app.post("/rooms", response_model=RoomResponse)
async def create_room(room: RoomCreate):
    """Create a new room configuration"""
    from bson import ObjectId

    now = datetime.utcnow().isoformat()

    room_doc = {
        "name": room.name,
        "dimensions": room.dimensions,
        "description": room.description,
        "room_data": room.room_data,
        "created_at": now,
        "updated_at": now
    }

    result = await rooms_collection.insert_one(room_doc)

    return RoomResponse(
        id=str(result.inserted_id),
        name=room.name,
        dimensions=room.dimensions,
        description=room.description,
        created_at=now,
        updated_at=now,
        room_data=room.room_data
    )


@app.put("/rooms/{room_id}", response_model=RoomResponse)
async def update_room(room_id: str, room: RoomCreate):
    """Update an existing room configuration"""
    from bson import ObjectId

    try:
        obj_id = ObjectId(room_id)
    except:
        raise HTTPException(status_code=400, detail="Invalid room ID format")

    now = datetime.utcnow().isoformat()

    update_doc = {
        "$set": {
            "name": room.name,
            "dimensions": room.dimensions,
            "description": room.description,
            "room_data": room.room_data,
            "updated_at": now
        }
    }

    result = await rooms_collection.find_one_and_update(
        {"_id": obj_id},
        update_doc,
        return_document=True
    )

    if not result:
        raise HTTPException(status_code=404, detail="Room not found")

    return RoomResponse(
        id=str(result["_id"]),
        name=result["name"],
        dimensions=result["dimensions"],
        description=result.get("description"),
        created_at=result.get("created_at", ""),
        updated_at=result["updated_at"],
        room_data=result.get("room_data")
    )


@app.delete("/rooms/{room_id}")
async def delete_room(room_id: str):
    """Delete a room configuration"""
    from bson import ObjectId

    try:
        obj_id = ObjectId(room_id)
    except:
        raise HTTPException(status_code=400, detail="Invalid room ID format")

    result = await rooms_collection.delete_one({"_id": obj_id})

    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Room not found")

    return {"message": "Room deleted successfully", "id": room_id}


# -------------------------
# Acoustic Analysis Endpoints
# -------------------------
@app.post("/analyze-with-materials")
async def analyze_with_materials(
        audio_file: UploadFile = File(...),
        room_data: str = Form(...)
):
    """
    Analyze recording with detailed material and furniture information.
    Materials can be referenced by name (fetched from database) or provided as full objects.
    Accepts both direct format and legacy format (auto-converts if needed).
    """
    room_dict = json.loads(room_data)

    # Check if this is the old frontend format that needs conversion
    if "data" in room_dict and "room_model" in room_dict.get("data", {}):
        # Auto-convert from frontend format
        converted = await convert_room_json(room_dict)
        room = RoomMeasurement(**converted["converted_room_data"])
    else:
        # Direct format
        room = RoomMeasurement(**room_dict)

    # Resolve all material references from database
    room = await resolve_room_materials(room)

    data, fs = sf.read(audio_file.file)

    if data.ndim > 1:
        data = data[:, 0]

    results = await analyze_recording(data, fs, room)

    return results


@app.get("/materials")
async def get_materials(category: Optional[str] = None):
    """Get list of all available materials from database"""
    query = {}
    if category:
        query["category"] = category

    cursor = materials_collection.find(query)
    materials = await cursor.to_list(length=1000)

    # Remove MongoDB _id from response
    for mat in materials:
        mat["id"] = mat.pop("_id")

    return {
        "count": len(materials),
        "materials": materials
    }


@app.get("/materials/{material_id}")
async def get_material_detail(material_id: str):
    """Get detailed information about a specific material"""
    material = await materials_collection.find_one({"_id": material_id})

    if not material:
        raise HTTPException(status_code=404, detail=f"Material '{material_id}' not found")

    material["id"] = material.pop("_id")
    return material


@app.post("/materials")
async def add_material(material: Material):
    """Add a new material to the database"""
    material_dict = material.dict()

    # Use lowercase name with underscores as ID
    material_id = material.name.lower().replace(" ", "_")
    material_dict["_id"] = material_id

    # Check if already exists
    existing = await materials_collection.find_one({"_id": material_id})
    if existing:
        raise HTTPException(status_code=400, detail=f"Material '{material_id}' already exists")

    await materials_collection.insert_one(material_dict)

    return {"message": "Material added successfully", "id": material_id}


@app.put("/materials/{material_id}")
async def update_material(material_id: str, material: Material):
    """Update an existing material"""
    material_dict = material.dict()

    result = await materials_collection.update_one(
        {"_id": material_id},
        {"$set": material_dict}
    )

    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail=f"Material '{material_id}' not found")

    return {"message": "Material updated successfully"}


@app.delete("/materials/{material_id}")
async def delete_material(material_id: str):
    """Delete a material from the database"""
    result = await materials_collection.delete_one({"_id": material_id})

    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail=f"Material '{material_id}' not found")

    return {"message": "Material deleted successfully"}


@app.post("/predict-rt60-only")
async def predict_rt60_only(room_data: str = Form(...)):
    """
    Predict RT60 without measurement (design phase).
    """
    room = RoomMeasurement(**json.loads(room_data))

    predictions = {}
    for freq in [125, 250, 500, 1000, 2000, 4000]:
        predictions[f"{freq}Hz"] = {
            "sabine": predict_rt60_sabine(room, freq),
            "eyring": predict_rt60_eyring(room, freq)
        }

    total_absorption = calculate_total_absorption(room, 1000)
    volume = room.length * room.width * room.height

    return {
        "predictions": predictions,
        "room_volume_m3": volume,
        "total_absorption_1kHz_sabins": total_absorption,
        "recommendation": "Use Eyring formula if average absorption > 0.2"
    }


@app.post("/generate-sweep")
async def generate_sweep(
        start_freq: float = 20.0,
        end_freq: float = 20000.0,
        duration: float = 3.0,
        sample_rate: int = 48000
):
    """
    Generate a logarithmic sine sweep for room measurement.
    Returns audio file that can be played through speakers.
    """
    sweep = generate_log_sweep(start_freq, end_freq, duration, sample_rate)

    # Add silence before and after
    silence_duration = 0.5  # seconds
    silence = np.zeros(int(silence_duration * sample_rate))

    full_signal = np.concatenate([silence, sweep, silence])

    # Convert to 16-bit PCM
    full_signal_int = (full_signal * 32767).astype(np.int16)

    # Save to temporary file
    import tempfile
    import os

    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix='.wav')
    sf.write(temp_file.name, full_signal_int, sample_rate)

    # Return file
    from fastapi.responses import FileResponse

    return FileResponse(
        temp_file.name,
        media_type='audio/wav',
        filename=f'sweep_{start_freq}_{end_freq}Hz_{duration}s.wav',
        headers={
            "Content-Disposition": f"attachment; filename=sweep_{start_freq}_{end_freq}Hz_{duration}s.wav"
        }
    )


@app.post("/convert-room-json")
async def convert_room_json(room_json: dict):
    """
    Convert external room JSON format to acoustic measurement format.
    Handles different coordinate systems and adds default acoustic properties.
    """
    try:
        room_model = room_json.get("data", {}).get("room_model", {})
        rooms = room_model.get("rooms", [])

        if not rooms:
            raise HTTPException(status_code=400, detail="No rooms found in JSON")

        # Take first room
        room = rooms[0]

        # Extract dimensions
        dims = room.get("dimensions", {})
        width = dims.get("width", 5.0)
        depth = dims.get("depth", 4.0)
        height = dims.get("height", 2.5)

        # Get walls to determine if rectangular or custom
        walls = room.get("walls", [])

        # Check if it's approximately rectangular (4-5 walls)
        is_rectangular = len(walls) in [4, 5]  # 5 if one has door

        if is_rectangular:
            # Convert to rectangular room
            converted = {
                "room_shape": "rectangular",
                "length": width,
                "width": depth,
                "height": height,
                "surfaces": {
                    "floor": room.get("floor", {}).get("material", "hardwood_floor"),
                    "ceiling": "gypsum_board",  # Default
                    "wall_north": "painted_concrete",
                    "wall_south": "painted_concrete",
                    "wall_east": "painted_concrete",
                    "wall_west": "painted_concrete"
                },
                "furniture": [],
                "speaker_positions": [
                    {"x": width / 4, "y": depth / 4, "z": 1.2}
                ],
                "mic_positions": [
                    {"x": 3 * width / 4, "y": 3 * depth / 4, "z": 1.5}
                ],
                "measurement_type": "clap",
                "temperature_celsius": 20.0
            }
        else:
            # Convert to custom shape
            floor_vertices = []
            custom_walls = []

            # Extract floor polygon from wall start/end points
            for i, wall in enumerate(walls):
                start = wall.get("start", {})
                floor_vertices.append([
                    start.get("x", 0),
                    start.get("z", 0),  # Note: z in 3D becomes y in floor plan
                    0
                ])

                # Convert wall to custom wall format
                start_point = wall.get("start", {})
                end_point = wall.get("end", {})
                wall_height = wall.get("height", 2.5)

                custom_walls.append({
                    "name": f"Wall_{i + 1}",
                    "vertices": [
                        [start_point.get("x", 0), start_point.get("z", 0), 0],
                        [end_point.get("x", 0), end_point.get("z", 0), 0],
                        [end_point.get("x", 0), end_point.get("z", 0), wall_height],
                        [start_point.get("x", 0), start_point.get("z", 0), wall_height]
                    ],
                    "material": "painted_concrete"
                })

            converted = {
                "room_shape": "custom",
                "floor_vertices": floor_vertices,
                "floor_material": room.get("floor", {}).get("material", "hardwood_floor"),
                "ceiling_height": height,
                "ceiling_material": "gypsum_board",
                "custom_walls": custom_walls,
                "furniture": [],
                "speaker_positions": [{"x": 0, "y": 0, "z": 1.2}],
                "mic_positions": [{"x": 2, "y": 2, "z": 1.5}],
                "measurement_type": "clap",
                "temperature_celsius": 20.0
            }

        # Convert furniture
        furniture_list = room.get("furniture", [])
        furniture_type_map = {
            "table": "wood_paneling",
            "chair": "upholstered_furniture",
            "sofa": "upholstered_furniture",
            "bed": "upholstered_furniture",
            "desk": "wood_paneling",
            "shelf": "bookshelf_filled"
        }

        for furn in furniture_list:
            pos = furn.get("position", {})
            dims = furn.get("dimensions", {})
            furn_type = furn.get("type", "table")

            converted["furniture"].append({
                "name": furn.get("id", f"{furn_type}_{len(converted['furniture'])}"),
                "position": [
                    pos.get("x", 0),
                    pos.get("z", 0),  # z becomes y
                    pos.get("y", 0)  # y becomes z (height)
                ],
                "dimensions": [
                    dims.get("width", 1.0),
                    dims.get("depth", 1.0),
                    dims.get("height", 0.75)
                ],
                "material": furniture_type_map.get(furn_type, "wood_paneling"),
                "is_porous": furn_type in ["chair", "sofa", "bed"]
            })

        return {
            "status": "success",
            "converted_room_data": converted,
            "notes": [
                "Default materials assigned - customize as needed",
                "Speaker and mic positions are estimates - adjust based on measurement",
                "Check coordinate system matches your setup",
                "Use /materials endpoint to see available material names"
            ],
            "next_steps": [
                "1. Review and adjust speaker_positions and mic_positions",
                "2. Update materials using /materials endpoint for accurate names",
                "3. Record audio measurement (clap or sweep)",
                "4. POST to /analyze-with-materials with audio file and this room_data"
            ]
        }

    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Conversion error: {str(e)}")


@app.get("/measurement-methods")
async def measurement_methods():
    """Information about different measurement methods"""
    return {
        "methods": {
            "clap": {
                "name": "Hand Clap",
                "description": "Simple impulse using hand clap",
                "pros": ["Very simple", "No special equipment", "Quick"],
                "cons": ["Lower SNR", "Limited frequency content", "Not repeatable"],
                "best_for": "Quick measurements, small rooms"
            },
            "log_sweep": {
                "name": "Logarithmic Sine Sweep",
                "description": "Exponential frequency sweep (recommended)",
                "pros": ["High SNR", "Full frequency range", "Rejects distortion", "Professional quality"],
                "cons": ["Requires playback system", "Takes longer", "Needs post-processing"],
                "best_for": "Accurate measurements, all room sizes",
                "how_to": "1. Generate sweep with /generate-sweep, 2. Play through speaker, 3. Record, 4. Upload with measurement_type='log_sweep'"
            },
            "sine_sweep": {
                "name": "Linear Sine Sweep",
                "description": "Linear frequency sweep",
                "pros": ["Good SNR", "Simpler than log sweep"],
                "cons": ["Less uniform frequency coverage than log sweep"],
                "best_for": "General purpose measurements"
            },
            "mls": {
                "name": "Maximum Length Sequence",
                "description": "Pseudo-random binary sequence",
                "pros": ["Very high SNR", "Fast measurement"],
                "cons": ["Sensitive to nonlinearities", "Requires sequence generation"],
                "best_for": "Research, laboratory measurements"
            },
            "noise_burst": {
                "name": "Noise Burst",
                "description": "Short burst of noise",
                "pros": ["Simple", "Good frequency coverage"],
                "cons": ["Lower SNR than sweep"],
                "best_for": "Quick field measurements"
            }
        },
        "recommended": "log_sweep",
        "workflow": {
            "1_generate": "GET /generate-sweep?duration=3",
            "2_play": "Play generated WAV through speakers in the room",
            "3_record": "Record with microphone (smartphone or interface)",
            "4_analyze": "POST /analyze-with-materials with measurement_type='log_sweep'"
        }
    }


@app.get("/measurement-guide-detailed")
async def measurement_guide_detailed():
    """Complete guide with materials, multi-mic support, custom room shapes, and sweep measurements"""
    return {
        "instructions": [
            "1. Choose measurement method (clap or log_sweep recommended)",
            "2. For sweep: generate sweep with /generate-sweep endpoint",
            "3. Measure room dimensions (length, width, height in meters)",
            "4. For non-rectangular rooms, map out wall vertices and floor polygon",
            "5. Identify material of each surface (use /materials to see options)",
            "6. List all furniture with dimensions and materials",
            "7. Set up speaker(s) at known positions",
            "8. Set up microphone(s) at known positions",
            "9a. For clap: make sharp hand clap and record",
            "9b. For sweep: play generated sweep and record simultaneously",
            "10. Upload with complete material and position data"
        ],
        "rectangular_room_clap_example": {
            "description": "Standard rectangular room with hand clap",
            "room_shape": "rectangular",
            "length": 5.0,
            "width": 4.0,
            "height": 2.8,
            "surfaces": {
                "floor": "hardwood_floor",
                "ceiling": "gypsum_board",
                "wall_north": "painted_concrete",
                "wall_south": "painted_concrete",
                "wall_east": "glass_window",
                "wall_west": "painted_concrete"
            },
            "furniture": [],
            "speaker_positions": [{"x": 1.0, "y": 1.0, "z": 1.2}],
            "mic_positions": [{"x": 3.5, "y": 2.5, "z": 1.5}],
            "measurement_type": "clap",
            "temperature_celsius": 20.0
        },
        "rectangular_room_sweep_example": {
            "description": "Professional measurement with log sweep",
            "room_shape": "rectangular",
            "length": 5.0,
            "width": 4.0,
            "height": 2.8,
            "surfaces": {
                "floor": "hardwood_floor",
                "ceiling": "acoustic_ceiling",
                "wall_north": "gypsum_board",
                "wall_south": "gypsum_board",
                "wall_east": "glass_window",
                "wall_west": "gypsum_board"
            },
            "furniture": [
                {
                    "name": "Sofa",
                    "position": [1.0, 1.0, 0.0],
                    "dimensions": [2.0, 0.9, 0.8],
                    "material": "upholstered_furniture",
                    "is_porous": "true"
                }
            ],
            "speaker_positions": [{"x": 1.0, "y": 1.0, "z": 1.2}],
            "mic_positions": [{"x": 3.5, "y": 2.5, "z": 1.5}],
            "measurement_type": "log_sweep",
            "sweep_start_freq": 20.0,
            "sweep_end_freq": 20000.0,
            "sweep_duration": 5.0,
            "temperature_celsius": 20.0
        },
        "sweep_measurement_workflow": {
            "step_1": "Generate sweep: GET /generate-sweep?duration=5&start_freq=20&end_freq=20000",
            "step_2": "Download the generated sweep.wav file",
            "step_3": "Connect speaker to audio player (phone, laptop, interface)",
            "step_4": "Place speaker at measurement position",
            "step_5": "Start recording on microphone (or multi-channel interface)",
            "step_6": "Play the sweep through speaker at comfortable volume",
            "step_7": "Stop recording after sweep completes",
            "step_8": "Upload recording with measurement_type='log_sweep' and sweep parameters",
            "note": "Recording should capture the entire sweep plus 1-2 seconds before/after"
        },
        "tips_for_sweep_measurements": {
            "volume": "Play sweep at 70-80 dB SPL for best results",
            "timing": "Start recording 0.5s before playing sweep",
            "duration": "Use 3-5 second sweeps for rooms, 10+ seconds for large spaces",
            "multiple_positions": "Measure 3-5 positions per room for ISO 3382 compliance",
            "background_noise": "Turn off HVAC, close windows for best SNR",
            "equipment": "Use same sample rate for playback and recording (48kHz recommended)"
        },


    "l_shaped_room_example": {
        "description": "L-shaped room (common in apartments)",
        "room_shape": "custom",
        "floor_vertices": [
            [0, 0, 0],  # Corner 1
            [6, 0, 0],  # Corner 2
            [6, 3, 0],  # Corner 3
            [3, 3, 0],  # Inner corner 1
            [3, 5, 0],  # Inner corner 2
            [0, 5, 0]  # Corner 6
        ],
        "floor_material": {
            "name": "Hardwood Floor",
            "absorption_125": 0.15,
            "absorption_500": 0.10,
            "absorption_1000": 0.07
        },
        "ceiling_height": 2.8,
        "ceiling_material": {
            "name": "Gypsum Board",
            "absorption_500": 0.05
        },
        "custom_walls": [
            {
                "name": "North Wall Segment 1",
                "vertices": [[0, 0, 0], [6, 0, 0], [6, 0, 2.8], [0, 0, 2.8]],
                "material": {"name": "Painted Concrete", "absorption_500": 0.06}
            },
            {
                "name": "East Wall",
                "vertices": [[6, 0, 0], [6, 3, 0], [6, 3, 2.8], [6, 0, 2.8]],
                "material": {"name": "Painted Concrete", "absorption_500": 0.06}
            },
            {
                "name": "Inner Wall 1",
                "vertices": [[6, 3, 0], [3, 3, 0], [3, 3, 2.8], [6, 3, 2.8]],
                "material": {"name": "Gypsum Board", "absorption_500": 0.05}
            },
            {
                "name": "Inner Wall 2",
                "vertices": [[3, 3, 0], [3, 5, 0], [3, 5, 2.8], [3, 3, 2.8]],
                "material": {"name": "Gypsum Board", "absorption_500": 0.05}
            },
            {
                "name": "North Wall Segment 2",
                "vertices": [[3, 5, 0], [0, 5, 0], [0, 5, 2.8], [3, 5, 2.8]],
                "material": {"name": "Glass Window", "absorption_500": 0.18}
            },
            {
                "name": "West Wall",
                "vertices": [[0, 5, 0], [0, 0, 0], [0, 0, 2.8], [0, 5, 2.8]],
                "material": {"name": "Painted Concrete", "absorption_500": 0.06}
            }
        ],
        "furniture": [],
        "speaker_positions": [{"x": 1.5, "y": 1.5, "z": 1.2}],
        "mic_positions": [{"x": 1.5, "y": 3.5, "z": 1.5}],
        "measurement_type": "clap"
    },
    "circular_room_example": {
        "description": "Circular/cylindrical room (approximated with polygon)",
        "room_shape": "custom",
        "floor_vertices": [
            [3.0, 0.0, 0],  # 12 points approximating circle
            [2.6, 1.5, 0],  # radius = 3m
            [1.5, 2.6, 0],
            [0.0, 3.0, 0],
            [-1.5, 2.6, 0],
            [-2.6, 1.5, 0],
            [-3.0, 0.0, 0],
            [-2.6, -1.5, 0],
            [-1.5, -2.6, 0],
            [0.0, -3.0, 0],
            [1.5, -2.6, 0],
            [2.6, -1.5, 0]
        ],
        "floor_material": {"name": "Tile", "absorption_500": 0.02},
        "ceiling_height": 3.5,
        "ceiling_material": {"name": "Acoustic Ceiling Tiles", "absorption_500": 0.70},
        "custom_walls": "... 12 wall segments ...",
        "note": "Use 8-16 segments for circular approximation"
    },
    "trapezoidal_room_example": {
        "description": "Trapezoidal room (attic, auditorium)",
        "room_shape": "custom",
        "floor_vertices": [
            [0, 0, 0],
            [8, 0, 0],
            [7, 5, 0],
            [1, 5, 0]
        ],
        "floor_material": {"name": "Carpet", "absorption_500": 0.57},
        "ceiling_height": 3.0,
        "ceiling_material": {"name": "Gypsum Board", "absorption_500": 0.05},
        "custom_walls": [
            {"name": "Front", "vertices": "[[0,0,0], [8,0,0], [8,0,3], [0,0,3]]"},
            {"name": "Right", "vertices": "[[8,0,0], [7,5,0], [7,5,3], [8,0,3]]"},
            {"name": "Back", "vertices": "[[7,5,0], [1,5,0], [1,5,3], [7,5,3]]"},
            {"name": "Left", "vertices": "[[1,5,0], [0,0,0], [0,0,3], [1,5,3]]"}
        ]
    },
    "tips_for_custom_rooms": {
        "vertex_ordering": "Always use counter-clockwise ordering when viewing from above",
        "wall_definition": "Define walls as 4-point rectangles for vertical walls",
        "floor_polygon": "Use minimum vertices needed to define the shape",
        "approximations": "Curved walls can be approximated with 8-16 segments",
        "coordinate_system": "X = width, Y = depth, Z = height (origin at floor level)",
        "measurement": "Use a floor plan or measure walls with laser distance meter"
    },
    "supported_shapes": [
        "Rectangular (standard 6 walls)",
        "L-shaped",
        "T-shaped",
        "U-shaped",
        "Trapezoidal",
        "Circular (approximated)",
        "Irregular polygons",
        "Open-plan with columns",
        "Rooms with alcoves/niches"
    ]

}
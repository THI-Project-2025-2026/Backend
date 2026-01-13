from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import pathlib
import re
import tempfile
import uuid

import numpy as np
import soundfile as sf
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response

from app.analysis.audio_generator import (
    MeasurementSignalConfig,
    generate_measurement_audio_bytes,
    generate_measurement_signal,
    generate_log_chirp,
    apply_fade,
    get_signal_timing,
)
from app.analysis.frontend_converter import convert_frontend_room_to_acoustic
from app.analysis.io import normalize_peak, read_audio_mono
from app.analysis.materials import (
    RoomMeasurement,
    get_all_materials,
    resolve_room_materials,
)
from app.analysis.room_acoustics import (
    analyze_recording,
    generate_log_sweep,
    generate_sweep_with_chirps,
)
from app.reference_store import reference_store
from app.analysis.metrics import (
    build_display_metrics,
    deconvolve_sweep,
    drr_metrics,
    freq_response_summary,
    snr_quality,
)
from app.analysis.sti import sti_from_impulse_response
from app.models import AnalyzeRequest, AnalyzeResponse, CreateJobRequest, CreateJobResponse
from app.settings import settings
from app.storage import LocalJobStore

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1")
store = LocalJobStore(root_dir=pathlib.Path(settings.data_dir))

_SAFE_UPLOAD_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")


@router.get("/health")
def health() -> dict:
    return {"status": "ok"}


@router.post("/jobs", response_model=CreateJobResponse)
def create_job(req: CreateJobRequest) -> CreateJobResponse:
    job_id = str(uuid.uuid4())
    job_dir = store.ensure_job(job_id)
    store.write_json(job_dir / "map.json", req.map.model_dump(mode="json"))
    store.write_json(job_dir / "job_meta.json", req.meta)
    return CreateJobResponse(job_id=job_id)


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    job_dir = store.ensure_job(job_id)
    payload = {
        "job_id": job_id,
        "map": store.read_json(job_dir / "map.json"),
        "meta": store.read_json(job_dir / "job_meta.json"),
        "uploads": sorted([p.name for p in (job_dir / "uploads").glob("*") if p.is_file()]),
    }
    results_path = job_dir / "results" / "analysis.json"
    if results_path.exists():
        payload["results"] = store.read_json(results_path)
    return payload


@router.post("/jobs/{job_id}/uploads/{upload_name}")
def upload(job_id: str, upload_name: str, file: UploadFile = File(...)) -> dict:
    if not _SAFE_UPLOAD_RE.match(upload_name):
        raise HTTPException(status_code=400, detail="Invalid upload_name")
    content = file.file
    size = 0
    # enforce max size
    max_bytes = int(settings.max_upload_mb) * 1024 * 1024
    job_dir = store.ensure_job(job_id)
    path = job_dir / "uploads" / upload_name
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("wb") as f:
        while True:
            chunk = content.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > max_bytes:
                tmp_path.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail=f"Upload too large (>{settings.max_upload_mb} MB)")
            f.write(chunk)
    tmp_path.replace(path)
    return {"job_id": job_id, "upload": upload_name, "bytes": size}


@router.post("/jobs/{job_id}/analyze", response_model=AnalyzeResponse)
def analyze(job_id: str, req: AnalyzeRequest) -> AnalyzeResponse:
    job_dir = store.ensure_job(job_id)
    uploads_dir = job_dir / "uploads"

    if req.source == "impulse_response":
        name = req.impulse_response_upload or "impulse_response"
        ir_path = uploads_dir / name
        if not ir_path.exists():
            raise HTTPException(status_code=400, detail=f"Missing upload '{name}'")

        ir, fs = read_audio_mono(str(ir_path))
        ir = normalize_peak(ir)

    elif req.source == "sweep_deconvolution":
        rec_name = req.recording_upload or "recording"
        sweep_name = req.sweep_reference_upload or "sweep_reference"
        rec_path = uploads_dir / rec_name
        sweep_path = uploads_dir / sweep_name
        if not rec_path.exists() or not sweep_path.exists():
            raise HTTPException(status_code=400, detail=f"Missing uploads '{rec_name}' and/or '{sweep_name}'")

        rec, fs_r = read_audio_mono(str(rec_path))
        sweep, fs_s = read_audio_mono(str(sweep_path))
        if fs_r != fs_s:
            raise HTTPException(status_code=400, detail=f"Samplerate mismatch recording={fs_r} sweep={fs_s}")

        ir = deconvolve_sweep(rec, sweep)
        ir = normalize_peak(ir)
        fs = fs_r

    else:
        raise HTTPException(status_code=400, detail="Invalid source")

    # Use new calculation logic from room_acoustics.py
    from app.analysis.room_acoustics import (
        compute_rt60,
        compute_rt60_bands,
        compute_c50_c80,
        compute_g,
        compute_d50,
        compute_edt,
    )
    from app.analysis.metrics import rt_metrics_from_ir
    from app.analysis.materials import (
        RoomMeasurement,
        resolve_room_materials,
        predict_rt60_sabine,
        calculate_room_volume,
        calculate_surface_areas,
        calculate_total_absorption,
    )

    # Compute metrics using new logic
    rt60_measured = compute_rt60(ir, fs)
    rt60_bands = compute_rt60_bands(ir, fs)
    c50, c80 = compute_c50_c80(ir, fs)
    g = compute_g(ir)
    d50 = compute_d50(ir, fs)
    edt = compute_edt(ir, fs)

    # Also compute existing metrics for backwards compatibility
    drr = drr_metrics(ir, fs)
    quality = snr_quality(ir)
    freq_resp = freq_response_summary(ir, fs)
    sti = sti_from_impulse_response(ir, fs)

    # Get original rt metrics for edc_db and t20/t30 values
    rt_original = rt_metrics_from_ir(ir, fs)

    # Build RT dict in same format as before (use new rt60 but keep edc_db from original)
    rt = {
        "rt60_s": rt60_measured if rt60_measured is not None else rt_original.get("rt60_s"),
        "edt_s": edt if edt is not None else rt_original.get("edt_s"),
        "t20_rt60_s": rt_original.get("t20_rt60_s"),
        "t30_rt60_s": rt_original.get("t30_rt60_s"),
        "rt60_bands": rt60_bands,
        "edc_db": rt_original.get("edc_db"),
    }

    # Build clarity dict in same format as before
    clarity = {
        "c50_db": c50,
        "c80_db": c80,
        "d50": d50,
    }

    # Process room data if provided for RT60 prediction
    room_info = None
    rt60_predicted = None
    rt60_bands_predicted = None
    interpretation = None

    if req.room_data:
        try:
            # Check if frontend format and convert
            room_dict = req.room_data
            if "message" in room_dict or ("data" in room_dict and "room_model" in room_dict.get("data", {})):
                room_dict = convert_frontend_room_to_acoustic(room_dict)

            room = RoomMeasurement(**room_dict)
            room = resolve_room_materials(room)

            # Calculate predicted RT60 using Sabine formula
            rt60_predicted = predict_rt60_sabine(room, 1000)
            rt60_bands_predicted = {}
            for freq in [125, 250, 500, 1000, 2000, 4000]:
                rt60_bands_predicted[freq] = predict_rt60_sabine(room, freq)

            # Calculate room info
            volume = calculate_room_volume(room)
            total_surface_area = sum(calculate_surface_areas(room).values())
            total_absorption = calculate_total_absorption(room, 1000)

            room_info = {
                "shape": room.room_shape,
                "volume_m3": volume,
                "total_surface_area_m2": total_surface_area,
                "total_absorption_sabins": total_absorption,
                "num_sources": len(room.speaker_positions),
                "num_microphones": len(room.mic_positions),
            }

            # Add dimensions if rectangular
            if room.room_shape == "rectangular":
                room_info["dimensions"] = f"{room.length}m × {room.width}m × {room.height}m"

            # Build interpretation
            interpretation = {}
            if rt60_measured and rt60_predicted:
                diff_percent = abs(rt60_measured - rt60_predicted) / rt60_predicted * 100
                interpretation["rt60_comparison"] = {
                    "measured": round(rt60_measured, 2),
                    "predicted": round(rt60_predicted, 2),
                    "difference_percent": round(diff_percent, 1),
                    "method": "Sabine"
                }

                if diff_percent < 15:
                    interpretation["prediction_accuracy"] = "Excellent match"
                elif diff_percent < 30:
                    interpretation["prediction_accuracy"] = "Good match"
                else:
                    interpretation["prediction_accuracy"] = "Poor match"

            if rt60_measured:
                if rt60_measured < 0.3:
                    interpretation["reverberation"] = "Very dry"
                elif rt60_measured < 0.6:
                    interpretation["reverberation"] = "Dry (good for speech/recording)"
                elif rt60_measured < 1.0:
                    interpretation["reverberation"] = "Moderate"
                else:
                    interpretation["reverberation"] = "Reverberant"

            if c50 is not None:
                if c50 > 2:
                    interpretation["speech_clarity"] = "Excellent"
                elif c50 > 0:
                    interpretation["speech_clarity"] = "Good"
                else:
                    interpretation["speech_clarity"] = "Poor"

        except Exception as e:
            logger.warning(f"Failed to process room data: {e}")

    results = {
        "samplerate_hz": fs,
        "rt": rt,
        "clarity": clarity,
        "drr": drr,
        "quality": quality,
        "frequency_response": freq_resp,
        "sti": sti,
        # Additional metrics from new logic
        "strength_g_db": g,
        # Universal display format - frontend renders this dynamically
        "display_metrics": build_display_metrics(
            rt=rt,
            clarity=clarity,
            drr=drr,
            quality=quality,
            sti=sti,
        ),
    }

    # Add room-based predictions if room data was provided
    if rt60_predicted is not None:
        results["rt60_predicted"] = rt60_predicted
    if rt60_bands_predicted is not None:
        results["rt60_bands_predicted"] = rt60_bands_predicted
    if room_info is not None:
        results["room_info"] = room_info
    if interpretation is not None:
        results["interpretation"] = interpretation

    store.write_json(job_dir / "results" / "analysis.json", results)

    return AnalyzeResponse(job_id=job_id, results=results)


# =============================================================================
# Measurement Audio Endpoints
# =============================================================================

@router.get("/measurement/audio")
def get_measurement_audio(
    session_id: str | None = Query(default=None, description="Session ID for tracking"),
    sample_rate: int = Query(default=48000, ge=8000, le=192000, description="Sample rate in Hz"),
    format: str = Query(default="wav", description="Audio format: wav or flac"),
    sweep_f_start: float = Query(default=20.0, ge=20.0, le=20000.0, description="Sweep start frequency in Hz"),
    sweep_f_end: float = Query(default=20000.0, ge=20.0, le=20000.0, description="Sweep end frequency in Hz"),
) -> Response:
    """
    Get the measurement audio file.
    
    Returns a WAV or FLAC file containing the measurement signal:
    - 0.0s - 0.5s: Sync Chirp (2kHz - 10kHz)
    - 0.5s - 2.5s: Silence
    - 2.5s - 12.5s: Measurement Sweep (configurable frequency range)
    - 12.5s - 14.5s: Silence (reverb tail)
    - 14.5s - 15.0s: Sync Chirp
    
    The chirp and sweep signals are stored for later use during analysis,
    keyed by the audio hash returned in X-Audio-Hash header.
    
    Query parameters:
    - sweep_f_start: Start frequency of the measurement sweep (default: 20 Hz)
    - sweep_f_end: End frequency of the measurement sweep (default: 20000 Hz)
    
    For smartphone measurements, use sweep_f_start=200 and sweep_f_end=12000
    to stay within the typical smartphone speaker/microphone range.
    """
    config = MeasurementSignalConfig(
        sample_rate=sample_rate,
        sweep_f_start=sweep_f_start,
        sweep_f_end=sweep_f_end,
    )
    
    if format.lower() == "flac":
        audio_format = "FLAC"
        media_type = "audio/flac"
        extension = "flac"
    else:
        audio_format = "WAV"
        media_type = "audio/wav"
        extension = "wav"
    
    audio_bytes = generate_measurement_audio_bytes(
        config=config,
        format=audio_format,
        subtype="PCM_16",
    )
    
    filename = f"measurement_signal.{extension}"
    if session_id:
        filename = f"measurement_{session_id}.{extension}"
    
    # Calculate SHA-256 hash of the audio bytes
    sha256_hash = hashlib.sha256(audio_bytes).hexdigest()

    # Store reference signals (chirp, sweep, full signal) for later alignment/deconvolution
    # This ensures we use the exact same signals that were played during measurement
    if not reference_store.has_reference(sha256_hash):
        try:
            # Generate the raw signals for storage
            full_signal, _ = generate_measurement_signal(config)
            
            # Generate the sync chirp
            fade_samples = int(config.fade_duration * config.sample_rate)
            chirp = generate_log_chirp(
                duration=config.sync_chirp_duration,
                f_start=config.sync_chirp_f_start,
                f_end=config.sync_chirp_f_end,
                sample_rate=config.sample_rate,
                amplitude=config.amplitude,
            )
            chirp = apply_fade(chirp, fade_samples)
            
            # Extract the sweep from the full signal
            timing = get_signal_timing(config)
            sweep_start = int(timing["sweep_start"] * config.sample_rate)
            sweep_end = int(timing["sweep_end"] * config.sample_rate)
            sweep = full_signal[sweep_start:sweep_end]
            
            # Store everything
            reference_store.store_reference(
                audio_hash=sha256_hash,
                sample_rate=config.sample_rate,
                config_dict=dataclasses.asdict(config),
                chirp=chirp,
                sweep=sweep,
                full_signal=full_signal,
            )
            logger.info(f"Stored reference signals for audio hash {sha256_hash[:16]}...")
        except Exception as e:
            logger.warning(f"Failed to store reference signals: {e}")

    # Save generated audio to disk for debugging
    try:
        debug_dir = pathlib.Path(settings.debug_dir)
        debug_dir.mkdir(parents=True, exist_ok=True)
        debug_file = debug_dir / filename
        with open(debug_file, "wb") as f:
            f.write(audio_bytes)
        logger.info(f"Saved debug audio to {debug_file}")
    except Exception as e:
        logger.warning(f"Failed to save debug audio: {e}")
    
    return Response(
        content=audio_bytes,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Duration-Seconds": str(config.total_duration),
            "X-Sample-Rate": str(config.sample_rate),
            "X-Audio-Hash": sha256_hash,
        },
    )


@router.get("/measurement/audio/info")
def get_measurement_audio_info(
    sample_rate: int = Query(default=48000, ge=8000, le=192000, description="Sample rate in Hz"),
    sweep_f_start: float = Query(default=20.0, ge=20.0, le=20000.0, description="Sweep start frequency in Hz"),
    sweep_f_end: float = Query(default=20000.0, ge=20.0, le=20000.0, description="Sweep end frequency in Hz"),
) -> dict:
    """
    Get timing information about the measurement signal.
    
    Returns the structure and timing of each segment in the measurement audio.
    Useful for clients to know when to start/stop recording and where the
    sync chirps are located.
    """
    config = MeasurementSignalConfig(
        sample_rate=sample_rate,
        sweep_f_start=sweep_f_start,
        sweep_f_end=sweep_f_end,
    )
    return get_signal_timing(config)


# =============================================================================
# Materials Endpoints
# =============================================================================

@router.get("/materials")
def get_materials(category: str | None = Query(default=None, description="Filter by category: wall, floor, ceiling, furniture, general")) -> dict:
    """Get list of available materials"""
    materials = get_all_materials(category)
    return {
        "count": len(materials),
        "materials": materials
    }


# =============================================================================
# Room Acoustics Analysis Endpoints
# =============================================================================

@router.post("/analyze-with-materials")
def analyze_with_materials(
        audio_file: UploadFile = File(...),
        room_data: str = Form(...)
) -> dict:
    """
    Analyze recording with room configuration including materials.

    This endpoint accepts an audio file and room configuration JSON,
    performs acoustic analysis, and returns RT60, clarity indices,
    and other acoustic metrics along with predicted values based on
    room geometry and materials.

    The room_data can be in frontend format (with nested structure)
    or in direct acoustic format.
    """
    room_dict = json.loads(room_data)

    # Check if frontend format
    if "message" in room_dict or ("data" in room_dict and "room_model" in room_dict.get("data", {})):
        room_dict = convert_frontend_room_to_acoustic(room_dict)

    room = RoomMeasurement(**room_dict)
    room = resolve_room_materials(room)

    data, fs = sf.read(audio_file.file)

    if data.ndim > 1 and data.shape[1] == 1:
        data = data[:, 0]

    results = analyze_recording(data, fs, room)

    return results


@router.post("/convert-room-json")
def convert_room_json(room_json: dict) -> dict:
    """
    Convert frontend room JSON to acoustic format.

    This utility endpoint converts the frontend room model format
    to the internal acoustic measurement format.
    """
    try:
        converted = convert_frontend_room_to_acoustic(room_json)
        return {
            "status": "success",
            "converted_room_data": converted
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Conversion error: {str(e)}")


# =============================================================================
# Sweep Generation Endpoints
# =============================================================================

@router.post("/generate-sweep")
def generate_sweep(
        start_freq: float = Query(default=20.0, ge=20.0, le=20000.0, description="Starting frequency in Hz"),
        end_freq: float = Query(default=20000.0, ge=20.0, le=20000.0, description="Ending frequency in Hz"),
        duration: float = Query(default=3.0, ge=0.5, le=30.0, description="Sweep duration in seconds"),
        sample_rate: int = Query(default=48000, ge=8000, le=192000, description="Sample rate in Hz"),
        include_chirps: bool = Query(default=True, description="Add sync chirps at start and end")
) -> FileResponse:
    """
    Generate logarithmic sine sweep with optional sync chirps.

    Parameters:
    - start_freq: Starting frequency in Hz (default: 20)
    - end_freq: Ending frequency in Hz (default: 20000)
    - duration: Sweep duration in seconds (default: 3.0)
    - sample_rate: Sample rate in Hz (default: 48000)
    - include_chirps: Add sync chirps at start and end (default: True)

    Returns:
    - WAV file with sweep (and chirps if enabled)
    """
    if include_chirps:
        # Generate sweep with sync chirps
        full_signal = generate_sweep_with_chirps(start_freq, end_freq, duration, sample_rate)
    else:
        # Generate plain sweep
        sweep = generate_log_sweep(start_freq, end_freq, duration, sample_rate)

        # Add silence before and after
        silence_duration = 0.5
        silence = np.zeros(int(silence_duration * sample_rate))
        full_signal = np.concatenate([silence, sweep, silence])

    # Convert to 16-bit PCM
    full_signal_int = (full_signal * 32767).astype(np.int16)

    # Save to temporary file
    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix='.wav')
    sf.write(temp_file.name, full_signal_int, sample_rate)

    filename = f'sweep_{start_freq}_{end_freq}Hz_{duration}s{"_sync" if include_chirps else ""}.wav'

    return FileResponse(
        temp_file.name,
        media_type='audio/wav',
        filename=filename,
        headers={
            "Content-Disposition": f"attachment; filename={filename}",
            "X-Chirps-Included": str(include_chirps),
            "X-Sweep-Duration": str(duration),
            "X-Chirp-Duration": "0.1" if include_chirps else "0"
        }
    )


@router.get("/sweep-info")
def sweep_info() -> dict:
    """Information about sweep generation and sync chirps"""
    return {
        "description": "Generate logarithmic sine sweep for room acoustic measurements",
        "sync_chirps": {
            "purpose": "Automatic synchronization and boundary detection",
            "description": "Short chirps (1-2 kHz, 100ms) added before and after sweep",
            "benefits": [
                "Automatic detection of sweep boundaries in recording",
                "Handles timing variations between playback and recording",
                "Removes need for manual alignment",
                "Compensates for device latency"
            ],
            "structure": "start_chirp (100ms) + silence (200ms) + sweep (duration) + silence (200ms) + end_chirp (100ms)"
        },
        "usage": {
            "1_generate": "POST /v1/generate-sweep?duration=5&include_chirps=true",
            "2_playback": "Play generated sweep through speakers",
            "3_record": "Record with microphone (start before playback, stop after)",
            "4_analyze": "POST /v1/analyze-with-materials - chirps detected automatically",
            "note": "Recording must capture full signal including both chirps"
        },
        "parameters": {
            "start_freq": {"default": 20.0, "unit": "Hz", "description": "Sweep start frequency"},
            "end_freq": {"default": 20000.0, "unit": "Hz", "description": "Sweep end frequency"},
            "duration": {"default": 3.0, "unit": "s", "description": "Sweep duration (not including chirps)"},
            "sample_rate": {"default": 48000, "unit": "Hz", "description": "Audio sample rate"},
            "include_chirps": {"default": True, "type": "bool", "description": "Add sync chirps"}
        },
        "timing": {
            "without_chirps": "silence (0.5s) + sweep (duration) + silence (0.5s)",
            "with_chirps": "start_chirp (0.1s) + silence (0.2s) + sweep (duration) + silence (0.2s) + end_chirp (0.1s)",
            "total_with_chirps": "duration + 0.6s"
        }
    }



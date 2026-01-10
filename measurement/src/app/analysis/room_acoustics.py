"""
Signal processing functions for room acoustics measurements.

Includes chirp generation, sweep generation, IR extraction, and acoustic metrics.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy.signal import butter, sosfilt, find_peaks
from scipy.ndimage import uniform_filter1d

from .materials import (
    RoomMeasurement,
    calculate_room_volume,
    calculate_surface_areas,
    calculate_total_absorption,
    predict_rt60_sabine,
    get_speed_of_sound,
    calculate_distance,
)


# -------------------------
# Signal Generation Functions
# -------------------------
def generate_sync_chirp(duration: float, fs: int, start_freq: float = 1000, end_freq: float = 2000) -> np.ndarray:
    """Generate a short chirp for synchronization"""
    t = np.arange(0, duration, 1 / fs)
    # Linear chirp
    chirp = np.sin(2 * np.pi * (start_freq * t + (end_freq - start_freq) * t ** 2 / (2 * duration)))

    # Apply envelope to avoid clicks
    envelope = np.hanning(len(chirp))
    chirp = chirp * envelope

    # Normalize
    chirp = chirp / np.max(np.abs(chirp))

    return chirp


def detect_chirp(signal: np.ndarray, fs: int, chirp_duration: float = 0.1) -> Tuple[Optional[int], Optional[int]]:
    """Detect start and end chirps in the recording using cross-correlation"""
    # Generate reference chirp
    reference_chirp = generate_sync_chirp(chirp_duration, fs)

    # Cross-correlate to find chirps
    correlation = np.correlate(signal, reference_chirp, mode='full')
    correlation = np.abs(correlation)

    # Normalize correlation
    correlation = correlation / np.max(correlation)

    # Find peaks (should be 2: start and end)
    peaks, properties = find_peaks(correlation, height=0.5, distance=int(fs * 1.0))

    if len(peaks) < 2:
        # Fallback: couldn't find both chirps
        return None, None

    # Convert correlation indices to signal indices
    # Correlation mode='full' adds len(reference_chirp)-1 offset
    offset = len(reference_chirp) - 1

    # First peak is start chirp, last peak is end chirp
    start_chirp_idx = peaks[0] - offset
    end_chirp_idx = peaks[-1] - offset

    # Return indices marking the END of start chirp and START of end chirp
    start_idx = start_chirp_idx + len(reference_chirp)
    end_idx = end_chirp_idx

    return start_idx, end_idx


def generate_log_sweep(start_freq: float, end_freq: float, duration: float, fs: int) -> np.ndarray:
    """Generate logarithmic sine sweep"""
    t = np.arange(0, duration, 1 / fs)

    k = duration * start_freq / np.log(end_freq / start_freq)
    l = duration / np.log(end_freq / start_freq)

    phase = 2 * np.pi * k * (np.exp(t / l) - 1)
    sweep = np.sin(phase)

    fade_samples = int(0.01 * fs)
    fade_in = np.linspace(0, 1, fade_samples)
    fade_out = np.linspace(1, 0, fade_samples)

    sweep[:fade_samples] *= fade_in
    sweep[-fade_samples:] *= fade_out

    return sweep


def generate_sweep_with_chirps(start_freq: float, end_freq: float, duration: float, fs: int,
                               chirp_duration: float = 0.1) -> np.ndarray:
    """Generate sweep with sync chirps at start and end"""
    # Generate main sweep
    sweep = generate_log_sweep(start_freq, end_freq, duration, fs)

    # Generate sync chirps
    start_chirp = generate_sync_chirp(chirp_duration, fs)
    end_chirp = generate_sync_chirp(chirp_duration, fs)

    # Add silence gaps
    gap_duration = 0.2  # 200ms gap
    gap = np.zeros(int(gap_duration * fs))

    # Concatenate: start_chirp + gap + sweep + gap + end_chirp
    full_signal = np.concatenate([
        start_chirp,
        gap,
        sweep,
        gap,
        end_chirp
    ])

    return full_signal


def generate_inverse_filter(sweep: np.ndarray, fs: int) -> np.ndarray:
    """Generate inverse filter for deconvolution"""
    inverse = sweep[::-1]

    n = len(inverse)
    t = np.arange(n) / fs
    envelope = np.exp(-t * 6 / (len(inverse) / fs))
    inverse = inverse * envelope

    inverse = inverse / np.max(np.abs(inverse))

    return inverse


# -------------------------
# IR Extraction Functions
# -------------------------
def extract_ir_from_sweep(recorded: np.ndarray, sweep_params: dict, fs: int) -> Tuple[np.ndarray, float]:
    """Extract IR from recorded sweep with chirp synchronization"""
    chirp_duration = 0.1  # Must match generation

    # Detect chirps to find the sweep boundaries
    start_idx, end_idx = detect_chirp(recorded, fs, chirp_duration)

    if start_idx is None or end_idx is None:
        # Fallback: use entire recording if chirps not found
        print("Warning: Sync chirps not detected, using full recording")
        sweep_recording = recorded
    else:
        # Extract only the sweep between chirps
        sweep_recording = recorded[start_idx:end_idx]

    # Generate the reference sweep (without chirps)
    original_sweep = generate_log_sweep(
        sweep_params['start_freq'],
        sweep_params['end_freq'],
        sweep_params['duration'],
        fs
    )

    # Match lengths (recording might be slightly different)
    min_len = min(len(sweep_recording), len(original_sweep))
    sweep_recording = sweep_recording[:min_len]
    original_sweep = original_sweep[:min_len]

    # Create inverse filter
    inverse_filter = generate_inverse_filter(original_sweep, fs)

    # Deconvolution
    ir = np.convolve(sweep_recording, inverse_filter, mode='same')

    # Find peak
    peak_idx = np.argmax(np.abs(ir))

    # Extract IR
    ir_length = min(int(2 * fs), len(ir) - peak_idx)
    ir_extracted = ir[peak_idx:peak_idx + ir_length]

    # Normalize
    ir_extracted = ir_extracted / np.max(np.abs(ir_extracted))

    direct_delay = peak_idx / fs

    return ir_extracted, direct_delay


def detect_impulse_start(data: np.ndarray, fs: int, threshold_db: float = -20) -> int:
    """Detect impulse start"""
    envelope = np.abs(data)

    window_size = int(0.001 * fs)
    if window_size % 2 == 0:
        window_size += 1

    envelope_smooth = uniform_filter1d(envelope, size=window_size)

    max_val = np.max(envelope_smooth)
    threshold = max_val * 10 ** (threshold_db / 20)

    onset_idx = np.where(envelope_smooth > threshold)[0]
    if len(onset_idx) > 0:
        return int(onset_idx[0])
    return 0


def extract_ir_from_clap(data: np.ndarray, fs: int) -> Tuple[np.ndarray, float]:
    """Extract IR from clap"""
    onset = detect_impulse_start(data, fs, threshold_db=-30)
    ir_length = min(int(3 * fs), len(data) - onset)
    ir = data[onset:onset + ir_length]
    ir = ir / np.max(np.abs(ir))
    return ir, onset / fs


# -------------------------
# Acoustic Metrics Functions
# -------------------------
def compute_rt60(rir: np.ndarray, fs: int) -> Optional[float]:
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
    return float(rt60)


def compute_edt(rir: np.ndarray, fs: int) -> Optional[float]:
    """Early Decay Time"""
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
    return float(edt)


def compute_rt60_bands(rir: np.ndarray, fs: int, bands: Optional[List[int]] = None) -> Dict[int, Optional[float]]:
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


def compute_c50_c80(rir: np.ndarray, fs: int) -> Tuple[float, float]:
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

    return float(c50), float(c80)


def compute_g(rir: np.ndarray) -> float:
    """Strength factor"""
    total_energy = np.sum(rir ** 2)
    if total_energy <= 0:
        return -float('inf')
    return float(10 * np.log10(total_energy))


def compute_d50(rir: np.ndarray, fs: int) -> float:
    """Definition"""
    early = np.sum(rir[:int(0.05 * fs)] ** 2)
    total = np.sum(rir ** 2)

    if total <= 0:
        return 0.0

    return float(early / total)


# -------------------------
# Main Analysis Function
# -------------------------
def analyze_recording(
        data: np.ndarray,
        fs: int,
        room: RoomMeasurement
) -> dict:
    """Analyze recording with materials and furniture"""

    if data.ndim == 1:
        data = data.reshape(-1, 1)

    num_channels = data.shape[1]
    num_mics = len(room.mic_positions)
    num_sources = len(room.speaker_positions)

    if room.audio_channel_mapping:
        if len(room.audio_channel_mapping) != num_channels:
            raise ValueError(f"Channel mapping length mismatch")
        channel_to_mic = room.audio_channel_mapping
    else:
        if num_channels != num_mics:
            channel_to_mic = [0] * num_mics
        else:
            channel_to_mic = list(range(num_mics))

    sound_speed = get_speed_of_sound(room.temperature_celsius)

    total_absorption_1k = calculate_total_absorption(room, 1000)
    volume = calculate_room_volume(room)
    total_surface_area = sum(calculate_surface_areas(room).values())

    if total_surface_area > 0:
        avg_absorption = total_absorption_1k / total_surface_area
    else:
        avg_absorption = 0

    rt60_predicted = predict_rt60_sabine(room, 1000)
    prediction_method = "Sabine"

    rt60_bands_predicted = {}
    for freq in [125, 250, 500, 1000, 2000, 4000]:
        rt60_bands_predicted[freq] = predict_rt60_sabine(room, freq)

    all_metrics = []

    for source_idx, speaker_pos in enumerate(room.speaker_positions):
        for mic_idx, mic_pos in enumerate(room.mic_positions):
            channel_idx = channel_to_mic[mic_idx]
            if channel_idx >= num_channels:
                continue

            channel_data = data[:, channel_idx]

            if room.measurement_type == "clap" or room.measurement_type == "noise_burst":
                ir, direct_delay = extract_ir_from_clap(channel_data, fs)
            elif room.measurement_type == "sine_sweep" or room.measurement_type == "log_sweep":
                sweep_params = {
                    'start_freq': room.sweep_start_freq or 20.0,
                    'end_freq': room.sweep_end_freq or 20000.0,
                    'duration': room.sweep_duration or 3.0
                }
                ir, direct_delay = extract_ir_from_sweep(channel_data, sweep_params, fs)
            else:
                ir = channel_data
                direct_delay = 0

            distance = calculate_distance(speaker_pos, mic_pos)

            expected_delay_ms = (distance / sound_speed) * 1000
            actual_delay_ms = direct_delay * 1000 if direct_delay > 0 else None

            rt60_measured = compute_rt60(ir, fs)
            rt60_bands_measured = compute_rt60_bands(ir, fs)
            c50, c80 = compute_c50_c80(ir, fs)
            g = compute_g(ir)
            d50 = compute_d50(ir, fs)
            edt = compute_edt(ir, fs)

            metrics = {
                "RT60": rt60_measured,
                "RT60_bands": rt60_bands_measured,
                "RT60_predicted": rt60_predicted,
                "C50": c50,
                "C80": c80,
                "G": g,
                "D50": d50,
                "EDT": edt,
                "distance_m": distance,
                "direct_sound_delay_ms": actual_delay_ms,
                "total_absorption_sabins": total_absorption_1k,
                "source_index": source_idx,
                "mic_index": mic_idx
            }

            interpretation = {}
            if rt60_measured and rt60_predicted:
                diff_percent = abs(rt60_measured - rt60_predicted) / rt60_predicted * 100
                interpretation["rt60_comparison"] = {
                    "measured": round(rt60_measured, 2),
                    "predicted": round(rt60_predicted, 2),
                    "difference_percent": round(diff_percent, 1),
                    "method": prediction_method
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

            if c50 > 2:
                interpretation["speech_clarity"] = "Excellent"
            elif c50 > 0:
                interpretation["speech_clarity"] = "Good"
            else:
                interpretation["speech_clarity"] = "Poor"

            all_metrics.append({
                "source_index": source_idx,
                "mic_index": mic_idx,
                "source_position": {"x": speaker_pos.x, "y": speaker_pos.y, "z": speaker_pos.z},
                "mic_position": {"x": mic_pos.x, "y": mic_pos.y, "z": mic_pos.z},
                "audio_channel": channel_idx,
                "metrics": metrics,
                "interpretation": interpretation
            })

    if len(all_metrics) > 1:
        rt60_values = [m["metrics"]["RT60"] for m in all_metrics if m["metrics"]["RT60"]]
        overall_stats = {
            "num_source_mic_pairs": len(all_metrics),
            "avg_rt60": float(np.mean(rt60_values)) if rt60_values else None,
            "std_rt60": float(np.std(rt60_values)) if rt60_values else None,
            "min_rt60": float(np.min(rt60_values)) if rt60_values else None,
            "max_rt60": float(np.max(rt60_values)) if rt60_values else None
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
            "num_audio_channels": num_channels
        }
    }


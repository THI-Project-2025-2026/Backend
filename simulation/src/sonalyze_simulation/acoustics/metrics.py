from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class BasicMetrics:
    rt60_s: float | None
    t20_s: float | None
    t30_s: float | None
    edt_s: float | None
    d50: float | None
    c50_db: float | None
    c80_db: float | None
    drr_db: float | None
    g_db: float | None


def _safe_db(x: float) -> float:
    return float(10.0 * np.log10(max(x, 1e-20)))


def _schroeder_edc_db(ir: np.ndarray) -> np.ndarray:
    """Internal helper for computing Schroeder EDC in dB."""
    energy = np.square(ir.astype(float))
    edc = np.cumsum(energy[::-1])[::-1]
    if not np.isfinite(edc).all() or edc[0] <= 0:
        return np.full_like(edc, fill_value=np.nan, dtype=float)
    edc /= edc[0]
    return 10.0 * np.log10(np.maximum(edc, 1e-20))


def compute_schroeder_edc(ir: np.ndarray) -> np.ndarray:
    """Compute Schroeder Energy Decay Curve (EDC) in dB.
    
    The Schroeder curve L(t) shows how energy decays over time in a room:
    1. Compute squared impulse response: h²(t) (momentane Energie)
    2. Backward cumulative sum: E(t) = ∫[t→∞] h²(τ) dτ (rückwärts integriert)
    3. Normalize to 0 dB at start
    4. Convert to dB: L(t) = 10·log₁₀(E(t))
    
    Args:
        ir: Impulse response array
        
    Returns:
        Schroeder EDC in dB, same length as input
    """
    if ir.size == 0:
        return np.array([], dtype=float)
    
    # Find peak (direct sound) and use tail for better SNR
    peak_idx = int(np.argmax(np.abs(ir)))
    tail = ir[peak_idx:]
    
    edc_db = _schroeder_edc_db(tail)
    
    # Pad with zeros before peak
    if peak_idx > 0:
        padding = np.full(peak_idx, fill_value=edc_db[0] if edc_db.size > 0 else 0.0)
        edc_db = np.concatenate([padding, edc_db])
    
    return edc_db


def compute_ideal_schroeder_edc(num_samples: int, sample_rate_hz: int, rt60_s: float) -> np.ndarray:
    """Generate ideal Schroeder curve based on theoretical RT60 decay.
    
    The ideal curve follows exponential decay: L(t) = -60 * t / RT60
    This represents a perfectly diffuse room with uniform energy decay.
    
    Args:
        num_samples: Number of time samples to generate
        sample_rate_hz: Sample rate in Hz
        rt60_s: Reverberation time (RT60) in seconds
        
    Returns:
        Ideal Schroeder EDC in dB, length num_samples
    """
    if num_samples <= 0 or rt60_s <= 0:
        return np.array([], dtype=float)
    
    # Time axis in seconds
    time_s = np.arange(num_samples) / sample_rate_hz
    
    # Ideal decay: L(t) = -60 * t / RT60
    # Clamp to minimum of -60 dB to avoid excessive negative values
    ideal_edc_db = -60.0 * time_s / rt60_s
    ideal_edc_db = np.maximum(ideal_edc_db, -60.0)
    
    return ideal_edc_db


def _linear_rt_from_range(edc_db: np.ndarray, fs: int, db_hi: float, db_lo: float) -> float | None:
    if edc_db.size < 8 or not np.isfinite(edc_db).any():
        return None

    idx = np.where((edc_db <= db_hi) & (edc_db >= db_lo))[0]
    if idx.size < 8:
        return None

    t = idx.astype(float) / float(fs)
    y = edc_db[idx].astype(float)

    slope, intercept = np.polyfit(t, y, deg=1)
    if not np.isfinite(slope) or slope >= 0:
        return None

    return float(-60.0 / slope)


def _compute_tx(edc_db: np.ndarray, fs: int, db_hi: float, db_lo: float) -> float | None:
    """Generalized Txx helper using an EDC dB range."""
    return _linear_rt_from_range(edc_db, fs=fs, db_hi=db_hi, db_lo=db_lo)


def compute_rt60(ir: np.ndarray, fs: int) -> float | None:
    if ir.size == 0:
        return None

    peak = int(np.argmax(np.abs(ir)))
    tail = ir[peak:]
    edc_db = _schroeder_edc_db(tail)

    # Prefer T30 if possible (-5..-35 dB), else T20 (-5..-25 dB)
    rt60 = _compute_tx(edc_db, fs=fs, db_hi=-5.0, db_lo=-35.0)
    if rt60 is None:
        rt60 = _compute_tx(edc_db, fs=fs, db_hi=-5.0, db_lo=-25.0)
    return rt60


def compute_t30(ir: np.ndarray, fs: int) -> float | None:
    if ir.size == 0:
        return None

    peak = int(np.argmax(np.abs(ir)))
    tail = ir[peak:]
    edc_db = _schroeder_edc_db(tail)

    return _compute_tx(edc_db, fs=fs, db_hi=-5.0, db_lo=-35.0)


def compute_t20(ir: np.ndarray, fs: int) -> float | None:
    if ir.size == 0:
        return None

    peak = int(np.argmax(np.abs(ir)))
    tail = ir[peak:]
    edc_db = _schroeder_edc_db(tail)

    return _compute_tx(edc_db, fs=fs, db_hi=-5.0, db_lo=-25.0)


def compute_edt(ir: np.ndarray, fs: int) -> float | None:
    if ir.size == 0:
        return None

    peak = int(np.argmax(np.abs(ir)))
    tail = ir[peak:]
    edc_db = _schroeder_edc_db(tail)

    # EDT based on -0..-10 dB region, extrapolated to 60 dB
    rt60 = _linear_rt_from_range(edc_db, fs=fs, db_hi=0.0, db_lo=-10.0)
    return rt60


def compute_dxx(ir: np.ndarray, fs: int, early_ms: float) -> float | None:
    if ir.size == 0:
        return None

    peak = int(np.argmax(np.abs(ir)))
    ir = ir[peak:]

    early_n = int(round((early_ms / 1000.0) * fs))
    early_n = max(1, min(early_n, ir.size))

    e_total = float(np.sum(np.square(ir)))
    if e_total <= 0 or not np.isfinite(e_total):
        return None

    e_early = float(np.sum(np.square(ir[:early_n])))
    return float(e_early / e_total)


def compute_cxx_db(ir: np.ndarray, fs: int, early_ms: float) -> float | None:
    if ir.size == 0:
        return None

    peak = int(np.argmax(np.abs(ir)))
    ir = ir[peak:]

    early_n = int(round((early_ms / 1000.0) * fs))
    early_n = max(1, min(early_n, ir.size))

    e_early = float(np.sum(np.square(ir[:early_n])))
    e_late = float(np.sum(np.square(ir[early_n:])))
    if e_early <= 0 or not np.isfinite(e_early) or not np.isfinite(e_late):
        return None

    return _safe_db(e_early / max(e_late, 1e-20))


def compute_drr_db(ir: np.ndarray, fs: int, direct_ms: float = 2.5) -> float | None:
    if ir.size == 0:
        return None

    peak = int(np.argmax(np.abs(ir)))
    ir = ir[peak:]

    n_direct = int(round((direct_ms / 1000.0) * fs))
    n_direct = max(1, min(n_direct, ir.size))

    e_direct = float(np.sum(np.square(ir[:n_direct])))
    e_reverb = float(np.sum(np.square(ir[n_direct:])))

    if e_direct <= 0 or not np.isfinite(e_direct) or not np.isfinite(e_reverb):
        return None

    return _safe_db(e_direct / max(e_reverb, 1e-20))


def compute_strength_g(ir: np.ndarray, fs: int, reference_distance_m: float = 10.0) -> float | None:
    """Compute strength G (ISO 3382) using broadband energy reference at given distance.

    G = 10 * log10(E_total / E_ref), with E_ref = 1 / (4 * pi * r^2).
    """
    if ir.size == 0 or reference_distance_m <= 0:
        return None

    peak = int(np.argmax(np.abs(ir)))
    ir = ir[peak:]

    e_total = float(np.sum(np.square(ir)))
    if e_total <= 0 or not np.isfinite(e_total):
        return None

    ref_energy = 1.0 / (4.0 * np.pi * reference_distance_m**2)
    return _safe_db(e_total / max(ref_energy, 1e-20))


def compute_basic_metrics(ir: np.ndarray, fs: int) -> BasicMetrics:
    return BasicMetrics(
        rt60_s=compute_rt60(ir, fs=fs),
        t20_s=compute_t20(ir, fs=fs),
        t30_s=compute_t30(ir, fs=fs),
        edt_s=compute_edt(ir, fs=fs),
        d50=compute_dxx(ir, fs=fs, early_ms=50.0),
        c50_db=compute_cxx_db(ir, fs=fs, early_ms=50.0),
        c80_db=compute_cxx_db(ir, fs=fs, early_ms=80.0),
        drr_db=compute_drr_db(ir, fs=fs),
        g_db=compute_strength_g(ir, fs=fs),
    )


def compute_sti_best_effort(ir: np.ndarray, fs: int) -> tuple[float | None, str | None, str | None]:
    """Best-effort STI.

    STI is non-trivial to compute correctly (band filtering, modulation frequencies, noise).
    If pyroomacoustics exposes an STI helper in your installed version, we use it.
    Otherwise we return null with a warning.
    """

    try:
        import pyroomacoustics as pra

        sti_fn = None
        if hasattr(pra, "acoustics") and hasattr(pra.acoustics, "sti"):
            sti_fn = pra.acoustics.sti
        elif hasattr(pra, "sti"):
            sti_fn = pra.sti

        if sti_fn is None:
            return None, None, "STI not available (no STI function found in pyroomacoustics)."

        value = float(sti_fn(ir, fs))
        if not np.isfinite(value):
            return None, "pyroomacoustics", "STI computation returned non-finite value."

        return value, "pyroomacoustics", None

    except Exception as exc:  # noqa: BLE001
        return None, None, f"STI computation failed: {type(exc).__name__}: {exc}"

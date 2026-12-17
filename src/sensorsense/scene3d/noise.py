"""Deterministic value-noise fBm on numpy arrays.

Integer hashing (uint64 arithmetic) makes the result identical on every platform and numpy
version, so a scene config + seed always rebuilds the same terrain.
"""

from __future__ import annotations

import numpy as np

_M1 = np.uint64(0x9E3779B97F4A7C15)
_M2 = np.uint64(0xBF58476D1CE4E5B9)
_M3 = np.uint64(0x94D049BB133111EB)
_MASK = np.uint64(0xFFFFFFFFFFFFFFFF)


def _hash01(ix: np.ndarray, iy: np.ndarray, seed: int) -> np.ndarray:
    """splitmix64 of (ix, iy, seed) -> uniform floats in [0, 1)."""
    with np.errstate(over="ignore"):
        h = (ix.astype(np.int64).astype(np.uint64) * _M1
             + iy.astype(np.int64).astype(np.uint64) * _M2
             + np.uint64(seed & 0xFFFFFFFF) * _M3) & _MASK
        h ^= h >> np.uint64(30)
        h *= _M2
        h ^= h >> np.uint64(27)
        h *= _M3
        h ^= h >> np.uint64(31)
    return (h >> np.uint64(11)).astype(np.float64) / float(1 << 53)


def value_noise(x: np.ndarray, y: np.ndarray, seed: int) -> np.ndarray:
    """Smooth (quintic) value noise in [0, 1) on a unit lattice."""
    fx0, fy0 = np.floor(x), np.floor(y)
    fx, fy = x - fx0, y - fy0
    ix, iy = fx0.astype(np.int64), fy0.astype(np.int64)
    u = fx * fx * fx * (fx * (fx * 6 - 15) + 10)
    v = fy * fy * fy * (fy * (fy * 6 - 15) + 10)
    a, b = _hash01(ix, iy, seed), _hash01(ix + 1, iy, seed)
    c, d = _hash01(ix, iy + 1, seed), _hash01(ix + 1, iy + 1, seed)
    top = a + (b - a) * u
    return top + (c + (d - c) * u - top) * v


def fbm(x: np.ndarray, y: np.ndarray, *, seed: int, wavelength: float, octaves: int = 5,
        gain: float = 0.5, lacunarity: float = 2.03, ridged: bool = False) -> np.ndarray:
    """Fractal sum of value noise, roughly in [-1, 1] (ridged: [0, 1], sharp crests).

    Each octave is rotated (~37 deg) so lattice axes do not line up into visible streaks.
    """
    total = np.zeros(np.broadcast(x, y).shape)
    norm, amp, freq = 0.0, 1.0, 1.0 / wavelength
    cos, sin = np.cos(0.65), np.sin(0.65)
    px, py = np.asarray(x, float), np.asarray(y, float)
    for o in range(octaves):
        n = value_noise(px * freq + 17.3 * o, py * freq - 9.1 * o, seed + 101 * o)
        if ridged:
            n = (1.0 - np.abs(2.0 * n - 1.0)) ** 2
        else:
            n = 2.0 * n - 1.0
        total += amp * n
        norm += amp
        amp *= gain
        freq *= lacunarity
        px, py = px * cos - py * sin, px * sin + py * cos
    return total / norm

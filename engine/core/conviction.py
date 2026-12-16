"""Conviction is computed in PYTHON, never by the model.

    conviction = materiality * novelty * source_factor(source_weight) * corroboration_factor
    corroboration_factor = min(1.0, 0.7 + 0.1 * corroboration_count)

DEVIATION from the brief (D-07): the brief multiplies by the raw source weight. With the brief's
own numbers (seed weight 0.5, min_conviction 0.62, corroboration 1 -> 0.8) the maximum reachable
conviction is 0.5 * 0.8 = 0.40 < 0.62, so nothing could ever trade and, because weights only move
on outcomes, nothing could ever learn. We keep the *shape* (conviction is proportional to source
trust) but make 0.5 the neutral weight: source_factor = clamp(2 * weight, 0.2, 1.3).
  weight 0.5 -> 1.0 (neutral)   weight 0.2 -> 0.4 (heavily discounted)   weight 0.65+ -> 1.3 (cap)
"""
from __future__ import annotations


def source_factor(weight: float) -> float:
    return max(0.2, min(1.3, 2.0 * weight))


def corroboration_factor(count: int) -> float:
    return min(1.0, 0.7 + 0.1 * max(1, count))


def conviction(materiality: float, novelty: float, source_weight: float, corroboration_count: int) -> float:
    c = materiality * novelty * source_factor(source_weight) * corroboration_factor(corroboration_count)
    return round(max(0.0, min(1.0, c)), 4)

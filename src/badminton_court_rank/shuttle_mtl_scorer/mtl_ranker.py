"""Dual-objective MTL scoring, IPS debiasing, max-shift softmax, and OOD rejection."""

from __future__ import annotations

import math
from typing import Mapping, Sequence

from ..court_feature_builder.contracts import (
    CourtFeatureBatch,
    CourtFeatureVector,
    FeatureReferenceStats,
)
from .contracts import (
    MtlScoreBatch,
    MtlScorerConfig,
    ScoredCourtCandidate,
)


def sigmoid(value: float) -> float:
    """Numerically stable logistic sigmoid avoiding overflow on negative inputs."""
    if value >= 0.0:
        z = math.exp(-min(value, 60.0))
        return 1.0 / (1.0 + z)
    z = math.exp(max(value, -60.0))
    return z / (1.0 + z)


def stable_softmax(logits: Sequence[float], temperature: float = 1.0) -> list[float]:
    """Compute temperature-scaled max-shift Softmax probabilities."""
    if not logits:
        return []
    temp = max(1e-3, float(temperature))
    scaled = [float(x) / temp for x in logits]
    max_logit = max(scaled)
    exps = [math.exp(max(-700.0, min(0.0, val - max_logit))) for val in scaled]
    denom = sum(exps)
    if denom <= 0.0 or not math.isfinite(denom):
        uniform = 1.0 / len(logits)
        return [uniform for _ in logits]
    return [val / denom for val in exps]


def compute_ips_weight(
    exposure_propensity: float,
    historical_pos: int,
    propensity_floor: float,
    ips_cap: float,
) -> float:
    """Compute bounded Inverse Propensity Scoring weight to debias position bias."""
    pos_factor = 1.0 / (1.0 + 0.12 * max(0, historical_pos - 1))
    effective_prop = exposure_propensity
    if not math.isfinite(effective_prop) or effective_prop <= 0.0:
        effective_prop = pos_factor
    clamped = max(propensity_floor, min(1.0, effective_prop))
    raw_ips = 1.0 / clamped
    # Smoothly damp extreme tail lift while preserving lower-slot recovery
    damped = 1.0 + 0.35 * (raw_ips - 1.0)
    return min(ips_cap, max(1.0, damped))


def detect_ood_candidate(
    vector: CourtFeatureVector,
    reference_stats: Mapping[str, FeatureReferenceStats],
    z_threshold: float,
) -> tuple[bool, float, str]:
    """Detect out-of-distribution feature profiles via standardized z-score."""
    if not reference_stats:
        return False, 0.0, ""

    observed = {
        "ceiling_height_m": vector.ceiling_height_m,
        "lighting_lux": vector.lighting_lux,
        "distance_km": vector.distance_km,
        "hourly_price_cny": vector.hourly_price_cny,
        "cancel_rate": vector.cancel_rate,
    }
    max_z = 0.0
    worst_field = ""
    for field_name, val in observed.items():
        stat = reference_stats.get(field_name)
        if stat is None:
            continue
        z_val = abs(val - stat.mean) / max(1e-6, stat.std)
        if z_val > max_z:
            max_z = z_val
            worst_field = field_name

    if max_z > z_threshold:
        return True, round(max_z, 4), f"ood_{worst_field}_z={max_z:.2f}"
    return False, round(max_z, 4), ""


def score_feature_batch(
    feature_batch: CourtFeatureBatch,
    config: MtlScorerConfig,
    reference_stats: Mapping[str, FeatureReferenceStats] | None = None,
) -> MtlScoreBatch:
    """Score court candidates on booking & rebook towers with IPS, softmax, and OOD guard."""
    if feature_batch.empty_guard_triggered or not feature_batch.items:
        return MtlScoreBatch(
            request_id=feature_batch.request_id,
            items=(),
            ood_rejected_count=0,
            max_ips_weight=1.0,
            softmax_entropy=0.0,
            degraded_mode=True,
            degraded_reason=feature_batch.degraded_reason or "empty_candidates",
        )

    stats = dict(reference_stats or {})
    raw_logits: list[float] = []
    intermediate: list[dict[str, object]] = []
    ood_count = 0

    for vec in feature_batch.items:
        nf = vec.normalized_features
        is_ood, max_z, ood_reason = detect_ood_candidate(vec, stats, config.ood_z_threshold)

        # Tower 1: immediate booking intent (proximity, vacancy, price, match, CTR)
        book_logit = (
            1.45 * nf["proximity_norm"]
            + 1.15 * nf["vacancy_ratio"]
            + 0.85 * nf["affordability_norm"]
            + 0.70 * nf["surface_match"]
            + 1.10 * nf["historical_ctr"]
            - 0.65
        )
        # Tower 2: repeat re-booking retention (maple/pvc quality, ceiling, lux, reliability)
        rebook_logit = (
            1.50 * nf["surface_quality"]
            + 1.10 * nf["ceiling_norm"]
            + 0.85 * nf["lighting_norm"]
            + 1.25 * nf["reliability_norm"]
            + 1.05 * nf["historical_rebook"]
            - 1.05
        )
        p_book = sigmoid(book_logit)
        p_rebook = sigmoid(rebook_logit)
        ips_weight = compute_ips_weight(
            exposure_propensity=vec.exposure_propensity,
            historical_pos=vec.historical_pos,
            propensity_floor=config.propensity_floor,
            ips_cap=config.ips_cap,
        )

        if is_ood:
            ood_count += 1
            debiased = config.ood_fallback_prior
            combined_logit = math.log(max(1e-4, debiased) / max(1e-4, 1.0 - debiased))
        else:
            blended_prob = config.booking_weight * p_book + config.rebook_weight * p_rebook
            # Apply bounded IPS exposure recovery factor without violating [0, 1.5] range
            ips_boost = 1.0 + 0.14 * (ips_weight - 1.0)
            debiased = min(0.999, blended_prob * ips_boost)
            combined_logit = config.booking_weight * book_logit + config.rebook_weight * rebook_logit

        # Sold-out courts (0 vacant) are heavily suppressed so bookable courts surface first.
        if vec.vacant_court_count <= 0:
            debiased *= 0.15
            combined_logit -= 4.0

        # M0: courts that are expired or physically unreachable at query time are
        # hard-suppressed so they can never outrank a reachable, bookable court.
        if not vec.is_query_bookable:
            debiased *= 0.15
            combined_logit -= 4.0

        raw_logits.append(combined_logit)
        intermediate.append(
            {
                "vec": vec,
                "raw_logit": combined_logit,
                "p_book": p_book,
                "p_rebook": p_rebook,
                "ips_weight": ips_weight,
                "debiased": debiased,
                "is_ood": is_ood,
                "max_z": max_z,
                "ood_reason": ood_reason,
                "book_logit": book_logit,
                "rebook_logit": rebook_logit,
            }
        )

    probs = stable_softmax(raw_logits, temperature=config.temperature)
    scored_items: list[ScoredCourtCandidate] = []
    entropy = 0.0
    max_ips = 1.0

    for entry, prob in zip(intermediate, probs):
        vec = entry["vec"]  # type: ignore[assignment]
        ips_w = float(entry["ips_weight"])  # type: ignore[arg-type]
        max_ips = max(max_ips, ips_w)
        if prob > 1e-12:
            entropy -= prob * math.log(prob)
        scored_items.append(
            ScoredCourtCandidate(
                court_id=vec.court_id,
                venue_id=vec.venue_id,
                venue_name=vec.venue_name,
                district_code=vec.district_code,
                brand_code=vec.brand_code,
                surface_type=vec.surface_type,
                vacant_court_count=vec.vacant_court_count,
                slot_start_hhmm=vec.slot_start_hhmm,
                minutes_to_kickoff=vec.minutes_to_kickoff,
                raw_logit=round(float(entry["raw_logit"]), 6),  # type: ignore[arg-type]
                p_book=round(float(entry["p_book"]), 6),  # type: ignore[arg-type]
                p_rebook=round(float(entry["p_rebook"]), 6),  # type: ignore[arg-type]
                ips_weight=round(ips_w, 6),
                debiased_score=round(float(entry["debiased"]), 6),  # type: ignore[arg-type]
                softmax_prob=round(prob, 6),
                is_ood=bool(entry["is_ood"]),
                ood_max_z=float(entry["max_z"]),  # type: ignore[arg-type]
                ood_reason=str(entry["ood_reason"]),
                score_breakdown={
                    "book_logit": round(float(entry["book_logit"]), 4),  # type: ignore[arg-type]
                    "rebook_logit": round(float(entry["rebook_logit"]), 4),  # type: ignore[arg-type]
                    "ips_weight": round(ips_w, 4),
                    "softmax_prob": round(prob, 6),
                },
                countdown_refreshed=vec.countdown_refreshed,
                is_query_bookable=vec.is_query_bookable,
                reach_tier=vec.reach_tier,
                distance_over_limit_km=vec.distance_over_limit_km,
                commute_minutes=vec.commute_minutes,
            )
        )

    scored_items.sort(key=lambda item: (-item.debiased_score, item.court_id))
    return MtlScoreBatch(
        request_id=feature_batch.request_id,
        items=tuple(scored_items),
        ood_rejected_count=ood_count,
        max_ips_weight=round(max_ips, 6),
        softmax_entropy=round(entropy, 6),
        degraded_mode=bool(feature_batch.degraded_reason) or ood_count > 0,
        degraded_reason=feature_batch.degraded_reason or ("ood_rejected" if ood_count > 0 else ""),
    )

"""Feature sanitization, surface quality encoding, and batch normalization algorithms."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .contracts import (
    CourtCandidateInput,
    CourtFeatureBatch,
    CourtFeatureVector,
    FeatureReferenceStats,
)

DEFAULT_SURFACE_SCORES: dict[str, float] = {
    "wooden_maple": 1.0,
    "pvc_mat": 0.86,
    "wooden_composite": 0.82,
    "synthetic_acrylic": 0.55,
    "concrete_painted": 0.25,
}


def sanitize_float(
    value: Any,
    fallback: float,
    field_name: str,
    sanitized_log: list[str],
    min_bound: float | None = None,
    max_bound: float | None = None,
) -> float:
    """Parse finite numeric values and record any fallback or bound clamping."""
    if value is None or isinstance(value, bool):
        sanitized_log.append(field_name)
        return fallback
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        sanitized_log.append(field_name)
        return fallback
    if not math.isfinite(parsed):
        sanitized_log.append(field_name)
        return fallback
    if min_bound is not None and parsed < min_bound:
        sanitized_log.append(field_name)
        return min_bound
    if max_bound is not None and parsed > max_bound:
        sanitized_log.append(field_name)
        return max_bound
    return parsed


def sanitize_int(
    value: Any,
    fallback: int,
    field_name: str,
    sanitized_log: list[str],
    min_bound: int | None = None,
    max_bound: int | None = None,
) -> int:
    """Parse finite integer values with explicit fallback tracking."""
    if value is None or isinstance(value, bool):
        sanitized_log.append(field_name)
        return fallback
    try:
        parsed_f = float(value)
    except (TypeError, ValueError):
        sanitized_log.append(field_name)
        return fallback
    if not math.isfinite(parsed_f):
        sanitized_log.append(field_name)
        return fallback
    parsed = int(round(parsed_f))
    if min_bound is not None and parsed < min_bound:
        sanitized_log.append(field_name)
        return min_bound
    if max_bound is not None and parsed > max_bound:
        sanitized_log.append(field_name)
        return max_bound
    return parsed


def build_feature_batch(
    request_id: str,
    candidates: Sequence[CourtCandidateInput],
    surface_scores: Mapping[str, float] | None = None,
    reference_stats: Mapping[str, FeatureReferenceStats] | None = None,
    preferred_surface: str = "",
) -> CourtFeatureBatch:
    """Construct normalized court feature vectors with empty-candidate protection."""
    if not candidates:
        return CourtFeatureBatch(
            request_id=request_id,
            items=(),
            empty_guard_triggered=True,
            degraded_reason="empty_candidates",
            sanitized_field_count=0,
            feature_summary={"candidate_count": 0.0},
        )

    surfaces = dict(DEFAULT_SURFACE_SCORES)
    if surface_scores:
        surfaces.update({k.lower(): float(v) for k, v in surface_scores.items()})

    stats = dict(reference_stats or {})
    pref = preferred_surface.strip().lower()
    raw_vectors: list[CourtFeatureVector] = []
    total_sanitized = 0

    for idx, cand in enumerate(candidates):
        sanitized: list[str] = []
        court_id = cand.court_id or f"CT-AUTO-{idx + 1:03d}"
        if not cand.court_id:
            sanitized.append("court_id")

        surface_key = cand.surface_type.lower()
        if surface_key not in surfaces:
            sanitized.append("surface_type")
            surface_quality = 0.45
        else:
            surface_quality = surfaces[surface_key]

        ceiling_h = sanitize_float(
            cand.ceiling_height_m,
            fallback=stats["ceiling_height_m"].mean if "ceiling_height_m" in stats else 9.5,
            field_name="ceiling_height_m",
            sanitized_log=sanitized,
            min_bound=3.0,
        )
        lux = sanitize_float(
            cand.lighting_lux,
            fallback=stats["lighting_lux"].mean if "lighting_lux" in stats else 500.0,
            field_name="lighting_lux",
            sanitized_log=sanitized,
            min_bound=50.0,
        )
        distance = sanitize_float(
            cand.distance_km,
            fallback=stats["distance_km"].mean if "distance_km" in stats else 4.0,
            field_name="distance_km",
            sanitized_log=sanitized,
            min_bound=0.05,
        )
        price = sanitize_float(
            cand.hourly_price_cny,
            fallback=stats["hourly_price_cny"].mean if "hourly_price_cny" in stats else 115.0,
            field_name="hourly_price_cny",
            sanitized_log=sanitized,
            min_bound=20.0,
        )
        total_courts = sanitize_int(
            cand.total_court_count,
            fallback=8,
            field_name="total_court_count",
            sanitized_log=sanitized,
            min_bound=1,
            max_bound=64,
        )
        vacant_courts = sanitize_int(
            cand.vacant_court_count,
            fallback=0,
            field_name="vacant_court_count",
            sanitized_log=sanitized,
            min_bound=0,
            max_bound=total_courts,
        )
        cancel_rate = sanitize_float(
            cand.cancel_rate,
            fallback=0.06,
            field_name="cancel_rate",
            sanitized_log=sanitized,
            min_bound=0.0,
            max_bound=1.0,
        )
        hist_pos = sanitize_int(
            cand.historical_pos,
            fallback=idx + 1,
            field_name="historical_pos",
            sanitized_log=sanitized,
            min_bound=1,
            max_bound=100,
        )
        propensity = sanitize_float(
            cand.exposure_propensity,
            fallback=0.5,
            field_name="exposure_propensity",
            sanitized_log=sanitized,
            min_bound=0.0,
            max_bound=1.0,
        )
        # M0 query-time refresh takes precedence over the stale source countdown.
        countdown_source = cand.minutes_to_kickoff
        countdown_refreshed = False
        if cand.refreshed_minutes_to_kickoff is not None and not isinstance(
            cand.refreshed_minutes_to_kickoff, bool
        ):
            try:
                refreshed_val = float(cand.refreshed_minutes_to_kickoff)
            except (TypeError, ValueError):
                refreshed_val = float("nan")
            if math.isfinite(refreshed_val):
                countdown_source = cand.refreshed_minutes_to_kickoff
                countdown_refreshed = True
        minutes_left = sanitize_int(
            countdown_source,
            fallback=60,
            field_name="minutes_to_kickoff",
            sanitized_log=sanitized,
            min_bound=-240,
            max_bound=1440,
        )
        hist_ctr = sanitize_float(
            cand.historical_ctr,
            fallback=0.22,
            field_name="historical_ctr",
            sanitized_log=sanitized,
            min_bound=0.0,
            max_bound=1.0,
        )
        hist_rebook = sanitize_float(
            cand.historical_rebook,
            fallback=0.40,
            field_name="historical_rebook",
            sanitized_log=sanitized,
            min_bound=0.0,
            max_bound=1.0,
        )

        over_limit = sanitize_float(
            cand.distance_over_limit_km,
            fallback=0.0,
            field_name="distance_over_limit_km",
            sanitized_log=[],
            min_bound=0.0,
        )
        commute_mins = sanitize_float(
            cand.commute_minutes,
            fallback=0.0,
            field_name="commute_minutes",
            sanitized_log=[],
            min_bound=0.0,
        )
        is_bookable = bool(cand.is_query_bookable) if cand.is_query_bookable is not None else True
        reach_tier = cand.reach_tier.strip() if isinstance(cand.reach_tier, str) else ""

        ceiling_norm = min(1.0, max(0.0, (ceiling_h - 6.0) / 8.0))
        lighting_norm = min(1.0, max(0.0, (lux - 200.0) / 600.0))
        proximity_norm = 1.0 / (1.0 + 0.35 * distance)
        vacancy_ratio = float(vacant_courts) / float(max(1, total_courts))
        affordability_norm = min(1.0, max(0.0, 1.0 - (price - 50.0) / 180.0))
        reliability_norm = max(0.0, 1.0 - cancel_rate)
        surface_match = 1.0 if pref and surface_key == pref else (0.5 if not pref else 0.0)

        norm_map = {
            "surface_quality": round(surface_quality, 6),
            "ceiling_norm": round(ceiling_norm, 6),
            "lighting_norm": round(lighting_norm, 6),
            "proximity_norm": round(proximity_norm, 6),
            "vacancy_ratio": round(vacancy_ratio, 6),
            "affordability_norm": round(affordability_norm, 6),
            "reliability_norm": round(reliability_norm, 6),
            "surface_match": round(surface_match, 6),
            "historical_ctr": round(hist_ctr, 6),
            "historical_rebook": round(hist_rebook, 6),
        }
        total_sanitized += len(sanitized)
        raw_vectors.append(
            CourtFeatureVector(
                court_id=court_id,
                venue_id=cand.venue_id or f"VN-AUTO-{idx + 1:03d}",
                venue_name=cand.venue_name,
                district_code=cand.district_code,
                brand_code=cand.brand_code,
                surface_type=surface_key,
                surface_quality=surface_quality,
                ceiling_height_m=ceiling_h,
                lighting_lux=lux,
                distance_km=distance,
                hourly_price_cny=price,
                vacant_court_count=vacant_courts,
                total_court_count=total_courts,
                cancel_rate=cancel_rate,
                historical_pos=hist_pos,
                exposure_propensity=propensity,
                slot_start_hhmm=cand.slot_start_hhmm,
                minutes_to_kickoff=minutes_left,
                historical_ctr=hist_ctr,
                historical_rebook=hist_rebook,
                normalized_features=norm_map,
                sanitized_fields=tuple(sanitized),
                preferred_surface_match=surface_match,
                countdown_refreshed=countdown_refreshed,
                is_query_bookable=is_bookable,
                reach_tier=reach_tier,
                distance_over_limit_km=over_limit,
                commute_minutes=commute_mins,
            )
        )

    avg_vacancy = sum(v.normalized_features["vacancy_ratio"] for v in raw_vectors) / len(raw_vectors)
    avg_surface = sum(v.surface_quality for v in raw_vectors) / len(raw_vectors)
    degraded_reason = "sanitized_dirty_fields" if total_sanitized > 0 else ""

    return CourtFeatureBatch(
        request_id=request_id,
        items=tuple(raw_vectors),
        empty_guard_triggered=False,
        degraded_reason=degraded_reason,
        sanitized_field_count=total_sanitized,
        feature_summary={
            "candidate_count": float(len(raw_vectors)),
            "avg_vacancy_ratio": round(avg_vacancy, 4),
            "avg_surface_quality": round(avg_surface, 4),
        },
    )

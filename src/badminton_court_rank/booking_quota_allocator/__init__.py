"""M5 district display quota allocator using the Largest Remainder Method."""

from .contracts import (
    DistrictQuotaAllocation,
    QuotaAllocationResult,
    QuotaConservationError,
    RankedBookingCourt,
)
from .service import BookingQuotaAllocatorService
from .weight_rebaser import (
    DEFAULT_ANCHOR_WEIGHT_SHARE,
    rebase_district_weights,
    resolve_quota_weights,
)

__all__ = [
    "BookingQuotaAllocatorService",
    "DEFAULT_ANCHOR_WEIGHT_SHARE",
    "DistrictQuotaAllocation",
    "QuotaAllocationResult",
    "QuotaConservationError",
    "RankedBookingCourt",
    "rebase_district_weights",
    "resolve_quota_weights",
]

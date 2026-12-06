"""Service facade for M3 venue diversity window with config_hash cache invalidation."""

from __future__ import annotations

from ..court_policy_versions.contracts import PolicySnapshot
from ..shuttle_mtl_scorer.contracts import MtlScoreBatch
from .contracts import DiversityRerankBatch, DiversityWindowRule
from .scatter_reranker import scatter_with_window


class VenueDiversityWindowService:
    """Maintains compiled diversity rules keyed by active policy config_hash."""

    def __init__(self, initial_policy: PolicySnapshot | None = None) -> None:
        base_policy = initial_policy or PolicySnapshot(policy_version="v1.0.0", revision=1, config_hash="default")
        self._rule_cache: dict[str, DiversityWindowRule] = {}
        self._active_hash = ""
        self._refresh_count = 0
        self.on_policy_updated(base_policy)

    def on_policy_updated(self, snapshot: PolicySnapshot) -> None:
        """Invalidate prior cached rule and compile fresh rule when config_hash changes."""
        if snapshot.config_hash != self._active_hash:
            self._rule_cache.clear()
            self._rule_cache[snapshot.config_hash] = DiversityWindowRule.from_policy(snapshot)
            self._active_hash = snapshot.config_hash
            self._refresh_count += 1

    @property
    def active_config_hash(self) -> str:
        """Return currently bound policy config_hash."""
        return self._active_hash

    @property
    def cache_refresh_count(self) -> int:
        """Return number of times rule cache was invalidated and reloaded."""
        return self._refresh_count

    def current_rule(self) -> DiversityWindowRule:
        """Return active compiled DiversityWindowRule."""
        return self._rule_cache[self._active_hash]

    def rerank(
        self,
        score_batch: MtlScoreBatch,
        policy_snapshot: PolicySnapshot | None = None,
    ) -> DiversityRerankBatch:
        """Apply sliding-window diversity reranking, refreshing cache if policy hash changed."""
        if policy_snapshot is not None:
            self.on_policy_updated(policy_snapshot)
        rule = self.current_rule()
        return scatter_with_window(
            score_batch=score_batch,
            rule=rule,
            cache_refresh_count=self._refresh_count,
        )

    def measure_consecutive_runs(self, batch: DiversityRerankBatch) -> dict[str, int]:
        """Measure maximum consecutive identical district and brand runs in reranked list."""
        if not batch.items:
            return {"max_district_run": 0, "max_brand_run": 0}
        max_d, cur_d, prev_d = 0, 0, ""
        max_b, cur_b, prev_b = 0, 0, ""
        for item in batch.items:
            cur_d = cur_d + 1 if item.district_code == prev_d else 1
            prev_d = item.district_code
            max_d = max(max_d, cur_d)

            cur_b = cur_b + 1 if item.brand_code == prev_b else 1
            prev_b = item.brand_code
            max_b = max(max_b, cur_b)
        return {"max_district_run": max_d, "max_brand_run": max_b}

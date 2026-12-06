# 架构与核心设计 · 羽毛球馆场地精排与馆区打散黄金档时效重排 (`badminton_court_rank`)

- **运行栈**：Python 3.11 标准库（CLI + HTTP JSON API + SQLite WAL）

## 子系统与模块边界

| 子系统 | 核心职责 | 核心源码 | 单元测试 |
| --- | --- | --- | --- |
| `court_feature_builder` | 场地材质/层高/照度/空余片数特征构建与空候选保护 | `src/badminton_court_rank/court_feature_builder/__init__.py` `src/badminton_court_rank/court_feature_builder/contracts.py` `src/badminton_court_rank/court_feature_builder/feature_extractor.py` `src/badminton_court_rank/court_feature_builder/service.py` | `tests/test_court_feature_builder.py` |
| `shuttle_mtl_scorer` | 下单率+复订率双目标精排、IPS 纠偏、max-shift Softmax 与 OOD 拒识 | `src/badminton_court_rank/shuttle_mtl_scorer/__init__.py` `src/badminton_court_rank/shuttle_mtl_scorer/contracts.py` `src/badminton_court_rank/shuttle_mtl_scorer/mtl_ranker.py` `src/badminton_court_rank/shuttle_mtl_scorer/service.py` | `tests/test_shuttle_mtl_scorer.py` |
| `venue_diversity_window` | 馆区与连锁品牌滑动打散窗重排与哈希失效刷新 | `src/badminton_court_rank/venue_diversity_window/__init__.py` `src/badminton_court_rank/venue_diversity_window/contracts.py` `src/badminton_court_rank/venue_diversity_window/scatter_reranker.py` `src/badminton_court_rank/venue_diversity_window/service.py` | `tests/test_venue_diversity_window.py` |
| `prime_slot_urgency` | 18:00–22:00 半开黄金档窗口与临近开场加权衰减 | `src/badminton_court_rank/prime_slot_urgency/__init__.py` `src/badminton_court_rank/prime_slot_urgency/contracts.py` `src/badminton_court_rank/prime_slot_urgency/urgency_decay.py` `src/badminton_court_rank/prime_slot_urgency/service.py` | `tests/test_prime_slot_urgency.py` |
| `booking_quota_allocator` | 按馆区展示权重执行最大余额法分配并断言配额守恒 | `src/badminton_court_rank/booking_quota_allocator/__init__.py` `src/badminton_court_rank/booking_quota_allocator/contracts.py` `src/badminton_court_rank/booking_quota_allocator/quota_balancer.py` `src/badminton_court_rank/booking_quota_allocator/service.py` | `tests/test_booking_quota_allocator.py` |
| `court_policy_versions` | SQLite WAL `BEGIN IMMEDIATE` 乐观锁发版/回滚/熔断与哈希广播 | `src/badminton_court_rank/court_policy_versions/__init__.py` `src/badminton_court_rank/court_policy_versions/contracts.py` `src/badminton_court_rank/court_policy_versions/policy_wal_store.py` `src/badminton_court_rank/court_policy_versions/service.py` | `tests/test_court_policy_versions.py` |
| `court_rank_evidence` | 精排与重排因果凭证台账与原子 JSON 导出 | `src/badminton_court_rank/court_rank_evidence/__init__.py` `src/badminton_court_rank/court_rank_evidence/contracts.py` `src/badminton_court_rank/court_rank_evidence/evidence_ledger.py` `src/badminton_court_rank/court_rank_evidence/service.py` | `tests/test_court_rank_evidence.py` |

## 关键工程约束与不变量

| 约束编号 | 边界场景与工程实现 | 实现位置 | 回归测试 |
| --- | --- | --- | --- |
| INV-01 | 黄金档窗口必须采用半开区间 `[18:00, 22:00)`（即 `1080 <= m < 1320`），避免 `22:00` 边界误计入与非法时刻字符串崩溃 | `src/badminton_court_rank/prime_slot_urgency/urgency_decay.py:35` | `tests/test_prime_slot_urgency.py::TestPrimeSlotUrgency::test_half_open_prime_window_boundaries` |
| INV-02 | 按馆区展示配额分配采用 `Decimal` 最大余额法（Hamilton Method），并强制断言整数席位之和严格等于总展示名额 | `src/badminton_court_rank/booking_quota_allocator/quota_balancer.py:23` | `tests/test_booking_quota_allocator.py::TestBookingQuotaAllocator::test_largest_remainder_exact_fractional_distribution_and_sum_conservation` |
| INV-03 | 策略发版与回滚使用 SQLite WAL `BEGIN IMMEDIATE` 事务加 `expected_revision` 乐观锁校验，并发过期修订号直接抛出冲突异常 | `src/badminton_court_rank/court_policy_versions/policy_wal_store.py:97` | `tests/test_court_policy_versions.py::TestCourtPolicyVersions::test_stale_expected_revision_raises_optimistic_lock_conflict` |
| INV-04 | 多目标排序概率校准采用 max-shift Softmax（先减最大 logit 再取指数），防止极端大数 logit 溢出或退化为 NaN | `src/badminton_court_rank/shuttle_mtl_scorer/mtl_ranker.py:30` | `tests/test_shuttle_mtl_scorer.py::TestShuttleMtlScorer::test_max_shift_softmax_avoids_overflow_on_extreme_logits` |
| INV-05 | 空候选列表或全缺失维度输入触发空候选保护，返回结构化降级批次而不触发除零或 `min/max` 异常 | `src/badminton_court_rank/court_feature_builder/feature_extractor.py:90` | `tests/test_court_feature_builder.py::TestCourtFeatureBuilder::test_empty_candidate_list_returns_guarded_batch` |
| INV-06 | 基于参考均值/标准差计算多维 z-score，超出 OOD 阈值时拒识并回退至先验安全分，避免离群场馆外推放大 | `src/badminton_court_rank/shuttle_mtl_scorer/mtl_ranker.py:67` | `tests/test_shuttle_mtl_scorer.py::TestShuttleMtlScorer::test_ood_candidate_rejected_to_fallback_prior` |
| INV-07 | IPS 曝光位置纠偏对零/极小曝光倾向执行下界截断（`propensity_floor`）与权值上限封顶（`ips_cap`），消除分母归零爆炸 | `src/badminton_court_rank/shuttle_mtl_scorer/mtl_ranker.py:50` | `tests/test_shuttle_mtl_scorer.py::TestShuttleMtlScorer::test_ips_debiasing_clips_zero_propensity_and_lifts_buried_court` |
| INV-08 | 策略发版/回滚/熔断广播新 `config_hash` 至 `venue_diversity_window`、`prime_slot_urgency` 与 `court_rank_evidence`，即时失效重建规则缓存 | `src/badminton_court_rank/court_policy_versions/service.py:13` | `tests/test_court_policy_versions.py::TestCourtPolicyVersions::test_deploy_rollback_and_circuit_breaker_broadcast_config_hash` |

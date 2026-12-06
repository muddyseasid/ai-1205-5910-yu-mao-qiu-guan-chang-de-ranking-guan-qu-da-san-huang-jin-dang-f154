# 系统设计文档 · 羽毛球馆场地精排与馆区打散黄金档时效重排（`badminton_court_rank`）

## 1. 系统定位与架构概览

- **领域**：AI/ML - 搜索与推荐
- **形态**：CLI/API（纯后端零第三方依赖 Python 3.11 标准库）
- **核心场景**：羽毛球馆场地精排与馆区打散黄金档时效重排
- **业务对象与输出**：对象：球友夜间羽毛球馆订场列表与馆区打散及黄金档窗口；结果：馆区多样性受限且含临近开场加权的订场终排单
- **运行与存储基线**：零第三方运行时依赖；持久化采用本地 SQLite WAL 事务与原子 JSON 快照写入，支持只读目录挂载下自动回退临时运行目录。

## 2. 子系统职责与模块边界

各功能子系统采用物理子包隔离，仅通过公开契约（`contracts.py` / `service.py` / `__init__.py`）交互，模块依赖保持严格有向无环图（DAG）。

| 子系统 | 核心职责 | 调用入口 | 关键源码 | 对应测试 |
| --- | --- | --- | --- | --- |
| `query_time_horizon` | 按查询时刻重算倒计时、可订状态与通勤可达性四层划分 | 模块门面 `service.py` | `src/badminton_court_rank/query_time_horizon/__init__.py`, `src/badminton_court_rank/query_time_horizon/contracts.py`, `src/badminton_court_rank/query_time_horizon/horizon.py`, `src/badminton_court_rank/query_time_horizon/service.py` | `tests/test_query_time_horizon.py` |
| `court_feature_builder` | 场地材质/层高/照度/空余片数特征构建、M0 倒计时覆盖与空候选保护 | 模块门面 `service.py` | `src/badminton_court_rank/court_feature_builder/__init__.py`, `src/badminton_court_rank/court_feature_builder/contracts.py`, `src/badminton_court_rank/court_feature_builder/feature_extractor.py`, `src/badminton_court_rank/court_feature_builder/service.py` | `tests/test_court_feature_builder.py` |
| `shuttle_mtl_scorer` | 下单率+复订率双目标精排、IPS 纠偏、max-shift Softmax 与 OOD 拒识 | 模块门面 `service.py` | `src/badminton_court_rank/shuttle_mtl_scorer/__init__.py`, `src/badminton_court_rank/shuttle_mtl_scorer/contracts.py`, `src/badminton_court_rank/shuttle_mtl_scorer/mtl_ranker.py`, `src/badminton_court_rank/shuttle_mtl_scorer/service.py` | `tests/test_shuttle_mtl_scorer.py` |
| `venue_diversity_window` | 馆区与连锁品牌滑动打散窗重排与哈希失效刷新 | 模块门面 `service.py` | `src/badminton_court_rank/venue_diversity_window/__init__.py`, `src/badminton_court_rank/venue_diversity_window/contracts.py`, `src/badminton_court_rank/venue_diversity_window/scatter_reranker.py`, `src/badminton_court_rank/venue_diversity_window/service.py` | `tests/test_venue_diversity_window.py` |
| `prime_slot_urgency` | 18:00–22:00 半开黄金档窗口与临近开场加权衰减 | 模块门面 `service.py` | `src/badminton_court_rank/prime_slot_urgency/__init__.py`, `src/badminton_court_rank/prime_slot_urgency/contracts.py`, `src/badminton_court_rank/prime_slot_urgency/urgency_decay.py`, `src/badminton_court_rank/prime_slot_urgency/service.py` | `tests/test_prime_slot_urgency.py` |
| `booking_quota_allocator` | 按馆区锚点重定基权重、最大余额法分配、通勤分层选场并断言配额守恒 | 模块门面 `service.py` | `src/badminton_court_rank/booking_quota_allocator/__init__.py`, `src/badminton_court_rank/booking_quota_allocator/contracts.py`, `src/badminton_court_rank/booking_quota_allocator/quota_balancer.py`, `src/badminton_court_rank/booking_quota_allocator/weight_rebaser.py`, `src/badminton_court_rank/booking_quota_allocator/service.py` | `tests/test_booking_quota_allocator.py`, `tests/test_quota_rebase_and_commute.py` |
| `court_policy_versions` | SQLite WAL `BEGIN IMMEDIATE` 乐观锁发版/回滚/熔断与哈希广播 | 模块门面 `service.py` | `src/badminton_court_rank/court_policy_versions/__init__.py`, `src/badminton_court_rank/court_policy_versions/contracts.py`, `src/badminton_court_rank/court_policy_versions/policy_wal_store.py`, `src/badminton_court_rank/court_policy_versions/service.py` | `tests/test_court_policy_versions.py` |
| `court_rank_evidence` | 精排与重排因果凭证台账与原子 JSON 导出 | 模块门面 `service.py` | `src/badminton_court_rank/court_rank_evidence/__init__.py`, `src/badminton_court_rank/court_rank_evidence/contracts.py`, `src/badminton_court_rank/court_rank_evidence/evidence_ledger.py`, `src/badminton_court_rank/court_rank_evidence/service.py` | `tests/test_court_rank_evidence.py` |

### 模块调用关系


```text
core (court_wal_db)
├──> court_policy_versions (M6)
│ ├──> venue_diversity_window (M3) ──┐
│ └──> prime_slot_urgency (M4) ──────┼──> booking_quota_allocator (M5)
└──> query_time_horizon (M0)         │
     └──> court_feature_builder (M1) │
          └──> shuttle_mtl_scorer (M2) ┴──> court_rank_evidence (M7)
```

M0 在每次请求最前端按 `query_time_hhmm` 重算倒计时并标注通勤可达分层，其注解经 M1→M2→M3→M4 不可变透传至 M5 分层选场；所有跨模块导入严格限制在 `__init__.py`、`contracts.py` 与 `service.py` 门面文件内，无循环依赖且无私有算法穿透。

## 3. 边界条件与可靠性设计

下表汇总系统在数值计算、时间窗口、并发版本、数据隔离及状态同步等关键边界上的工程保护策略：

| 边界场景 | 异常风险与背景 | 工程实现方案 | 代码位置 | 验证测试 |
| --- | --- | --- | --- | --- |
| 半开时间与数值区间边界 | 黄金档窗口必须采用半开区间 `[18:00 | 22:00)`（即 `1080 <= m < 1320`），避免 `22:00` 边界误计入与非法时刻字符串崩溃 | `src/badminton_court_rank/prime_slot_urgency/urgency_decay.py:35` | `tests/test_prime_slot_urgency.py::TestPrimeSlotUrgency::test_half_open_prime_window_boundaries` |
| 离散配额舍入守恒分配 | 按馆区展示配额分配采用 `Decimal` 最大余额法（Hamilton Method） | 并强制断言整数席位之和严格等于总展示名额 | `src/badminton_court_rank/booking_quota_allocator/quota_balancer.py:23` | `tests/test_booking_quota_allocator.py::TestBookingQuotaAllocator::test_largest_remainder_exact_fractional_distribution_and_sum_conservation` |
| 并发更新乐观锁冲突拦截 | 边界输入与退化状态处理（并发更新乐观锁冲突拦截） | 策略发版与回滚使用 SQLite WAL `BEGIN IMMEDIATE` 事务加 `expected_revision` 乐观锁校验，并发过期修订号直接抛出冲突异常 | `src/badminton_court_rank/court_policy_versions/policy_wal_store.py:97` | `tests/test_court_policy_versions.py::TestCourtPolicyVersions::test_stale_expected_revision_raises_optimistic_lock_conflict` |
| 极端得分数值溢出稳定性 | 多目标排序概率校准采用 max-shift Softmax（先减最大 logit 再取指数） | 防止极端大数 logit 溢出或退化为 NaN | `src/badminton_court_rank/shuttle_mtl_scorer/mtl_ranker.py:30` | `tests/test_shuttle_mtl_scorer.py::TestShuttleMtlScorer::test_max_shift_softmax_avoids_overflow_on_extreme_logits` |
| 空集与零正样本安全评测 | 空候选列表或全缺失维度输入触发空候选保护 | 返回结构化降级批次而不触发除零或 `min/max` 异常 | `src/badminton_court_rank/court_feature_builder/feature_extractor.py:90` | `tests/test_court_feature_builder.py::TestCourtFeatureBuilder::test_empty_candidate_list_returns_guarded_batch` |
| 置信度校准与分布外拒识 | 基于参考均值/标准差计算多维 z-score | 超出 OOD 阈值时拒识并回退至先验安全分，避免离群场馆外推放大 | `src/badminton_court_rank/shuttle_mtl_scorer/mtl_ranker.py:67` | `tests/test_shuttle_mtl_scorer.py::TestShuttleMtlScorer::test_ood_candidate_rejected_to_fallback_prior` |
| 多路异构分数融合与位置纠偏 | 边界输入与退化状态处理（多路异构分数融合与位置纠偏） | IPS 曝光位置纠偏对零/极小曝光倾向执行下界截断（`propensity_floor`）与权值上限封顶（`ips_cap`），消除分母归零爆炸 | `src/badminton_court_rank/shuttle_mtl_scorer/mtl_ranker.py:50` | `tests/test_shuttle_mtl_scorer.py::TestShuttleMtlScorer::test_ips_debiasing_clips_zero_propensity_and_lifts_buried_court` |
| 版本与参数变更缓存自动失效 | 边界输入与退化状态处理（版本与参数变更缓存自动失效） | 策略发版/回滚/熔断广播新 `config_hash` 至 `venue_diversity_window`、`prime_slot_urgency` 与 `court_rank_evidence`，即时失效重建规则缓存 | `src/badminton_court_rank/court_policy_versions/service.py:13` | `tests/test_court_policy_versions.py::TestCourtPolicyVersions::test_deploy_rollback_and_circuit_breaker_broadcast_config_hash` |

## 4. 核心不变式与一致性约束

- **版本与缓存一致性**：每次策略、词典、特征契约或权限配置发生发布或回滚，均生成确定性配置指纹并同步失效关联子系统缓存。
- **并发写原子性**：所有状态切换均在 SQLite WAL 事务内执行版本校验与原子落盘，过期提交直接拒绝并保留错误码。
- **数值与边界稳定性**：概率归一化、方差归约与空集指标计算均经过极端值保护，确保无 `NaN` / `Inf` 或除零异常。

## 5. 运行边界与非目标范围

- 本系统定位为单机离线自足的检索/推荐核心引擎（CLI + 标准库 HTTP 服务），不依赖外部消息队列、分布式向量库或第三方 Python 运行时包。
- 持久化状态默认写入本地 SQLite WAL 数据库与原子 JSON 快照文件；容器部署支持纯标准库跨架构（`arm64` / `amd64`）无网运行。

# 数据字典 (`DATA-DICTIONARY.md`)

## 1. 球馆场地候选输入 (`CourtCandidateInput`)

| 字段名 | 类型 | 取值范围 / 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `court_id` | `str` | 非空；缺失时自动补 `CT-AUTO-NNN` | 场地唯一编号 |
| `venue_id` | `str` | 非空；缺失时自动补 `VN-AUTO-NNN` | 所属球馆编号 |
| `venue_name` | `str` | 非空文本 | 球馆展示名称 |
| `district_code` | `str` | 小写行政区/商圈码（如 `chaoyang`, `haidian`） | 打散窗与配额分桶键 |
| `brand_code` | `str` | 小写连锁品牌码（如 `feiyang_sports`） | 品牌打散键 |
| `surface_type` | `str` | `wooden_maple`, `pvc_mat`, `wooden_composite`, `synthetic_acrylic`, `concrete_painted` | 场地铺装材质 |
| `ceiling_height_m` | `float` | 清洗下界 `>= 3.0` | 挑高（米），影响高远球体验 |
| `lighting_lux` | `float` | 清洗下界 `>= 50.0` | 灯光照度（lux） |
| `distance_km` | `float` | 清洗下界 `>= 0.05` | 球友距球馆直线/通勤距离（公里） |
| `hourly_price_cny` | `float` | 清洗下界 `>= 20.0` | 夜间单小时场租（人民币元） |
| `vacant_court_count` | `int` | `[0, total_court_count]` | 当前时段剩余可订片数 |
| `total_court_count` | `int` | `[1, 64]` | 球馆总场地片数 |
| `cancel_rate` | `float` | `[0.0, 1.0]` | 历史临时退改/爽约率 |
| `historical_pos` | `int` | `[1, 100]` | 历史默认列表曝光顺位 |
| `exposure_propensity` | `float` | `[0.0, 1.0]` | 曝光倾向概率，用于 IPS 纠偏 |
| `slot_start_hhmm` | `str` | `HH:MM`（`00:00`–`23:59`） | 开场时刻 |
| `minutes_to_kickoff` | `int` | `[-240, 1440]`；`< 0` 视为已过期 | 源数据距开场分钟数；M0 会按本次查询时刻重算并覆盖 |

## 1.1 查询时效与通勤请求字段 (M0 `QueryTimeContext`)

| 字段名 | 类型 | 取值范围 / 约束 | 说明 |
| :--- | :--- | :--- | :--- |
| `query_time_hhmm` | `str` | `HH:MM`；非法时 `query_time_valid=False` 并回退源倒计时 | 本次查询时刻，驱动倒计时重算 |
| `query_district` | `str` | 小写馆区码（如 `haidian`） | 球友当前所在馆区，作为配额权重重定基锚点 |
| `max_distance_km` | `float` | `>= 0`，默认 `8.0` | 通勤距离上限，划分通勤内/超距 |
| `commute_speed_kmh` | `float` | `> 0`，默认 `24.0` | 估算通勤分钟的平均时速（km/h） |
| `commute_buffer_minutes` | `int` | `>= 0`，默认 `10` | 到场安全缓冲，可达判定预留分钟 |

### 可达性分层 (`reach_tier`)

| 分层值 | 判定条件 | 选场语义 |
| :--- | :--- | :--- |
| `within_commute` | 可订且 `distance_km <= max_distance_km` 且物理可达 | 主榜单，优先按馆区主配额填充 |
| `reachable_overflow` | 可订、超距但通勤时间仍赶得上开场 | 弹性补位，仅在通勤内供给不足时补入 |
| `unreachable` | 可订但 `commute_minutes > minutes_to_kickoff - buffer` | 硬排除，永不入榜 |
| `unbookable` | 倒计时 `< 0`（过期）或 `vacant_court_count = 0`（售罄） | 硬排除，永不入榜 |

## 1.2 查询时效输出字段 (rerank 响应)

| 字段名 | 类型 | 含义 |
| :--- | :--- | :--- |
| `countdown_refreshed_count` | `int` | 本次查询成功重算倒计时的候选数 |
| `bookable_candidate_count` / `expired_candidate_count` | `int` | 重算后可订 / 已过期候选数 |
| `within_commute_candidate_count` / `reachable_overflow_candidate_count` / `unreachable_candidate_count` | `int` | 各可达性分层候选数 |
| `quota_weights_rebased` | `bool` | 是否因 `query_district` 触发了配额权重重定基 |
| `effective_district_weights` | `dict[str, float]` | 重定基后实际用于 Hamilton 分配的馆区权重 |
| `within_commute_selected` / `reachable_overflow_selected` | `int` | 最终榜单中来自通勤内 / 超距弹性补位的席位数 |

## 2. 精排与重排核心输出字段

| 字段名 | 产出模块 | 类型 | 含义 |
| :--- | :--- | :--- | :--- |
| `p_book` | M2 | `float` | 即时下单转化预估概率 |
| `p_rebook` | M2 | `float` | 复订留存预估概率 |
| `ips_weight` | M2 | `float` | 经 `[propensity_floor, 1.0]` 与 `ips_cap` 约束的曝光纠偏权重 |
| `debiased_score` | M2 | `float` | 经 IPS 纠偏与 OOD 保护后的融合精排分 |
| `softmax_prob` | M2 | `float` | max-shift 温度缩放归一化概率 |
| `is_ood` / `ood_max_z` | M2 | `bool` / `float` | 是否触发特征分布外拒识及最大标准差偏离倍数 |
| `diversity_penalty` | M3 | `float` | 馆区与品牌滑动窗重复扣分 |
| `scattered_score` | M3 | `float` | 扣除打散惩罚后的阶段分数 |
| `is_prime_window` | M4 | `bool` | 是否落在 `[prime_start_minute, prime_end_minute)` 半开黄金档 |
| `urgency_boost` | M4 | `float` | 黄金档空场临近开场指数衰减加分 |
| `final_rank_score` | M4 | `float` | 终排综合分数（`scattered_score + urgency_boost + expiry_penalty`） |
| `allocated_slots` | M5 | `int` | 最大余额法分配的馆区目标展示名额 |
| `quota_bucket_source` | M5 | `str` | `primary_quota`（主配额命中）、`reachable_overflow`（超距弹性补位）或 `spillover_fill`（供给缺口顺延） |
| `reach_tier` | M0/M5 | `str` | 可达性分层：`within_commute` / `reachable_overflow` / `unreachable` / `unbookable` |
| `within_commute_limit` | M0/M5 | `bool` | 是否落在通勤距离上限内 |
| `distance_over_limit_km` | M0/M5 | `float` | 超出通勤上限的公里数（上限内为 `0.0`） |
| `commute_minutes` | M0/M5 | `float` | 按 `distance_km / commute_speed_kmh` 估算的通勤分钟 |
| `is_query_bookable` | M0/M5 | `bool` | 按本次查询重算后是否仍可订（未过期且有空场） |
| `countdown_refreshed` | M0/M5 | `bool` | 该场倒计时是否已由本次查询时刻重算 |

## 3. SQLite WAL 持久化表结构 (`court_wal_db.py`)

| 表名 | 主键与索引 | 核心字段 | 用途 |
| :--- | :--- | :--- | :--- |
| `court_policy_revisions` | `PK(revision)`, `UNIQUE(policy_version)` | `revision`, `policy_version`, `config_hash`, `payload_json`, `action`, `operator`, `created_at` | 不可变策略修订历史审计表 |
| `court_policy_active` | `PK(slot_id=1)`, `FK(revision)` | `slot_id`, `revision`, `policy_version`, `config_hash`, `updated_at` | 单槽位激活指针，配合 `BEGIN IMMEDIATE` 实现乐观锁 |
| `court_rank_evidence_log` | `PK(evidence_id)`, `IDX(created_at DESC)` | `evidence_id`, `request_id`, `player_id`, `policy_version`, `config_hash`, `degraded_mode`, `degraded_reason`, `summary_json`, `created_at` | 精排与重排因果凭证台账 |

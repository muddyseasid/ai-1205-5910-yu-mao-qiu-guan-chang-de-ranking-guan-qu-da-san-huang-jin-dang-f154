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
| `minutes_to_kickoff` | `int` | `[-240, 1440]`；`< 0` 视为已过期 | 距开场剩余分钟数 |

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
| `quota_bucket_source` | M5 | `str` | `primary_quota`（主配额命中）或 `spillover_fill`（供给缺口顺延） |

## 3. SQLite WAL 持久化表结构 (`court_wal_db.py`)

| 表名 | 主键与索引 | 核心字段 | 用途 |
| :--- | :--- | :--- | :--- |
| `court_policy_revisions` | `PK(revision)`, `UNIQUE(policy_version)` | `revision`, `policy_version`, `config_hash`, `payload_json`, `action`, `operator`, `created_at` | 不可变策略修订历史审计表 |
| `court_policy_active` | `PK(slot_id=1)`, `FK(revision)` | `slot_id`, `revision`, `policy_version`, `config_hash`, `updated_at` | 单槽位激活指针，配合 `BEGIN IMMEDIATE` 实现乐观锁 |
| `court_rank_evidence_log` | `PK(evidence_id)`, `IDX(created_at DESC)` | `evidence_id`, `request_id`, `player_id`, `policy_version`, `config_hash`, `degraded_mode`, `degraded_reason`, `summary_json`, `created_at` | 精排与重排因果凭证台账 |

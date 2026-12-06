# 系统架构与接口契约 (`SPEC.md`)

## 1. 设计目标与运行环境

`badminton_court_rank` 专注于夜间羽毛球馆场地精排、馆区/连锁品牌打散以及黄金档临近开场时效调度。整套系统仅依赖 Python 3.11 标准库（`http.server`, `sqlite3`, `dataclasses`, `decimal`, `argparse`, `json`, `math`, `hashlib`, `tempfile`），可在 Apple Silicon (`arm64`) 与标准 Linux 容器中直接运行，无需任何外部包安装。

## 2. 七阶段精排与重排链路

0. **M0 查询时效与通勤可达 (`query_time_horizon`)**：
   - 以本次请求的 `query_time_hhmm` 与候选 `slot_start_hhmm` 重算 `minutes_to_kickoff`，旧倒计时立即作废；当天早于查询时刻的开场判负（已过期），不再跨午夜误加 1440 分钟。
   - 按重算倒计时与 `vacant_court_count` 判定可订状态（过期或零空场为不可订），并依据 `max_distance_km`、`commute_speed_kmh`、`commute_buffer_minutes` 计算通勤分钟，划分四层：`within_commute`（通勤上限内可订）、`reachable_overflow`（超距但物理可达）、`unreachable`（开场前来不及赶到）、`unbookable`（过期/售罄）。
   - 可达性为硬约束：`commute_minutes > minutes_to_kickoff - buffer` 的场永不入榜，宁短勿凑。
1. **M1 特征构建 (`court_feature_builder`)**：
   - 将球馆木地板/PVC 塑胶垫/亚克力材质、层高、照度、距球友距离、空余片数、时租价格与历史取消率清洗为有限数值；M0 重算倒计时经 `refreshed_minutes_to_kickoff` 覆盖旧值并贯穿全链路。
   - 空候选输入触发 `empty_guard_triggered=True` 保护返回空批次；NaN/Inf/越界负数自动回退并记录 `sanitized_fields`。
2. **M2 多目标精排 (`shuttle_mtl_scorer`)**：
   - 双塔独立建模即时下单意图（`p_book`）与复订粘性（`p_rebook`），按可配置权重融合。
   - 引入有界 IPS（`propensity_floor` 下界 + `ips_cap` 上界）对低曝光位场馆进行曝光纠偏；采用 max-shift Softmax 进行温度缩放概率校准；对超出 `ood_z_threshold` 的离群场馆拒识并赋予安全先验分 `ood_fallback_prior`。
3. **M3 馆区打散重排 (`venue_diversity_window`)**：
   - 以贪心滑动窗扫描最近 `district_window_size - 1` 与 `brand_window_size - 1` 槽位，对重复出现的馆区或连锁品牌施加线性惩罚。
   - 当 `circuit_breaker_open=True` 时自动旁路惩罚，维持精排原序并标记 `circuit_breaker_bypass=True`。
4. **M4 黄金档时效加权 (`prime_slot_urgency`)**：
   - 以半开区间 `[prime_start_minute, prime_end_minute)`（默认 `[1080, 1320)` 即 `18:00–22:00`）判定黄金档归属。
   - 对仍有空场且开场在 `0 <= minutes_to_kickoff <= max_kickoff_horizon_minutes` 内的黄金档场地施加指数衰减临近加权，倒计时已由 M0 按本次查询时刻重算；已过期场次（`minutes_to_kickoff < 0`）施加 `-0.50` 沉降惩罚。
5. **M5 馆区配额分配 (`booking_quota_allocator`)**：
   - 球友换馆区时，先按 `query_district` 对配额权重重定基（锚点区占主导份额，其余区按原相对比例分配剩余权重），再以 `Decimal` 精度最大余额法（Hamilton Method）计算各馆区整数展示名额，严格校验配额总和等于 `effective_total_slots`。
   - 选场分层：通勤上限内可订场（`within_commute`）优先按主配额席位填充；供给不足时再将物理可达的超距场（`reachable_overflow`）弹性补入；跨区缺口经 `spillover_fill` 顺延。`unreachable`/`unbookable` 永不入选，`effective_total_slots` 按可订可达供给收敛，确保最终输出守恒且不推荐赶不上的场。
6. **M6 策略版本与 M7 因果台账 (`court_policy_versions` & `court_rank_evidence`)**：
   - M6 通过 SQLite WAL `BEGIN IMMEDIATE` 事务校验 `expected_revision`，在发版、回滚或熔断时生成 16 位 SHA-256 `config_hash` 并推送至 M3、M4、M7 监听器。
   - M7 持久化每次请求的阶段归因摘要并支持通过 `tempfile` + `os.fsync` + `os.replace` 原子导出 JSON 台账快照。

## 3. HTTP API 契约

| 方法与路径 | 请求体 / 查询参数 | 正常响应 | 异常语义 |
| :--- | :--- | :--- | :--- |
| `GET /healthz` | 无 | `200` 含 `policy_version`、`revision`、`config_hash`、`journal_mode=wal` | - |
| `GET /routes` | 无 | `200` 返回全部已注册路由列表 | - |
| `POST /api/v1/court/rerank` | `request_id`, `player_id`, `top_k`, `preferred_surface`, `candidates[]`, 可选 `query_time_hhmm`, `query_district`, `max_distance_km`, `commute_speed_kmh`, `commute_buffer_minutes`, `district_quota_weights` | `200` 返回最终排单、馆区配额、M0 倒计时/可达性分层、重定基权重、归因摘要与四模块一致 `config_hash` | `400` 非法 JSON |
| `POST /api/v1/court/policy/deploy` | `expected_revision`, `updates`（`policy_version` 及窗口/时效参数）, 可选 `operator` | `200` 返回新 `revision`、`config_hash` 及下游同步哈希 | `409` 乐观锁版本冲突；`400` 参数非法或重名版本 |
| `POST /api/v1/court/policy/rollback` | `target_version`, `expected_revision`, 可选 `operator` | `200` 返回新单调递增 `revision` 与恢复后 `config_hash` | `409` 乐观锁冲突；`400` 目标版本不存在 |
| `GET /api/v1/court/evidence/recent` | `?limit=N`（默认 `20`） | `200` 返回最近因果凭证列表与当前 `active_config_hash` | - |

## 4. CLI 子命令契约

- `python3 -m badminton_court_rank.cli demo [--db-path PATH]`：运行标准夜间黄金档样例，输出完整 JSON 排单与四模块同步哈希。
- `python3 -m badminton_court_rank.cli degraded [--db-path PATH]`：执行空候选保护、脏字段清洗、OOD 拒识以及 `18:00` / `22:00` 半开区间边界演练。
- `python3 -m badminton_court_rank.cli rerank --venues FILE --requests FILE [--top-k N] [--query-time HH:MM] [--query-district CODE] [--max-distance KM] [--export-evidence FILE]`：执行指定数据文件重排，可覆盖查询时刻、锚点馆区与通勤上限，并可选原子导出台账快照。
- `python3 -m badminton_court_rank.cli deploy-policy --version VER [--expected-revision R] [--district-window N] [--prime-boost F] [--circuit-breaker open|closed]`：发布新策略版本并输出广播结果。

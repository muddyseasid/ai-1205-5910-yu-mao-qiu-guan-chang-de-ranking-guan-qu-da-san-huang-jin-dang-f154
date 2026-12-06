> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 羽毛球馆场地精排与馆区打散黄金档时效重排 (`badminton_court_rank`)

面向夜间羽毛球订场场景的精排重排与约束调度引擎，纯 Python 3.11 标准库实现（零第三方依赖），支持 CLI 离线演练、HTTP API 服务与 SQLite WAL 策略版本控制。

## 核心能力与模块架构

项目采用物理隔离的 8 个业务子包（严格 DAG 单向依赖，仅通过 `contracts.py` / `service.py` 跨包交互）：

0. **`query_time_horizon`**：按本次请求 `query_time_hhmm` 重算开场倒计时（旧倒计时立即作废），判定可订/过期状态，并结合 `max_distance_km`、通勤时速与安全缓冲划分 `within_commute` / `reachable_overflow` / `unreachable` / `unbookable` 四层；可达性为硬约束，赶不上开场的场永不入榜（``）。
1. **`court_feature_builder`**：解析木地板/PVC 塑胶垫/亚克力材质、挑高（米）、照明照度（lux）、距离（km）、空余片数、时租价格与历史爽约率特征，M0 重算倒计时在此覆盖旧值，内置空候选与异常维度保护（``）。
2. **`shuttle_mtl_scorer`**：下单率（`p_book`）+ 复订率（`p_rebook`）双目标多任务打分、IPS 曝光位置纠偏（``）、max-shift Softmax（``）、温度校准与 OOD 特征拒识降级（``）。
3. **`venue_diversity_window`**：馆区（`district_code`）与连锁品牌（`brand_code`）滑动窗口打散重排，订阅策略 `config_hash` 自动失效刷新（``）。
4. **`prime_slot_urgency`**：18:00–22:00 夜间黄金档半开区间 `[start, end)` 判断（``）与基于 M0 重算倒计时的临近开场空场加权衰减，随策略版本实时更新（``）。
5. **`booking_quota_allocator`**：球友换馆区时按 `query_district` 重定基配额权重（锚点区主导），再以最大余额法（Hamilton Method）整数席位分配；选场先填通勤上限内可订场、再弹性补入物理可达的超距场，严格保障配额总数守恒（``）。
6. **`court_policy_versions`**：基于 SQLite WAL（`PRAGMA journal_mode=WAL` + `BEGIN IMMEDIATE`）的乐观锁策略发版、回滚与熔断控制（``），变更时向 `venue_diversity_window`、`prime_slot_urgency`、`court_rank_evidence` 广播 `config_hash`（``）。
7. **`court_rank_evidence`**：记录精排打分、IPS/OOD 诊断、打散交换与配额分配因果凭证台账，支持原子 JSON 快照导出（`tempfile` + `os.replace`）。

## 快速运行

### 1. 运行完整单元测试（67+ 用例）

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v
```

### 2. CLI 命令演示

```bash
# 标准夜间黄金档精排与重排演示
PYTHONPATH=src python3 -m badminton_court_rank.cli demo

# 脏数据 / 空候选 / OOD / 边界时效降级演练
PYTHONPATH=src python3 -m badminton_court_rank.cli degraded

# 指定请求文件与输出数量执行重排（可覆盖查询时刻、锚点馆区与通勤上限）
PYTHONPATH=src python3 -m badminton_court_rank.cli rerank --venues sample_data/badminton_venues.json --requests sample_data/evening_slot_requests.json --top-k 8 --query-time 19:10 --query-district haidian --max-distance 4.0

# 发布新策略版本并触发下游哈希同步
PYTHONPATH=src python3 -m badminton_court_rank.cli deploy-policy --version v2.1.0 --district-window 3 --prime-boost 0.22
```

### 3. 启动 HTTP 服务或 Docker Compose

```bash
# 本地直接启动
PYTHONPATH=src COURT_DB_PATH=/tmp/badminton_rank.db python3 -m badminton_court_rank.server --host 127.0.0.1 --port 18710

# 容器化启动（宿主机默认映射 18710 -> 8000）
docker compose up --build -d
```

### API 端点

- `GET /healthz`：健康检查与当前激活 `policy_version` / `config_hash`
- `GET /routes`：已注册 HTTP 路由清单
- `POST /api/v1/court/rerank`：执行查询时效重算（M0）、场地特征提取、双目标精排、打散重排、黄金档时效加权、配额重定基与通勤分层分配
- `POST /api/v1/court/policy/deploy`：带 `expected_revision` 乐观锁发版并广播 `config_hash`
- `POST /api/v1/court/policy/rollback`：策略回滚至目标版本号
- `GET /api/v1/court/evidence/recent`：查询近期精排与重排因果凭证记录

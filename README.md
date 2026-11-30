# 负荷指标数据服务（ETL + FastAPI + SQLite）

[![CI](https://github.com/keqingadd/load-metrics-service/actions/workflows/ci.yml/badge.svg)](https://github.com/keqingadd/load-metrics-service/actions/workflows/ci.yml)
![tests](https://img.shields.io/badge/tests-18%20passed-brightgreen)
![rows](https://img.shields.io/badge/data-50%2C400%20rows-blue)
![p50](https://img.shields.io/badge/daily%20API-p50%204.6%20ms-informational)

把欧洲公开的小时级电力负荷数据（OPSD，50,400 行，2015-01 ~ 2020-09）灌进 SQLite，
对外提供 4 个指标查询接口和 1 个运维接口；后台线程按间隔做增量 ETL，每次运行都落一条 `etl_runs` 记录。

这个项目要回答的面试问题不是「会不会写 CRUD」，而是：**数据怎么进来、进来后怎么保证可重复、
查询慢了是哪一步慢、失败能不能查**。

## 1. 一条命令跑起来

```bash
pip install -r requirements.txt
python -m app.main          # 首次自动把 data/raw/load_hourly.csv 灌库，然后起在 http://127.0.0.1:8100
```

打开 <http://127.0.0.1:8100/docs> 是自动生成的 Swagger。

```bash
curl --noproxy '*' "http://127.0.0.1:8100/health"
curl --noproxy '*' "http://127.0.0.1:8100/metrics/summary?start=2020-01-01&end=2020-09-30"
```

> Windows 上系统代理开着时，访问 127.0.0.1 也要加 `--noproxy '*'`，否则请求会被塞进代理返回 502。

数据已经随仓库带了一份（`data/raw/load_hourly.csv`，3.0 MB）。想从源头重新拉：

```bash
python scripts/fetch_source.py --force    # 下 OPSD 宽表（约 127 MB）再裁成 load_hourly.csv
```

## 2. 数据模型

三张表，都在 `app/db.py` 的 `SCHEMA` 里：

| 表 | 主键 | 作用 |
| --- | --- | --- |
| `readings` | `ts_utc` | 原始小时读数，含 UTC 与本地时间两列（本地时间用于按"自然日"聚合） |
| `daily_metrics` | `day` | ETL 时预聚合的日汇总：均值/峰/谷/电量/峰值时刻/小时数 |
| `etl_runs` | `id` | 每次 ETL 的开始/结束时间、总行数、新增行数、状态、错误信息 |

为什么把日汇总单独存一张表：`/metrics/daily` 是最常被调的接口，预聚合后 4.6 ms 返回 400 天，
不用每次扫 5 万行；代价是写入时要重算（全量 16 s，见第 5 节）。

## 3. 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 读数条数、天数、最近一次 ETL 状态 |
| GET | `/metrics/summary` | 区间汇总：均值/峰/谷/电量/负荷率 |
| GET | `/metrics/daily` | 日汇总列表（`limit` 默认 400） |
| GET | `/metrics/peaks` | Top-N 尖峰小时（`top` 1~200，`order=desc\|asc`） |
| GET | `/metrics/hourly_profile` | 24 个小时刻的平均负荷（典型日曲线） |
| GET | `/etl/runs` | 最近 N 次 ETL 运行记录 |
| POST | `/etl/run` | 手动触发一次 ETL（返回本次运行记录） |

真实调用结果（2020-01-01 ~ 2020-09-30，本地 SQLite）：

```json
GET /metrics/summary
{"start":"2020-01-01","end":"2020-09-30","n_hours":6575,"n_days":274,
 "avg_mw":53372.21,"peak_mw":75551,"peak_at_utc":"2020-02-12 10:00:00+00:00",
 "min_mw":31923,"energy_mwh":350922257,"load_factor":0.7064}
```

```json
GET /metrics/peaks?top=3
{"rows":[{"ts_utc":"2020-02-12 10:00:00+00:00","ts_local":"2020-02-12 11:00:00+01:00","load_mw":75551},
         {"ts_utc":"2020-02-11 10:00:00+00:00","ts_local":"2020-02-11 11:00:00+01:00","load_mw":75265},
         {"ts_utc":"2020-01-29 10:00:00+00:00","ts_local":"2020-01-29 11:00:00+01:00","load_mw":74965}]}
```

```json
GET /metrics/daily?start=2020-09-28&end=2020-09-30
{"count":3,"rows":[
 {"day":"2020-09-28","avg_mw":56228.96,"peak_mw":65791,"min_mw":39860,"energy_mwh":1349495,"peak_hour_local":10,"n_hours":24},
 {"day":"2020-09-29","avg_mw":57823.96,"peak_mw":67574,"min_mw":44021,"energy_mwh":1387775,"peak_hour_local":10,"n_hours":24},
 {"day":"2020-09-30","avg_mw":57739.46,"peak_mw":66669,"min_mw":44159,"energy_mwh":1385747,"peak_hour_local":9,"n_hours":24}]}
```

错误统一成 `{"error": {"code", "message", "details"}}`：

| code | HTTP | 触发 |
| --- | --- | --- |
| `INVALID_DATE` | 400 | 日期不是 `YYYY-MM-DD` |
| `INVALID_RANGE` | 400 | start > end，或区间超过 `MAX_RANGE_DAYS` |
| `NO_DATA` | 404 | 该区间没有任何读数 |
| `DB_NOT_READY` | 503 | 数据库还没初始化 |
| `INTERNAL_ERROR` | 500 | 兜底 |

`top=0`、`top=999`、`limit=0` 这类参数越界交给 Pydantic 约束，返回 **422**（框架默认结构）。

## 4. 定时 ETL 怎么跑

三种触发方式走同一个 `run_etl()`：

1. **服务启动时**：`python -m app.main` 先同步跑一次，再起 uvicorn；
2. **进程内定时器**：`app/scheduler.py` 的守护线程，默认每 `ETL_INTERVAL_SECONDS=300` 秒一次；
3. **手动补数**：`python -m app.etl --source data/raw/load_hourly.csv` 或 `POST /etl/run`。

没引 APScheduler/Celery：只有一个作业、单进程，`threading.Event().wait(interval)` 就能既定时又能立刻停。
每次运行写一行 `etl_runs`，失败会把异常字符串截断 500 字存进 `message`，定时器本身不会因为一次异常退出。

`INSERT OR IGNORE` + 按日 `ON CONFLICT DO UPDATE` 保证重复执行不会重复计数：
第二次跑同一份 CSV，`rows_new=0`，读数还是 50,400 条。

## 5. 实测数字（本机 Windows 11 / Python 3.12 / SQLite，未做任何缓存）

| 项 | 实测 |
| --- | --- |
| 首次全量 ETL（50,400 行 CSV → 建库 + 2,101 天日汇总） | **16.1 s** |
| 第二次同源重跑（幂等，`rows_new=0`） | **16.0 s** |
| `/metrics/summary`（区间 2015-01-01~2020-09-30，扫 5 万行） | p50 **29.8 ms** / p95 31.1 ms |
| `/metrics/daily?limit=400`（读预聚合表） | p50 **4.6 ms** / p95 4.9 ms |
| `/metrics/peaks?top=10` | p50 **13.6 ms** / p95 14.2 ms |
| `/metrics/hourly_profile`（全天区间，GROUP BY 小时） | p50 **27.6 ms** / p95 28.5 ms |

口径：每个接口顺序请求 40 次取分位，客户端与 uvicorn 同机、`ETL_ENABLED=0` 排除后台抽数干扰。

**第二次重跑也要 16 s，是因为日汇总每次都全表重算**（2,101 个日期的峰值时刻是逐日子查询）。
这是已知的取舍：数据量再大就应该改成"只重算受影响的日期"，或者把峰值时刻用窗口函数一次算完。
现在没做，是因为 16 s 对一个 5 万行的批处理还不算问题，先如实写在这里。

## 6. 测试

```bash
pip install -r requirements-dev.txt
pytest -q            # 18 passed
```

覆盖点（全部用 72 行的手算夹具，不依赖真实数据文件）：

- ETL：行数/天数正确、**幂等**（重跑 `rows_new=0`）、源文件缺失返回 `skipped` 而不是崩、日电量等于当日求和；
- 接口：`summary` 的均值/峰/谷/电量与测试里独立算的一致、`daily` 每天一行且峰值小时对、`peaks` 降序与升序、`hourly_profile` 恰好 24 桶；
- 错误：日期格式错 400、区间倒置 400、无数据 404、参数越界 422；
- 运维：`/etl/runs` 有记录、`POST /etl/run` 返回 success、OpenAPI 里五个路径都在。

## 7. 局限与下一步

- `summary` 是实时扫表，区间越大越慢；数据量涨到千万行要加 `(ts_local)` 之外的预聚合（月表）或换 PostgreSQL 分区表。
- 没做鉴权、限流、分页游标——这是内网数据服务的最小版本。
- 定时器是进程内的，多副本部署会重复抽数；真要上生产应换成外部调度（cron / Airflow）加数据库锁。
- 没做 Docker 镜像（RAG 那个项目已经演示过容器化，这里不重复堆料）。

## 8. 简历两行版

> **负荷指标数据服务**（Python / FastAPI / SQLite / ETL）：把 5.04 万行小时级公开负荷数据按幂等 ETL 灌入 SQLite，
> 预聚合 2,101 天日指标，提供 4 个指标查询接口（p50 4.6~29.8 ms）与 ETL 运行审计；18 条 pytest 覆盖幂等、
> 边界与错误码，GitHub Actions 跑单测 + 起服务冒烟。

## 9. 数据来源

OPSD — Open Power System Data, *time_series* 数据集（CC-BY 4.0），列 `load_actual_entsoe_transparency`（德国实际负荷）。

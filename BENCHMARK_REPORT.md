# Benchmark & Observability Report — Day 14

> Mọi con số dưới đây lấy từ file trong `reports/` (load test, eval), `benchmark-results/` (Locust CSV),
> truy vấn Prometheus API và ảnh trong `screenshots/`. Không có số ước lượng.

**Họ tên:** Nguyen Anh Duong — 2A202604087
**Ngày chạy:** 2026-11-26 (giờ Việt Nam, GMT+7)
**Môi trường:** Laptop Windows 11, AMD Ryzen 5 5625U, 15.4 GB RAM; Docker Desktop (WSL2 backend) cấp 12 CPU / 7.4 GiB. Agent develop chạy trong container `python:3.11-slim`; công cụ đo (`load_test.py`, `run_eval.py`) chạy bằng `docker exec` ngay trong container agent, gọi `http://localhost:8001` / `http://localhost:8002`.

---

## 1. SLO của agent

| SLI | SLO | Lý do chọn ngưỡng này |
|---|---|---|
| p95 latency `/ask` | < 500 ms | LLM mock mất ~120–180 ms + retrieval ~20 ms, đo được p95 ≈ 220 ms ở tải thường (c1–c10). 500 ms chừa ~2 lần dư địa cho jitter, nhưng vẫn bắt được khi tail latency lan lên p95 (vd `MOCK_SLOW_RATE=0.1` → p95 1687.6 ms). Đây cũng là mặc định của `load_test.py` |
| Error rate `/ask` | < 2 % | Mock LLM có sẵn ~1% lỗi upstream (`MOCK_ERROR_RATE=0.01`), đo được 0.67–1.67%. Ngưỡng 2% chấp nhận nhiễu nền nhưng báo động khi lỗi tăng gấp đôi. (Alert production dùng ngưỡng 5% trong 1 phút để tránh báo động giả) |
| Accuracy trên golden dataset | ≥ 85 % (CI), mục tiêu 100 % | 85% là ngưỡng chặn merge trong CI ([.github/workflows/eval.yml](.github/workflows/eval.yml)); kèm điều kiện **không regression** so với baseline. Sau khi sửa knowledge base v2 đạt 23/23 nên lần chạy cuối dùng `--min-accuracy 1.0` |

---

## 1.1 Exercise 7.1 — Đọc metrics của agent (develop)

Chạy agent v2 (`AGENT_VERSION=v2 PORT=8002 python app.py`), gửi 1 câu hỏi rồi đọc `/metrics`:

```text
$ curl -s -X POST http://localhost:8002/ask -H "Content-Type: application/json" \
    -d '{"question": "Prometheus thu thập metrics như thế nào?"}'
{"answer":"Prometheus pull metrics bằng cách scrape endpoint /metrics theo chu kỳ. ...","model":"mock-llm-small","agent_version":"v2","usage":{"input_tokens":91,"output_tokens":55,"cost_usd":4.665e-05},"llm_latency_ms":151.6,"request_id":"bbfb291c1a08"}

$ curl -s http://localhost:8002/metrics | grep -v "^#"   (trích)
http_requests_total{method="POST",route="/ask",status="200"} 1.0
agent_in_flight_requests 0.0
llm_request_duration_seconds_bucket{le="0.1",model="mock-llm-small"} 0.0
llm_request_duration_seconds_bucket{le="0.2",model="mock-llm-small"} 1.0
llm_request_duration_seconds_count{model="mock-llm-small"} 1.0
llm_request_duration_seconds_sum{model="mock-llm-small"} 0.15158477802742332
llm_tokens_total{model="mock-llm-small",type="input"} 91.0
llm_tokens_total{model="mock-llm-small",type="output"} 55.0
llm_cost_usd_total{model="mock-llm-small"} 4.6649999999999996e-05
agent_question_length_chars_bucket{le="+Inf"} 1.0
agent_question_length_chars_count 1.0
agent_question_length_chars_sum 40.0
agent_info{model="mock-llm-small",version="v2"} 1.0
```

**1. Ví dụ cho mỗi loại metric:**

| Loại | Ví dụ trong output | Đặc điểm |
|---|---|---|
| **Counter** | `http_requests_total{method="POST",route="/ask",status="200"} 1.0`, `llm_tokens_total{...,type="input"} 91.0` | Chỉ tăng (reset về 0 khi process restart), tên kết thúc bằng `_total`. Đọc bằng `rate()` để ra req/s, tokens/s |
| **Gauge** | `agent_in_flight_requests 0.0`, `agent_info{model="mock-llm-small",version="v2"} 1.0` | Lên xuống tuỳ thời điểm: số request đang xử lý (saturation); `agent_info` là gauge hằng = 1 để mang label phiên bản |
| **Histogram** | `llm_request_duration_seconds_bucket{le="0.2",...} 1.0` + `_count` + `_sum` | Đếm số quan sát rơi vào từng bucket `le` (luỹ kế); `_sum / _count` ra trung bình, `histogram_quantile(0.95, ...)` ra p95. Ở đây LLM mất 0.152 s nên nằm ở bucket `le="0.2"`, chưa vào `le="0.1"` |

**2. Nếu dùng `request.url.path` thay cho `route.path` làm label `route`:** mỗi URL khác nhau tạo một time series mới cho **mỗi tổ hợp** `method × route × status` (và nhân thêm ~13 series cho histogram latency). Bot quét gọi hàng nghìn URL lạ (`/wp-admin`, `/.env`, `/a1b2c3`…), mỗi URL trả 404, sẽ sinh ra hàng nghìn → hàng chục nghìn series chỉ dùng một lần. Đây là **cardinality bùng nổ**: Prometheus giữ mỗi series trong RAM và index, nên tốn bộ nhớ, query chậm, có thể OOM; dashboard và alert cũng bị nhiễu. Hơn nữa, bất kỳ ai ngoài internet cũng điều khiển được số series, tức là có thể tấn công từ chối dịch vụ vào hệ thống giám sát. Dùng route **template** (`/ask`, và gom mọi URL không khớp vào `unmatched`) giữ số giá trị label cố định và nhỏ.

**Nhiệm vụ — metric `agent_question_length_chars`:** đã thêm vào [develop/app.py](06-lab-complete/benchmark-observability/develop/app.py):

```python
QUESTION_LENGTH = Histogram(
    "agent_question_length_chars", "Độ dài câu hỏi (ký tự)",
    buckets=(20, 50, 100, 200, 500, 1000, 2000),
)
# trong ask(), trước khi gọi LLM:
QUESTION_LENGTH.observe(len(body.question))
```

Output ở trên cho thấy metric hoạt động: câu hỏi 40 ký tự → `_count 1.0`, `_sum 40.0`. Dùng Histogram (bucket cố định) chứ không dùng label `length=<số>`, vì độ dài có vô số giá trị, làm label sẽ gây đúng vấn đề cardinality nêu ở câu 2.

---

## 2. Benchmark hiệu năng (develop, `load_test.py`)

### 2.1 Concurrency vs latency (agent v2)

`python load_test.py --url http://localhost:8002 --requests 300 --concurrency <c> --out reports/load_v2_c<c>.json`

| Concurrency | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Error rate | SLO |
|---|---|---|---|---|---|---|
| 1 | 4.26 | 187.7 | 218.7 | 1689.5 | 1.00% (3×503) | ✅ PASS |
| 10 | 34.67 | 193.0 | 226.8 | 1700.1 | 1.00% (3×503) | ✅ PASS |
| 50 | 110.84 | 201.6 | 294.5 | 1705.5 | 1.33% (4×503) | ✅ PASS |
| 100 | 49.52 | 867.2 | 3862.0 | 4368.2 | 1.67% (5×503) | ❌ FAIL (p95) |

Nguồn: `reports/load_v2_c1.json`, `load_v2_c10.json`, `load_v2_c50.json`, `load_v2_c100.json`.

**Nhận xét:** Từ 1 → 50, RPS tăng gần tuyến tính (4.26 → 34.67 → 110.84, tức ×8.1 rồi ×3.2) trong khi p50 gần như không đổi (~190–200 ms). Lý do: thời gian mỗi request chủ yếu là `asyncio.sleep` mô phỏng LLM, agent async nên chờ song song được, throughput ≈ concurrency / latency (1 / 0.234 s ≈ 4.3 RPS ở c=1). Mức 50 đã không còn tuyến tính hoàn toàn (lý tưởng ~210 RPS), p95 bắt đầu tăng (294.5 ms). Ở c=100 hệ thống **quá tải**: RPS giảm còn 49.52, p50 lên 867 ms, p95 3862 ms. Agent chỉ có 1 process uvicorn (1 event loop) và chạy chung CPU với chính load generator trong cùng container, nên khi 100 request đồng thời thì thời gian xếp hàng ở event loop (parse JSON, Pydantic, đếm metric, ghi log) lớn hơn thời gian chờ LLM. Đây là giả thuyết từ số liệu; muốn tách bạch cần chạy load generator ở máy/container khác. Kết luận: một instance giữ được SLO tới khoảng 50 request đồng thời; trên mức đó phải scale ngang.

p99 ≈ 1.7 s ở mọi mức là do `MOCK_SLOW_RATE=0.03` mặc định: 3% request bị cộng thêm 1500 ms, nằm đúng vùng p99.

### 2.2 Tail latency

`MOCK_SLOW_RATE=<x> AGENT_VERSION=v2 PORT=8002 python app.py`, rồi `load_test.py --requests 300 --concurrency 20 --out reports/load_v2_slow_<x>.json`

| `MOCK_SLOW_RATE` | avg (ms) | p95 (ms) | p99 (ms) |
|---|---|---|---|
| 0 | 189.4 | 218.2 | 235.9 |
| 0.03 (mặc định) | 222.8 | 221.5 | 1696.7 |
| 0.1 | 354.1 | 1687.6 | 1713.8 |

Nguồn: `reports/load_v2_slow_0.json`, `load_v2_slow_0.03.json`, `load_v2_slow_0.1.json`. (Lần chạy 0.03 có error rate 2.33% — 7 lỗi 503 ngẫu nhiên của mock — nên `load_test.py` báo FAIL ở tiêu chí error rate, p95 vẫn PASS.)

**Nhận xét:**
- Từ 0 → 0.03: avg chỉ tăng **+33.4 ms** (189.4 → 222.8), p95 gần như đứng yên (+3.3 ms), nhưng **p99 nhảy ×7.2** (235.9 → 1696.7 ms). 3% request chậm nằm trên ngưỡng 97% nên chỉ p99 "thấy".
- Từ 0 → 0.1: hơn 5% request chậm nên **p95 cũng nhảy lên 1687.6 ms** (×7.7), trong khi avg mới tăng +164.7 ms (×1.87).
- **p99 nhạy nhất** với request chậm, sau đó tới p95 khi tỉ lệ chậm vượt 5%. Average trộn 97% request nhanh với 3% request rất chậm thành một con số "trông ổn" (222.8 ms), che mất việc cứ 100 người dùng thì 3 người phải chờ ~1.7 s. SLO đặt theo average sẽ không bao giờ báo động cho nhóm người dùng này; đặt theo p95/p99 thì nói thẳng "95%/99% người dùng nhanh hơn X ms", tức là cam kết cho cả phần đuôi.

---

## 3. Benchmark chất lượng (develop, `eval/run_eval.py`)

| Chỉ số | Agent v1 | Agent v2 | Agent v2 (sau khi sửa KB) |
|---|---|---|---|
| Accuracy | 4.3% (1/23) | 91.3% (21/23) | 100.0% (23/23) |
| Avg tokens / câu | 57.0 | 109.0 | 115.0 |
| Tổng cost (USD) | 0.000403 | 0.000760 | 0.000802 |
| Cost / câu đúng (USD) | 0.00040275 | 0.00003619 | 0.00003488 |
| Latency p50 / p95 (ms) | 161.1 / 190.6 | 191.1 / 216.6 | 190.9 / 217.1 |
| Quality gate | FAIL (accuracy < 80%) | PASS (≥ 80%, 0 regression so với v1) | PASS (≥ 100%, 0 regression so với v2) |

Nguồn: `reports/eval_v1.json`, `reports/eval_v2.json` (`--baseline reports/eval_v1.json`), `reports/eval_v2_fixed.json` (`--min-accuracy 1.0 --baseline reports/eval_v2.json`).

**Những câu v2 trả lời sai ban đầu và cách bạn sửa:**

| ID | Keyword bị thiếu | Bạn đã sửa gì |
|---|---|---|
| security-02 ("JWT khác gì API key trong xác thực?") | `token`, `hết hạn`, `chữ ký` | Thêm entry `(["jwt", "api key", "xác thực"], ...)` vào `KNOWLEDGE_BASE`: API key là chuỗi bí mật cố định, không tự hết hạn; JWT là token có chữ ký số, chứa user và thời điểm hết hạn, server chỉ cần xác minh chữ ký |
| scaling-03 ("Kubernetes HPA scale dựa trên những chỉ số nào?") | `cpu`, `memory`, `custom metrics` | Thêm entry `(["hpa", "kubernetes", "autoscal"], ...)`: HPA tăng/giảm số pod dựa trên CPU, memory hoặc custom metrics như RPS, độ dài hàng đợi |

Trước khi thêm, mình grep `golden_dataset.jsonl` để chắc keyword mới (`jwt`, `api key`, `xác thực`, `hpa`, `kubernetes`, `autoscal`) chỉ xuất hiện ở đúng 2 câu này, và thêm entry vào **cuối** danh sách (khi hoà điểm, `retrieve_context` giữ thứ tự cũ) nên không câu nào khác đổi tài liệu được retrieve. Kết quả: `Câu được cải thiện: 2`, `Câu bị regression: 0`, `Quality gate (accuracy ≥ 100%, không regression): ✅ PASS`. Không sửa `golden_dataset.jsonl`. Phần sửa cũng được chép sang `production/utils/mock_llm.py`.

**Quality gate trong CI:** [.github/workflows/eval.yml](.github/workflows/eval.yml) chạy mỗi pull request: cài dependencies, bật agent v2 (`MOCK_ERROR_RATE=0`), chạy `python eval/run_eval.py --min-accuracy 0.85 --baseline reports/eval_v2_fixed.json`. `run_eval.py` trả **exit code 1** khi accuracy dưới ngưỡng hoặc có câu từng đúng ở baseline nay sai (regression) → step fail → job `quality-gate` đỏ. Bật branch protection "Require status checks to pass" cho job này thì PR không merge được. Đã kiểm chứng exit code ở local: v1 → `exit=1`, v2 → `exit=0`.

**Nhận xét về trade-off chất lượng / chi phí / latency giữa v1 và v2:**
- **Chất lượng:** v2 có retrieval nên accuracy tăng từ 4.3% lên 91.3% (+87 điểm %), sau khi bổ sung tài liệu lên 100%.
- **Chi phí:** prompt v2 kèm tài liệu nên tokens/câu tăng ×1.91 (57 → 109) và tổng cost tăng ×1.89. Nhưng v1 gần như luôn trả lời sai, nên **cost trên mỗi câu đúng của v2 rẻ hơn ×11.1** (0.00040275 → 0.00003619 USD). So "cost/câu" thì v1 rẻ hơn; so "cost/câu đúng" mới thấy v1 là phương án đắt nhất vì tiền trả cho câu trả lời vô dụng.
- **Latency:** v2 chậm hơn ~26–30 ms (p95 190.6 → 216.6 ms) do bước retrieval (~20 ms) và prompt dài hơn (latency mock tăng 0.2 ms/token đầu vào). Vẫn rất xa SLO 500 ms.
- Sửa KB tăng thêm 6 tokens/câu (+0.000042 USD tổng) để đạt 100%, cost/câu đúng còn giảm nhẹ.

---

## 4. Observability stack (production)

Stack: `docker compose -p k5-day14-observability up -d --build` (Nginx + agent + Prometheus + Grafana + Jaeger + Locust). Unit test alert rules: `promtool test rules /p/alert_rules_test.yml` → `SUCCESS`.

> Ghi chú: Dockerfile mẫu của `production/` bị lỗi `ModuleNotFoundError: No module named 'uvicorn'` (user `agent` có home `/app` nên Python tìm package ở `/app/.local`, trong khi package được copy vào `/home/agent/.local`). Mình thêm `ENV PYTHONUSERBASE=/home/agent/.local` (giống Dockerfile ở `05-scaling-reliability/`) rồi mới chạy được.

### 4.1 Screenshot

- [x] Dashboard Grafana khi đang có tải: [screenshots/grafana-dashboard.png](screenshots/grafana-dashboard.png) (Locust 30 users, 2 instance; lúc chụp: 18.5 req/s, error rate 0.59%, p95 293.02 ms, 2 instances up; phần đầu biểu đồ là 2 lần benchmark scaling 100 users)
- [x] Một trace chậm trong Jaeger: [screenshots/jaeger-slow-trace.png](screenshots/jaeger-slow-trace.png)
- [x] Một trace lỗi trong Jaeger (có event `exception`): [screenshots/jaeger-error-trace.png](screenshots/jaeger-error-trace.png)
- [x] Trang Alerts của Prometheus với 2 alert đang **firing** cùng lúc (`AgentHighErrorRate`, `AgentHighLatencyP95`): [screenshots/prometheus-alert-firing.png](screenshots/prometheus-alert-firing.png)

**Trả lời Exercise 7.4** (Locust 30 users / ramp 5, 2 instance, truy vấn Prometheus lúc 15:48:35):

1. **p95 = 294 ms, avg = 233 ms** (p50 = 174 ms, p99 = 1835 ms). avg và p95 gần nhau vì phần lớn request nhanh và đều; nhưng p99 gấp ~8 lần avg. Khoảng cách avg ↔ p99 chính là tail latency: ~3% request chậm thêm 1.5 s (`MOCK_SLOW_RATE=0.03`). Avg bị kéo lên một chút nên trông "hơi chậm", trong khi thực tế đa số request rất nhanh và một nhóm nhỏ rất chậm — chỉ percentile mới cho thấy hình dạng phân bố đó.
2. **Nginx chia đều:** 9.64 req/s (172.20.0.5) và 9.53 req/s (172.20.0.8), lệch ~1%. Nginx dùng round-robin trên các IP mà Docker DNS trả về cho `agent` (`resolve`), nên khi scale lên 3 thì panel cũng thấy 3 đường gần bằng nhau.
3. **Input tokens/s (1469) > output tokens/s (773):** prompt gửi vào LLM gồm system prompt + tài liệu retrieve được (agent v2) + câu hỏi, còn output chỉ là câu trả lời ngắn. Với v2 context chiếm phần lớn prompt; khi đổi sang v1 (thí nghiệm E) input tokens/s giảm còn 686 vì không còn context.
4. **`curl http://localhost:8080/metrics` → `404 Not Found` (trang lỗi của nginx).** `nginx.conf` có `location = /metrics` trả 404: endpoint này chỉ dành cho Prometheus scrape trực tiếp từng agent trong mạng nội bộ Docker. Mở ra ngoài sẽ lộ thông tin nội bộ (số request, model, chi phí, phiên bản), cho phép người ngoài dò tải hệ thống, và mỗi lần gọi qua LB chỉ trúng một instance nên số liệu cũng vô nghĩa.

### 4.2 Thí nghiệm "phá hệ thống"

Locust chạy nền 30 users suốt thời gian thí nghiệm. Mỗi lần đổi `.env` rồi `docker compose -p k5-day14-observability up -d agent`; thời gian đo bằng script poll `GET /api/v1/alerts` mỗi 5 giây, tính từ lúc chạy lệnh (T0).

| # | Thay đổi | Alert nào firing | Thời gian từ lúc đổi → firing | Panel nào phản ánh rõ nhất |
|---|---|---|---|---|
| A | `MOCK_ERROR_RATE=0.2` (chạy cùng B) | `AgentHighErrorRate` (value 0.186 = 18.6%) | pending +35 s, **firing +95 s** (T0 15:55:34 → 15:57:09) | Error rate (đỏ), LLM calls ok/error, Requests/s theo status (503 tăng) |
| B | `MOCK_SLOW_RATE=0.3` (chạy cùng A) | `AgentHighLatencyP95` (value 1.886 s) | pending +30 s, **firing +150 s** (→ 15:58:04) | Latency p50/p95/p99: p95, p99 vọt lên ~1.9 s, avg tăng ít hơn |
| C | `LLM_MODEL=mock-llm-large` | `LLMCostBurnRateHigh` | **firing +152 s** (T0 16:04:20 → 16:06:51) | Cost burn rate: 1m-rate từ ~$2.46/giờ lên **$22.60/giờ**; LLM latency p95 0.50 s; p95 /ask 736 ms |
| D | `docker pause k5-day14-observability-agent-1` | `AgentInstanceDown` (instance 172.20.0.8:8000, `up == 0`) | pending +16 s, **firing +46.5 s** (T0 16:07:48 → 16:08:34) | Instances up: 2 → 1. Error rate của agent vẫn xanh (1.79%), trong khi Nginx log ghi **29 lỗi 504** trong lúc pause |
| E | `AGENT_VERSION=v1` | **Không có** (sau ~3 phút, `/api/v1/alerts` trả `[]`) | — | Retrieval hit ratio mất dữ liệu (không còn retrieval), tokens/s input 1398 → 686, bảng "Phiên bản đang chạy" đổi sang v1. p95 199 ms, error rate 1.0% → mọi panel hạ tầng vẫn xanh |

Quan sát thêm:
- `LLMCostBurnRateHigh` **đã firing ngay ở tải nền** trước khi làm thí nghiệm C: 30 users tạo ~19 req/s × ~$0.00003/req ≈ $2.0–2.5/giờ, sát ngưỡng $2. Ở thí nghiệm C alert đi từ pending (vừa reset sau khi restart) tới firing sau 152 s. Ngưỡng $2/giờ quá thấp so với tải 30 users; production nên đặt ngưỡng theo budget thật (vd budget ngày / 24 × hệ số) thay vì con số cố định.
- Khi A+B chạy, `LLMCostBurnRateHigh` lại về inactive: request chậm + lỗi làm Locust (closed-loop) gửi ít request hơn, nên tiền tiêu/giờ giảm. Một sự cố có thể làm một metric khác "đẹp lên".
- Mỗi lần `up -d agent` tạo lại container với IP mới, `AgentInstanceDown` vào **pending** cho IP cũ ~10–15 s rồi biến mất (không firing vì `for: 30s` và Prometheus refresh DNS mỗi 10 s). `for:` giúp tránh báo động giả lúc redeploy.

**Thí nghiệm E không làm alert nào firing. Bạn sẽ phát hiện loại sự cố này trong production bằng cách nào?**

Đổi sang v1 làm accuracy rơi từ 100% xuống 4.3% (theo eval), nhưng latency còn *tốt hơn* và error rate không đổi, nên các alert hạ tầng (4 Golden Signals) không thể thấy: request vẫn trả 200, chỉ là trả lời sai. Cách phát hiện:
1. **Chặn trước khi deploy:** quality gate eval trong CI/CD ([.github/workflows/eval.yml](.github/workflows/eval.yml)) — v1 chỉ đúng 1/23 (4.3%), tức 22 câu từng đúng ở baseline `eval_v2_fixed.json` (23/23) nay sai, nên pipeline fail, không lên được production.
2. **Giám sát chất lượng khi đang chạy:** chạy eval định kỳ (synthetic check) trên golden dataset với production rồi đẩy accuracy thành metric (vd `agent_eval_accuracy`) và alert khi < 85%; theo dõi metric proxy như retrieval hit ratio (alert khi tụt về 0), tokens/s đầu vào giảm đột ngột, `agent_info{version}` đổi ngoài kế hoạch deploy.
3. **Tín hiệu từ người dùng:** thu feedback 👍/👎, tỉ lệ hỏi lại, và LLM-as-judge chấm mẫu ngẫu nhiên các câu trả lời thật.

### 4.3 Debug bằng trace

Trace chậm nhất trong 12 phút (tìm qua Jaeger API v3, `duration_min=1500ms`, sắp xếp theo thời lượng):

- `trace_id`: `76d7c686ec1f0766a4605d70367b1b73`
- Tổng thời gian: **1763.6 ms** (`POST /ask`, HTTP 200)
- Span chiếm nhiều thời gian nhất: **`chat mock-llm-small` (1692.2 ms, 96.0%)** — gọi LLM; `agent.retrieve_context` chỉ 24.5 ms (1.4%), phần code còn lại của agent ~47 ms. Kết luận: chậm do LLM upstream (request rơi vào nhóm "slow" của mock), không phải code của agent → hướng xử lý là timeout/retry/fallback model hoặc streaming, không phải tối ưu code.

```text
POST /ask                    1763.6 ms 100.0%
└── agent.run                1716.9 ms  97.4%  agent.version=v2, agent.question.length=47
    ├── agent.retrieve_context  24.5 ms   1.4%  retrieval.documents=1
    └── chat mock-llm-small   1692.2 ms  96.0%  gen_ai.request.model=mock-llm-small,
                                                gen_ai.usage.input_tokens=70, output_tokens=33
```

- Dòng log tương ứng (`docker compose -p k5-day14-observability logs agent | grep 76d7c686ec1f0766a4605d70367b1b73`):

```json
{"ts": "2026-11-26T08:44:01.451744+00:00", "level": "INFO", "service": "observable-agent", "instance": "a1cf6ae0eab3", "event": "llm_call", "trace_id": "76d7c686ec1f0766a4605d70367b1b73", "span_id": "9c857de8b120247d", "request_id": "26f75145a23a", "model": "mock-llm-small", "agent_version": "v2", "input_tokens": 70, "output_tokens": 33, "cost_usd": 3e-05, "llm_ms": 1692.4}
{"ts": "2026-11-26T08:44:01.452902+00:00", "level": "INFO", "service": "observable-agent", "instance": "a1cf6ae0eab3", "event": "http_request", "trace_id": "76d7c686ec1f0766a4605d70367b1b73", "span_id": "9c857de8b120247d", "request_id": "26f75145a23a", "method": "POST", "route": "/ask", "status": 200, "ms": 1719.5}
```

Trace lỗi (ảnh `jaeger-error-trace.png`): `trace_id` **`ea24907d1c1d73fce94e4faf20957386`**, `POST /ask` 108.4 ms trả **503**; span `chat mock-llm-small` (84.0 ms) có status error và event `exception` (`exception.type=utils.mock_llm.LLMError`, `exception.message=Upstream LLM error: 503 Service Unavailable (mock)`). Log tương ứng tìm bằng `grep llm_error`:

```json
{"ts": "2026-11-26T08:52:40.676242+00:00", "level": "INFO", "service": "observable-agent", "instance": "045dfb75c117", "event": "llm_error", "trace_id": "ea24907d1c1d73fce94e4faf20957386", "span_id": "963ae3e850501239", "request_id": "8e1fc8a7ced4", "error": "Upstream LLM error: 503 Service Unavailable (mock)"}
```

---

## 5. Benchmark scaling (production, Locust headless, 100 users, 2 phút)

```bash
docker compose -p k5-day14-observability up -d --build --scale agent=1
docker compose -p k5-day14-observability run --rm --no-deps locust -f /mnt/locust/locustfile.py --host http://nginx \
  --headless -u 100 -r 10 -t 2m --csv /mnt/results/scale_1
docker compose -p k5-day14-observability up -d --scale agent=3      # chờ Prometheus thấy đủ 3 target up=1
docker compose -p k5-day14-observability run --rm --no-deps locust ... --csv /mnt/results/scale_3
```

(Thêm `--no-deps` vì `compose run` mặc định khởi động lại dependency theo `deploy.replicas: 2`, làm lần chạy "1 instance" thành 2 instance.)

Số liệu dòng `POST /ask` trong `benchmark-results/scale_1_stats.csv` và `scale_3_stats.csv`:

| Số instance | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Failures |
|---|---|---|---|---|---|
| 1 | 60.16 | 190 | 290 | 1700 | 80 / 7199 (1.11%, đều là 503 từ mock LLM) |
| 3 | 59.47 | 190 | 230 | 1700 | 73 / 7119 (1.03%, đều là 503 từ mock LLM) |

(Dòng Aggregated gồm cả `GET /health`: 65.73 RPS vs 65.61 RPS.)

**Giải thích kết quả:** Scale 1 → 3 instance **không tăng RPS** (60.16 → 59.47) và chỉ cải thiện p95 một chút (290 → 230 ms); p50 và p99 không đổi.
- RPS không đổi vì Locust là **closed-loop**: 100 user, mỗi user chờ `between(0.5, 2)` giây (trung bình 1.25 s) rồi mới gửi request tiếp. Trần lý thuyết ≈ 100 / (1.25 + 0.24) ≈ 67 req/s — đúng bằng mức đo được (65.7 tổng). Lượng tải do Locust quyết định, không phải do agent, nên thêm instance không thể tăng RPS.
- 1 instance (giới hạn 0.5 CPU) đã gánh được ~60 req/s mà p50 vẫn 190 ms, vì phần lớn thời gian là chờ LLM (`await asyncio.sleep`), không tốn CPU. Ở 1 instance p95 bắt đầu nhích lên (290 ms) do chút xếp hàng CPU; chia ra 3 instance thì hàng đợi này biến mất (230 ms).
- p99 = 1700 ms ở cả hai vì là `MOCK_SLOW_RATE=0.03` của LLM: request chậm tại upstream thì thêm instance agent không giúp gì. **Nút thắt là LLM upstream** (latency và lỗi 503 ~1%), không phải số instance. Muốn cải thiện tail latency cần timeout + retry sang provider/model khác, cache câu trả lời, hoặc streaming để người dùng thấy token đầu sớm hơn.

---

## 6. Kết luận

- 3 điều bạn học được về benchmark & observability:
  1. **Đặt SLO theo percentile, không theo average.** Chỉ 3% request chậm đã làm p99 tăng ×7.2 trong khi avg tăng 33 ms; 10% request chậm làm p95 tăng ×7.7 mà avg chưa tới ×2.
  2. **Hạ tầng xanh ≠ agent tốt.** Đổi sang v1 làm accuracy 100% → 4.3% mà không alert nào kêu; ngược lại "cost/câu" của v1 rẻ hơn nhưng "cost/câu đúng" đắt gấp 11 lần. Với AI agent, eval chất lượng phải là một phần của pipeline và của giám sát, cùng cấp với latency/error.
  3. **Metric chỉ thấy những gì chính service đó thấy, và phải đọc metric cùng trace/log.** Pause một instance → Nginx trả 29 lỗi 504 nhưng error rate của agent vẫn 1.79%; trace cho biết ngay 96% thời gian của request chậm nằm ở LLM, và `trace_id` trong log JSON nối log ↔ trace.
- Nếu đưa agent này lên production thật, bạn sẽ thêm metric / alert nào nữa?
  - Metric ở tầng **Nginx/LB** (tỉ lệ 5xx, 504, upstream response time) và **synthetic check từ bên ngoài**, để bắt được lỗi mà agent không thấy (thí nghiệm D).
  - **Accuracy từ eval định kỳ** (`agent_eval_accuracy`) + alert khi < 85%; alert khi retrieval hit ratio tụt về 0 hoặc `agent_info{version}` đổi ngoài lịch deploy (thí nghiệm E).
  - **Cost theo budget thật**: alert theo % budget ngày/tháng đã tiêu (khớp với cost guard ở Part 6) thay cho ngưỡng cố định $2/giờ đang báo động giả ở tải 30 users; thêm cost theo model/tenant.
  - **Multi-window burn-rate alert** cho error budget (vd 1h + 6h) thay vì ngưỡng tĩnh 5% trong 1 phút, và **time-to-first-token** nếu chuyển sang streaming.
  - Saturation: `agent_in_flight_requests` theo instance, CPU/memory container, độ dài hàng đợi event loop (ở c=100 latency vỡ dù CPU host còn dư).

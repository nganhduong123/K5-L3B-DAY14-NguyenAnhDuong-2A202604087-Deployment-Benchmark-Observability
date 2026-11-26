# Day 14 Lab — Mission Answers

> Môi trường chạy: Windows 11, Docker Desktop (engine 29.9.2, Compose v5.6.1), Python 3.13 (host) / Python 3.11-slim (container).
> Các app mẫu Part 1–5 chạy trong container `python:3.11-slim` (hoặc image của bài) và map ra cổng khác 8000
> (18020, 18040, 18041, 18050) vì cổng 8000 trên máy đang bận. Lệnh `curl` bên dưới ghi đúng cổng đã gọi.

---

## Part 1: Localhost vs Production

### Exercise 1.1: Anti-patterns trong `01-localhost-vs-production/develop/app.py`

| # | Anti-pattern | Dòng | Vì sao nguy hiểm |
|---|---|---|---|
| 1 | Hardcode secret: `OPENAI_API_KEY = "sk-hardcoded-..."` và `DATABASE_URL` chứa mật khẩu `password123` | 17–18 | Push lên GitHub là lộ key/mật khẩu; xoá file sau đó vẫn còn trong lịch sử git. Muốn đổi key phải sửa code và deploy lại |
| 2 | Log ra secret: `print(f"[DEBUG] Using key: {OPENAI_API_KEY}")` | 34 | Secret nằm trong log của platform, ai đọc được log là có key |
| 3 | Dùng `print()` thay vì logging có cấu trúc, không có level, không có request id | 33, 38 | Không lọc/tìm được trong log aggregator; không phân biệt INFO/ERROR; log cả nội dung câu trả lời |
| 4 | Config cứng trong code: `DEBUG = True`, `MAX_TOKENS = 500` | 21–22 | Muốn đổi giữa dev/staging/prod phải sửa code; debug bật trong production |
| 5 | Không có `/health` (và `/ready`) | 42–43 | Platform không biết app còn sống hay đã treo để restart; LB không biết lúc nào được route traffic. Đã kiểm chứng: `GET /health` → **404** |
| 6 | Bind `host="localhost"` | 51 | Trong container chỉ nhận kết nối từ chính container → từ ngoài không gọi được |
| 7 | Port cố định `port=8000` | 52 | Railway/Render cấp port qua biến `PORT`; port cứng → healthcheck fail, deploy fail |
| 8 | `reload=True` | 53 | Chế độ dev: tốn CPU theo dõi file, có thể restart giữa chừng; không dùng cho production |
| 9 | Không xử lý shutdown (không lifespan, không SIGTERM) | — | Khi platform tắt/redeploy, request đang chạy bị cắt ngang |
| 10 | Không validate input: `question: str` qua query, không giới hạn độ dài | 31 | Câu hỏi rất dài → tốn token/tiền; gửi JSON body thì nhận 422 |

### Exercise 1.2: Chạy bản develop

```text
$ curl -X POST "http://localhost:8000/ask?question=Hello"
HTTP/1.1 200 OK
server: uvicorn
content-type: application/json

{"answer":"Agent đang hoạt động tốt! (mock response) Hỏi thêm câu hỏi đi nhé."}

$ curl -i http://localhost:8000/health
HTTP/1.1 404 Not Found
{"detail":"Not Found"}

$ curl -X POST http://localhost:8000/ask -H 'Content-Type: application/json' -d '{"question":"Hello"}'
422          # bản develop chỉ nhận question qua query string
```

Log server: `Uvicorn running on http://localhost:8000` và `Started reloader process ... using WatchFiles` → đúng 2 anti-pattern (bind localhost, reload).
**Nhận xét:** chạy được nhưng chưa production-ready: không health check, secret nằm trong code, chỉ nghe trên localhost.

### Exercise 1.3: So sánh develop vs production

Kết quả chạy bản production (`cp .env.example .env && python app.py`):

```text
$ curl http://localhost:8000/health
{"status":"ok","uptime_seconds":46.6,"version":"1.0.0","environment":"development","timestamp":"2026-11-26T07:50:48.741007+00:00"}
$ curl http://localhost:8000/ready
{"ready":true}
$ curl -X POST http://localhost:8000/ask -H "Content-Type: application/json" -d '{"question":"Hello"}'
{"question":"Hello","answer":"Agent đang hoạt động tốt! (mock response) Hỏi thêm câu hỏi đi nhé.","model":"gpt-4o-mini"}
```

Log khởi động: `WARNING:root:OPENAI_API_KEY not set — using mock LLM` và `Uvicorn running on http://0.0.0.0:8000`.

| Feature | Develop | Production | Tại sao quan trọng? |
|---|---|---|---|
| Config | Hardcode trong code (`DEBUG = True`, key, DB URL) | `config.py` đọc env (`os.getenv`), có `validate()` fail-fast khi thiếu `AGENT_API_KEY` ở production | Cùng một image chạy được ở dev/staging/prod chỉ bằng đổi biến môi trường; secret không vào git |
| Secrets | `sk-...` trong code và còn bị `print` ra log | Đọc từ env, log chỉ ghi `question_length` | Lộ key = mất tiền; secret phải xoay vòng được mà không sửa code |
| Health check | Không có (404) | `/health` (liveness: uptime, version) + `/ready` (readiness: `is_ready`, 503 khi chưa sẵn sàng) | Platform restart container khi liveness fail; LB chỉ gửi traffic khi ready |
| Logging | `print()` text tự do | Log định dạng JSON qua `logging` | JSON parse được ở Loki/Datadog, lọc theo field, không lẫn secret |
| Host / Port | `localhost:8000` cứng | `HOST=0.0.0.0`, `PORT` từ env | Container cần nghe 0.0.0.0; platform cấp port động |
| Reload / Debug | `reload=True` luôn bật | `reload=settings.debug` (mặc định false) | Production không theo dõi file, không bật debug |
| Shutdown | Đột ngột | `lifespan` có phần shutdown + handler SIGTERM | Hoàn thành request đang chạy trước khi tắt, không mất dữ liệu khi redeploy |
| CORS | Không có | `allowed_origins` từ env | Chỉ frontend được phép mới gọi được từ trình duyệt |

**Một điểm mình quan sát được khi chạy:** log JSON `agent_request` của bản production *không* xuất hiện. Nguyên nhân: `config.py` gọi `logging.warning(...)` lúc import, việc này tự cấu hình root logger (format mặc định, level WARNING) trước khi `app.py` gọi `logging.basicConfig(...)`, nên `basicConfig` sau đó không có tác dụng và log INFO bị bỏ. Đây là lý do ở Part 6 mình tự gắn handler + `JsonFormatter` cho logger riêng thay vì dựa vào `basicConfig`.

---

## Part 2: Docker

### Exercise 2.1: Câu hỏi về `02-docker/develop/Dockerfile`

1. **Base image:** `python:3.11` — bản Python đầy đủ (Debian + build tools), đo được image cuối 1.67 GB.
2. **Working directory:** `/app` (`WORKDIR /app`); mọi lệnh `COPY`/`RUN`/`CMD` sau đó chạy trong thư mục này.
3. **Vì sao `COPY requirements.txt` trước:** Docker cache theo từng layer. Requirements ít thay đổi, code thay đổi liên tục. Copy requirements + `pip install` trước thì khi chỉ sửa `app.py`, layer cài thư viện vẫn dùng cache → build lại mất vài giây thay vì cài lại toàn bộ. Nếu `COPY . .` trước thì mỗi lần sửa code đều làm hỏng cache của bước `pip install`.
4. **CMD vs ENTRYPOINT:** `ENTRYPOINT` là lệnh cố định của container (chỉ đổi được bằng `--entrypoint`); `CMD` là lệnh/tham số mặc định, bị thay thế khi truyền lệnh sau `docker run <image> ...`. Khi dùng cả hai, `CMD` trở thành tham số mặc định cho `ENTRYPOINT`. Dạng exec (`["python","app.py"]`) giúp process là PID 1 và nhận được SIGTERM.

### Exercise 2.2: Build và run

```text
$ docker build -f 02-docker/develop/Dockerfile -t my-agent:develop .
$ docker run -d -p 18020:8000 my-agent:develop
$ curl -X POST "http://localhost:18020/ask?question=What%20is%20Docker%3F"
{"answer":"Container là cách đóng gói app để chạy ở mọi nơi. Build once, run anywhere!"}
$ curl http://localhost:18020/health
{"status":"ok","uptime_seconds":0.9,"container":true}
$ docker images my-agent:develop
IMAGE              ID             DISK USAGE   CONTENT SIZE
my-agent:develop   70632a2a7596       1.67GB          426MB
```

### Exercise 2.3: Multi-stage build (`02-docker/production/Dockerfile`)

- **Stage 1 (builder, `python:3.11-slim`):** cài `gcc`, `libpq-dev` rồi `pip install --user -r requirements.txt` vào `/root/.local`. Stage này có compiler, apt cache… nhưng **không** được deploy.
- **Stage 2 (runtime, `python:3.11-slim`):** tạo user `appuser` (non-root), chỉ `COPY --from=builder /root/.local` (40.8 MB theo `docker history`) + `main.py` + `utils/`, thêm `HEALTHCHECK`, chạy `uvicorn` 2 worker.
- **Vì sao nhỏ hơn:** base `slim` thay vì bản full (~1.6 GB → ~190 MB), và gcc/header/apt cache ở lại stage builder, không vào image cuối.

```text
$ docker build -f 02-docker/production/Dockerfile -t my-agent:advanced .
$ docker images | grep my-agent
my-agent:advanced   84aa160d11cb    240MB    57.4MB
my-agent:develop    70632a2a7596   1.67GB     426MB
$ docker image inspect -f '{{.Size}}' my-agent:develop my-agent:advanced
1667792287
239815238
```

- Develop: **1667.8 MB**
- Production: **239.8 MB**
- Chênh lệch: (1667.8 − 239.8) / 1667.8 = **giảm 85.6%** (image production chỉ bằng 14.4% image develop)

### Exercise 2.4: Docker Compose stack (`02-docker/production/docker-compose.yml`)

```text
                      network "internal" (bridge)
 Client ──:80──▶ ┌────────┐  proxy_pass   ┌───────────┐  REDIS_URL   ┌─────────┐
  (curl)         │ nginx  │ ────────────▶ │  agent    │ ───────────▶ │  redis  │ :6379
                 │ :80    │  agent:8000   │  :8000    │              └─────────┘
                 └────────┘  rate limit   │ (uvicorn  │  QDRANT_URL  ┌─────────┐
                             10r/s/IP     │  2 worker)│ ───────────▶ │ qdrant  │ :6333
                                          └───────────┘              └─────────┘
```

- **Services được start:** `nginx` (reverse proxy + load balancer, cổng duy nhất mở ra ngoài: 80/443), `agent` (build từ Dockerfile, target `runtime`, không expose port), `redis` (cache/session/rate limit), `qdrant` (vector DB cho RAG).
- **Giao tiếp:** cùng network bridge `internal`, gọi nhau bằng tên service qua DNS nội bộ của Docker (`agent:8000`, `redis://redis:6379/0`, `http://qdrant:6333`). `agent` chỉ start khi `redis` và `qdrant` healthy (`depends_on: condition: service_healthy`).

```text
$ docker compose -p k5-day14-docker up -d          # đã `touch .env.local` trước
$ docker compose -p k5-day14-docker ps
NAME                       IMAGE                   STATUS                    PORTS
k5-day14-docker-agent-1    k5-day14-docker-agent   Up 15 seconds (healthy)   8000/tcp
k5-day14-docker-nginx-1    nginx:alpine            Up 15 seconds             0.0.0.0:80->80/tcp, 0.0.0.0:443->443/tcp
k5-day14-docker-qdrant-1   qdrant/qdrant:v1.9.0    Up 27 seconds (healthy)   6333-6334/tcp
k5-day14-docker-redis-1    redis:7-alpine          Up 26 seconds (healthy)   6379/tcp

$ curl -i http://localhost/health
HTTP/1.1 200 OK
Server: nginx
X-Frame-Options: DENY
X-Content-Type-Options: nosniff
{"status":"ok","uptime_seconds":14.4,"version":"2.0.0","timestamp":"2026-11-26T08:32:53.764006"}

$ curl -X POST http://localhost/ask -H "Content-Type: application/json" -d '{"question": "Explain microservices"}'
HTTP/1.1 200 OK
Server: nginx
{"answer":"Đây là câu trả lời từ AI agent (mock). Trong production, đây sẽ là response từ OpenAI/Anthropic."}
```

Header `Server: nginx` và các security header chứng tỏ request đi qua Nginx rồi mới tới agent.

---

## Part 3: Cloud Deployment

### Exercise 3.1: Deploy agent Part 6 lên Railway

- URL: **https://agent-production-b0a63135.up.railway.app** (agent Part 6 + Redis trên Railway)
- 4 lệnh tự kiểm của CP6: `/health` **200**, `/ready` **200**, `/ask` không key **401**, `/ask` có key **200**; vượt 10 request/phút → **429**.
- Chi tiết, biến môi trường, lệnh test và ảnh: xem [DEPLOYMENT.md](DEPLOYMENT.md) và `screenshots/`.

### Exercise 3.2: So sánh `railway.toml` với `render.yaml`

| Khía cạnh | `railway.toml` (06-lab-complete) | `render.yaml` (06-lab-complete) |
|---|---|---|
| Phạm vi | Cấu hình **một** service (build + deploy) | **Blueprint** mô tả cả hạ tầng: web service + Redis (`keyvalue`) trong cùng một file |
| Build | `builder = "DOCKERFILE"` | `runtime: docker`, cần `rootDir`/`dockerfilePath` vì repo có nhiều thư mục |
| Healthcheck | `healthcheckPath = "/health"`, `healthcheckTimeout` | `healthCheckPath: /health` |
| Restart | `restartPolicyType = "ON_FAILURE"`, số lần retry | Render tự quản lý, không khai báo |
| Biến môi trường / secret | Không nằm trong file; đặt bằng `railway variables set` hoặc dashboard | Khai báo ngay trong file: giá trị thường ghi thẳng, secret dùng `sync: false` (nhập tay) hoặc `generateValue: true`; `REDIS_URL` lấy bằng `fromService` từ Redis cùng Blueprint |
| Redis | Thêm plugin/service Redis riêng trên Railway rồi tham chiếu biến | Khai báo service `keyvalue` trong cùng file |
| Region / plan | Chọn trên dashboard | `region: singapore`, `plan: free` trong file |
| Port | Railway inject `PORT`; Dockerfile dùng `${PORT:-8000}` | Render cũng inject `PORT`; dùng chung Dockerfile |

**Vì sao khác:** Railway thiên về "deploy nhanh một service từ CLI", phần còn lại cấu hình trên dashboard; Render dùng mô hình Infrastructure-as-Code (Blueprint) nên một file mô tả đủ service, database và cách nối biến môi trường giữa chúng. So với bản mẫu trong `03-cloud-deployment/` (Nixpacks/`runtime: python` + `startCommand`), bản của mình build bằng Dockerfile nên chạy giống hệt image đã test local.

### Exercise 3.3: Pipeline Cloud Run (`cloudbuild.yaml` + `service.yaml`)

1. **test** — Cloud Build chạy container `python:3.11-slim`, cài requirements + pytest và chạy `pytest tests/`; test fail thì pipeline dừng.
2. **build** — `docker build` image, gắn 2 tag `gcr.io/$PROJECT_ID/ai-agent:$COMMIT_SHA` và `:latest`, dùng `--cache-from :latest` để tận dụng layer cache (`waitFor: [test]`).
3. **push** — đẩy mọi tag lên Container Registry.
4. **deploy** — `gcloud run deploy` image theo `$COMMIT_SHA` lên region `asia-southeast1`: min 1 / max 10 instance, 512Mi, 1 CPU, timeout 60s, `ENVIRONMENT=production`, `OPENAI_API_KEY` lấy từ Secret Manager.
5. `service.yaml` mô tả cùng service theo dạng Knative khai báo: autoscaling (`minScale 1`, `maxScale 10`, target 80 request đồng thời/instance), secret qua `secretKeyRef`, `livenessProbe` gọi `/health`, `startupProbe` gọi `/ready`.

---

## Part 4: API Security

### Exercise 4.1: API Key authentication (`04-api-gateway/develop`)

- **Key được check ở đâu:** dependency `verify_api_key()` dùng `APIKeyHeader(name="X-API-Key")`, gắn vào `/ask` bằng `Depends(verify_api_key)`. Key đúng lấy từ env `AGENT_API_KEY`.
- **Sai key:** thiếu header → **401**; có header nhưng sai → **403** `Invalid API key`. (Ở Part 6 mình trả 401 cho cả hai trường hợp theo hợp đồng của bài.)
- **Rotate key:** đổi giá trị `AGENT_API_KEY` trên platform rồi restart/redeploy, không sửa code. Muốn không downtime thì cho phép tạm thời 2 key (cũ + mới), báo client chuyển sang key mới rồi bỏ key cũ.

Chạy với `AGENT_API_KEY=secret-key-123 python app.py`:

```text
$ curl -i -X POST http://localhost:18040/ask -H "Content-Type: application/json" -d '{"question": "Hello"}'
HTTP/1.1 401 Unauthorized
{"detail":"Missing API key. Include header: X-API-Key: <your-key>"}

$ curl -i -X POST http://localhost:18040/ask -H "X-API-Key: wrong-key" -H "Content-Type: application/json" -d '{"question": "Hello"}'
HTTP/1.1 403 Forbidden
{"detail":"Invalid API key."}

$ curl -i -X POST http://localhost:18040/ask -H "X-API-Key: secret-key-123" -H "Content-Type: application/json" -d '{"question": "Hello"}'
HTTP/1.1 200 OK
{"question":"Hello","answer":"Đây là câu trả lời từ AI agent (mock). Trong production, đây sẽ là response từ OpenAI/Anthropic."}
```

### Exercise 4.2: JWT (`04-api-gateway/production`)

**JWT flow (`auth.py`):** `POST /auth/token` kiểm tra username/password → `create_token()` ký payload `{sub, role, iat, exp(+60 phút)}` bằng HS256 với `JWT_SECRET` → client gửi `Authorization: Bearer <token>` → `verify_token()` kiểm chữ ký và hạn, lấy `username`, `role` mà không cần tra database. Hết hạn → 401, chữ ký sai → 403.

```text
$ curl -i -X POST http://localhost:18041/auth/token -H "Content-Type: application/json" -d '{"username": "student", "password": "demo123"}'
HTTP/1.1 200 OK
{"access_token":"<TOKEN>","token_type":"bearer","expires_in_minutes":60,"hint":"Include in header: Authorization: Bearer <TOKEN>..."}

$ curl -i -X POST http://localhost:18041/ask -H "Content-Type: application/json" -d '{"question": "Explain JWT"}'
HTTP/1.1 401 Unauthorized
www-authenticate: Bearer
{"detail":"Authentication required. Include: Authorization: Bearer <token>"}

$ curl -i -X POST http://localhost:18041/ask -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"question": "Explain JWT"}'
HTTP/1.1 200 OK
{"question":"Explain JWT","answer":"Tôi là AI agent được deploy lên cloud. Câu hỏi của bạn đã được nhận.","usage":{"requests_remaining":9,"budget_remaining_usd":1.9e-05}}
```

### Exercise 4.3: Rate limiting

- **Algorithm:** sliding window log — mỗi user một `deque` timestamp; bỏ các timestamp cũ hơn 60 giây, đếm phần còn lại.
- **Limit:** user thường 10 request/phút (`rate_limiter_user`), admin 100 request/phút (`rate_limiter_admin`).
- **Bypass cho admin:** `/ask` chọn limiter theo `role` trong JWT → tài khoản `teacher` (role `admin`) dùng limiter 100/phút. Muốn bỏ hẳn giới hạn thì bỏ qua `limiter.check()` khi `role == "admin"`.
- **Hạn chế:** state nằm trong RAM của process → nhiều worker/instance thì mỗi nơi đếm riêng, restart là mất. Part 6 mình chuyển sang Redis sorted set.

Vòng lặp 20 request với token của `student` (request đầu tiên ở 4.2 đã tính 1 lần vào cửa sổ):

```text
$ for i in {1..20}; do curl -s -o /dev/null -w "Request $i: %{http_code}\n" -X POST http://localhost:18041/ask \
    -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d "{\"question\": \"Test $i\"}"; done
Request 1: 200
Request 2: 200
...
Request 9: 200
Request 10: 429
Request 11: 429
...
Request 20: 429

$ curl -i -X POST http://localhost:18041/ask -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"question": "Test 21"}'
HTTP/1.1 429 Too Many Requests
x-ratelimit-limit: 10
x-ratelimit-remaining: 0
x-ratelimit-reset: 1795681526
retry-after: 54
{"detail":{"error":"Rate limit exceeded","limit":10,"window_seconds":60,"retry_after_seconds":54}}

$ curl -s http://localhost:18041/me/usage -H "Authorization: Bearer $TOKEN"
{"user_id":"student","date":"2026-11-26","requests":10,"input_tokens":40,"output_tokens":304,"cost_usd":0.000188,"budget_usd":1.0,"budget_remaining_usd":0.999812,"budget_used_pct":0.0}
```

Đúng 10 request thành công (1 ở bước 4.2 + 9 trong vòng lặp), request thứ 11 trở đi bị 429 kèm `Retry-After`.

### Exercise 4.4: Cost guard

Cách mình làm (code ở [06-lab-complete/app/cost_guard.py](06-lab-complete/app/cost_guard.py)):

```python
def check_budget() -> None:                      # gọi TRƯỚC khi gọi LLM
    daily_key, monthly_key = _keys()             # cost:daily:2026-11-26, cost:monthly:2026-11 (UTC)
    daily, monthly = r.mget(daily_key, monthly_key)
    if float(daily or 0) >= settings.daily_budget_usd:     raise HTTPException(402, "Daily budget exceeded")
    if float(monthly or 0) >= settings.monthly_budget_usd: raise HTTPException(402, "Monthly budget exceeded")

def record_cost(input_tokens, output_tokens) -> float:   # gọi SAU khi gọi LLM
    cost = input_tokens/1000*0.00015 + output_tokens/1000*0.0006
    pipe = r.pipeline()
    pipe.incrbyfloat(daily_key, cost);   pipe.expire(daily_key, 2*24*3600)
    pipe.incrbyfloat(monthly_key, cost); pipe.expire(monthly_key, 32*24*3600)
    pipe.execute()
```

- **Lưu ở Redis**, không ở RAM: mọi worker/instance cộng dồn vào cùng một key, restart không mất số liệu.
- **Reset tự động:** key gắn ngày/tháng UTC trong tên → sang ngày/tháng mới là key mới (tổng = 0); `EXPIRE` dọn key cũ.
- **Nguyên tử:** `INCRBYFLOAT` chạy trong Redis nên nhiều request đồng thời không ghi đè nhau.
- **Hai lớp ngân sách:** `DAILY_BUDGET_USD` chặn đốt tiền trong một ngày, `MONTHLY_BUDGET_USD` (mặc định $10) là trần tháng; vượt một trong hai → **402 Payment Required**.
- **Kiểm chứng:** script chấm đặt budget 0.000001 USD → request đầu qua, request kế tiếp nhận 402.
- So với solution mẫu trong CODE_LAB (kiểm `current + estimated_cost > 10` rồi mới cộng): mình cộng chi phí *thật* sau khi có số token đầu ra, còn kiểm tra trước thì dùng tổng đã tiêu; đổi lại có thể vượt budget tối đa bằng chi phí của các request đang chạy cùng lúc.
- **Rate limit và cost guard bổ sung cho nhau:** rate limit chặn *tốc độ* (một client spam), cost guard chặn *tổng tiền* (nhiều client hợp lệ cộng lại, hoặc prompt dài làm mỗi request đắt hơn).

---

## Part 5: Scaling & Reliability

### Exercise 5.1: Health checks (`05-scaling-reliability/develop`)

- `/health` (liveness): trả 200 khi process còn chạy, kèm uptime, version, kiểm tra RAM bằng `psutil` (`degraded` nếu > 90%).
- `/ready` (readiness): 503 khi `_is_ready = False` (đang khởi động hoặc đang shutdown), 200 khi sẵn sàng, kèm số request đang xử lý.
- **Khác nhau:** liveness fail → platform **restart** container; readiness fail → LB **ngừng gửi traffic** nhưng không restart (vd đang warm-up, mất kết nối Redis tạm thời). Vì vậy `/health` không nên phụ thuộc Redis (Redis chết mà restart agent cũng không sửa được), còn `/ready` thì nên.

```text
$ curl -i http://localhost:18050/health
HTTP/1.1 200 OK
{"status":"ok","uptime_seconds":1.5,"version":"1.0.0","environment":"development","timestamp":"2026-11-26T08:24:41.107084+00:00","checks":{"memory":{"status":"ok","used_percent":13.3}}}

$ curl -i http://localhost:18050/ready
HTTP/1.1 200 OK
{"ready":true,"in_flight_requests":1}
```

### Exercise 5.2: Graceful shutdown

Gửi 1 request rồi ~50 ms sau gửi SIGTERM vào container (app là PID 1):

```text
$ curl -X POST "http://localhost:18050/ask?question=Long%20task" &  ;  sleep 0.05; docker kill -s TERM p5dev
Kết quả request:
{"answer":"Đây là câu trả lời từ AI agent (mock). ..."} -> HTTP 200
Container: status=exited exit=0
--- docker logs
INFO:     Shutting down
INFO:     172.17.0.1:60560 - "POST /ask?question=Long%20task HTTP/1.1" 200 OK
INFO:     Waiting for application shutdown.
2026-11-26 08:24:44,877 INFO 🔄 Graceful shutdown initiated...
2026-11-26 08:24:44,877 INFO ✅ Shutdown complete
INFO:     Application shutdown complete.
INFO:     Finished server process [1]
2026-11-26 08:24:44,877 INFO Received signal 15 — uvicorn will handle graceful shutdown
```

**Kết quả:** request đang chạy **hoàn thành với 200** dù SIGTERM đến trước; process thoát exit code 0.
**Cơ chế:** uvicorn nhận SIGTERM → ngừng nhận kết nối mới (`Shutting down`) → chờ request in-flight xong → chạy phần shutdown của `lifespan` → thoát. Handler `handle_sigterm` của app chỉ log (dòng cuối) — handler tự viết không được nuốt mất xử lý của uvicorn, nếu không process sẽ không tắt. Trong Part 6, mình để uvicorn xử lý SIGTERM, dùng `lifespan` để dọn dẹp, `--timeout-graceful-shutdown 8` để `docker stop` (chờ 10s) luôn kết thúc trước khi bị SIGKILL, và `CMD ["sh","-c","exec uvicorn ..."]` để uvicorn là PID 1.

### Exercise 5.3: Stateless design

`05-scaling-reliability/production/app.py` lưu session/history trong Redis (`save_session` → `SETEX session:<id>` TTL 1 giờ, `load_session` → `GET`), mỗi response ghi `served_by` để thấy instance nào xử lý. Chỉ khi không kết nối được Redis mới rơi về `_memory_store` (và trả `"storage": "in-memory"` để dễ phát hiện).
**Vì sao:** khi chạy nhiều instance sau LB, mỗi instance có RAM riêng. Nếu history nằm trong RAM, request 2 của cùng user rơi vào instance khác sẽ không thấy history, restart/scale-in cũng làm mất dữ liệu. Đưa state ra Redis thì instance nào cũng phục vụ được bất kỳ user nào. Part 6 áp dụng cùng nguyên tắc cho rate limit và cost guard.

### Exercise 5.4: Load balancing

```text
$ cd 05-scaling-reliability/production && touch .env.local
$ docker compose -p k5-day14-scaling up -d --build --scale agent=3
$ docker compose -p k5-day14-scaling ps
NAME                       IMAGE                    STATUS                    PORTS
k5-day14-scaling-agent-1   k5-day14-scaling-agent   Up 12 seconds (healthy)   8000/tcp
k5-day14-scaling-agent-2   k5-day14-scaling-agent   Up 13 seconds (healthy)   8000/tcp
k5-day14-scaling-agent-3   k5-day14-scaling-agent   Up 13 seconds (healthy)   8000/tcp
k5-day14-scaling-nginx-1   nginx:alpine             Up 12 seconds             0.0.0.0:8080->80/tcp
k5-day14-scaling-redis-1   redis:7-alpine           Up 24 seconds (healthy)   6379/tcp

$ for i in {1..10}; do curl -s -X POST http://localhost:8080/chat -H "Content-Type: application/json" -d "{\"question\": \"Request $i\"}"; done
Request 1 -> served_by instance-4bafb0 | storage redis
Request 2 -> served_by instance-a71669 | storage redis
Request 3 -> served_by instance-06e7f8 | storage redis
Request 4 -> served_by instance-4bafb0 | storage redis
Request 5 -> served_by instance-a71669 | storage redis
Request 6 -> served_by instance-06e7f8 | storage redis
Request 7 -> served_by instance-4bafb0 | storage redis
Request 8 -> served_by instance-a71669 | storage redis
Request 9 -> served_by instance-06e7f8 | storage redis
Request 10 -> served_by instance-4bafb0 | storage redis
```

Nginx (`upstream agent_cluster { server agent:8000; }`, Docker DNS trả về 3 IP) chia **round-robin** đều cho 3 instance (4/3/3 request).
**Một instance chết:** `docker stop k5-day14-scaling-agent-2` rồi gửi tiếp 6 request → cả **6/6 trả 200**. Nginx có `proxy_next_upstream error timeout http_503` nên request tới instance chết được thử lại ở instance khác.

### Exercise 5.5: Test stateless

```text
$ python test_stateless.py
Session ID: 1cba3672-b98a-49ab-9b9b-cbf6f0c919af

Request 1: [instance-a71669]   Q: What is Docker?
Request 2: [instance-06e7f8]   Q: Why do we need containers?
Request 3: [instance-4bafb0]   Q: What is Kubernetes?
Request 4: [instance-a71669]   Q: How does load balancing work?
Request 5: [instance-06e7f8]   Q: What is Redis used for?
------------------------------------------------------------
Total requests: 5
Instances used: {'instance-06e7f8', 'instance-4bafb0', 'instance-a71669'}
✅ All requests served despite different instances!

--- Conversation History ---
Total messages: 10
  [user]: What is Docker?...
  [assistant]: Container là cách đóng gói app để chạy ở mọi nơi. Build once...
  ... (đủ 5 cặp user/assistant)
✅ Session history preserved across all instances via Redis!
```

**Giải thích:** 5 câu của cùng một session lần lượt rơi vào cả 3 instance, nhưng history đọc lại vẫn đủ 10 message theo đúng thứ tự, vì mỗi instance đọc/ghi cùng key `session:<id>` trong Redis chứ không giữ trong RAM của mình. Script không tự tắt instance; phần "instance chết" mình đã thử ở 5.4. Dọn: `docker compose -p k5-day14-scaling down`.

---

## Part 6: Final Project — output `check_production_ready.py`

Chạy bản đầy đủ trong WSL2 Ubuntu (Python 3.11 venv, Docker Desktop bật WSL integration), từ thư mục `06-lab-complete/`:
`python check_production_ready.py`

```text
================================================================
  📋 Checklist Deliverable
     ✅ Dockerfile (multi-stage, < 500 MB)
     ✅ docker-compose.yml (agent + redis)
     ✅ .dockerignore
     ✅ Health check endpoint (GET /health)
     ✅ Readiness endpoint (GET /ready)
     ✅ API Key authentication
     ✅ Rate limiting
     ✅ Cost guard
     ✅ Config từ environment variables
     ✅ Structured logging
     ✅ Graceful shutdown
     ✅ Public URL ready (Railway / Render config)
----------------------------------------------------------------
  Result: 12/12 tiêu chí đạt · 43/43 checks passed
  🎉 PASS 12/12 — PRODUCTION READY! Deploy nào!
================================================================
```

Chi tiết trong cùng lần chạy:

```text
✅ 11. Graceful shutdown
     ✅ Code xử lý SIGTERM / lifespan shutdown
     ✅ Khi chạy: SIGTERM lúc đang có request → request vẫn 200, process tự thoát — exit code 0
     ✅ Docker: `docker stop` tắt êm (exit code 0, < 10s) — exit code 0, 1.1s
```

Các điểm đáng chú ý khác: image 273 MB; 429 sau đúng 5 request (RATE_LIMIT_PER_MINUTE=5, 2 worker dùng chung Redis); restart agent vẫn 429 (state nằm trong Redis); Redis mất → `/ready` 503, `/health` vẫn 200; budget 0.000001 USD → 402 ở request thứ 1.

---

## AI log

| # | Hỏi / nhờ AI làm gì | Nhận được gì | Mình tự sửa / kiểm tra thế nào |
|---|---|---|---|
| 1 | Dùng Claude Code (Claude Opus) đọc toàn bộ repo (README, RULES, CHECKPOINTS, RUBRIC, script chấm) và lập kế hoạch làm bài | Tóm tắt yêu cầu từng Part, các quy ước script chấm kiểm tra | Đối chiếu lại với `06-lab-complete/README.md` mục "Script chấm dựa vào..." |
| 2 | Nhờ viết code các TODO Part 6 (`config.py`, `auth.py`, `redis_client.py`, `rate_limiter.py`, `cost_guard.py`, `main.py`, Dockerfile, compose, `.dockerignore`, `.env.example`, `railway.toml`, `render.yaml`) | Code hoàn chỉnh: rate limit sliding window bằng Redis sorted set, cost guard theo ngày/tháng bằng `INCRBYFLOAT`, log JSON bằng `JsonFormatter`, graceful shutdown dựa vào uvicorn + `lifespan` | Chạy `check_production_ready.py` bản đầy đủ trên Windows (11/12, 42/42 checks) và bản `--skip-docker` trong container Linux để kiểm SIGTERM (✅). Đọc lại từng file để giải thích được |
| 3 | AI chạy các app mẫu Part 1, 2, 4, 5 và ghi output | Output thật của `curl`, `docker images`, `test_stateless.py` dán ở trên | Số MB, mã HTTP lấy trực tiếp từ lệnh đã chạy; không dùng số trong README |
| 4 | Debug: Docker Hub trả 429 khi pull `python:3.11-slim` | Pull cùng image qua `mirror.gcr.io` rồi `docker tag` lại, không đổi Dockerfile | Build lại thành công, digest giống image gốc |
| 5 | Debug: stack Part 7 production, agent restart liên tục `No module named 'uvicorn'` | Home của user `agent` là `/app` nên Python tìm user-site ở `/app/.local`; thêm `ENV PYTHONUSERBASE=/home/agent/.local` vào Dockerfile Part 7 (giống Dockerfile Part 5) | Rebuild, agent healthy, gọi `/ask` qua Nginx trả 200 |
| 7 | Debug: `railway up` báo `header key "exclude-patterns" contains value with non-printable ASCII characters` | Các lần sửa đầu (đổi comment trong `.dockerignore`, `Dockerfile`, `railway.toml`, `.gitignore` sang ASCII, thêm `.railwayignore`) **không** hết lỗi. Thí nghiệm loại trừ cho thấy: (1) thư mục bị link nhầm vào service database `Redis` — tạo service `agent` riêng và link lại; (2) upload thẳng từ `06-lab-complete/` trong repo luôn lỗi, còn cùng các file đó (`diff -r` giống hệt) upload từ bản copy ngoài repo thì build OK → deploy bằng `railway up --service agent --path-as-root <bản copy>`. Các lần deploy thử khi còn link nhầm đã ghi đè service `Redis`, nên agent dùng database `Redis-V5Qn` | 4 lệnh CP6 trên URL public: 200/200/401/200; 429 sau 10 request; `check_production_ready.py --public-url` ✅; log `redis_ok=true` |
| 6 | Part 7: chạy load test, eval, sửa `KNOWLEDGE_BASE`, chạy Locust, thí nghiệm alert, viết `BENCHMARK_REPORT.md` | Các file JSON/CSV trong `reports/`, `benchmark-results/` | Mọi số trong report đối chiếu lại với file JSON/CSV |

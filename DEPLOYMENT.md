# Deployment Information

## Public URL

https://agent-production-b0a63135.up.railway.app

## Platform

Railway (project `day14-deploy`, environment `production`, region sfo):

| Service | Vai trò |
|---|---|
| `agent` | Agent Part 6, build từ [06-lab-complete/Dockerfile](06-lab-complete/Dockerfile) (multi-stage) theo [06-lab-complete/railway.toml](06-lab-complete/railway.toml): `builder = "DOCKERFILE"`, `healthcheckPath = "/health"` |
| `Redis-V5Qn` | Redis database của Railway; agent nối tới qua private network `redis-v5qn.railway.internal:6379` |

## Test Commands

```bash
BASE=https://agent-production-b0a63135.up.railway.app
AGENT_API_KEY=<key đã đặt trên Railway>     # không ghi key thật vào repo
```

### Tự kiểm (4 lệnh của CP6)

```bash
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/health"     # 200
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/ready"      # 200
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -d '{"question":"Hello"}'   # 401
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -H "X-API-Key: $AGENT_API_KEY" -d '{"question":"Hello"}'   # 200
```

Kết quả đo được (2026-11-26):

```text
200  /health
200  /ready
401  /ask khong key
200  /ask co key
```

### Health check / readiness

```bash
curl "$BASE/health"
# {"status":"ok","environment":"production"}
curl "$BASE/ready"
# {"status":"ready","redis":"ok"}
```

### API test (có xác thực)

```bash
curl -X POST "$BASE/ask" \
  -H "X-API-Key: $AGENT_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"user_id": "test", "question": "What is deployment?"}'
```

### Rate limit (RATE_LIMIT_PER_MINUTE=10, state trong Redis)

```bash
for i in $(seq 1 12); do
  curl -s -o /dev/null -w "$i:%{http_code} " -X POST "$BASE/ask" \
    -H "X-API-Key: $AGENT_API_KEY" -H "Content-Type: application/json" -d '{"question":"test"}'
done
```

Kết quả đo được (cửa sổ 60 giây đã có 1 request trước đó):

```text
1:200 2:200 3:200 4:200 5:200 6:200 7:200 8:200 9:200 10:429 11:429 12:429
```

### Script chấm với URL public

```text
$ python check_production_ready.py --static-only --public-url https://agent-production-b0a63135.up.railway.app
     ✅ Public URL: GET https://agent-production-b0a63135.up.railway.app/health → 200
```

## Environment Variables Set (service `agent` trên Railway, không có trong code)

| Biến | Giá trị |
|---|---|
| `AGENT_API_KEY` | secret ngẫu nhiên 48 ký tự hex (`openssl rand -hex 24`), chỉ đặt trong Railway Variables |
| `REDIS_URL` | tham chiếu Railway: `${{Redis-V5Qn.REDIS_URL}}` → `redis://default:***@redis-v5qn.railway.internal:6379` |
| `ENVIRONMENT` | `production` |
| `RATE_LIMIT_PER_MINUTE` | `10` |
| `DAILY_BUDGET_USD` | `1.0` |
| `MONTHLY_BUDGET_USD` | `10.0` |
| `LOG_LEVEL` | `INFO` |
| `PORT` | Railway tự cấp (`8080`); Dockerfile lắng nghe `${PORT:-8000}` |

Log khởi động trên Railway: `event="startup" environment="production" port=8080 redis_ok=true`.

## Screenshots

- [Deployment dashboard](screenshots/dashboard.png)
- [Service running](screenshots/running.png)
- [Test results](screenshots/test.png)

## Cách deploy (Railway CLI, chạy trong WSL)

```bash
npm i -g @railway/cli
railway login --browserless
cd 06-lab-complete
railway init                              # project day14-deploy
railway add --database redis              # Redis trên cloud
railway add --service agent               # service cho agent
railway service agent                     # link thư mục với service agent
railway variables --service agent \
  --set "AGENT_API_KEY=<secret>" --set 'REDIS_URL=${{Redis-V5Qn.REDIS_URL}}' \
  --set "ENVIRONMENT=production" --set "RATE_LIMIT_PER_MINUTE=10" \
  --set "DAILY_BUDGET_USD=1.0" --set "MONTHLY_BUDGET_USD=10.0" --set "LOG_LEVEL=INFO"

# Upload một bản sạch của 06-lab-complete (xem ghi chú bên dưới)
rm -rf ~/day14-deploy && mkdir -p ~/day14-deploy
tar --exclude=benchmark-observability --exclude=check_production_ready.py \
    --exclude=__pycache__ --exclude=.env -cf - . | tar -xf - -C ~/day14-deploy
railway up --service agent --path-as-root ~/day14-deploy

railway domain --service agent            # tạo public URL
```

**Ghi chú về 2 sự cố khi deploy:**

1. Lúc đầu thư mục bị link nhầm vào service database `Redis` (chưa có service agent), nên `railway up` đẩy code lên service Redis. Đã tạo service `agent` riêng và link lại (`railway add --service agent`, `railway service agent`).
2. Upload thẳng từ `06-lab-complete/` bên trong repo (thư mục nằm trên `/mnt/c`, trong repo git) luôn bị builder của Railway báo `header key "exclude-patterns" contains value with non-printable ASCII characters`. Cùng các file đó (so bằng `diff -r`: giống hệt) upload từ một bản copy ngoài repo thì build và deploy thành công. Không tìm ra được byte nào gây lỗi phía máy; vì vậy deploy bằng bản copy sạch như lệnh ở trên. Code được deploy chính là code trong `06-lab-complete/`.

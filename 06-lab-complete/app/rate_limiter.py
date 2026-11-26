"""
Rate limiting (tiêu chí 7).

  • Mỗi API key tối đa RATE_LIMIT_PER_MINUTE request trong 60 giây (sliding window)
  • Vượt giới hạn → HTTP 429 kèm header Retry-After
  • State nằm trong Redis (sorted set) nên mọi worker / instance dùng chung
    và vẫn còn sau khi restart agent.
"""
import hashlib
import math
import time
import uuid

import redis
from fastapi import HTTPException

from app.config import settings
from app.redis_client import r

WINDOW_SECONDS = 60


def _bucket(key: str) -> str:
    # Không lưu API key thô trong Redis.
    return "ratelimit:" + hashlib.sha256(key.encode()).hexdigest()[:24]


def check_rate_limit(key: str) -> None:
    limit = settings.rate_limit_per_minute
    bucket = _bucket(key)
    now = time.time()
    member = f"{now}:{uuid.uuid4().hex[:8]}"
    try:
        pipe = r.pipeline()  # MULTI/EXEC → các lệnh chạy nguyên tử
        pipe.zremrangebyscore(bucket, 0, now - WINDOW_SECONDS)
        pipe.zcard(bucket)
        pipe.zadd(bucket, {member: now})
        pipe.expire(bucket, WINDOW_SECONDS + 1)
        _, count, _, _ = pipe.execute()

        if count >= limit:
            # Request bị chặn không được tính vào cửa sổ.
            r.zrem(bucket, member)
            oldest = r.zrange(bucket, 0, 0, withscores=True)
            retry = WINDOW_SECONDS - (now - oldest[0][1]) if oldest else WINDOW_SECONDS
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded: {limit} requests / {WINDOW_SECONDS}s",
                headers={"Retry-After": str(max(1, math.ceil(retry)))},
            )
    except redis.RedisError:
        # Không có Redis thì không kiểm soát được → từ chối thay vì cho qua.
        raise HTTPException(status_code=503, detail="Rate limiter unavailable")

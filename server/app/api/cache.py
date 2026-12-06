from fastapi import APIRouter, Depends, Path
from redis.asyncio import Redis

from app.api.dependencies import get_redis
from app.schemas.cache import CacheReadResponse, CacheValue, CacheWriteResponse

router = APIRouter(prefix="/api/cache", tags=["cache"])


def cache_key(
    key: str = Path(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9:_-]+$"),
) -> str:
    return key


@router.get("/{key}", response_model=CacheReadResponse)
async def read_cache(
    key: str = Depends(cache_key),
    redis: Redis = Depends(get_redis),
) -> CacheReadResponse:
    value = await redis.get(key)
    return CacheReadResponse(key=key, value=value, cache_hit=value is not None)


@router.put("/{key}", response_model=CacheWriteResponse)
async def write_cache(
    cache_value: CacheValue,
    key: str = Depends(cache_key),
    redis: Redis = Depends(get_redis),
) -> CacheWriteResponse:
    await redis.set(key, cache_value.value, ex=cache_value.ttl_seconds)
    return CacheWriteResponse(
        key=key,
        value=cache_value.value,
        ttl_seconds=cache_value.ttl_seconds,
    )

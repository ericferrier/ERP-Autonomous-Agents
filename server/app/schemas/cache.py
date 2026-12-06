from pydantic import BaseModel, Field


class CacheValue(BaseModel):
    value: str = Field(max_length=2048)
    ttl_seconds: int = Field(default=60, gt=0, le=86400)


class CacheReadResponse(BaseModel):
    key: str
    value: str | None
    cache_hit: bool


class CacheWriteResponse(BaseModel):
    key: str
    value: str
    ttl_seconds: int

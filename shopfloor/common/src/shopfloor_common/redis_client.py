"""Redis client factory."""

from redis.asyncio import Redis


def create_redis(url: str) -> "Redis":
    # socket_timeout must stay above the worker's XREADGROUP BLOCK (2 s).
    return Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=5,
        health_check_interval=30,
    )

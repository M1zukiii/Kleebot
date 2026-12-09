from dataclasses import dataclass


class ResolutionError(RuntimeError):
    """Media lookup failed before the queue changed."""


@dataclass
class Track:
    title: str
    webpage_url: str
    stream_url: str
    duration: int | None
    requester: str
    http_headers: dict[str, str]
    cookies: str | None = None
    local_path: str | None = None
    resolver_name: str | None = None

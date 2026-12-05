"""Public server-clock calibration shared by the console, independent of the selected activity."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import statistics
import time
from typing import Callable
import urllib.error
import urllib.request

from backend.core.runtime import assets_dir


@dataclass(frozen=True)
class TimeServer:
    """A public HTTP endpoint returning the server epoch at `field` in `unit` ('ms' or 's')."""

    id: str
    label: str
    url: str
    field: tuple[str, ...]
    unit: str = 'ms'

    @property
    def precision_ms(self) -> int:
        return 1000 if self.unit == 's' else 1

    def to_dict(self) -> dict:
        return {'id': self.id, 'label': self.label, 'url': self.url, 'precision_ms': self.precision_ms}


def load_servers(path: Path | None = None) -> tuple[TimeServer, ...]:
    """Read the console's 时间校对 servers; add an entry to `config/time_servers.json` to offer it."""
    data = json.loads((path or assets_dir() / 'backend/core/config/time_servers.json').read_text(encoding='utf-8'))
    servers = tuple(TimeServer(str(item['id']), str(item['label']), str(item['url']), tuple(item['field']),
                               item.get('unit', 'ms')) for item in data['servers'])
    if not servers or any(server.unit not in ('ms', 's') for server in servers):
        raise ValueError('时间服务器配置无效')
    return servers


TIME_SERVERS: tuple[TimeServer, ...] = load_servers()


def time_server(server_id: str | None, servers: tuple[TimeServer, ...] = TIME_SERVERS) -> TimeServer:
    if not server_id:
        return servers[0]
    for server in servers:
        if server.id == server_id:
            return server
    raise ValueError(f'未知时间服务器：{server_id}')


def _fetch_json(url: str, timeout_s: float) -> dict:
    request = urllib.request.Request(url, headers={'User-Agent': 'MiaoTask/TimeSync'}, method='GET')
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        return json.loads(response.read().decode('utf-8', errors='replace'))


def _server_ms(server: TimeServer, payload) -> float:
    value = payload
    for key in server.field:
        value = value.get(key) if isinstance(value, dict) else None
    number = float(value)
    # A second-resolution stamp covers the whole second; its midpoint halves the worst-case error.
    return number * 1000 + 500 if server.unit == 's' else number


def sync_time(
    server_id: str | None = None,
    samples: int = 3,
    timeout_s: float = 1.5,
    *,
    servers: tuple[TimeServer, ...] = TIME_SERVERS,
    fetch: Callable[[str, float], dict] | None = None,
) -> dict:
    """Return `offset_ms = server_ms - local_ms` from the median of the lowest-RTT samples."""
    server = time_server(server_id, servers)
    fetch = fetch or _fetch_json
    measured: list[tuple[float, float]] = []
    for _ in range(max(1, samples)):
        t0 = time.time() * 1000
        try:
            payload = fetch(server.url, timeout_s)
            t1 = time.time() * 1000
            server_ms = _server_ms(server, payload)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, TypeError):
            continue
        rtt = t1 - t0
        measured.append((rtt, server_ms - (t0 + rtt / 2)))
    if not measured:
        raise RuntimeError(f'无法连接{server.label}（{server.url}）进行时间校对')
    measured.sort(key=lambda item: item[0])
    best = measured[: len(measured) // 2 + 1]
    offset = float(statistics.median(offset for _, offset in best))
    local_ms = time.time() * 1000
    return dict(server.to_dict(), server=server.id, offset_ms=round(offset, 1),
                rtt_ms=round(float(statistics.median(rtt for rtt, _ in best)), 1),
                samples=len(measured), synced_at_ms=int(local_ms), server_ms=int(local_ms + offset))

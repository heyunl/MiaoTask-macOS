"""Damai mtop server clock synchronization and interruptible sub-millisecond countdown."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import re
import statistics
import time
from typing import Callable
import urllib.error
import urllib.parse
import urllib.request

TAOBAO_TS_URL = 'https://api.m.taobao.com/rest/api3.do?api=mtop.common.getTimestamp'
MTOP_TS_URL = 'https://mtop.damai.cn/gw/mtop.common.getTimestamp/'
TS_SOURCES = (TAOBAO_TS_URL, MTOP_TS_URL)
SELL_RE = re.compile(r'(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日\s*(\d{1,2}):(\d{2})(?::(\d{2}))?')
REL_SELL_RE = re.compile(r'(今天|明天|后天)\s*(\d{1,2}):(\d{2})(?::(\d{2}))?')


@dataclass(frozen=True)
class ClockSync:
    """One mtop timestamp synchronization: `offset_ms = server_ms - local_ms` at `local_ms`."""

    offset_ms: float
    rtt_ms: float
    source: str
    samples: int
    local_ms: float

    @property
    def server_ms(self) -> float:
        return self.local_ms + self.offset_ms

    def to_dict(self) -> dict:
        return {
            'offset_ms': round(self.offset_ms, 1),
            'rtt_ms': round(self.rtt_ms, 1),
            'source': self.source,
            'samples': self.samples,
            'synced_at_ms': int(self.local_ms),
            'server_ms': int(self.server_ms),
        }


def format_ms(epoch_ms: float) -> str:
    return datetime.fromtimestamp(epoch_ms / 1000.0).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]


def _fetch_json(url: str, timeout_s: float) -> dict:
    req = urllib.request.Request(url, headers={'User-Agent': 'MiaoTask/DamaiClock'}, method='GET')
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode('utf-8', errors='replace'))


def _sample(url: str, samples: int, timeout_s: float, fetch, check) -> list[tuple[float, float]]:
    measured: list[tuple[float, float]] = []
    for _ in range(max(1, samples)):
        if check is not None:
            check()
        t0 = time.time() * 1000
        try:
            payload = fetch(url, timeout_s)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            continue
        t1 = time.time() * 1000
        raw_t = (payload.get('data') or {}).get('t') if isinstance(payload, dict) else None
        try:
            srv = float(raw_t)
        except (TypeError, ValueError):
            continue
        rtt = t1 - t0
        measured.append((rtt, srv - (t0 + rtt / 2)))
    return measured


def sync_server_clock(
    samples: int = 5,
    timeout_s: float = 2.0,
    *,
    sources: tuple[str, ...] = TS_SOURCES,
    fetch: Callable[[str, float], dict] | None = None,
    check: Callable[[], None] | None = None,
) -> ClockSync:
    """Sync with the first reachable `mtop.common.getTimestamp` source using median low-RTT samples.

    `check` (e.g. `RunControl.check`) runs before every request so a stop interrupts sampling.
    """
    fetch = fetch or _fetch_json
    for url in sources:
        measured = _sample(url, samples, timeout_s, fetch, check)
        if not measured:
            continue
        measured.sort(key=lambda item: item[0])
        best = measured[: max(1, len(measured) // 2 + 1)]
        return ClockSync(
            offset_ms=float(statistics.median(offset for _, offset in best)),
            rtt_ms=float(statistics.median(rtt for rtt, _ in best)),
            source=urllib.parse.urlsplit(url).hostname or url,
            samples=len(measured),
            local_ms=time.time() * 1000,
        )
    hosts = ' / '.join(urllib.parse.urlsplit(url).hostname or url for url in sources)
    raise RuntimeError(f'无法连接大麦时间接口（{hosts}）进行时钟校准')


def server_offset_ms(samples: int = 5, timeout_s: float = 2.0) -> float:
    """Return `server_ms - local_ms`; kept for existing callers."""
    return sync_server_clock(samples, timeout_s).offset_ms


def parse_sell_time(text: str, now: datetime | None = None) -> datetime | None:
    """Parse Damai detail sell-time strings such as '04月29日 15:18 开抢' or '今天 20:00'."""
    if not text:
        return None
    ref = now or datetime.now()
    rel = REL_SELL_RE.search(text)
    if rel:
        day_word, hh, mm, ss = rel.groups()
        delta_days = {'今天': 0, '明天': 1, '后天': 2}[day_word]
        base = (ref + timedelta(days=delta_days)).replace(
            hour=int(hh), minute=int(mm), second=int(ss or 0), microsecond=0
        )
        return base

    match = SELL_RE.search(text)
    if not match:
        return None
    yr, mo, dy, hh, mm, ss = match.groups()
    year = int(yr) if yr else ref.year
    dt = datetime(year, int(mo), int(dy), int(hh), int(mm), int(ss or 0))
    if not yr and dt < ref and (ref - dt).days > 180:
        dt = dt.replace(year=ref.year + 1)
    return dt


def parse_config_time(value: str, now: datetime | None = None) -> datetime:
    cleaned = value.strip().replace('T', ' ')
    ref = now or datetime.now()
    for fmt in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M'):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    for fmt in ('%H:%M:%S.%f', '%H:%M:%S', '%H:%M'):
        try:
            parsed = datetime.strptime(cleaned, fmt)
            return ref.replace(
                hour=parsed.hour,
                minute=parsed.minute,
                second=parsed.second,
                microsecond=parsed.microsecond,
            )
        except ValueError:
            continue
    raise ValueError(f'无法解析开售时间：{value!r}')


def wait_until(
    target_server_ms: float,
    offset_ms: float,
    *,
    control=None,
    on_tick: Callable[[float], None] | None = None,
) -> None:
    """Wait until estimated Damai server clock reaches `target_server_ms`, respecting `RunControl`."""
    target_local_s = (target_server_ms - offset_ms) / 1000.0
    last_tick = 0.0
    while True:
        if control is not None:
            control.check()
        rem = target_local_s - time.time()
        if rem <= 0:
            return
        now_mono = time.monotonic()
        if on_tick is not None and (last_tick == 0.0 or now_mono - last_tick >= 0.5):
            last_tick = now_mono
            on_tick(rem)
        if rem > 0.05:
            chunk = min(0.25, rem - 0.02)
            if control is not None:
                control.wait(chunk)
            else:
                time.sleep(chunk)
        elif rem > 0.002:
            time.sleep(rem - 0.001)
        # Final <= 2ms: spin for sub-millisecond trigger accuracy.

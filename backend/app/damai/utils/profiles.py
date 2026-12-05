"""Named Damai coordinate profiles saved inside the project's ignored runtime directory."""
from __future__ import annotations

from datetime import datetime
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

from backend.core.runtime import data_dir

if TYPE_CHECKING:
    from backend.app.damai.utils.locators.cached import CoordCache

PROFILE_ID_RE = re.compile(r'profile-\d{1,6}')
_SAFE_SERIAL_RE = re.compile(r'[^A-Za-z0-9_.-]+')
# Repo-bundled per-device profiles: configs/damai/<serial>.json survive re-clones.
BUNDLED_DIR = Path(__file__).resolve().parents[4] / 'configs' / 'damai'


def profiles_dir() -> Path:
    return data_dir() / 'damai' / 'profiles'


def seed_bundled(device) -> str | None:
    """Copy the repo-bundled profile for this device serial into runtime profiles once.

    Returns the new profile id, or None when no bundled file matches or it was already seeded.
    """
    serial = str(getattr(device, 'identity_serial', None) or getattr(device, 'serial', None) or '').strip()
    if not serial:
        return None
    safe = _SAFE_SERIAL_RE.sub('_', serial) or 'default'
    path = BUNDLED_DIR / f'{safe}.json'
    if not path.is_file():
        return None
    directory = profiles_dir()
    if directory.is_dir():
        for existing in sorted(directory.glob('profile-*.json')):
            if not PROFILE_ID_RE.fullmatch(existing.stem):
                continue
            try:
                other = json.loads(existing.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if isinstance(other, dict) and other.get('bundled_key') == safe:
                return None
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    entries = raw.get('entries') if isinstance(raw, dict) else None
    if not isinstance(entries, dict) or not entries:
        return None
    index = _next_index()
    profile_id = f'profile-{index}'
    record = {
        'id': profile_id,
        'label': f'设备坐标信息-{index}',
        'device_serial': str(raw.get('device_serial') or serial),
        'device_model': str(raw.get('device_model') or ''),
        'screen_size': raw.get('screen_size') if isinstance(raw.get('screen_size'), list) else None,
        'saved_at': str(raw.get('saved_at') or ''),
        'bundled_key': safe,
        'entries': entries,
    }
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f'{profile_id}.json'
    tmp = target.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(target)
    return profile_id


def _profile_path(profile_id: str) -> Path:
    if not PROFILE_ID_RE.fullmatch(str(profile_id or '')):
        raise ValueError('坐标档案编号无效')
    return profiles_dir() / f'{profile_id}.json'


def _next_index() -> int:
    highest = 0
    directory = profiles_dir()
    if directory.is_dir():
        for path in directory.glob('profile-*.json'):
            match = PROFILE_ID_RE.fullmatch(path.stem)
            if match:
                highest = max(highest, int(path.stem.split('-', 1)[1]))
    return highest + 1


def list_profiles() -> list[dict[str, object]]:
    """Summaries of saved coordinate profiles, ordered by their auto-assigned index."""
    directory = profiles_dir()
    result: list[dict[str, object]] = []
    if not directory.is_dir():
        return result
    for path in sorted(directory.glob('profile-*.json')):
        if not PROFILE_ID_RE.fullmatch(path.stem):
            continue
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        entries = raw.get('entries')
        result.append({
            'id': str(raw.get('id') or path.stem),
            'label': str(raw.get('label') or path.stem),
            'device_serial': str(raw.get('device_serial') or ''),
            'device_model': str(raw.get('device_model') or ''),
            'screen_size': raw.get('screen_size') if isinstance(raw.get('screen_size'), list) else None,
            'saved_at': str(raw.get('saved_at') or ''),
            'target_count': len(entries) if isinstance(entries, dict) else 0,
        })
    result.sort(key=lambda item: int(str(item['id']).split('-', 1)[1]) if '-' in str(item['id']) else 0)
    return result


def save_profile(device, cache: 'CoordCache') -> dict[str, object]:
    """Snapshot the current device's coordinate cache into a new auto-numbered profile."""
    entries = cache.entries()
    if not entries:
        raise ValueError('当前设备坐标缓存为空，请先校准页面坐标再保存档案')
    index = _next_index()
    profile_id = f'profile-{index}'
    serial = str(getattr(device, 'identity_serial', None) or getattr(device, 'serial', None) or '')
    model = str(getattr(device, 'model', None) or getattr(device, 'device_model', None) or '')
    sizes = [e.get('screen_size') for e in entries.values()
             if isinstance(e, dict) and isinstance(e.get('screen_size'), list)]
    record = {
        'id': profile_id,
        'label': f'设备坐标信息-{index}',
        'device_serial': serial,
        'device_model': model,
        'screen_size': sizes[0] if sizes else None,
        'saved_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'entries': entries,
    }
    directory = profiles_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f'{profile_id}.json'
    tmp = path.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)
    return {key: value for key, value in record.items() if key != 'entries'} | {'target_count': len(entries)}


def load_profile(profile_id: str) -> dict[str, dict]:
    """Return the raw coordinate entries stored in a profile."""
    path = _profile_path(profile_id)
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError as exc:
        raise ValueError('所选坐标档案不存在或已被删除，请重新校准或选择其他档案') from exc
    except (OSError, ValueError) as exc:
        raise ValueError('坐标档案文件无法读取，请重新校准坐标') from exc
    entries = raw.get('entries') if isinstance(raw, dict) else None
    if not isinstance(entries, dict) or not entries:
        raise ValueError('坐标档案内容为空或已损坏，请重新校准坐标')
    return entries


def delete_profile(profile_id: str) -> None:
    path = _profile_path(profile_id)
    try:
        path.unlink()
    except FileNotFoundError as exc:
        raise ValueError('所选坐标档案不存在或已被删除') from exc
    except OSError as exc:
        raise ValueError(f'删除坐标档案失败：{exc}') from exc

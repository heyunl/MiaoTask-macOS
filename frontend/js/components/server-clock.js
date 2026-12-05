'use strict';
(() => {
  const STORAGE_KEY = 'miaotask.time-server.v1';
  const STALE_MS = 10 * 60 * 1000;
  const listeners = new Set();
  let servers = [];
  let selected = '';
  let sync = null;
  let pending = false;
  let error = '';
  const $ = id => document.getElementById(id);

  function stored() {
    try { return localStorage.getItem(STORAGE_KEY) || ''; } catch { return ''; }
  }
  function remember(id) {
    try { localStorage.setItem(STORAGE_KEY, id); } catch { /* preference only */ }
  }
  const pad = (value, size = 2) => String(value).padStart(size, '0');
  function format(ms) {
    const d = new Date(ms);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} `
      + `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`;
  }
  function span(ms) {
    const total = Math.max(0, ms) / 1000;
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const sec = (total % 60).toFixed(1);
    return h ? `${h} 小时 ${m} 分 ${sec} 秒` : (m ? `${m} 分 ${sec} 秒` : `${sec} 秒`);
  }
  function now() {
    return sync ? Date.now() + Number(sync.offset_ms || 0) : null;
  }
  function emit() {
    for (const listener of listeners) {
      try { listener(sync); } catch { /* one subscriber must not stop the clock */ }
    }
  }

  function render() {
    const timeEl = $('server-clock-time');
    const metaEl = $('server-clock-meta');
    if (!timeEl || !metaEl) return;
    $('server-clock-sync').disabled = pending || !selected;
    $('server-clock-server').disabled = pending;
    if (pending) {
      metaEl.textContent = '正在校对…';
    }
    if (!sync) {
      timeEl.textContent = '--:--:--.---';
      if (!pending) metaEl.textContent = error || '未校对';
      return;
    }
    const age = Date.now() - Number(sync.synced_at_ms || Date.now());
    const offset = Math.round(Number(sync.offset_ms || 0));
    timeEl.textContent = format(now());
    if (pending) return;
    metaEl.textContent = `${sync.label} · 本机${offset >= 0 ? '慢' : '快'} ${Math.abs(offset)}ms`
      + ` · RTT ${Math.round(Number(sync.rtt_ms || 0))}ms`
      + (Number(sync.precision_ms) > 1 ? ` · 接口精度 ${sync.precision_ms}ms` : '')
      + ` · ${span(age)}前校对`
      + (error ? ` · ${error}` : (age > STALE_MS ? ' · 建议重新校对' : ''));
  }

  async function refresh() {
    if (pending || !selected) return sync;
    const server = selected;
    pending = true;
    error = '';
    render();
    try {
      const result = await MiaoAPI.request(`/api/server_time?server=${encodeURIComponent(server)}`, {timeout: 15000});
      if (server === selected) sync = result;
    } catch (exc) {
      if (server === selected) error = exc.message || '时间校对失败';
    } finally {
      pending = false;
      render();
      emit();
    }
    return sync;
  }

  function select(id) {
    if (!servers.some(item => item.id === id) || id === selected) return;
    selected = id;
    sync = null;
    remember(id);
    const picker = $('server-clock-server');
    if (picker) picker.value = id;
    emit();
    refresh();
  }

  async function init() {
    const picker = $('server-clock-server');
    if (!picker) return;
    picker.addEventListener('change', () => select(picker.value));
    $('server-clock-sync').addEventListener('click', () => refresh());
    try {
      servers = (await MiaoAPI.request('/api/server_time')).servers || [];
    } catch (exc) {
      error = exc.message || '无法读取时间服务器列表';
      render();
      return;
    }
    picker.replaceChildren(...servers.map(item => {
      const option = document.createElement('option');
      option.value = item.id;
      option.textContent = item.label;
      return option;
    }));
    const saved = stored();
    selected = servers.some(item => item.id === saved) ? saved : (servers[0]?.id || '');
    picker.value = selected;
    render();
    refresh();
  }

  window.MiaoClock = Object.freeze({
    get server() { return selected; },
    get servers() { return servers.slice(); },
    get sync() { return sync; },
    now,
    format,
    span,
    refresh,
    select,
    subscribe(listener) { listeners.add(listener); return () => listeners.delete(listener); },
  });
  if (typeof setInterval === 'function') setInterval(render, 100);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();

"""
Real host & PostgreSQL resource metrics collector.

Supports:
1. Lightweight metrics_agent.py JSON endpoint (default port 9105)
2. Prometheus node_exporter text endpoint (default port 9100)
3. Per-node explicit URLs via .env (SITE_A_METRICS_URL, SITE_B_METRICS_URL, etc.)
4. Read-only PostgreSQL SQL telemetry (connections, database size, cache hit ratio)

Never returns fabricated OS percentages; returns None when no host agent is reachable.
"""
import os
import re
import time
import logging
import requests
from typing import Dict, Any, Optional, Tuple
from sqlalchemy import text

logger = logging.getLogger("metrics_collector")

# Caches keep 3.5s dashboard polling fast even when remote metric ports are unreachable
_host_cache: Dict[str, Dict[str, Any]] = {}
_sql_cache: Dict[str, Dict[str, Any]] = {}
_prev_node_cpu: Dict[str, Tuple[float, float]] = {}

SUCCESS_TTL_SECONDS = 8.0
FAIL_BACKOFF_SECONDS = 45.0
SQL_CACHE_TTL_SECONDS = 8.0
HTTP_TIMEOUT_SECONDS = 0.8


def _empty_host_metrics(source: str = "none") -> Dict[str, Any]:
    return {
        "cpu_percent": None,
        "ram_percent": None,
        "disk_percent": None,
        "ram_used_gb": None,
        "ram_total_gb": None,
        "disk_used_gb": None,
        "disk_total_gb": None,
        "metrics_source": source,
    }


def _parse_node_exporter_text(body: str, cache_key: str) -> Optional[Dict[str, Any]]:
    """Parse Prometheus node_exporter text format into real CPU/RAM/Disk percentages."""
    cpu_idle = 0.0
    cpu_total = 0.0
    mem_total = 0.0
    mem_avail = 0.0
    mem_free = 0.0
    fs_size = 0.0
    fs_avail = 0.0

    for line in body.splitlines():
        if not line or line.startswith("#"):
            continue
        if line.startswith("node_cpu_seconds_total{"):
            m = re.search(r'mode="([^"]+)".*\s+([0-9.eE+-]+)$', line)
            if m:
                mode, val = m.group(1), float(m.group(2))
                cpu_total += val
                if mode == "idle":
                    cpu_idle += val
        elif line.startswith("node_memory_MemTotal_bytes "):
            mem_total = float(line.split()[-1])
        elif line.startswith("node_memory_MemAvailable_bytes "):
            mem_avail = float(line.split()[-1])
        elif line.startswith("node_memory_MemFree_bytes "):
            mem_free = float(line.split()[-1])
        elif line.startswith("node_filesystem_size_bytes{") and 'mountpoint="/"' in line:
            fs_size = max(fs_size, float(line.split()[-1]))
        elif line.startswith("node_filesystem_avail_bytes{") and 'mountpoint="/"' in line:
            fs_avail = max(fs_avail, float(line.split()[-1]))

    if mem_total <= 0 and fs_size <= 0 and cpu_total <= 0:
        return None

    cpu_pct: Optional[float] = None
    if cpu_total > 0:
        prev = _prev_node_cpu.get(cache_key)
        _prev_node_cpu[cache_key] = (cpu_idle, cpu_total)
        if prev is not None:
            d_total = cpu_total - prev[1]
            d_idle = cpu_idle - prev[0]
            if d_total > 0:
                cpu_pct = round(max(0.0, min(100.0, (1.0 - d_idle / d_total) * 100.0)), 1)

    avail = mem_avail if mem_avail > 0 else mem_free
    ram_pct = round(max(0.0, min(100.0, ((mem_total - avail) / mem_total) * 100.0)), 1) if mem_total > 0 else None
    disk_pct = round(max(0.0, min(100.0, ((fs_size - fs_avail) / fs_size) * 100.0)), 1) if fs_size > 0 else None
    gb = 1024.0 ** 3

    return {
        "cpu_percent": cpu_pct,
        "ram_percent": ram_pct,
        "disk_percent": disk_pct,
        "ram_used_gb": round((mem_total - avail) / gb, 2) if mem_total > 0 else None,
        "ram_total_gb": round(mem_total / gb, 2) if mem_total > 0 else None,
        "disk_used_gb": round((fs_size - fs_avail) / gb, 2) if fs_size > 0 else None,
        "disk_total_gb": round(fs_size / gb, 2) if fs_size > 0 else None,
        "metrics_source": "node_exporter",
    }


def _candidate_urls(host: str, node_id: str) -> list:
    urls = []
    # Explicit per-node override via .env, e.g. SITE_A_METRICS_URL=http://132.154.154.202:9105/metrics
    env_key = f"{node_id.upper()}_METRICS_URL"
    explicit = os.getenv(env_key, "").strip()
    if explicit:
        urls.append(explicit)

    agent_port = os.getenv("METRICS_AGENT_PORT", "9105").strip() or "9105"
    node_exporter_port = os.getenv("NODE_EXPORTER_PORT", "9100").strip() or "9100"
    if host:
        urls.append(f"http://{host}:{agent_port}/metrics")
        urls.append(f"http://{host}:{node_exporter_port}/metrics")
    return urls


def fetch_host_metrics(host: str, node_id: str) -> Dict[str, Any]:
    """Fetch real OS CPU/RAM/Disk from metrics_agent.py or node_exporter (cached)."""
    now = time.time()
    cache_key = f"{node_id}:{host}"
    cached = _host_cache.get(cache_key)
    if cached and now < cached["expires_at"]:
        return cached["data"]

    for url in _candidate_urls(host, node_id):
        try:
            resp = requests.get(url, timeout=HTTP_TIMEOUT_SECONDS)
            if resp.status_code != 200:
                continue
            ctype = resp.headers.get("Content-Type", "")
            if "application/json" in ctype or resp.text.lstrip().startswith("{"):
                data = resp.json()
                if any(k in data for k in ("cpu_percent", "ram_percent", "disk_percent")):
                    parsed = {
                        "cpu_percent": round(float(data["cpu_percent"]), 1) if data.get("cpu_percent") is not None else None,
                        "ram_percent": round(float(data["ram_percent"]), 1) if data.get("ram_percent") is not None else None,
                        "disk_percent": round(float(data["disk_percent"]), 1) if data.get("disk_percent") is not None else None,
                        "ram_used_gb": data.get("ram_used_gb"),
                        "ram_total_gb": data.get("ram_total_gb"),
                        "disk_used_gb": data.get("disk_used_gb"),
                        "disk_total_gb": data.get("disk_total_gb"),
                        "metrics_source": "agent",
                    }
                    _host_cache[cache_key] = {"data": parsed, "expires_at": now + SUCCESS_TTL_SECONDS}
                    return parsed
            else:
                parsed = _parse_node_exporter_text(resp.text, cache_key)
                if parsed:
                    _host_cache[cache_key] = {"data": parsed, "expires_at": now + SUCCESS_TTL_SECONDS}
                    return parsed
        except Exception:
            continue

    empty = _empty_host_metrics("none")
    _host_cache[cache_key] = {"data": empty, "expires_at": now + FAIL_BACKOFF_SECONDS}
    return empty


def fetch_pg_sql_metrics(engine, node_id: str) -> Dict[str, Any]:
    """Fetch real read-only PostgreSQL telemetry available over port 5432."""
    now = time.time()
    cached = _sql_cache.get(node_id)
    if cached and now < cached["expires_at"]:
        return cached["data"]

    result = {
        "connections_used": None,
        "connections_max": None,
        "db_size_mb": None,
        "cache_hit_pct": None,
    }
    try:
        with engine.connect() as conn:
            row = conn.execute(text("""
                SELECT
                    (SELECT count(*) FROM pg_stat_activity),
                    current_setting('max_connections')::int,
                    round(pg_database_size(current_database()) / 1024.0 / 1024.0, 2),
                    (SELECT round(100.0 * sum(blks_hit) / NULLIF(sum(blks_hit) + sum(blks_read), 0), 1) FROM pg_stat_database)
            """)).fetchone()
            if row:
                result = {
                    "connections_used": int(row[0]) if row[0] is not None else None,
                    "connections_max": int(row[1]) if row[1] is not None else None,
                    "db_size_mb": float(row[2]) if row[2] is not None else None,
                    "cache_hit_pct": float(row[3]) if row[3] is not None else None,
                }
    except Exception as e:
        logger.debug(f"[Metrics] SQL stats unavailable for {node_id}: {e}")

    _sql_cache[node_id] = {"data": result, "expires_at": now + SQL_CACHE_TTL_SECONDS}
    return result

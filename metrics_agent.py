#!/usr/bin/env python3
"""
Lightweight Zero-Dependency Host Metrics Agent for Parallel Database Management.

Run on each Linux database server (Site A, Site B, Site C, etc.):
    python3 metrics_agent.py --host 0.0.0.0 --port 9105

Exposes GET /metrics returning real live OS CPU, RAM, and Disk usage as JSON.
Uses Python standard library only (reads /proc/stat, /proc/meminfo, statvfs).
"""
import argparse
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_state_lock = threading.Lock()
_latest_metrics = {
    "cpu_percent": 0.0,
    "ram_percent": 0.0,
    "ram_used_gb": 0.0,
    "ram_total_gb": 0.0,
    "disk_percent": 0.0,
    "disk_used_gb": 0.0,
    "disk_total_gb": 0.0,
    "updated_at": None,
}


def _read_cpu_times():
    with open("/proc/stat", "r", encoding="utf-8") as f:
        first = f.readline().split()
    values = [int(v) for v in first[1:]]
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    total = sum(values)
    return idle, total


def _read_mem_info():
    info = {}
    with open("/proc/meminfo", "r", encoding="utf-8") as f:
        for line in f:
            parts = line.split(":")
            if len(parts) == 2:
                info[parts[0].strip()] = int(parts[1].strip().split()[0])  # kB
    total_kb = info.get("MemTotal", 0)
    avail_kb = info.get("MemAvailable", info.get("MemFree", 0))
    used_kb = max(0, total_kb - avail_kb)
    pct = round((used_kb / total_kb) * 100.0, 1) if total_kb > 0 else 0.0
    gb = 1024.0 * 1024.0
    return pct, round(used_kb / gb, 2), round(total_kb / gb, 2)


def _read_disk_info(path="/"):
    st = os.statvfs(path)
    total = st.f_blocks * st.f_frsize
    free = st.f_bavail * st.f_frsize
    used = max(0, total - free)
    pct = round((used / total) * 100.0, 1) if total > 0 else 0.0
    gb = 1024.0 ** 3
    return pct, round(used / gb, 2), round(total / gb, 2)


def _sampler_loop(disk_path="/", interval=2.0):
    prev_idle, prev_total = _read_cpu_times()
    while True:
        time.sleep(interval)
        try:
            idle, total = _read_cpu_times()
            delta_total = total - prev_total
            delta_idle = idle - prev_idle
            prev_idle, prev_total = idle, total
            cpu_pct = round(max(0.0, min(100.0, (1.0 - delta_idle / delta_total) * 100.0)), 1) if delta_total > 0 else 0.0
            ram_pct, ram_used, ram_total = _read_mem_info()
            disk_pct, disk_used, disk_total = _read_disk_info(disk_path)
            with _state_lock:
                _latest_metrics.update({
                    "cpu_percent": cpu_pct,
                    "ram_percent": ram_pct,
                    "ram_used_gb": ram_used,
                    "ram_total_gb": ram_total,
                    "disk_percent": disk_pct,
                    "disk_used_gb": disk_used,
                    "disk_total_gb": disk_total,
                    "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                })
        except Exception as e:
            print(f"[metrics_agent] Sampling error: {e}", flush=True)


class MetricsHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?")[0] not in ("/metrics", "/health", "/"):
            self.send_response(404)
            self.end_headers()
            return
        with _state_lock:
            payload = json.dumps(_latest_metrics).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):
        return


def main():
    parser = argparse.ArgumentParser(description="Lightweight CPU/RAM/Disk metrics agent")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=9105, help="Port to listen on (default: 9105)")
    parser.add_argument("--disk", default="/", help="Disk mount path to monitor (default: /)")
    args = parser.parse_args()

    t = threading.Thread(target=_sampler_loop, args=(args.disk, 2.0), daemon=True)
    t.start()

    # Initial snapshot
    ram_pct, ram_used, ram_total = _read_mem_info()
    disk_pct, disk_used, disk_total = _read_disk_info(args.disk)
    with _state_lock:
        _latest_metrics.update({
            "ram_percent": ram_pct,
            "ram_used_gb": ram_used,
            "ram_total_gb": ram_total,
            "disk_percent": disk_pct,
            "disk_used_gb": disk_used,
            "disk_total_gb": disk_total,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        })

    print(f"[metrics_agent] Serving real CPU/RAM/Disk metrics at http://{args.host}:{args.port}/metrics", flush=True)
    ThreadingHTTPServer((args.host, args.port), MetricsHandler).serve_forever()


if __name__ == "__main__":
    main()

import os
import time
import json
import base64
import logging
import threading
import re
from urllib.parse import quote_plus
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, List, Optional, Tuple, Callable

from dotenv import load_dotenv
from sqlalchemy import create_engine, text, inspect
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.exc import OperationalError, DBAPIError

from app.models import Base, Account, User, LoginLog, StoredFile
from app.security import hash_password
from app.metrics_collector import fetch_host_metrics, fetch_pg_sql_metrics
from app.telegram_alerts import telegram_alerter

load_dotenv()
logger = logging.getLogger("parallel_db")
logging.basicConfig(level=logging.INFO)

BASE_PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CUSTOM_DB_FILE = os.path.join(BASE_PROJECT_DIR, "custom_databases.json")
ENV_FILE = os.path.join(BASE_PROJECT_DIR, ".env")
ENV_CUSTOM_START = "# --- CUSTOM_CLUSTER_DATABASES_START ---"
ENV_CUSTOM_END = "# --- CUSTOM_CLUSTER_DATABASES_END ---"

# -----------------------------------------------------------------------------
# Base Seed Databases Configuration (Site A & Site B)
# -----------------------------------------------------------------------------
SITE_A_URL = os.getenv(
    "SITE_A_URL",
    "postgresql+psycopg2://demobariflo:Bariflo%402401@132.154.154.202:5432/demobariflo_db"
)
if SITE_A_URL.startswith("postgresql://"):
    SITE_A_URL = SITE_A_URL.replace("postgresql://", "postgresql+psycopg2://", 1)

SITE_B_URL = os.getenv(
    "SITE_B_URL",
    "postgresql+psycopg2://siteb_user:Bariflo%402401@192.168.1.206:5432/siteb_database"
)
if SITE_B_URL.startswith("postgresql://"):
    SITE_B_URL = SITE_B_URL.replace("postgresql://", "postgresql+psycopg2://", 1)

engine_a = create_engine(
    SITE_A_URL,
    pool_size=10,
    max_overflow=5,
    pool_timeout=4,
    pool_pre_ping=True,
    connect_args={"connect_timeout": 2}
)

engine_b = create_engine(
    SITE_B_URL,
    pool_size=10,
    max_overflow=5,
    pool_timeout=4,
    pool_pre_ping=True,
    connect_args={
        "connect_timeout": 2,
        "options": "-c search_path=siteb_schema,public"
    }
)

SessionLocalA = sessionmaker(autocommit=False, autoflush=False, bind=engine_a)
SessionLocalB = sessionmaker(autocommit=False, autoflush=False, bind=engine_b)


# -----------------------------------------------------------------------------
# Cluster Registry: Engines, Sessions, and Metadata for All Nodes
# -----------------------------------------------------------------------------
cluster_nodes: Dict[str, Dict[str, Any]] = {
    "site_a": {
        "id": "site_a",
        "name": os.getenv("SITE_A_NAME", "Site A (Remote 132.154.154.202)"),
        "host": os.getenv("SITE_A_HOST", "132.154.154.202"),
        "port": int(os.getenv("SITE_A_PORT", "5432")),
        "db": os.getenv("SITE_A_DB", "demobariflo_db"),
        "user": os.getenv("SITE_A_USER", "demobariflo"),
        "engine": engine_a,
        "session_maker": SessionLocalA,
        "is_builtin": True,
        "is_custom": False,
        "schema": "public",
    },
    "site_b": {
        "id": "site_b",
        "name": os.getenv("SITE_B_NAME", "Site B (Local 192.168.1.206)"),
        "host": os.getenv("SITE_B_HOST", "192.168.1.206"),
        "port": int(os.getenv("SITE_B_PORT", "5432")),
        "db": os.getenv("SITE_B_DB", "siteb_database"),
        "user": os.getenv("SITE_B_USER", "siteb_user"),
        "engine": engine_b,
        "session_maker": SessionLocalB,
        "is_builtin": True,
        "is_custom": False,
        "schema": "siteb_schema",
    }
}

# Live Cluster State Tracker
cluster_state: Dict[str, Any] = {
    "site_a": {
        "id": "site_a",
        "name": os.getenv("SITE_A_NAME", "Site A (Remote 132.154.154.202)"),
        "host": os.getenv("SITE_A_HOST", "132.154.154.202"),
        "port": int(os.getenv("SITE_A_PORT", "5432")),
        "db": os.getenv("SITE_A_DB", "demobariflo_db"),
        "user": os.getenv("SITE_A_USER", "demobariflo"),
        "is_online": True,
        "simulated_offline": False,
        "latency_ms": 0.0,
        "last_checked": None,
        "last_error": None,
        "query_count": 0,
        "user_count": 0,
        "file_count": 0,
        "is_custom": False,
    },
    "site_b": {
        "id": "site_b",
        "name": os.getenv("SITE_B_NAME", "Site B (Local 192.168.1.206)"),
        "host": os.getenv("SITE_B_HOST", "192.168.1.206"),
        "port": int(os.getenv("SITE_B_PORT", "5432")),
        "db": os.getenv("SITE_B_DB", "siteb_database"),
        "user": os.getenv("SITE_B_USER", "siteb_user"),
        "is_online": True,
        "simulated_offline": False,
        "latency_ms": 0.0,
        "last_checked": None,
        "last_error": None,
        "query_count": 0,
        "user_count": 0,
        "file_count": 0,
        "is_custom": False,
    },
    "active_primary": "Site A (Primary)",
    "failover_history": [],
    "last_sync_time": None,
    "last_sync_result": None,
}


# -----------------------------------------------------------------------------
# Dynamic Database Helper Functions
# -----------------------------------------------------------------------------
def build_engine(host: str, port: int, db: str, user: str, password: str, schema: Optional[str] = None):
    """Construct a thread-safe SQLAlchemy engine with short connect timeouts."""
    encoded_pw = quote_plus(password)
    url = f"postgresql+psycopg2://{user}:{encoded_pw}@{host}:{port}/{db}"
    connect_args = {"connect_timeout": 2}
    if schema and schema.strip() and schema.strip().lower() != "public":
        connect_args["options"] = f"-c search_path={schema.strip()},public"

    return create_engine(
        url,
        pool_size=5,
        max_overflow=3,
        pool_timeout=4,
        pool_pre_ping=True,
        connect_args=connect_args
    )


def _env_escape(value: str) -> str:
    """Escape a string value for double-quoted .env entries."""
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "")


def _custom_site_prefix(index: int) -> str:
    """Return env var prefix for custom node index (0 -> SITE_C, 1 -> SITE_D, ...)."""
    if index < 24:
        return f"SITE_{chr(ord('C') + index)}"
    return f"SITE_{index + 3}"


def sync_custom_databases_to_env(db_list: List[Dict[str, Any]]):
    """Mirror custom databases into a managed section inside .env (in-place for Docker bind mounts)."""
    try:
        content = ""
        if os.path.exists(ENV_FILE):
            with open(ENV_FILE, "r", encoding="utf-8") as f:
                content = f.read()

        # Remove any existing managed custom DB section
        pattern = re.compile(
            rf"\n?{re.escape(ENV_CUSTOM_START)}.*?{re.escape(ENV_CUSTOM_END)}\n?",
            re.DOTALL,
        )
        content = pattern.sub("\n", content).rstrip() + "\n"

        if db_list:
            lines = ["", ENV_CUSTOM_START]
            for idx, d in enumerate(db_list):
                prefix = _custom_site_prefix(idx)
                name = d.get("name", f"Custom DB {idx + 3}")
                host = d.get("host", "")
                port = d.get("port", 5432)
                user = d.get("user", "")
                password = d.get("password", "")
                db_name = d.get("db", "")
                schema = d.get("schema", "public") or "public"
                node_id = d.get("id", "")
                enc_user = quote_plus(str(user))
                enc_pw = quote_plus(str(password))
                url = f"postgresql+psycopg2://{enc_user}:{enc_pw}@{host}:{port}/{db_name}"

                lines.extend([
                    f"# {name} (Added dynamically)",
                    f'{prefix}_ID="{_env_escape(node_id)}"',
                    f'{prefix}_NAME="{_env_escape(name)}"',
                    f'{prefix}_HOST="{_env_escape(host)}"',
                    f"{prefix}_PORT={port}",
                    f'{prefix}_USER="{_env_escape(user)}"',
                    f'{prefix}_PASSWORD="{_env_escape(password)}"',
                    f'{prefix}_DB="{_env_escape(db_name)}"',
                    f'{prefix}_SCHEMA="{_env_escape(schema)}"',
                    f'{prefix}_URL="{_env_escape(url)}"',
                    "",
                ])
            lines.append(ENV_CUSTOM_END)
            content = content + "\n".join(lines) + "\n"

        # Open in-place so Docker single-file bind mount stays intact (no EBUSY)
        with open(ENV_FILE, "w", encoding="utf-8") as f:
            f.write(content)
        logger.info(f"[Custom DB] Synced {len(db_list)} custom database(s) to {ENV_FILE}")
    except Exception as e:
        logger.error(f"[Custom DB] Error syncing custom databases to {ENV_FILE}: {e}")


def load_custom_databases_from_env() -> List[Dict[str, Any]]:
    """Fallback loader for custom databases defined in the managed .env block."""
    if not os.path.exists(ENV_FILE):
        return []
    try:
        from dotenv import dotenv_values
        vals = dotenv_values(ENV_FILE)
        prefixes = sorted({
            m.group(1)
            for k in vals.keys()
            if (m := re.match(r"^(SITE_(?:[C-Z]|\d+))_HOST$", k))
        })
        dbs: List[Dict[str, Any]] = []
        for prefix in prefixes:
            host = (vals.get(f"{prefix}_HOST") or "").strip()
            db_name = (vals.get(f"{prefix}_DB") or "").strip()
            user = (vals.get(f"{prefix}_USER") or "").strip()
            if not (host and db_name and user):
                continue
            port = int(vals.get(f"{prefix}_PORT") or 5432)
            node_id = (vals.get(f"{prefix}_ID") or "").strip() or (
                f"node_{host.replace('.', '_').replace(':', '_').replace('-', '_')}_{port}_{db_name}".lower()
            )
            dbs.append({
                "id": node_id,
                "name": (vals.get(f"{prefix}_NAME") or f"Site ({host}:{port}/{db_name})").strip(),
                "host": host,
                "port": port,
                "db": db_name,
                "user": user,
                "password": vals.get(f"{prefix}_PASSWORD") or "",
                "schema": (vals.get(f"{prefix}_SCHEMA") or "public").strip(),
            })
        return dbs
    except Exception as e:
        logger.error(f"[Custom DB] Error loading custom databases from {ENV_FILE}: {e}")
        return []


def load_custom_databases() -> List[Dict[str, Any]]:
    """Load persistent list of custom added databases from JSON file (falling back to .env)."""
    if os.path.exists(CUSTOM_DB_FILE):
        try:
            with open(CUSTOM_DB_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list) and data:
                    return data
        except Exception as e:
            logger.error(f"[Custom DB] Error reading {CUSTOM_DB_FILE}: {e}")
    return load_custom_databases_from_env()


def save_custom_databases(db_list: List[Dict[str, Any]]):
    """Persist custom added databases to both custom_databases.json and .env."""
    try:
        with open(CUSTOM_DB_FILE, "w", encoding="utf-8") as f:
            json.dump(db_list, f, indent=2)
    except Exception as e:
        logger.error(f"[Custom DB] Error saving {CUSTOM_DB_FILE}: {e}")
    sync_custom_databases_to_env(db_list)


def test_database_connection(
    host: str,
    port: int,
    db: str,
    user: str,
    password: str,
    schema: Optional[str] = None
) -> Dict[str, Any]:
    """Test raw connection to a PostgreSQL database without registering it."""
    start = time.perf_counter()
    temp_engine = None
    try:
        temp_engine = build_engine(host, port, db, user, password, schema)
        with temp_engine.connect() as conn:
            pg_ver = conn.execute(text("SELECT version();")).scalar()
            latency = (time.perf_counter() - start) * 1000.0
            return {
                "success": True,
                "latency_ms": round(latency, 2),
                "version": pg_ver,
                "message": f"Connection verified successfully! Response time: {round(latency, 2)} ms."
            }
    except Exception as e:
        latency = (time.perf_counter() - start) * 1000.0
        return {
            "success": False,
            "latency_ms": round(latency, 2),
            "version": None,
            "message": f"Connection failed: {str(e)}"
        }
    finally:
        if temp_engine:
            try:
                temp_engine.dispose()
            except Exception:
                pass


def register_database_node(db_info: Dict[str, Any]) -> bool:
    """Instantiate and register an engine/session into the active cluster."""
    node_id = db_info["id"]
    host = db_info["host"]
    port = int(db_info.get("port", 5432))
    db = db_info["db"]
    user = db_info["user"]
    password = db_info["password"]
    schema = db_info.get("schema", "public")
    name = db_info.get("name") or f"Site ({host}:{port}/{db})"

    try:
        engine = build_engine(host, port, db, user, password, schema)
        session_maker = sessionmaker(autocommit=False, autoflush=False, bind=engine)

        cluster_nodes[node_id] = {
            "id": node_id,
            "name": name,
            "host": host,
            "port": port,
            "db": db,
            "user": user,
            "engine": engine,
            "session_maker": session_maker,
            "is_builtin": False,
            "is_custom": True,
            "schema": schema,
        }

        if node_id not in cluster_state:
            cluster_state[node_id] = {
                "id": node_id,
                "name": name,
                "host": host,
                "port": port,
                "db": db,
                "user": user,
                "is_online": True,
                "simulated_offline": False,
                "latency_ms": 0.0,
                "last_checked": None,
                "last_error": None,
                "query_count": 0,
                "user_count": 0,
                "file_count": 0,
                "is_custom": True,
            }
        logger.info(f"[Cluster Registry] Registered database node: {name} ({node_id})")
        return True
    except Exception as e:
        logger.error(f"[Cluster Registry] Failed registering node {name}: {e}")
        return False


def add_custom_database(
    host: str,
    port: int,
    db: str,
    user: str,
    password: str,
    name: Optional[str] = None,
    schema: Optional[str] = None,
    auto_create_tables: bool = True,
    sync_now: bool = True,
) -> Dict[str, Any]:
    """
    Validates, attaches, creates tables, syncs, and persistently registers a new database.
    """
    clean_host = host.strip()
    clean_db = db.strip()
    clean_user = user.strip()
    clean_schema = (schema or "public").strip()
    display_name = name.strip() if name and name.strip() else f"Site ({clean_host}:{port}/{clean_db})"

    # 1. Test connection
    test_res = test_database_connection(clean_host, port, clean_db, clean_user, password, clean_schema)
    if not test_res["success"]:
        return {
            "success": False,
            "message": test_res["message"]
        }

    # Generate a unique slug ID
    clean_id_host = clean_host.replace(".", "_").replace(":", "_").replace("-", "_")
    node_id = f"node_{clean_id_host}_{port}_{clean_db}".lower()

    # 2. Register node into in-memory cluster
    db_config = {
        "id": node_id,
        "name": display_name,
        "host": clean_host,
        "port": port,
        "db": clean_db,
        "user": clean_user,
        "password": password,
        "schema": clean_schema,
        "created_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    }

    if not register_database_node(db_config):
        return {
            "success": False,
            "message": "Failed to create database engine for cluster registration."
        }

    # 3. Create schema & tables if requested
    engine = cluster_nodes[node_id]["engine"]
    if auto_create_tables:
        try:
            if clean_schema and clean_schema.lower() != "public":
                with engine.connect() as conn:
                    conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {clean_schema} AUTHORIZATION {clean_user};"))
                    conn.execute(text(f"SET search_path TO {clean_schema}, public;"))
                    conn.commit()
            Base.metadata.create_all(bind=engine)
            logger.info(f"[Custom DB] Schema and tables created on {display_name}")
        except Exception as e:
            logger.warning(f"[Custom DB] Table setup warning on {display_name}: {e}")

    # 4. Save to JSON for persistence
    saved_dbs = load_custom_databases()
    saved_dbs = [d for d in saved_dbs if d.get("id") != node_id]
    saved_dbs.append(db_config)
    save_custom_databases(saved_dbs)

    # 5. Check user count
    try:
        sess = cluster_nodes[node_id]["session_maker"]()
        cluster_state[node_id]["user_count"] = sess.query(User).count()
        sess.close()
    except Exception:
        pass

    # 6. Synchronize existing cluster data to this database
    sync_msg = ""
    if sync_now:
        try:
            sync_res = sync_databases()
            sync_msg = f" Data synchronized: {sync_res.get('message', '')}"
        except Exception as e:
            sync_msg = f" (Initial sync notice: {e})"

    # Log activity
    log_activity(
        user_email="system@cluster",
        action="DATABASE_ADDED",
        source_node=display_name,
        status="ONLINE",
        ip_address=clean_host,
        details=f"New database node {display_name} ({clean_host}:{port}/{clean_db}) added to cluster.{sync_msg}"
    )

    refresh_cluster_health()

    return {
        "success": True,
        "node_id": node_id,
        "name": display_name,
        "message": f"Database '{display_name}' successfully added and integrated into cluster!{sync_msg}",
        "node": cluster_state[node_id]
    }


def remove_custom_database(node_id: str) -> Dict[str, Any]:
    """Removes a dynamic database node from the cluster and deletes it from storage."""
    if node_id in ["site_a", "site_b"]:
        return {"success": False, "message": "Cannot remove default core cluster nodes (Site A / Site B)."}
    if node_id not in cluster_nodes:
        return {"success": False, "message": f"Database node '{node_id}' not found in cluster."}

    node_name = cluster_nodes[node_id]["name"]
    try:
        cluster_nodes[node_id]["engine"].dispose()
    except Exception:
        pass

    del cluster_nodes[node_id]
    if node_id in cluster_state:
        del cluster_state[node_id]

    saved = load_custom_databases()
    saved = [d for d in saved if d.get("id") != node_id]
    save_custom_databases(saved)

    log_activity(
        user_email="system@cluster",
        action="DATABASE_REMOVED",
        source_node=node_name,
        status="REMOVED",
        ip_address="127.0.0.1",
        details=f"Database node '{node_name}' removed from cluster."
    )
    refresh_cluster_health()
    return {"success": True, "message": f"Database '{node_name}' removed from cluster."}


# -----------------------------------------------------------------------------
# Health Monitoring & Failover Event Logging
# -----------------------------------------------------------------------------
def record_failover_event(event_type: str, details: str, from_node: str, to_node: str):
    """Record a failover or failback event in the memory timeline."""
    event = {
        "timestamp": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        "event_type": event_type,
        "details": details,
        "from_node": from_node,
        "to_node": to_node,
    }
    cluster_state["failover_history"].insert(0, event)
    if len(cluster_state["failover_history"]) > 50:
        cluster_state["failover_history"].pop()
    logger.warning(f"[FAILOVER] {event_type}: {details} ({from_node} -> {to_node})")


# Non-blocking health cache & per-node unreachable backoff
_health_lock = threading.Lock()
_last_health_refresh_ts: float = 0.0
_node_retry_after: Dict[str, float] = {}
HEALTH_CACHE_TTL_SECONDS = 3.0
OFFLINE_NODE_RETRY_SECONDS = 15.0


def get_cluster_state() -> Dict[str, Any]:
    """Return the latest cached cluster state snapshot instantly without blocking."""
    node_keys = list(cluster_nodes.keys())
    cluster_state["nodes"] = [cluster_state[k] for k in node_keys if k in cluster_state]
    return cluster_state


def check_node_health(node_key: str, force: bool = False) -> Tuple[bool, float, Optional[str], int, int]:
    """Ping a database node, measure latency, count users, files, and handle simulated outages."""
    if node_key not in cluster_state or node_key not in cluster_nodes:
        return False, 0.0, "Node not found", 0, 0

    node = cluster_state[node_key]
    if node.get("simulated_offline", False):
        return False, 0.0, "Simulated Outage Enabled by User", 0, 0

    # Fast backoff when a node is unreachable so it doesn't stall every poll cycle
    now = time.time()
    if not force and not node.get("is_online", True) and now < _node_retry_after.get(node_key, 0.0):
        return False, node.get("latency_ms", 0.0), node.get("last_error"), 0, 0

    session_maker = cluster_nodes[node_key]["session_maker"]
    start = time.perf_counter()
    try:
        session = session_maker()
        try:
            session.execute(text("SELECT 1;"))
            user_count = session.query(User).count()
            try:
                file_count = session.query(StoredFile).count()
            except Exception:
                file_count = 0
            latency = (time.perf_counter() - start) * 1000.0
            _node_retry_after.pop(node_key, None)
            return True, round(latency, 2), None, user_count, file_count
        finally:
            session.close()
    except Exception as e:
        latency = (time.perf_counter() - start) * 1000.0
        _node_retry_after[node_key] = time.time() + OFFLINE_NODE_RETRY_SECONDS
        return False, round(latency, 2), str(e), 0, 0


def _compute_active_primary(node_keys: List[str]) -> str:
    """Determine the active primary label from current online cluster_state."""
    for k in node_keys:
        if cluster_state.get(k, {}).get("is_online", False):
            if k == "site_a":
                return "Site A (Primary)"
            if k == "site_b":
                return "Site B (Failover Active)"
            return f"{cluster_state[k]['name']} (Active)"
    return "ALL NODES OFFLINE"


def refresh_cluster_health(force: bool = False) -> Dict[str, Any]:
    """Perform health checks on all cluster databases concurrently with TTL caching."""
    global _last_health_refresh_ts
    now = time.time()
    if not force and (now - _last_health_refresh_ts) < HEALTH_CACHE_TTL_SECONDS:
        return get_cluster_state()

    if not _health_lock.acquire(blocking=force):
        return get_cluster_state()

    try:
        now = time.time()
        if not force and (now - _last_health_refresh_ts) < HEALTH_CACHE_TTL_SECONDS:
            return get_cluster_state()

        node_keys = list(cluster_nodes.keys())
        results = {}
        with ThreadPoolExecutor(max_workers=max(2, len(node_keys))) as executor:
            futures = {k: executor.submit(check_node_health, k, force) for k in node_keys}
            host_futures = {k: executor.submit(fetch_host_metrics, cluster_state[k].get("host", ""), k) for k in node_keys}
            for k, f in futures.items():
                results[k] = f.result()
            host_results = {k: f.result() for k, f in host_futures.items()}
        _last_health_refresh_ts = time.time()
    finally:
        _health_lock.release()

    transitions: List[Tuple[str, bool]] = []
    for k in node_keys:
        online, lat, err, count, f_count = results[k]
        old_online = cluster_state[k].get("is_online", True)

        cluster_state[k]["is_online"] = online
        cluster_state[k]["latency_ms"] = lat
        cluster_state[k]["last_error"] = err
        cluster_state[k]["user_count"] = count
        cluster_state[k]["file_count"] = f_count
        cluster_state[k]["last_checked"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        cluster_state[k].update(host_results.get(k, {}))
        if online:
            cluster_state[k].update(fetch_pg_sql_metrics(cluster_nodes[k]["engine"], k))
        else:
            cluster_state[k]["connections_used"] = None
            cluster_state[k]["connections_max"] = None
            cluster_state[k]["db_size_mb"] = None
            cluster_state[k]["cache_hit_pct"] = None

        # Detect transitions
        if old_online and not online:
            transitions.append((k, False))
            msg = f"Database {cluster_state[k]['name']} is STOPPED! Automatic failover activated."
            record_failover_event("DATABASE_STOPPED", msg, cluster_state[k]["name"], "Available Nodes")
            try:
                log_activity(
                    user_email="system@cluster",
                    action="DATABASE_STOPPED",
                    source_node=cluster_state[k]["name"],
                    status="OFFLINE / STOPPED",
                    ip_address="Cluster Monitor",
                    details=msg
                )
            except Exception:
                pass
        elif not old_online and online:
            transitions.append((k, True))
            msg = f"Database {cluster_state[k]['name']} is back ONLINE. Cluster redundancy re-established."
            record_failover_event("DATABASE_RECOVERED", msg, "Cluster", cluster_state[k]["name"])
            try:
                log_activity(
                    user_email="system@cluster",
                    action="DATABASE_RECOVERED",
                    source_node=cluster_state[k]["name"],
                    status="ONLINE / RESTORED",
                    ip_address="Cluster Monitor",
                    details=msg
                )
            except Exception:
                pass
            # Automatic synchronization upon database recovery
            try:
                rec_sync = sync_databases()
                logger.info(f"[Auto-Recovery Sync] {cluster_state[k]['name']} recovered: {rec_sync.get('message')}")
            except Exception as se:
                logger.error(f"[Auto-Recovery Sync Error] {se}")

    cluster_state["active_primary"] = _compute_active_primary(node_keys)
    cluster_state["nodes"] = [cluster_state[k] for k in node_keys]

    if transitions:
        for k, is_up in transitions:
            telegram_alerter.notify_node(cluster_state[k], is_up, cluster_state["active_primary"], cluster_state=cluster_state)
        if cluster_state["active_primary"] == "ALL NODES OFFLINE" and any(not is_up for _, is_up in transitions):
            telegram_alerter.notify_all_down(cluster_state["active_primary"], cluster_state=cluster_state)

    return cluster_state


# -----------------------------------------------------------------------------
# Failover Query Execution & Multi-Database Cluster Write
# -----------------------------------------------------------------------------
def execute_read_with_failover(query_func: Callable[[Session], Any]) -> Tuple[Any, str, bool]:
    """
    Execute read query with automatic transparent failover.
    Attempts primary node. If it fails or is offline, instantly falls back to subsequent nodes.
    Returns: (query_result, node_used_name, failover_occurred)
    """
    # Use cached cluster state when fresh (avoids blocking every DB read on offline nodes)
    if not any(cluster_state.get(k, {}).get("is_online") for k in cluster_nodes):
        refresh_cluster_health()
    node_keys = list(cluster_nodes.keys())
    first_node_key = node_keys[0] if node_keys else None
    attempted_nodes = []

    for node_key in node_keys:
        node = cluster_state.get(node_key, {})
        if not node.get("is_online", False):
            continue

        session_maker = cluster_nodes[node_key]["session_maker"]
        try:
            session = session_maker()
            try:
                result = query_func(session)
                cluster_state[node_key]["query_count"] += 1
                failover_occurred = (node_key != first_node_key)
                return result, cluster_state[node_key]["name"], failover_occurred
            finally:
                session.close()
        except Exception as e:
            attempted_nodes.append(f"{cluster_state[node_key]['name']}: {e}")
            logger.error(f"[Failover] Query on {cluster_state[node_key]['name']} failed: {e}. Trying next node...")
            was_online = cluster_state[node_key].get("is_online", False)
            cluster_state[node_key]["is_online"] = False
            cluster_state[node_key]["last_error"] = str(e)
            cluster_state["active_primary"] = _compute_active_primary(node_keys)
            record_failover_event(
                "DATABASE_STOPPED",
                f"{cluster_state[node_key]['name']} query failed: {str(e)[:120]}. Redirecting to next node.",
                cluster_state[node_key]["name"],
                "Next Node"
            )
            if was_online:
                cluster_state["nodes"] = [cluster_state[k] for k in node_keys if k in cluster_state]
                telegram_alerter.notify_node(cluster_state[node_key], False, cluster_state["active_primary"], cluster_state=cluster_state)
                if cluster_state["active_primary"] == "ALL NODES OFFLINE":
                    telegram_alerter.notify_all_down(cluster_state["active_primary"], cluster_state=cluster_state)

    raise RuntimeError(f"All online database servers failed to respond! Attempts: {'; '.join(attempted_nodes) or 'No online nodes'}")


def execute_dual_write(write_func: Callable[[Session, str], Any]) -> Dict[str, Any]:
    """
    Execute a write operation concurrently on ALL online cluster databases.
    Ensures high availability: as long as AT LEAST ONE node succeeds,
    the user operation is committed successfully without returning a 500 error!
    """
    # Use cached cluster state when fresh (avoids blocking every DB read on offline nodes)
    if not any(cluster_state.get(k, {}).get("is_online") for k in cluster_nodes):
        refresh_cluster_health()
    node_keys = list(cluster_nodes.keys())
    results = {
        "site_a_status": "SKIPPED",
        "site_b_status": "SKIPPED",
        "nodes_status": {},
        "success": False,
        "primary_result": None,
        "nodes_written": [],
        "errors": {},
    }

    def write_to_node(node_key: str, node_name: str, session_maker, is_online: bool):
        if not is_online:
            return node_key, node_name, False, "Node is offline", None
        try:
            session = session_maker()
            try:
                res = write_func(session, node_name)
                session.commit()
                return node_key, node_name, True, None, res
            except Exception as e:
                session.rollback()
                return node_key, node_name, False, str(e), None
            finally:
                session.close()
        except Exception as e:
            return node_key, node_name, False, str(e), None

    with ThreadPoolExecutor(max_workers=max(2, len(node_keys))) as executor:
        futures = [
            executor.submit(
                write_to_node,
                k,
                cluster_nodes[k]["name"],
                cluster_nodes[k]["session_maker"],
                cluster_state[k].get("is_online", False)
            )
            for k in node_keys
        ]
        write_results = [f.result() for f in futures]

    for k, name, ok, err, res in write_results:
        status_text = "SUCCESS" if ok else f"FAILED: {err}"
        results["nodes_status"][k] = status_text
        if k == "site_a":
            results["site_a_status"] = status_text
        elif k == "site_b":
            results["site_b_status"] = status_text

        if ok:
            results["nodes_written"].append(name)
            if not results["primary_result"]:
                results["primary_result"] = res
            cluster_state[k]["query_count"] += 1
        else:
            results["errors"][k] = err

    results["success"] = len(results["nodes_written"]) > 0
    if not results["success"]:
        raise RuntimeError(f"Cluster write failed on all databases: {results['errors']}")

    return results


# -----------------------------------------------------------------------------
# Parallel Concurrent Data Fetcher
# -----------------------------------------------------------------------------
def get_parallel_data() -> Dict[str, Any]:
    """
    Concurrently query ALL registered databases to fetch real-time state,
    user lists, stored files, and sync discrepancies side-by-side.
    """
    def fetch_from_node(session_maker, is_online: bool):
        if not is_online:
            return [], 0, [], 0, "Node Offline"
        try:
            session = session_maker()
            try:
                users = session.query(User).order_by(User.id.asc()).all()
                user_list = [u.to_dict() for u in users]
                try:
                    files = session.query(StoredFile).order_by(StoredFile.id.desc()).all()
                    file_list = [f.to_dict() for f in files]
                except Exception:
                    file_list = []
                return user_list, len(user_list), file_list, len(file_list), None
            finally:
                session.close()
        except Exception as e:
            return [], 0, [], 0, str(e)

    # Use cached cluster state when fresh (avoids blocking every DB read on offline nodes)
    if not any(cluster_state.get(k, {}).get("is_online") for k in cluster_nodes):
        refresh_cluster_health()
    node_keys = list(cluster_nodes.keys())

    node_data = {}
    with ThreadPoolExecutor(max_workers=max(2, len(node_keys))) as executor:
        futures = {
            k: executor.submit(
                fetch_from_node,
                cluster_nodes[k]["session_maker"],
                cluster_state[k].get("is_online", False)
            )
            for k in node_keys
        }
        for k, f in futures.items():
            users, count, files, files_count, err = f.result()
            node_data[k] = {
                "id": k,
                "name": cluster_state[k]["name"],
                "host": cluster_state[k]["host"],
                "port": cluster_state[k]["port"],
                "db": cluster_state[k]["db"],
                "is_online": cluster_state[k]["is_online"],
                "simulated_offline": cluster_state[k].get("simulated_offline", False),
                "latency_ms": cluster_state[k]["latency_ms"],
                "query_count": cluster_state[k].get("query_count", 0),
                "record_count": count,
                "files_count": files_count,
                "error": err,
                "users": users,
                "files": files,
                "is_custom": cluster_state[k].get("is_custom", False),
            }

    site_a_info = node_data.get("site_a", {
        "name": "Site A", "host": "", "port": 5432, "is_online": False,
        "latency_ms": 0, "record_count": 0, "files_count": 0, "error": "Not configured", "users": [], "files": []
    })
    site_b_info = node_data.get("site_b", {
        "name": "Site B", "host": "", "port": 5432, "is_online": False,
        "latency_ms": 0, "record_count": 0, "files_count": 0, "error": "Not configured", "users": [], "files": []
    })

    # Compare consistency across all online nodes
    online_nodes = [k for k in node_keys if cluster_state[k]["is_online"]]
    all_emails_by_node = {k: {u["email"] for u in node_data[k]["users"]} for k in online_nodes}
    all_files_by_node = {k: {f["filename"] for f in node_data[k]["files"]} for k in online_nodes}

    if len(online_nodes) >= 2:
        first_emails = list(all_emails_by_node.values())[0]
        first_files = list(all_files_by_node.values())[0]
        users_in_sync = all(emails == first_emails for emails in all_emails_by_node.values())
        files_in_sync = all(fns == first_files for fns in all_files_by_node.values())
        is_in_sync = users_in_sync and files_in_sync
    elif len(online_nodes) == 1:
        is_in_sync = True
        users_in_sync = True
        files_in_sync = True
    else:
        is_in_sync = False
        users_in_sync = False
        files_in_sync = False

    return {
        "timestamp": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        "cluster_state": cluster_state,
        "site_a": site_a_info,
        "site_b": site_b_info,
        "nodes": node_data,
        "nodes_list": list(node_data.values()),
        "sync_summary": {
            "is_in_sync": is_in_sync,
            "users_in_sync": users_in_sync,
            "files_in_sync": files_in_sync,
            "online_nodes_count": len(online_nodes),
            "total_nodes_count": len(node_keys),
        }
    }


# -----------------------------------------------------------------------------
# Multi-Node Data Synchronization
# -----------------------------------------------------------------------------
def _reset_pg_sequence(session: Session, table_name: str):
    """Safely advance a PostgreSQL serial/identity sequence to MAX(id)."""
    try:
        session.execute(text(
            f"SELECT setval(pg_get_serial_sequence('{table_name}', 'id'), "
            f"COALESCE((SELECT MAX(id) FROM {table_name}), 1), true);"
        ))
        session.commit()
    except Exception:
        session.rollback()


def ensure_node_schema(node_key: str) -> List[str]:
    """Ensure the node's schema and all required tables exist. Returns list of recreated table names."""
    if node_key not in cluster_nodes:
        return []
    node_info = cluster_nodes[node_key]
    engine = node_info["engine"]
    schema = (node_info.get("schema") or "public").strip()
    required = list(Base.metadata.tables.keys())
    recreated: List[str] = []
    try:
        if schema and schema.lower() != "public":
            with engine.connect() as conn:
                conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema};"))
                conn.commit()
        existing = set(inspect(engine).get_table_names(schema=schema if schema.lower() != "public" else None))
        missing = [t for t in required if t not in existing]
        if missing:
            Base.metadata.create_all(bind=engine)
            recreated = missing
            logger.info(f"[Schema Restore] Recreated missing table(s) on {node_info.get('name')}: {missing}")
    except Exception as e:
        logger.warning(f"[Schema Restore] Warning checking/creating tables on {node_info.get('name')}: {e}")
    return recreated


def sync_databases() -> Dict[str, Any]:
    """
    Bidirectionally synchronize schema & records across ALL online cluster databases.
    Recreates any dropped tables (accounts, users, stored_files, login_logs) and
    restores all missing rows and physical files from healthy nodes.
    """
    # Step 0: Recreate any dropped schema/tables on reachable nodes BEFORE checking counts
    recreated_by_node: Dict[str, List[str]] = {}
    for k in list(cluster_nodes.keys()):
        if cluster_state.get(k, {}).get("simulated_offline", False):
            continue
        recreated = ensure_node_schema(k)
        if recreated:
            recreated_by_node[cluster_state[k]["name"]] = recreated

    refresh_cluster_health(force=True)
    online_keys = [k for k in cluster_nodes.keys() if cluster_state[k].get("is_online", False)]
    if len(online_keys) < 2:
        return {
            "success": False,
            "message": "At least 2 database nodes must be online to execute synchronization.",
            "synced_records": 0,
            "synced_accounts": 0,
            "synced_users": 0,
            "synced_files": 0,
            "synced_logs": 0,
            "recreated_tables": recreated_by_node,
            "nodes_synced": [cluster_state[k]["name"] for k in online_keys]
        }

    total_synced = 0
    synced_accounts = 0
    synced_users = 0
    synced_files = 0
    synced_logs = 0
    all_accounts: Dict[int, Dict[str, Any]] = {}
    all_users: Dict[str, Dict[str, Any]] = {}
    all_files: Dict[str, Dict[str, Any]] = {}
    all_logs: Dict[tuple, Dict[str, Any]] = {}

    def _log_key(item: Any) -> tuple:
        ts = item.created_at.strftime("%Y-%m-%d %H:%M:%S") if getattr(item, "created_at", None) else ""
        return (ts, item.action or "", item.source_node or "", item.user_email or "", item.details or "")

    # Step 1: Collect complete union of accounts, users, stored files, and login_logs across online DBs
    for k in online_keys:
        node_name = cluster_state[k]["name"]
        sess = cluster_nodes[k]["session_maker"]()
        try:
            try:
                for acc in sess.query(Account).all():
                    if acc.id not in all_accounts:
                        all_accounts[acc.id] = {
                            "id": acc.id,
                            "name": acc.name,
                            "created_at": acc.created_at,
                            "updated_at": acc.updated_at
                        }
            except Exception as ae:
                sess.rollback()
                logger.warning(f"[Sync] Warning reading accounts from {node_name}: {ae}")

            try:
                for u in sess.query(User).all():
                    if u.email not in all_users:
                        all_users[u.email] = {
                            "first_name": u.first_name,
                            "last_name": u.last_name,
                            "email": u.email,
                            "role": u.role,
                            "encrypted_password": u.encrypted_password,
                            "account_id": u.account_id or 1,
                            "sign_in_count": u.sign_in_count or 0,
                            "current_sign_in_at": u.current_sign_in_at,
                            "last_sign_in_at": u.last_sign_in_at,
                            "current_sign_in_ip": u.current_sign_in_ip,
                            "last_sign_in_ip": u.last_sign_in_ip,
                            "created_at": u.created_at or datetime.utcnow(),
                            "updated_at": u.updated_at or datetime.utcnow(),
                            "uuid": u.uuid or "",
                        }
            except Exception as ue:
                sess.rollback()
                logger.warning(f"[Sync] Warning reading users from {node_name}: {ue}")

            try:
                for f_item in sess.query(StoredFile).all():
                    if f_item.filename not in all_files:
                        all_files[f_item.filename] = {
                            "filename": f_item.filename,
                            "original_name": f_item.original_name,
                            "file_type": f_item.file_type,
                            "file_category": f_item.file_category,
                            "file_size": f_item.file_size,
                            "storage_location": f_item.storage_location,
                            "absolute_path": f_item.absolute_path,
                            "data_base64": f_item.data_base64,
                            "uploaded_by": f_item.uploaded_by,
                            "created_at": f_item.created_at,
                            "updated_at": f_item.updated_at,
                        }
            except Exception as fe:
                sess.rollback()
                logger.warning(f"[Sync] Warning reading files from {node_name}: {fe}")

            try:
                for lg in sess.query(LoginLog).order_by(LoginLog.id.desc()).limit(250).all():
                    lk = _log_key(lg)
                    if lk not in all_logs:
                        all_logs[lk] = {
                            "user_email": lg.user_email,
                            "action": lg.action,
                            "source_node": lg.source_node,
                            "status": lg.status,
                            "ip_address": lg.ip_address,
                            "details": lg.details,
                            "created_at": lg.created_at or datetime.utcnow(),
                        }
            except Exception as le:
                sess.rollback()
                logger.warning(f"[Sync] Warning reading login_logs from {node_name}: {le}")
        finally:
            sess.close()

    # Step 2: Restore missing accounts, users, stored files, and login_logs on every online node
    for k in online_keys:
        node_name = cluster_state[k]["name"]
        sess = cluster_nodes[k]["session_maker"]()
        try:
            # 2a. Accounts
            try:
                existing_acc_ids = {a.id for a in sess.query(Account.id).all()}
                acc_added = 0
                for acc_id, a_data in all_accounts.items():
                    if acc_id not in existing_acc_ids:
                        sess.add(Account(
                            id=a_data["id"],
                            name=a_data["name"],
                            created_at=a_data["created_at"],
                            updated_at=a_data["updated_at"]
                        ))
                        acc_added += 1
                        total_synced += 1
                        synced_accounts += 1
                if acc_added:
                    sess.commit()
                    _reset_pg_sequence(sess, "accounts")
            except Exception as ae:
                sess.rollback()
                logger.error(f"[Sync Accounts Error on {node_name}] {ae}")

            # 2b. Users
            try:
                existing_emails = {u.email for u in sess.query(User.email).all()}
                user_added = 0
                for email, u_data in all_users.items():
                    if email not in existing_emails:
                        sess.add(User(
                            first_name=u_data["first_name"],
                            last_name=u_data["last_name"],
                            email=u_data["email"],
                            role=u_data["role"],
                            encrypted_password=u_data["encrypted_password"],
                            account_id=u_data["account_id"],
                            sign_in_count=u_data["sign_in_count"],
                            current_sign_in_at=u_data.get("current_sign_in_at"),
                            last_sign_in_at=u_data.get("last_sign_in_at"),
                            current_sign_in_ip=u_data.get("current_sign_in_ip"),
                            last_sign_in_ip=u_data.get("last_sign_in_ip"),
                            created_at=u_data["created_at"],
                            updated_at=u_data["updated_at"],
                            uuid=u_data["uuid"],
                        ))
                        user_added += 1
                        total_synced += 1
                        synced_users += 1
                if user_added:
                    sess.commit()
                    _reset_pg_sequence(sess, "users")
            except Exception as ue:
                sess.rollback()
                logger.error(f"[Sync Users Error on {node_name}] {ue}")

            # 2c. Stored Files
            try:
                existing_filenames = {f.filename for f in sess.query(StoredFile.filename).all()}
                file_added = 0
                for fn, f_data in all_files.items():
                    if fn not in existing_filenames:
                        sess.add(StoredFile(
                            filename=f_data["filename"],
                            original_name=f_data["original_name"],
                            file_type=f_data["file_type"],
                            file_category=f_data.get("file_category", "file"),
                            file_size=f_data.get("file_size", 0),
                            storage_location=f_data["storage_location"],
                            absolute_path=f_data["absolute_path"],
                            data_base64=f_data.get("data_base64"),
                            uploaded_by=f_data.get("uploaded_by"),
                            created_at=f_data.get("created_at") or datetime.utcnow(),
                            updated_at=f_data.get("updated_at") or datetime.utcnow(),
                        ))
                        file_added += 1
                        total_synced += 1
                        synced_files += 1
                if file_added:
                    sess.commit()
                    _reset_pg_sequence(sess, "stored_files")
            except Exception as fe:
                sess.rollback()
                logger.error(f"[Sync Files Error on {node_name}] {fe}")

            # 2d. Login / Audit Logs
            try:
                existing_log_keys = {_log_key(lg) for lg in sess.query(LoginLog).order_by(LoginLog.id.desc()).limit(400).all()}
                log_added = 0
                for lk, l_data in sorted(all_logs.items(), key=lambda kv: kv[1]["created_at"]):
                    if lk not in existing_log_keys:
                        sess.add(LoginLog(
                            user_email=l_data["user_email"],
                            action=l_data["action"],
                            source_node=l_data["source_node"],
                            status=l_data["status"],
                            ip_address=l_data["ip_address"],
                            details=l_data["details"],
                            created_at=l_data["created_at"],
                        ))
                        log_added += 1
                        total_synced += 1
                        synced_logs += 1
                if log_added:
                    sess.commit()
                    _reset_pg_sequence(sess, "login_logs")
            except Exception as le:
                sess.rollback()
                logger.error(f"[Sync Logs Error on {node_name}] {le}")
        finally:
            sess.close()

    # Step 3: Ensure disk files are restored if missing on disk
    for fn, f_data in all_files.items():
        abs_path = f_data.get("absolute_path")
        b64_data = f_data.get("data_base64")
        if abs_path and b64_data and not os.path.exists(abs_path):
            try:
                os.makedirs(os.path.dirname(abs_path), exist_ok=True)
                with open(abs_path, "wb") as disk_f:
                    disk_f.write(base64.b64decode(b64_data))
                logger.info(f"[Sync] Reconstructed physical file from database: {abs_path}")
            except Exception as disk_err:
                logger.warning(f"[Sync] Could not reconstruct file {abs_path}: {disk_err}")

    recreated_summary = ""
    if recreated_by_node:
        parts = [f"{n}: {', '.join(tbls)}" for n, tbls in recreated_by_node.items()]
        recreated_summary = f" Recreated missing tables ({'; '.join(parts)})."

    result_msg = (
        f"Sync Completed: {total_synced} items synchronized "
        f"({synced_accounts} accounts, {synced_users} users, {synced_files} files, {synced_logs} logs) "
        f"across {len(online_keys)} databases.{recreated_summary}"
    )
    cluster_state["last_sync_time"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    cluster_state["last_sync_result"] = result_msg

    log_activity(
        user_email="system@cluster",
        action="DATABASE_SYNC",
        source_node=f"Cluster ({len(online_keys)} databases)",
        status="SUCCESS",
        ip_address="127.0.0.1",
        details=result_msg
    )

    return {
        "success": True,
        "message": result_msg,
        "synced_records": total_synced,
        "synced_accounts": synced_accounts,
        "synced_users": synced_users,
        "synced_files": synced_files,
        "synced_logs": synced_logs,
        "recreated_tables": recreated_by_node,
        "nodes_synced": [cluster_state[k]["name"] for k in online_keys],
    }


def check_and_auto_sync() -> Optional[Dict[str, Any]]:
    """
    Continuous background auto-synchronization:
    Checks if online cluster databases have missing user records or file discrepancies.
    If detected, automatically replicates missing records without requiring user action.
    """
    online_keys = [k for k in cluster_nodes.keys() if cluster_state.get(k, {}).get("is_online", False)]
    if len(online_keys) < 2:
        return None

    # Check user counts and file counts across all online nodes
    u_counts = [cluster_state[k].get("user_count", 0) for k in online_keys]
    f_counts = [cluster_state[k].get("file_count", 0) for k in online_keys]
    counts_differ = (len(set(u_counts)) > 1) or (len(set(f_counts)) > 1)

    if counts_differ:
        logger.info(f"[Auto-Sync] Discrepancy detected across online nodes (users: {dict(zip(online_keys, u_counts))}, files: {dict(zip(online_keys, f_counts))}). Auto-synchronizing...")
        return sync_databases()

    return None


# -----------------------------------------------------------------------------
# Activity Logging & Audit Trail
# -----------------------------------------------------------------------------
def log_activity(user_email: str, action: str, source_node: str, status: str, ip_address: str, details: str):
    """Dual/multi-write an audit / event log to available database nodes."""
    def write_log(session: Session, node_name: str):
        log_entry = LoginLog(
            user_email=user_email,
            action=action,
            source_node=source_node,
            status=status,
            ip_address=ip_address,
            details=details,
            created_at=datetime.utcnow()
        )
        session.add(log_entry)
        return log_entry.id

    try:
        execute_dual_write(write_log)
    except Exception as e:
        logger.error(f"[Audit Log Error] Failed to write log: {e}")


def get_recent_activity_logs(limit: int = 15) -> List[Dict[str, Any]]:
    """Retrieve recent login and failover audit logs using failover read."""
    def query_logs(session: Session):
        logs = session.query(LoginLog).order_by(LoginLog.id.desc()).limit(limit).all()
        return [l.to_dict() for l in logs]

    try:
        logs, _, _ = execute_read_with_failover(query_logs)
        return logs
    except Exception as e:
        logger.error(f"[Logs Fetch Error] {e}")
        return []


def delete_user_dual(email: str) -> Dict[str, Any]:
    """Deletes a user by email concurrently from all online cluster databases."""
    def do_delete(session: Session, node_name: str):
        user = session.query(User).filter(User.email == email).first()
        if user:
            session.delete(user)
            return True
        return False

    return execute_dual_write(do_delete)


def delete_user_from_node(email: str, target_node: str = "both") -> Dict[str, Any]:
    """Deletes a user from a specific node ID or all nodes."""
    nodes_deleted = []
    errors = {}
    clean_target = (target_node or "both").lower().strip()

    targets = []
    if clean_target in ["both", "all", "cluster"]:
        targets = list(cluster_nodes.keys())
    elif clean_target in cluster_nodes:
        targets = [clean_target]

    for k in targets:
        if cluster_state[k].get("is_online", False):
            try:
                session = cluster_nodes[k]["session_maker"]()
                try:
                    user = session.query(User).filter(User.email == email).first()
                    if user:
                        session.delete(user)
                        session.commit()
                        nodes_deleted.append(cluster_state[k]["name"])
                finally:
                    session.close()
            except Exception as e:
                errors[k] = str(e)
        else:
            errors[k] = f"{cluster_state[k]['name']} is offline"

    return {
        "success": len(nodes_deleted) > 0,
        "nodes_deleted": nodes_deleted,
        "target_node": clean_target,
        "errors": errors
    }


def get_user_cluster_details(email: str) -> Dict[str, Any]:
    """Fetches full user record details from all cluster databases for inspection."""
    def fetch_user_record(session_maker, is_online: bool):
        if not is_online:
            return None, "Node Offline"
        try:
            s = session_maker()
            try:
                u = s.query(User).filter(User.email == email).first()
                return (u.to_dict() if u else None), None
            finally:
                s.close()
        except Exception as e:
            return None, str(e)

    refresh_cluster_health()
    node_records = {}
    record_a = None
    record_b = None

    for k, node in cluster_nodes.items():
        rec, err = fetch_user_record(node["session_maker"], cluster_state[k]["is_online"])
        node_records[k] = {
            "node_name": cluster_state[k]["name"],
            "host": cluster_state[k]["host"],
            "db": cluster_state[k]["db"],
            "is_online": cluster_state[k]["is_online"],
            "data": rec,
            "error": err,
        }
        if k == "site_a":
            record_a = rec
        elif k == "site_b":
            record_b = rec

    return {
        "email": email,
        "site_a": node_records.get("site_a", {}),
        "site_b": node_records.get("site_b", {}),
        "nodes": node_records,
        "is_synced": all(nr["data"] is not None for nr in node_records.values() if nr["is_online"])
    }


# -----------------------------------------------------------------------------
# Multi-Database File Storage & Synchronization Helpers
# -----------------------------------------------------------------------------
def save_file_dual(file_dict: Dict[str, Any]) -> Dict[str, Any]:
    """
    Saves a file record concurrently across all online cluster databases.
    Records filename, original name, type, size, storage_location, absolute_path,
    Base64 content, and uploader.
    """
    def insert_file(session: Session, node_name: str):
        stored_f = StoredFile(
            filename=file_dict["filename"],
            original_name=file_dict["original_name"],
            file_type=file_dict["file_type"],
            file_category=file_dict.get("file_category", "file"),
            file_size=file_dict.get("file_size", 0),
            storage_location=file_dict["storage_location"],
            absolute_path=file_dict["absolute_path"],
            data_base64=file_dict.get("data_base64"),
            uploaded_by=file_dict.get("uploaded_by", "admin@bariflo.com"),
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow()
        )
        session.add(stored_f)
        session.flush()
        return stored_f.to_dict()

    return execute_dual_write(insert_file)


def get_stored_files_list() -> List[Dict[str, Any]]:
    """Retrieve list of all stored files and images using failover read."""
    def query_files(session: Session):
        files = session.query(StoredFile).order_by(StoredFile.id.desc()).all()
        return [f.to_dict() for f in files]

    try:
        files, node_id, node_name = execute_read_with_failover(query_files)
        return files
    except Exception as e:
        logger.error(f"[Files Fetch Error] {e}")
        return []


def get_stored_file_by_id(file_id: int) -> Optional[Dict[str, Any]]:
    """Retrieve a stored file by ID including its Base64 data."""
    def query_f(session: Session):
        f = session.query(StoredFile).filter(StoredFile.id == file_id).first()
        if f:
            d = f.to_dict()
            d["data_base64"] = f.data_base64
            return d
        return None

    try:
        f_data, _, _ = execute_read_with_failover(query_f)
        return f_data
    except Exception as e:
        logger.error(f"[File Fetch by ID Error] {e}")
        return None


def delete_file_dual(file_id: int) -> Dict[str, Any]:
    """
    Deletes a stored file record from all online databases and removes its physical file from disk.
    """
    file_info = get_stored_file_by_id(file_id)
    if file_info and file_info.get("absolute_path"):
        try:
            if os.path.exists(file_info["absolute_path"]):
                os.remove(file_info["absolute_path"])
                logger.info(f"[File Delete] Removed disk file: {file_info['absolute_path']}")
        except Exception as e:
            logger.warning(f"[File Delete] Could not remove physical file: {e}")

    target_fn = file_info["filename"] if file_info else None

    def do_delete(session: Session, node_name: str):
        query = session.query(StoredFile)
        if target_fn:
            f = query.filter((StoredFile.id == file_id) | (StoredFile.filename == target_fn)).first()
        else:
            f = query.filter(StoredFile.id == file_id).first()

        if f:
            session.delete(f)
            return True
        return False

    res = execute_dual_write(do_delete)

    if file_info:
        log_activity(
            user_email=file_info.get("uploaded_by") or "admin@bariflo.com",
            action="FILE_DELETED",
            source_node=f"Cluster ({len(res.get('successful_nodes', []))} nodes)",
            status="SUCCESS" if res.get("success") else "FAILED",
            ip_address="127.0.0.1",
            details=f"File deleted: {file_info.get('original_name')} ({file_info.get('storage_location')})"
        )

    return res


# -----------------------------------------------------------------------------
# Cluster Initialization
# -----------------------------------------------------------------------------
def init_databases():
    """
    Initialize schemas, ensure tables, load custom databases, seed default admin user,
    and replicate existing records across the cluster.
    """
    logger.info("[Init] Initializing high-availability database cluster...")

    # 1. Ensure tables on Site B (siteb_schema)
    try:
        with engine_b.connect() as conn:
            conn.execute(text("CREATE SCHEMA IF NOT EXISTS siteb_schema AUTHORIZATION siteb_user;"))
            conn.execute(text("SET search_path TO siteb_schema, public;"))
            conn.commit()
        Base.metadata.create_all(bind=engine_b)
        logger.info("[Init] Site B schema and tables verified.")
    except Exception as e:
        logger.error(f"[Init] Site B table setup error: {e}")

    # 2. Ensure tables on Site A
    try:
        Base.metadata.create_all(bind=engine_a)
        logger.info("[Init] Site A schema and tables verified.")
    except Exception as e:
        logger.error(f"[Init] Site A table setup error: {e}")

    # 3. Load dynamically saved custom databases
    custom_dbs = load_custom_databases()
    for db_info in custom_dbs:
        try:
            if register_database_node(db_info):
                eng = cluster_nodes[db_info["id"]]["engine"]
                schema = db_info.get("schema", "public")
                if schema and schema.lower() != "public":
                    with eng.connect() as conn:
                        conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema};"))
                        conn.commit()
                Base.metadata.create_all(bind=eng)
        except Exception as e:
            logger.warning(f"[Init] Custom database {db_info.get('name')} setup notice: {e}")

    # 4. Seed default admin user (admin@bariflo.com / Bariflo@2401) across nodes
    admin_email = "admin@bariflo.com"
    default_password_hash = hash_password("Bariflo@2401")

    def seed_user(session: Session, node_name: str):
        acc = session.query(Account).filter(Account.id == 1).first()
        if not acc:
            session.add(Account(id=1, name="Bariflo Primary Account"))
            session.flush()

        user = session.query(User).filter(User.email == admin_email).first()
        if not user:
            user = User(
                first_name="Admin",
                last_name="Bariflo",
                email=admin_email,
                role="admin",
                encrypted_password=default_password_hash,
                account_id=1,
                sign_in_count=0,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            session.add(user)
            logger.info(f"[Init] Seeded admin user on {node_name}")
        return True

    try:
        execute_dual_write(seed_user)
    except Exception as e:
        logger.warning(f"[Init] Admin seeding notice: {e}")

    # 5. Synchronize databases across all nodes
    try:
        sync_res = sync_databases()
        logger.info(f"[Init] Initial synchronization: {sync_res}")
    except Exception as e:
        logger.error(f"[Init] Initial sync error: {e}")

    # 6. Refresh health state and send startup notification
    refresh_cluster_health()
    telegram_alerter.notify_started(cluster_state)
    logger.info(f"[Init] Database cluster initialization complete. Active: {cluster_state['active_primary']}")

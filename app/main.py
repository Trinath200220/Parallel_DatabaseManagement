import os
import asyncio
import base64
import logging
from datetime import datetime
from contextlib import asynccontextmanager
from typing import Optional, Dict, Any, List

from fastapi import FastAPI, Request, Response, Depends, HTTPException, status, Form, UploadFile, File
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, EmailStr

from app.database import (
    init_databases,
    refresh_cluster_health,
    get_cluster_state,
    ensure_node_schema,
    execute_read_with_failover,
    execute_dual_write,
    get_parallel_data,
    sync_databases,
    log_activity,
    get_recent_activity_logs,
    cluster_state,
    cluster_nodes,
    SessionLocalA,
    SessionLocalB,
    delete_user_dual,
    delete_user_from_node,
    get_user_cluster_details,
    test_database_connection,
    add_custom_database,
    remove_custom_database,
    load_custom_databases,
    check_and_auto_sync,
    save_file_dual,
    get_stored_files_list,
    get_stored_file_by_id,
    delete_file_dual,
)
from app.models import User, Account, StoredFile
from app.security import (
    hash_password,
    verify_password,
    create_access_token,
    decode_access_token,
)

logger = logging.getLogger("main")
logging.basicConfig(level=logging.INFO)

# Background task for cluster health monitoring & auto-sync
health_checker_task: Optional[asyncio.Task] = None

async def cluster_health_monitor_loop():
    """Background heartbeat loop that checks all databases in a worker thread without blocking FastAPI."""
    while True:
        try:
            await asyncio.to_thread(refresh_cluster_health, False)
            await asyncio.to_thread(check_and_auto_sync)
        except Exception as e:
            logger.error(f"[Health & Auto-Sync Monitor Exception] {e}")
        await asyncio.sleep(4)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Initialize tables, seed demo data, synchronize, and start monitor
    logger.info("[App Startup] Initializing dual database cluster...")
    init_databases()
    task = asyncio.create_task(cluster_health_monitor_loop())
    yield
    # Shutdown: Cancel monitor task
    task.cancel()
    logger.info("[App Shutdown] Cluster monitor stopped.")

app = FastAPI(
    title="High-Availability Parallel Database System",
    description="Dual-database parallel sync and automatic failover system for PostgreSQL",
    version="1.0.0",
    lifespan=lifespan,
)

# Static & Template directories
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
static_dir = os.path.join(BASE_DIR, "static")
templates_dir = os.path.join(BASE_DIR, "templates")

os.makedirs(static_dir, exist_ok=True)
os.makedirs(templates_dir, exist_ok=True)

app.mount("/static", StaticFiles(directory=static_dir), name="static")
templates = Jinja2Templates(directory=templates_dir)


# --------------------------------------------------------------------------
# Authentication Helpers
# --------------------------------------------------------------------------
def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "127.0.0.1"


def get_current_user_from_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    payload = decode_access_token(token)
    if not payload:
        return None
    email = payload.get("sub")
    if not email:
        return None

    def query_user(session):
        user = session.query(User).filter(User.email == email).first()
        return user.to_dict() if user else None

    try:
        user_dict, _, _ = execute_read_with_failover(query_user)
        return user_dict
    except Exception as e:
        logger.error(f"[Auth] Error resolving user from token: {e}")
        return None


def get_current_user(request: Request) -> Optional[Dict[str, Any]]:
    # Check Authorization header first
    auth_header = request.headers.get("Authorization")
    token = None
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ")[1]
    # Check cookie next
    if not token:
        token = request.cookies.get("access_token")
    return get_current_user_from_token(token)


# --------------------------------------------------------------------------
# Pydantic Request Schemas
# --------------------------------------------------------------------------
class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class RegisterRequest(BaseModel):
    first_name: str
    last_name: str
    email: EmailStr
    password: str
    role: Optional[str] = "user"

class FailoverSimulateRequest(BaseModel):
    node: str
    offline: bool

class DatabaseTestRequest(BaseModel):
    host: str
    port: int = 5432
    db: str
    user: str
    password: str
    schema_name: Optional[str] = "public"

class DatabaseAddRequest(BaseModel):
    host: str
    port: int = 5432
    db: str
    user: str
    password: str
    name: Optional[str] = None
    schema_name: Optional[str] = "public"
    auto_create_tables: bool = True
    sync_now: bool = True


# --------------------------------------------------------------------------
# HTML Pages
# --------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def root_redirect(request: Request):
    user = get_current_user(request)
    if user:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)
    return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    user = get_current_user(request)
    if user:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)
    state = get_cluster_state()
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"cluster": state, "title": "Parallel Login | High Availability"}
    )


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard_page(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    state = get_cluster_state()
    logs = await asyncio.to_thread(get_recent_activity_logs, 10)
    stored_files = await asyncio.to_thread(get_stored_files_list)
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "user": user,
            "cluster": state,
            "recent_logs": logs,
            "stored_files": stored_files,
            "active_page": "dashboard",
            "page_heading": "Dashboard",
            "page_subheading": "Live Node Telemetry & Failover Simulation",
            "title": "Dashboard | Dual-Database High Availability"
        }
    )


@app.get("/workflow", response_class=HTMLResponse)
async def workflow_page(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    state = get_cluster_state()
    return templates.TemplateResponse(
        request=request,
        name="workflow.html",
        context={
            "user": user,
            "cluster": state,
            "active_page": "workflow",
            "page_heading": "Workflow",
            "page_subheading": "DSA Platform Architecture & Live Data Flow",
            "title": "Workflow | Industrial DSA Platform"
        }
    )


@app.get("/database-nodes", response_class=HTMLResponse)
async def database_nodes_page(request: Request):
    return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)


@app.get("/parallel-stream", response_class=HTMLResponse)
async def parallel_stream_page(request: Request):
    return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)


@app.get("/file-storage", response_class=HTMLResponse)
async def file_storage_page(request: Request):
    return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)


@app.get("/audit-logs", response_class=HTMLResponse)
async def audit_logs_page(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    state = get_cluster_state()
    logs = await asyncio.to_thread(get_recent_activity_logs, 50)
    return templates.TemplateResponse(
        request=request,
        name="audit_logs.html",
        context={
            "user": user,
            "cluster": state,
            "recent_logs": logs,
            "active_page": "audit",
            "page_heading": "Audit Logs",
            "page_subheading": "Failover & Transaction Activity Stream",
            "title": "Audit Logs | High Availability Cluster"
        }
    )


@app.get("/refresh-health", response_class=HTMLResponse)
async def refresh_health_page(request: Request):
    return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)


@app.get("/add-database", response_class=HTMLResponse)
async def add_database_page(request: Request):
    """Renders the Add Database interface."""
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    state = get_cluster_state()
    custom_dbs = load_custom_databases()
    return templates.TemplateResponse(
        request=request,
        name="add_database.html",
        context={
            "user": user,
            "cluster": state,
            "custom_dbs": custom_dbs,
            "active_page": "add_db",
            "page_heading": "Add Database",
            "page_subheading": "Cluster Expansion & Node Addon",
            "title": "Add Database Node | High Availability Cluster"
        }
    )


# --------------------------------------------------------------------------
# Authentication REST APIs
# --------------------------------------------------------------------------
@app.post("/api/auth/login")
async def api_login(request: Request, response: Response, payload: LoginRequest):
    client_ip = get_client_ip(request)
    email = payload.email.strip().lower()

    # Query user using failover read
    def fetch_user(session):
        return session.query(User).filter(User.email == email).first()

    try:
        user_record, node_used, failover_occurred = execute_read_with_failover(fetch_user)
    except Exception as e:
        log_activity(
            user_email=email,
            action="LOGIN_ATTEMPT",
            source_node="None",
            status="SERVER_ERROR",
            ip_address=client_ip,
            details=f"Database query failure: {str(e)[:100]}"
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database service unavailable: {str(e)}"
        )

    if not user_record or not verify_password(payload.password, user_record.encrypted_password):
        log_activity(
            user_email=email,
            action="LOGIN_FAILURE",
            source_node=node_used,
            status="INVALID_CREDENTIALS",
            ip_address=client_ip,
            details="Invalid email or password provided."
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password."
        )

    # Login successful! Generate JWT
    token = create_access_token({"sub": user_record.email, "role": user_record.role})

    # Record login activity and update sign_in_count dual-write
    def update_user_signin(session, n_name):
        u = session.query(User).filter(User.email == email).first()
        if u:
            u.sign_in_count = (u.sign_in_count or 0) + 1
            u.last_sign_in_ip = client_ip
        return True

    try:
        execute_dual_write(update_user_signin)
    except Exception as e:
        logger.warning(f"[Login update notice] {e}")

    log_activity(
        user_email=email,
        action="LOGIN_SUCCESS",
        source_node=node_used,
        status="FAILOVER_ACTIVE" if failover_occurred else "PRIMARY_SUCCESS",
        ip_address=client_ip,
        details=f"Authenticated via {node_used}. Failover active: {failover_occurred}"
    )

    # Set auth cookie for browser session
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        max_age=86400,
        samesite="lax",
    )

    return {
        "success": True,
        "token": token,
        "user": user_record.to_dict(),
        "node_used": node_used,
        "failover_occurred": failover_occurred,
        "message": f"Successfully logged in via {node_used}!"
    }


@app.post("/api/auth/register")
async def api_register(request: Request, payload: RegisterRequest):
    client_ip = get_client_ip(request)
    email = payload.email.strip().lower()

    # Check if user already exists
    def check_exists(session):
        return session.query(User).filter(User.email == email).first()

    try:
        existing, _, _ = execute_read_with_failover(check_exists)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A user with this email address already exists."
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Register check error] {e}")

    hashed_pw = hash_password(payload.password)

    # Concurrently write user into ALL online databases
    def write_new_user(session, node_name: str):
        acc = session.query(Account).filter(Account.id == 1).first()
        if not acc:
            session.add(Account(id=1, name="Default Organization"))
            session.flush()

        new_user = User(
            first_name=payload.first_name.strip(),
            last_name=payload.last_name.strip(),
            email=email,
            role=payload.role or "user",
            encrypted_password=hashed_pw,
            account_id=1,
            sign_in_count=0,
            current_sign_in_ip=client_ip,
        )
        session.add(new_user)
        session.flush()
        return new_user.to_dict()

    try:
        write_result = execute_dual_write(write_new_user)
    except Exception as e:
        log_activity(
            user_email=email,
            action="REGISTER_FAILURE",
            source_node="Cluster Write",
            status="ERROR",
            ip_address=client_ip,
            details=f"Registration failed: {str(e)[:100]}"
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to write to databases: {str(e)}"
        )

    log_activity(
        user_email=email,
        action="REGISTER_SUCCESS",
        source_node="Cluster Write",
        status="COMMITTED",
        ip_address=client_ip,
        details=f"User registered. Written to: {', '.join(write_result['nodes_written'])}"
    )

    return {
        "success": True,
        "message": f"User created successfully! Replicated to: {', '.join(write_result['nodes_written'])}",
        "nodes_written": write_result["nodes_written"],
        "user": write_result["primary_result"]
    }


class UpdateProfileRequest(BaseModel):
    first_name: str
    last_name: str = ""


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str
    confirm_password: str


@app.put("/api/profile")
async def api_update_profile(request: Request, payload: UpdateProfileRequest):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated.")
    client_ip = get_client_ip(request)
    email = user["email"]
    first_name = payload.first_name.strip()
    last_name = payload.last_name.strip()

    if not first_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="First name is required.")

    def update_user_fn(session):
        rec = session.query(User).filter(User.email == email).first()
        if not rec:
            raise ValueError("User not found.")
        rec.first_name = first_name
        rec.last_name = last_name
        rec.updated_at = datetime.utcnow()
        session.flush()
        return rec.to_dict()

    try:
        write_result = execute_dual_write(update_user_fn)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update profile: {str(e)}"
        )

    log_activity(
        user_email=email,
        action="PROFILE_UPDATED",
        source_node="Cluster Write",
        status="SUCCESS",
        ip_address=client_ip,
        details=f"Updated profile name to '{first_name} {last_name}'. Written to: {', '.join(write_result['nodes_written'])}"
    )

    return {
        "success": True,
        "message": f"Profile updated across: {', '.join(write_result['nodes_written'])}",
        "user": write_result["primary_result"]
    }


@app.put("/api/profile/change-password")
async def api_change_password(request: Request, payload: ChangePasswordRequest):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated.")
    client_ip = get_client_ip(request)
    email = user["email"]

    if len(payload.new_password) < 6:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="New password must be at least 6 characters.")
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="New password and confirm password do not match.")

    def fetch_user(session):
        return session.query(User).filter(User.email == email).first()

    try:
        user_record, _, _ = execute_read_with_failover(fetch_user)
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"Database unavailable: {str(e)}")

    if not user_record or not verify_password(payload.current_password, user_record.encrypted_password):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect.")

    new_hash = hash_password(payload.new_password)

    def update_pw_fn(session):
        rec = session.query(User).filter(User.email == email).first()
        if not rec:
            raise ValueError("User not found.")
        rec.encrypted_password = new_hash
        rec.updated_at = datetime.utcnow()
        session.flush()
        return {"email": rec.email}

    try:
        write_result = execute_dual_write(update_pw_fn)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update password: {str(e)}"
        )

    log_activity(
        user_email=email,
        action="PASSWORD_CHANGED",
        source_node="Cluster Write",
        status="SUCCESS",
        ip_address=client_ip,
        details=f"Password changed and replicated to: {', '.join(write_result['nodes_written'])}"
    )

    return {
        "success": True,
        "message": f"Password changed successfully across: {', '.join(write_result['nodes_written'])}"
    }


@app.get("/logout")
async def get_logout(request: Request):
    """Direct HTTP logout: clears cookie and redirects to /login."""
    response = RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)
    user = get_current_user(request)
    client_ip = get_client_ip(request)
    if user:
        log_activity(
            user_email=user["email"],
            action="LOGOUT",
            source_node="Cluster",
            status="SUCCESS",
            ip_address=client_ip,
            details="User logged out."
        )
    response.delete_cookie("access_token", path="/")
    return response


@app.post("/api/auth/logout")
async def api_logout(request: Request, response: Response):
    user = get_current_user(request)
    client_ip = get_client_ip(request)
    if user:
        log_activity(
            user_email=user["email"],
            action="LOGOUT",
            source_node="Cluster",
            status="SUCCESS",
            ip_address=client_ip,
            details="User logged out."
        )
    response.delete_cookie("access_token", path="/")
    return {"success": True, "message": "Logged out successfully."}


# --------------------------------------------------------------------------
# Cluster & Database Management APIs
# --------------------------------------------------------------------------
@app.get("/api/cluster/status")
async def api_cluster_status():
    """Live cached cluster health, latencies, active primary, and failover timeline (instant response)."""
    return get_cluster_state()


@app.get("/api/database/parallel")
async def api_parallel_data():
    """Retrieves and compares records in parallel across all cluster databases."""
    return get_parallel_data()


@app.post("/api/database/sync")
async def api_sync_databases():
    """Triggers bidirectional sync across all online cluster databases."""
    result = sync_databases()
    return result


@app.post("/api/database/test-connection")
async def api_test_connection(payload: DatabaseTestRequest):
    """Test raw connection credentials to a PostgreSQL database."""
    res = test_database_connection(
        host=payload.host,
        port=payload.port,
        db=payload.db,
        user=payload.user,
        password=payload.password,
        schema=payload.schema_name
    )
    if not res["success"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=res["message"]
        )
    return res


@app.post("/api/database/add")
async def api_add_database(payload: DatabaseAddRequest, request: Request):
    """Add, initialize, and integrate a new database node into the cluster."""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")

    res = add_custom_database(
        host=payload.host,
        port=payload.port,
        db=payload.db,
        user=payload.user,
        password=payload.password,
        name=payload.name,
        schema=payload.schema_name,
        auto_create_tables=payload.auto_create_tables,
        sync_now=payload.sync_now
    )
    if not res["success"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=res["message"]
        )
    return res


@app.delete("/api/database/node/{node_id}")
async def api_remove_database_node(node_id: str, request: Request):
    """Remove a dynamic database node from the cluster."""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")

    res = remove_custom_database(node_id)
    if not res["success"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=res["message"]
        )
    return res


@app.get("/api/database/nodes")
async def api_get_cluster_nodes():
    """Returns all registered cluster databases and their live cached state."""
    state = get_cluster_state()
    return {
        "nodes": state.get("nodes", []),
        "active_primary": state.get("active_primary")
    }


@app.post("/api/database/simulate-failover")
async def api_simulate_failover(payload: FailoverSimulateRequest, request: Request):
    """Simulates database server failure or recovery on demand for any cluster node."""
    node_key = payload.node
    if node_key not in cluster_state:
        raise HTTPException(status_code=400, detail=f"Invalid node '{node_key}' specified.")

    cluster_state[node_key]["simulated_offline"] = payload.offline
    node_title = cluster_state[node_key]["name"]
    client_ip = get_client_ip(request)
    current_user = get_current_user(request)
    actor_email = current_user.get("email", "admin@bariflo.com") if current_user else "admin@bariflo.com"

    sync_result = None
    recreated_tables = []
    if payload.offline:
        state = await asyncio.to_thread(refresh_cluster_health, True)
        status_str = "OFFLINE (Simulated Outage)"
        log_activity(
            user_email=actor_email,
            action="DATABASE_STOPPED",
            source_node=node_title,
            status="OFFLINE / STOPPED",
            ip_address=client_ip,
            details=f"{node_title} is STOPPED! Failover routing active."
        )
        message = f"{node_title} disconnected. Failover routing active."
    else:
        status_str = "ONLINE (Restored)"
        # Recreate any dropped schema/tables and restore ALL missing data from healthy nodes
        recreated_tables = await asyncio.to_thread(ensure_node_schema, node_key)
        sync_result = await asyncio.to_thread(sync_databases)
        state = await asyncio.to_thread(refresh_cluster_health, True)
        restored_parts = []
        if recreated_tables:
            restored_parts.append(f"recreated tables: {', '.join(recreated_tables)}")
        if sync_result and sync_result.get("synced_records", 0) > 0:
            restored_parts.append(
                f"restored {sync_result.get('synced_accounts', 0)} accounts, "
                f"{sync_result.get('synced_users', 0)} users, "
                f"{sync_result.get('synced_files', 0)} files, "
                f"{sync_result.get('synced_logs', 0)} logs"
            )
        detail_extra = f" ({'; '.join(restored_parts)})" if restored_parts else " (all tables & records already in sync)"
        log_activity(
            user_email=actor_email,
            action="DATABASE_RECOVERED",
            source_node=node_title,
            status="ONLINE / RESTORED",
            ip_address=client_ip,
            details=f"{node_title} is back ONLINE! Redundancy restored.{detail_extra}"
        )
        message = f"{node_title} restored{detail_extra}."

    return {
        "success": True,
        "message": message,
        "node": node_key,
        "is_offline": payload.offline,
        "recreated_tables": recreated_tables,
        "sync_result": sync_result,
        "active_primary": state["active_primary"]
    }


@app.get("/api/audit-logs")
async def api_audit_logs():
    """Returns recent cluster activity and failover logs."""
    return get_recent_activity_logs(limit=20)


@app.get("/api/database/nodes/{node_id}/logs")
async def api_node_logs(node_id: str, limit: int = 50):
    """Returns audit/activity logs read directly from a specific database node."""
    from app.models import LoginLog

    if node_id not in cluster_nodes or node_id not in cluster_state:
        raise HTTPException(status_code=404, detail=f"Database node '{node_id}' not found.")

    safe_limit = max(1, min(limit, 200))
    info = cluster_state[node_id]
    node_name = (info.get("name") or "").strip()
    node_host = (info.get("host") or "").strip()

    # Build match keywords for logs specifically referencing this database
    keywords = [k.lower() for k in (node_name, node_host, node_id) if k]
    if node_id == "site_a":
        keywords.append("site a")
    elif node_id == "site_b":
        keywords.append("site b")

    def matches_node(log_dict: dict) -> bool:
        haystack = " ".join([
            str(log_dict.get("source_node") or ""),
            str(log_dict.get("details") or ""),
            str(log_dict.get("ip_address") or ""),
        ]).lower()
        return any(k in haystack for k in keywords)

    all_logs = []
    node_error = None
    if info.get("simulated_offline"):
        node_error = "Simulated outage is enabled for this database node."
    else:
        session = None
        try:
            session = cluster_nodes[node_id]["session_maker"]()
            rows = (
                session.query(LoginLog)
                .order_by(LoginLog.id.desc())
                .limit(safe_limit)
                .all()
            )
            all_logs = [r.to_dict() for r in rows]
        except Exception as e:
            node_error = str(e)
        finally:
            if session is not None:
                session.close()

    filtered_logs = [l for l in all_logs if matches_node(l)]

    return {
        "node_id": node_id,
        "name": node_name,
        "host": node_host,
        "port": info.get("port"),
        "db": info.get("db"),
        "is_online": info.get("is_online", False),
        "latency_ms": info.get("latency_ms", 0),
        "error": node_error,
        "node_logs": filtered_logs,
        "all_logs": all_logs,
    }


@app.post("/api/database/quick-test-user")
async def api_quick_test_user(request: Request):
    """Creates a timestamped test user written concurrently to all cluster databases."""
    import random
    client_ip = get_client_ip(request)
    num = random.randint(1000, 9999)
    test_email = f"testuser_{num}@bariflo.com"
    pw_hash = hash_password("Bariflo@2401")

    def write_test_user(session, node_name: str):
        u = User(
            first_name="LiveTest",
            last_name=f"User #{num}",
            email=test_email,
            role="tester",
            encrypted_password=pw_hash,
            account_id=1,
            sign_in_count=0,
            current_sign_in_ip=client_ip,
        )
        session.add(u)
        session.flush()
        return u.to_dict()

    res = execute_dual_write(write_test_user)
    log_activity(
        user_email=test_email,
        action="PARALLEL_TEST_WRITE",
        source_node="Cluster Write",
        status="COMMITTED",
        ip_address=client_ip,
        details=f"Test record written to: {', '.join(res['nodes_written'])}"
    )

    return {
        "success": True,
        "message": f"Record {test_email} written to: {', '.join(res['nodes_written'])}",
        "nodes_written": res["nodes_written"],
        "user": res["primary_result"],
    }


@app.get("/api/database/user/{email:path}")
async def api_get_user_details(email: str, request: Request):
    """Returns comprehensive details of a user record across all cluster databases."""
    current_user = get_current_user(request)
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required.")

    clean_email = email.strip().lower()
    details = get_user_cluster_details(clean_email)
    return details


@app.delete("/api/database/user/{email:path}")
async def api_delete_user(email: str, request: Request, node: Optional[str] = "both"):
    """Deletes a user record from a specific node ID or all nodes."""
    current_user = get_current_user(request)
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required.")

    clean_email = email.strip().lower()
    if current_user.get("email", "").lower() == clean_email:
        raise HTTPException(
            status_code=400,
            detail="Cannot delete the currently logged-in account."
        )

    client_ip = get_client_ip(request)
    target_node = (node or "both").lower().strip()
    try:
        del_result = delete_user_from_node(clean_email, target_node=target_node)
        node_label = f"Node {target_node}" if target_node in cluster_nodes else "Cluster (All Nodes)"

        log_activity(
            user_email=clean_email,
            action=f"USER_DELETED_{target_node.upper()}",
            source_node=node_label,
            status="SUCCESS",
            ip_address=client_ip,
            details=f"User deleted from {node_label}. Nodes affected: {', '.join(del_result['nodes_deleted'])}"
        )
        return {
            "success": True,
            "message": f"User {clean_email} removed! Nodes affected: {', '.join(del_result['nodes_deleted'])}",
            "nodes_deleted": del_result["nodes_deleted"],
            "target_node": target_node,
        }
    except Exception as e:
        log_activity(
            user_email=clean_email,
            action="USER_DELETE_ERROR",
            source_node=target_node,
            status="ERROR",
            ip_address=client_ip,
            details=f"Failed to delete user: {str(e)[:100]}"
        )
        raise HTTPException(
            status_code=500,
            detail=f"Failed to delete record: {str(e)}"
        )


# --------------------------------------------------------------------------
# File and Image Storage & Synchronization REST APIs
# --------------------------------------------------------------------------
@app.post("/api/files/upload")
async def api_upload_file(request: Request, file: UploadFile = File(...)):
    """
    Accepts an uploaded image or document file, saves it to disk at /static/uploads/,
    encodes it in Base64 for database portability, and synchronizes the record
    concurrently across ALL online cluster databases with its exact storage location.
    """
    current_user = get_current_user(request)
    client_ip = get_client_ip(request)
    uploader = current_user.get("email", "admin@bariflo.com") if current_user else "admin@bariflo.com"

    try:
        content = await file.read()
        if not content:
            raise HTTPException(status_code=400, detail="Empty file provided.")

        file_size = len(content)
        # Limit max upload size to 50MB
        if file_size > 50 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="File exceeds 50MB limit.")

        original_name = os.path.basename(file.filename or "file")
        content_type = file.content_type or "application/octet-stream"

        # Determine file category (image vs document/file)
        ext = os.path.splitext(original_name)[1].lower()
        if content_type.startswith("image/") or ext in [".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"]:
            file_category = "image"
        elif ext in [".pdf", ".doc", ".docx", ".txt", ".md", ".csv", ".xlsx", ".xls", ".json"]:
            file_category = "document"
        else:
            file_category = "file"

        # Safe unique filename
        timestamp_prefix = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        safe_filename = f"{timestamp_prefix}_{original_name.replace(' ', '_')}"

        # Target storage location
        uploads_dir = os.path.join(static_dir, "uploads")
        os.makedirs(uploads_dir, exist_ok=True)
        absolute_storage_path = os.path.join(uploads_dir, safe_filename)
        storage_location_url = f"/static/uploads/{safe_filename}"

        # Write to physical disk
        with open(absolute_storage_path, "wb") as f_out:
            f_out.write(content)

        # Base64 encode for full database payload synchronization
        b64_str = base64.b64encode(content).decode("utf-8")

        # Concurrently save record across all online cluster databases
        file_payload = {
            "filename": safe_filename,
            "original_name": original_name,
            "file_type": content_type,
            "file_category": file_category,
            "file_size": file_size,
            "storage_location": storage_location_url,
            "absolute_path": absolute_storage_path,
            "data_base64": b64_str,
            "uploaded_by": uploader,
        }

        dual_res = save_file_dual(file_payload)

        # Audit log entry
        log_activity(
            user_email=uploader,
            action="FILE_UPLOADED",
            source_node=f"Cluster ({len(dual_res.get('successful_nodes', []))} nodes)",
            status="COMMITTED",
            ip_address=client_ip,
            details=f"Uploaded '{original_name}' -> Stored at '{storage_location_url}'. Replicated to: {', '.join(dual_res.get('nodes_written', []))}"
        )

        return {
            "success": True,
            "message": f"'{original_name}' stored and synchronized across all active databases!",
            "file": dual_res.get("primary_result"),
            "storage_location": storage_location_url,
            "absolute_path": absolute_storage_path,
            "nodes_written": dual_res.get("nodes_written", []),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Upload Error] {e}")
        raise HTTPException(status_code=500, detail=f"File upload and sync failed: {str(e)}")


@app.get("/api/files")
async def api_get_files():
    """Returns list of all stored files/images from the cluster with failover."""
    files = get_stored_files_list()
    return {
        "success": True,
        "files": files,
        "count": len(files)
    }


@app.delete("/api/files/{file_id}")
async def api_delete_file(file_id: int, request: Request):
    """Deletes a file record across all databases and cleans up disk file."""
    current_user = get_current_user(request)
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required.")

    res = delete_file_dual(file_id)
    if not res.get("success"):
        raise HTTPException(status_code=404, detail="File not found or could not be deleted.")

    return {
        "success": True,
        "message": f"File ID {file_id} deleted and synchronized across databases.",
        "nodes_affected": res.get("nodes_written", [])
    }


@app.get("/api/files/{file_id}/download")
async def api_download_file(file_id: int):
    """Downloads a stored file, reconstructing it from database Base64 if absent on disk."""
    file_info = get_stored_file_by_id(file_id)
    if not file_info:
        raise HTTPException(status_code=404, detail="File not found.")

    abs_path = file_info.get("absolute_path")
    # If file is missing on local disk, restore it from database Base64 payload!
    if not os.path.exists(abs_path):
        b64_data = file_info.get("data_base64")
        if b64_data:
            try:
                os.makedirs(os.path.dirname(abs_path), exist_ok=True)
                with open(abs_path, "wb") as f_out:
                    f_out.write(base64.b64decode(b64_data))
            except Exception as e:
                logger.error(f"Error reconstructing file on disk: {e}")
                raise HTTPException(status_code=500, detail="Could not reconstruct file from database.")
        else:
            raise HTTPException(status_code=404, detail="Physical file missing and no database payload found.")

    return FileResponse(
        path=abs_path,
        media_type=file_info.get("file_type") or "application/octet-stream",
        filename=file_info.get("original_name") or file_info.get("filename")
    )

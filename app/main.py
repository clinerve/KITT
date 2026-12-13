
from contextlib import asynccontextmanager
import ipaddress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.core.dashboard_auth import (
    SESSION_COOKIE_NAME, authenticate_dashboard_user, create_dashboard_session,
    dashboard_auth_configured, is_signed_mt5_request, read_dashboard_session,
    validate_csrf,
)

from app.db.database import initialize_database
from app.execution.schema import initialize_execution_schema

from app.intelligence.research_schema import (
    initialize_research_schema,
)
from app.intelligence.backtest_schema import (
    initialize_backtest_schema,
)
from app.intelligence.research_backtest_schema import (
    initialize_research_backtest_schema,
)
from app.intelligence.research_comparison_schema import (
    initialize_research_comparison_schema,
)
from app.intelligence.backtest_validation_schema import (
    initialize_backtest_validation_schema,
)
from app.services.research_experiments import initialize_research_experiment_schema
from app.services.dataset_versions import initialize_dataset_version_schema
from app.services.research_audit import initialize_research_audit_schema

from app.services.learning import initialize_learning_schema
from app.services.feedback import initialize_feedback_schema
from app.services.walk_forward import initialize_walk_forward_schema
from app.services.setup_lifecycle import initialise_setup_lifecycle
from app.services.activity_log import initialise_activity_schema
from app.services.feed_monitor import initialise_feed_monitor
from app.services.research_jobs import initialize_research_jobs_schema
from app.services.research_worker import research_worker_manager
from app.services.research_schedule_worker import research_schedule_worker
from app.services.quick_trading import initialise_quick_session_schema
from app.services.quick_session_ownership import initialise_quick_ownership_schema
from app.services.long_trading_ownership import initialise_long_trading_schema

from app.api.routes import router
from app.api.dashboard import router as dashboard_router
from app.api.setup_routes import router as setup_router
from app.api.demo_routes import router as demo_router
from app.api.control_routes import router as control_router
from app.api.research_routes import router as research_router
from app.api.feed_routes import router as feed_router
from app.api.orchestrator_routes import router as orchestrator_router
from app.api.runtime_routes import router as runtime_router
from app.api.scheduler_routes import router as scheduler_router
from app.api.activity_routes import router as activity_router
from app.api.live_routes import router as live_router
from app.live.accounts import initialise_broker_profile_schema
from app.live.bridge import initialise_live_bridge_schema
from app.live.pairing import initialise_terminal_pairing_schema
from app.live.signal_delivery import initialise_signal_delivery_schema
from app.live.execution_commands import initialise_execution_command_schema
from app.api.research_job_routes import router as research_job_router
from app.api.quick_routes import router as quick_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize persistent services once and always stop managed workers."""

    initialize_database()
    initialize_execution_schema()
    initialise_broker_profile_schema()
    initialise_live_bridge_schema()
    initialise_terminal_pairing_schema()
    initialise_signal_delivery_schema()
    initialise_execution_command_schema()
    initialise_quick_session_schema()
    initialise_quick_ownership_schema()
    initialise_long_trading_schema()

    initialize_learning_schema()
    initialize_feedback_schema()
    initialize_walk_forward_schema()

    initialize_research_schema()
    initialize_backtest_schema()
    initialize_research_backtest_schema()
    initialize_research_comparison_schema()
    initialize_backtest_validation_schema()
    initialize_research_experiment_schema()
    initialize_dataset_version_schema()
    initialize_research_audit_schema()

    initialise_setup_lifecycle()
    initialise_activity_schema()
    initialise_feed_monitor()
    initialize_research_jobs_schema()
    research_schedule_worker.start()
    if settings.RESEARCH_WORKERS_ENABLED:
        research_worker_manager.worker_count = settings.RESEARCH_WORKER_COUNT
        research_worker_manager.poll_interval_seconds = settings.RESEARCH_WORKER_POLL_SECONDS
        research_worker_manager.start()

    try:
        yield
    finally:
        research_schedule_worker.stop()
        if settings.RESEARCH_WORKERS_ENABLED:
            research_worker_manager.stop(settings.RESEARCH_WORKER_SHUTDOWN_SECONDS)


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.VERSION,
    description=(
        "Independent algorithmic market research, "
        "market monitoring and paper-trading research system."
    ),
    lifespan=lifespan,
)

# MT5 requests use their own HMAC-authenticated bridge identity.


@app.middleware("http")
async def require_dashboard_session(request: Request, call_next):
    path = request.url.path
    if path in {"/login", "/auth/login", "/auth/session", "/status", "/health"}:
        return await call_next(request)
    if is_signed_mt5_request(path, request.method):
        return await call_next(request)

    session = read_dashboard_session(request.cookies.get(SESSION_COOKIE_NAME))
    if session is None:
        if path == "/auth/logout":
            return JSONResponse({"detail": "Dashboard session required."}, status_code=401)
        if path.startswith("/dashboard") or path == "/" or path.startswith("/static/"):
            return RedirectResponse("/login", status_code=303)
        return JSONResponse({"detail": "Dashboard authentication required."}, status_code=401)

    if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
        if not validate_csrf(session, request.headers.get("X-KITT-CSRF")):
            return JSONResponse({"detail": "CSRF validation failed."}, status_code=403)

    return await call_next(request)


@app.get("/login", response_class=HTMLResponse)
def dashboard_login_page():
    return HTMLResponse("""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>KITT · Secure sign in</title>
<style>
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b1220;color:#e8edf7;font:15px system-ui,sans-serif}
main{width:min(420px,calc(100% - 32px));padding:32px;border:1px solid #26344b;border-radius:18px;background:#121d2e;box-shadow:0 24px 80px #0006}
h1{margin:0 0 8px;font-size:27px}p{color:#9eacc1;line-height:1.55}label{display:block;margin:18px 0 7px;color:#cbd5e1}
input{width:100%;padding:13px;border:1px solid #35445c;border-radius:9px;background:#0b1423;color:#fff;font:inherit}
button{width:100%;margin-top:22px;padding:13px;border:0;border-radius:9px;background:#3478f6;color:white;font-weight:700;font:inherit;cursor:pointer}
#message{min-height:24px;color:#ffb4a9;font-size:13px}.small{font-size:12px}
</style></head><body><main><h1>KITT</h1><p>Secure operator sign-in. Your MT5 terminal continues using its separate signed bridge connection.</p>
<form id="login"><label for="username">Username</label><input id="username" name="username" autocomplete="username" required>
<label for="password">Password</label><input id="password" name="password" type="password" autocomplete="current-password" required>
<button id="submit" type="submit">Sign in</button><p id="message" role="status"></p>
<p class="small">Dashboard access requires server-side credentials and a session signing secret. Do not use your broker password here.</p></form></main>
<script>
document.getElementById("login").addEventListener("submit",async event=>{
 event.preventDefault();const button=document.getElementById("submit"),message=document.getElementById("message");
 button.disabled=true;message.textContent="Authenticating…";
 try{const response=await fetch("/auth/login",{method:"POST",headers:{"Content-Type":"application/json","Accept":"application/json"},body:JSON.stringify({username:document.getElementById("username").value,password:document.getElementById("password").value})});
 const result=await response.json();if(!response.ok)throw new Error(result.detail||"Sign-in failed.");
 location.replace("/dashboard/v2");
 }catch(error){message.textContent=error.message;}finally{button.disabled=false;document.getElementById("password").value="";}
});
</script></body></html>""")


@app.post("/auth/login")
async def dashboard_login(request: Request):
    if not dashboard_auth_configured():
        return JSONResponse(
            {"detail": "Dashboard authentication is not configured. Set DASHBOARD_USERNAME, a DASHBOARD_PASSWORD of at least 14 characters, and a DASHBOARD_SESSION_SECRET of at least 32 characters in the server environment."},
            status_code=503,
        )
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"detail": "Invalid sign-in request."}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"detail": "Invalid sign-in request."}, status_code=400)
    username = str(payload.get("username", ""))[:256]
    password = str(payload.get("password", ""))[:1024]
    client_ip = request.client.host if request.client else "unknown"
    try:
        loopback_client = ipaddress.ip_address(client_ip).is_loopback
    except ValueError:
        loopback_client = client_ip == "testclient"
    if request.url.scheme != "https" and not loopback_client:
        return JSONResponse(
            {"detail": "Remote dashboard sign-in requires HTTPS. Configure a trusted TLS reverse proxy."},
            status_code=400,
        )
    if not authenticate_dashboard_user(username, password, client_ip):
        return JSONResponse({"detail": "Invalid credentials or sign-in temporarily limited."}, status_code=401)
    token, csrf_token, ttl = create_dashboard_session()
    response = JSONResponse({"status": "authenticated", "expires_in": ttl})
    response.set_cookie(
        SESSION_COOKIE_NAME, token, max_age=ttl, httponly=True,
        secure=request.url.scheme == "https", samesite="strict", path="/",
    )
    return response


@app.get("/auth/session")
def dashboard_session(request: Request):
    session = read_dashboard_session(request.cookies.get(SESSION_COOKIE_NAME))
    if session is None:
        return JSONResponse({"authenticated": False}, status_code=200)
    return {"authenticated": True, "csrf_token": session["csrf"]}


@app.post("/auth/logout")
def dashboard_logout(request: Request):
    response = JSONResponse({"status": "logged_out"})
    response.delete_cookie(
        SESSION_COOKIE_NAME, path="/", httponly=True,
        secure=request.url.scheme == "https", samesite="strict",
    )
    return response



STATIC_DIR = Path(__file__).parent / "static"
app.mount(
    "/static",
    StaticFiles(directory=STATIC_DIR),
    name="static",
)


app.include_router(router)
app.include_router(dashboard_router)
app.include_router(setup_router)
app.include_router(demo_router)
app.include_router(control_router)
app.include_router(research_router)
app.include_router(feed_router)
app.include_router(orchestrator_router)
app.include_router(runtime_router)
app.include_router(scheduler_router)
app.include_router(activity_router)
app.include_router(live_router)
app.include_router(research_job_router)
app.include_router(quick_router)


@app.get("/status")
def status():
    return {
        "system": "KITT",
        "status": "online",
        "version": settings.VERSION,
        "mode": "paper_only",
    }


@app.get("/dashboard")
def dashboard():
    dashboard_file = (
        Path(__file__).parent
        / "static"
        / "index.html"
    )

    return FileResponse(dashboard_file)


@app.get("/dashboard/v2")
def dashboard_v2():
    dashboard_file = (
        Path(__file__).parent
        / "static"
        / "v2"
        / "index.html"
    )

    return FileResponse(dashboard_file)

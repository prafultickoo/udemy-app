"""Courses app: ask questions across Praful's Udemy courses. Served at apps.prafultickoo.com/courses."""
import hmac
import json
import os
import threading
import time
import urllib.parse
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, SignatureExpired, TimestampSigner
from pydantic import BaseModel

from . import db, ingest, llm, qa

STATIC = Path(__file__).parent / "static"
BASE = os.environ.get("BASE_PATH", "").rstrip("/")  # public prefix, e.g. "/courses"
COOKIE = "courses_session"
SESSION_DAYS = 30
OPEN_PATHS = ("/health", "/login", "/static/")
LOGIN_REQUIRED = os.environ.get("LOGIN_REQUIRED", "true").lower() != "false"


@asynccontextmanager
async def lifespan(_app):
    db.init()
    yield
    db.close()


app = FastAPI(title="Courses", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


# ---------- login ----------
def _signer() -> TimestampSigner:
    return TimestampSigner(os.environ["SESSION_SECRET"], salt="courses-login")


def _logged_in(request: Request) -> bool:
    token = request.cookies.get(COOKIE)
    if not token:
        return False
    try:
        _signer().unsign(token, max_age=SESSION_DAYS * 86400)
        return True
    except (BadSignature, SignatureExpired):
        return False


_failures: list[float] = []


@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    if not LOGIN_REQUIRED or path.startswith(OPEN_PATHS) or _logged_in(request):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"error": "Please log in again."}, status_code=401)
    return RedirectResponse(f"{BASE}/login", status_code=303)


def _page(name: str, **values) -> HTMLResponse:
    text = (STATIC / name).read_text()
    for k, v in {"BASE": BASE, "LOGOUT_DISPLAY": "block" if LOGIN_REQUIRED else "none", **values}.items():
        text = text.replace("{{" + k + "}}", v)
    return HTMLResponse(text, headers={"Cache-Control": "no-store"})


@app.get("/login")
def login_page(error: str = ""):
    if not LOGIN_REQUIRED:
        return RedirectResponse(f"{BASE}/", status_code=303)
    msg = {"wrong": "That password isn't right.", "locked": "Too many tries. Wait 15 minutes."}.get(error, "")
    return _page("login.html", ERROR=msg)


@app.post("/login")
async def login(request: Request):
    now = time.time()
    _failures[:] = [t for t in _failures if now - t < 900]
    if len(_failures) >= 10:
        return RedirectResponse(f"{BASE}/login?error=locked", status_code=303)
    form = await request.form()
    if not hmac.compare_digest(str(form.get("password", "")).encode(), os.environ.get("APP_PASSWORD", "").encode()) \
            or not os.environ.get("APP_PASSWORD"):
        _failures.append(now)
        return RedirectResponse(f"{BASE}/login?error=wrong", status_code=303)
    resp = RedirectResponse(f"{BASE}/", status_code=303)
    resp.set_cookie(COOKIE, _signer().sign(b"praful").decode(), max_age=SESSION_DAYS * 86400,
                    path=BASE or "/", httponly=True, secure=True, samesite="lax")
    return resp


@app.post("/logout")
def logout():
    resp = RedirectResponse(f"{BASE}/login", status_code=303)
    resp.delete_cookie(COOKIE, path=BASE or "/")
    return resp


# ---------- pages ----------
@app.get("/")
def home():
    return _page("index.html")


@app.get("/settings")
def settings_page():
    return _page("settings.html")


@app.get("/health")
def health():
    status = {"db": "ok", "litellm": "ok"}
    try:
        with db.conn() as c:
            c.execute("SELECT 1")
    except Exception:
        status["db"] = "down"
    try:
        status["litellm"] = "ok" if llm.ping() else "down"
    except Exception:
        status["litellm"] = "down"
    ok = status["db"] == "ok"
    return JSONResponse({"status": "ok" if ok else "degraded", **status}, status_code=200 if ok else 503)


# ---------- asking ----------
class AskBody(BaseModel):
    question: str
    mode: str = "courses"
    history: list[dict] = []


@app.post("/api/ask")
def ask(body: AskBody):
    q = body.question.strip()
    if not q:
        raise HTTPException(400, "Type a question first.")
    if body.mode not in ("courses", "web", "both"):
        raise HTTPException(400, "Unknown answer mode.")
    model = db.get_settings()["answer_model"]
    try:
        return qa.ask(q[:2000], body.mode, body.history, model if model in llm.ANSWER_MODELS else "pt-everyday")
    except llm.BudgetError as e:
        return JSONResponse({"error": str(e)}, status_code=402)
    except httpx.HTTPError:
        return JSONResponse({"error": "The AI service didn't respond properly. Try again in a minute."}, status_code=503)


@app.get("/api/budget")
def budget():
    return llm.budget()


# ---------- courses & settings ----------
@app.get("/api/courses")
def list_courses():
    with db.conn() as c:
        return c.execute(
            "SELECT co.id, co.title, co.url, co.image, co.enabled, co.imported_at, "
            "  (SELECT count(*) FROM lectures l WHERE l.course_id = co.id) AS lectures, "
            "  (SELECT count(*) FROM chunks ch WHERE ch.course_id = co.id) AS passages "
            "FROM courses co ORDER BY lower(co.title)").fetchall()


class Toggle(BaseModel):
    enabled: bool


@app.post("/api/courses/all")
def toggle_all(body: Toggle):
    with db.conn() as c:
        c.execute("UPDATE courses SET enabled = %s", (body.enabled,))
    return {"ok": True}


@app.post("/api/courses/{course_id}")
def toggle_course(course_id: int, body: Toggle):
    with db.conn() as c:
        if c.execute("UPDATE courses SET enabled = %s WHERE id = %s", (body.enabled, course_id)).rowcount == 0:
            raise HTTPException(404, "Course not found.")
    return {"ok": True}


@app.delete("/api/courses/{course_id}")
def delete_course(course_id: int):
    with db.conn() as c:
        c.execute("DELETE FROM courses WHERE id = %s", (course_id,))
    return {"ok": True}


@app.get("/api/settings")
def get_settings():
    return {**db.get_settings(), "models": llm.ANSWER_MODELS}


class SettingsBody(BaseModel):
    default_mode: str | None = None
    answer_model: str | None = None


@app.post("/api/settings")
def save_settings(body: SettingsBody):
    values = {}
    if body.default_mode is not None:
        if body.default_mode not in ("courses", "web", "both"):
            raise HTTPException(400, "Unknown answer mode.")
        values["default_mode"] = body.default_mode
    if body.answer_model is not None:
        if body.answer_model not in llm.ANSWER_MODELS:
            raise HTTPException(400, "Unknown model.")
        values["answer_model"] = body.answer_model
    db.save_settings(values)
    return db.get_settings()


# ---------- importing ----------
JOBS: dict[str, dict] = {}


def _run_import(job_id: str, courses: list[dict]):
    job = JOBS[job_id]
    try:
        for i, course in enumerate(courses, 1):
            job["message"] = f"Course {i} of {len(courses)}: {course['title']}"
            job["results"].append(ingest.import_course(course, lambda m: job.update(message=m)))
            job["done"] = i
        job["status"] = "done"
        job["message"] = f"Imported {len(courses)} course(s)."
    except llm.BudgetError as e:
        job.update(status="failed", message=str(e))
    except Exception as e:  # shown to Praful in Settings
        job.update(status="failed", message=f"Import stopped: {type(e).__name__}: {str(e)[:200]}")


@app.post("/api/import")
async def import_files(files: list[UploadFile] = File(...)):
    courses = []
    for f in files:
        try:
            courses += ingest.validate(json.loads(await f.read()))
        except (ValueError, json.JSONDecodeError) as e:
            raise HTTPException(400, f"{f.filename}: {e}")
    if not courses:
        raise HTTPException(400, "No courses found in the file(s).")
    if any(j["status"] == "running" for j in JOBS.values()):
        raise HTTPException(409, "An import is already running. Wait for it to finish, then try again.")
    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {"status": "running", "done": 0, "total": len(courses), "message": "Starting…", "results": []}
    threading.Thread(target=_run_import, args=(job_id, courses), daemon=True).start()
    return {"job": job_id, "total": len(courses)}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    if job_id not in JOBS:
        raise HTTPException(404, "Unknown import.")
    return JOBS[job_id]


@app.get("/api/bookmarklet", response_class=PlainTextResponse)
def bookmarklet():
    """The exporter as a javascript: link, with already-imported course ids baked in so they can be skipped."""
    with db.conn() as c:
        have = [r["id"] for r in c.execute("SELECT id FROM courses").fetchall()]
    code = (STATIC / "exporter.js").read_text().replace("__HAVE__", json.dumps(have))
    return "javascript:" + urllib.parse.quote(code, safe="")

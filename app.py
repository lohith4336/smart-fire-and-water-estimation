import math
import json
import time
import os
import re
import secrets
import sqlite3
import tempfile
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore
from urllib.request import Request, urlopen
from uuid import UUID, uuid4
from xml.sax.saxutils import escape

import bcrypt
import click
from flask import (
    Flask, Response, abort, g, jsonify, redirect, request, send_file, send_from_directory,
)
from flask_jwt_extended import (
    JWTManager, create_access_token, get_jwt, get_jwt_identity, jwt_required,
    set_access_cookies, unset_jwt_cookies, verify_jwt_in_request,
)
from flask_jwt_extended.exceptions import JWTExtendedException
from jwt.exceptions import PyJWTError
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from resources import normalize_plan, totals

from fire_analysis import (
    MAX_IMAGE_BYTES, MAX_VIDEO_BYTES, VIDEO_FORMATS, InvalidMedia,
    inspect_image, inspect_video,
)

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT / "data")).resolve()
DB_PATH = DATA_DIR / "database.db"
UPLOAD_DIR = DATA_DIR / "uploads"
LEGACY_UPLOAD_DIR = Path(
    os.environ.get("LEGACY_UPLOAD_DIR", ROOT / "static" / "uploads")
).resolve()
DEPLOYED = os.environ.get("RENDER") == "true" or os.environ.get("APP_ENV") == "production"
STATUSES = ("Pending", "Dispatched", "Resolved")
PRIORITIES = ("Unreviewed", "Low", "Moderate", "High")
INDIA = timezone(timedelta(hours=5, minutes=30))
LEGACY_NAME = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}_(?:img|vid)\.(?:jpg|png|webp|gif|mp4|webm|mov|avi)")
PRIVATE_NAME = re.compile(r"[0-9a-f]{32}\.(?:jpg|mp4|webm|mov|avi)")
REPORT_FIELDS = (
    "id", "citizen_lat", "citizen_lng", "address_hint", "submitted_at",
    "status", "notes", "citizen_name", "citizen_phone", "priority", "incident_id",
    "assessed_size", "growth", "crew_required", "crew_assigned", "practice",
)
INCIDENT_RADIUS_KM = 0.075
INCIDENT_WINDOW = timedelta(hours=2)

if DATA_DIR == ROOT or DATA_DIR.is_relative_to(ROOT / "static"):
    raise RuntimeError("DATA_DIR must be a separate directory outside static.")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)


def signing_key():
    configured = os.environ.get("JWT_SECRET_KEY")
    if configured and len(configured.encode()) >= 32:
        return configured
    if configured is not None or (DEPLOYED and os.environ.get("RENDER") != "true"):
        raise RuntimeError("Set JWT_SECRET_KEY to a random value of at least 32 bytes.")
    key_file = DATA_DIR / ".jwt-secret"
    if key_file.exists():
        return key_file.read_text()
    # A directly connected Render service might not have Blueprint variables.
    # Generate a private key shared by workers, never a public fallback secret.
    with tempfile.NamedTemporaryFile(dir=DATA_DIR, mode="w", delete=False) as file:
        file.write(secrets.token_hex(32))
        temp_key = Path(file.name)
    try:
        try:
            os.link(temp_key, key_file)
        except FileExistsError:
            pass
        except OSError:
            if not key_file.exists():
                temp_key.replace(key_file)
        return key_file.read_text()
    finally:
        temp_key.unlink(missing_ok=True)


app = Flask(__name__, static_folder=None)
app.config.update(
    JWT_SECRET_KEY=signing_key(),
    JWT_ACCESS_TOKEN_EXPIRES=timedelta(hours=8),
    JWT_TOKEN_LOCATION=["cookies"],
    JWT_COOKIE_SECURE=DEPLOYED,
    JWT_COOKIE_SAMESITE="Lax",
    JWT_ACCESS_COOKIE_PATH="/",
    MAX_CONTENT_LENGTH=42 * 1024 * 1024,
    MAX_FORM_MEMORY_SIZE=256 * 1024,
    MAX_FORM_PARTS=20,
)
if os.environ.get("TRUST_PROXY", "1" if os.environ.get("RENDER") == "true" else "0") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

jwt = JWTManager(app)
limiter = Limiter(get_remote_address, app=app, storage_uri="memory://")
media_slot = BoundedSemaphore(1)
event_slots = BoundedSemaphore(10)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def connect_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect_db()
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db():
    conn = connect_db()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS fire_offices (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, address TEXT,
                    lat REAL NOT NULL, lng REAL NOT NULL, contact TEXT,
                    password TEXT NOT NULL, created TEXT NOT NULL,
                    verified INTEGER NOT NULL DEFAULT 0,
                    session_version INTEGER NOT NULL DEFAULT 0
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS reports (
                    id TEXT PRIMARY KEY,
                    office_id TEXT NOT NULL REFERENCES fire_offices(id),
                    citizen_lat REAL NOT NULL, citizen_lng REAL NOT NULL,
                    address_hint TEXT, image_path TEXT, video_path TEXT,
                    submitted_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Pending',
                    notes TEXT, citizen_name TEXT, citizen_phone TEXT,
                    priority TEXT NOT NULL DEFAULT 'Unreviewed', client_request_id TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS report_status_history (
                    id TEXT PRIMARY KEY,
                    report_id TEXT NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
                    status TEXT NOT NULL, changed_at TEXT NOT NULL, note TEXT
                )
            """)
            migrations = {
                "fire_offices": {
                    "verified": "INTEGER NOT NULL DEFAULT 0",
                    "session_version": "INTEGER NOT NULL DEFAULT 0",
                    "report_version": "INTEGER NOT NULL DEFAULT 0",
                    "practice_only": "INTEGER NOT NULL DEFAULT 0",
                },
                "reports": {
                    "image_path": "TEXT", "video_path": "TEXT", "notes": "TEXT",
                    "citizen_name": "TEXT", "citizen_phone": "TEXT",
                    "priority": "TEXT NOT NULL DEFAULT 'Unreviewed'",
                    "client_request_id": "TEXT",
                    "incident_id": "TEXT",
                    "analysis": "TEXT",
                    "assessed_size": "TEXT",
                    "growth": "TEXT",
                    "crew_required": "INTEGER",
                    "crew_assigned": "INTEGER",
                    "resource_plan": "TEXT",
                    "practice": "INTEGER NOT NULL DEFAULT 0",
                },
            }
            for table, columns in migrations.items():
                existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
                for column, definition in columns.items():
                    if column not in existing:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS reports_request ON reports(client_request_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS reports_office_time ON reports(office_id, submitted_at, id)")
            conn.execute("CREATE INDEX IF NOT EXISTS report_history ON report_status_history(report_id, changed_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS folder_lookup ON reports(office_id, incident_id, submitted_at)")
            conn.execute("UPDATE reports SET incident_id=id WHERE incident_id IS NULL")
            # Increment inside the write transaction. Rollbacks don't wake viewers.
            for operation, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
                conn.execute(f"""
                    CREATE TRIGGER IF NOT EXISTS changed_{operation} AFTER {operation} ON reports
                    BEGIN
                        UPDATE fire_offices SET report_version=report_version+1 WHERE id={row}.office_id;
                    END
                """)
    finally:
        conn.close()


init_db()


@app.after_request
def response_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https://tile.openstreetmap.org; "
        "media-src 'self' blob:; connect-src 'self' https://api.open-meteo.com; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    if request.path.startswith("/api/") or request.path == "/dashboard":
        response.headers["Cache-Control"] = "private, no-store"
    return response


@app.errorhandler(HTTPException)
def http_error(error):
    return jsonify(error=error.description), error.code


@app.errorhandler(500)
def internal_error(_):
    return jsonify(error="An unexpected server error occurred."), 500


@app.errorhandler(InvalidMedia)
def media_error(error):
    return jsonify(error=str(error)), 422


@jwt.unauthorized_loader
@jwt.invalid_token_loader
def session_error(_):
    return jsonify(error="Sign in again to continue."), 401


@jwt.expired_token_loader
def expired_session(_, __):
    return session_error(None)


@jwt.token_in_blocklist_loader
def revoked_session(_, payload):
    office = get_db().execute(
        "SELECT verified, practice_only, session_version FROM fire_offices WHERE id=?", (payload["sub"],)
    ).fetchone()
    return (not office or not (office["verified"] or office["practice_only"])
            or payload.get("version") != office["session_version"])


@jwt.revoked_token_loader
def revoked_response(_, __):
    return session_error(None)


def json_body():
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400, "Send a JSON object.")
    return data


def clean_text(data, key, max_length, min_length=0):
    value = data.get(key, "")
    if not isinstance(value, str):
        abort(400, f"{key.replace('_', ' ').capitalize()} must be text.")
    value = value.strip()
    if not min_length <= len(value) <= max_length or "\x00" in value:
        abort(400, f"{key.replace('_', ' ').capitalize()} must be {min_length} to {max_length} characters.")
    return value


def coordinates(data):
    lat, lng = data.get("lat"), data.get("lng")
    try:
        if isinstance(lat, bool) or isinstance(lng, bool):
            raise ValueError
        lat, lng = float(lat), float(lng)
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        abort(400, "Enter valid latitude and longitude.")
    return lat, lng


def phone(data, key):
    value = clean_text(data, key, 24)
    if value and (not re.fullmatch(r"[+0-9 ()-]+", value) or not 7 <= sum(c.isdigit() for c in value) <= 15):
        abort(400, "Enter a valid phone number or leave it blank.")
    return value


def password_bytes(value, minimum=1):
    if not isinstance(value, str) or not minimum <= len(value) or "\x00" in value:
        return None
    encoded = value.encode("utf-8")
    return encoded if len(encoded) <= 72 else None


def public_office(row):
    return {key: row[key] for key in ("id", "name", "address", "lat", "lng", "contact")}


def haversine(lat1, lng1, lat2, lng2):
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    half_lat = math.radians(lat2 - lat1) / 2
    half_lng = math.radians(lng2 - lng1) / 2
    a = math.sin(half_lat)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(half_lng)**2
    return 6371 * 2 * math.asin(math.sqrt(min(1, max(0, a))))


def nearest_office(lat, lng):
    offices = get_db().execute("""
        SELECT id, name, address, lat, lng, contact FROM fire_offices
        WHERE verified=1 AND lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180
        ORDER BY id
    """).fetchall()
    return min(offices, key=lambda row: haversine(lat, lng, row["lat"], row["lng"]), default=None)


def nearby_incident(conn, office_id, lat, lng, created, practice=False):
    """Compare with the first pin so successive reports cannot drift down a street."""
    cutoff = (datetime.fromisoformat(created) - INCIDENT_WINDOW).isoformat(timespec="microseconds")
    anchors = conn.execute("""
        SELECT r.* FROM reports r
        WHERE r.office_id=? AND r.practice=? AND r.submitted_at>=? AND r.submitted_at<=?
          AND r.id=(SELECT a.id FROM reports a
                    WHERE a.office_id=r.office_id AND a.incident_id=r.incident_id
                    ORDER BY a.submitted_at, a.id LIMIT 1)
          AND EXISTS (SELECT 1 FROM reports s WHERE s.office_id=r.office_id
                      AND s.incident_id=r.incident_id AND s.status!='Resolved')
        ORDER BY r.submitted_at DESC
    """, (office_id, practice, cutoff, created))
    best, radius = None, INCIDENT_RADIUS_KM
    for row in anchors:
        if not isinstance(row['citizen_lat'], (int, float)) or not isinstance(row['citizen_lng'], (int, float)):
            continue
        distance = haversine(lat, lng, row['citizen_lat'], row['citizen_lng'])
        if distance <= radius:
            best, radius = row, distance
    return best


@app.get("/")
@app.get("/login")
@app.get("/register")
def page():
    name = request.path.removeprefix("/") or "index"
    return send_from_directory(ROOT / "static", f"{name}.html")


@app.get("/index.html")
@app.get("/login.html")
@app.get("/register.html")
@app.get("/dashboard.html")
def html_redirect():
    target = "/" if request.path == "/index.html" else request.path.removesuffix(".html")
    return redirect(target)


@app.get("/favicon.ico")
def favicon():
    return send_from_directory(ROOT / "static" / "icons", "icon-192.png")


@app.get("/dashboard")
def dashboard_page():
    try:
        verify_jwt_in_request()
    except (JWTExtendedException, PyJWTError):
        return redirect("/login")
    return send_from_directory(ROOT / "static", "dashboard.html")


@app.get("/manifest.json")
def web_manifest():
    return static_assets("manifest.json")


@app.get("/<any(css,js,vendor,icons):folder>/<path:name>")
@app.get("/static/<path:name>")
def static_assets(name, folder=None):
    # Pages use sibling paths so the same files work in a nested Live Server preview.
    if folder:
        name = f"{folder}/{name}"
    allowed = name == "manifest.json" or name.startswith(("css/", "js/", "vendor/", "icons/"))
    if allowed and ".." not in Path(name).parts:
        mime = "font/woff2" if name.endswith(".woff2") else None
        return send_from_directory(ROOT / "static", name, mimetype=mime)
    abort(404)


@app.get("/api/health")
def health():
    get_db().execute("SELECT id FROM reports LIMIT 1").fetchone()
    return jsonify(status="ok", server="FireSense", version=os.getenv("RENDER_GIT_COMMIT", "local")[:12])


@app.post("/api/auth/register")
@limiter.limit("8 per hour")
def register():
    data = json_body()
    name = clean_text(data, "name", 100, 3)
    address = clean_text(data, "address", 250)
    contact = phone(data, "contact")
    lat, lng = coordinates(data)
    password = password_bytes(data.get("password"), minimum=12)
    if password is None:
        abort(400, "Use a password of at least 12 characters and at most 72 UTF-8 bytes.")
    password_hash = bcrypt.hashpw(password, bcrypt.gensalt()).decode()
    office_id = str(uuid4())
    conn = get_db()
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT id FROM fire_offices WHERE name COLLATE NOCASE=?", (name,)).fetchone():
            abort(409, "A station with that name already exists.")
        conn.execute("""
            INSERT INTO fire_offices (id, name, address, lat, lng, contact, password, created, verified, practice_only)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (office_id, name, address, lat, lng, contact, password_hash, utc_now(), not DEPLOYED, DEPLOYED))
    return jsonify(id=office_id, message="Station registered.", practice_only=DEPLOYED), 201


@app.post("/api/auth/login")
@limiter.limit("15 per 10 minutes")
def login():
    data = json_body()
    name = clean_text(data, "name", 100, 1)
    password = password_bytes(data.get("password"))
    office = get_db().execute("""
        SELECT * FROM fire_offices WHERE name COLLATE NOCASE=? ORDER BY verified DESC LIMIT 1
    """, (name,)).fetchone()
    if password is None or not office:
        abort(401, "Invalid station name or password.")
    try:
        valid = bcrypt.checkpw(password, office["password"].encode())
    except ValueError:
        valid = False
    if not valid or not (office["verified"] or office["practice_only"]):
        abort(401, "Invalid credentials or station approval is pending.")
    response = jsonify(office=public_office(office))
    token = create_access_token(identity=office["id"], additional_claims={"version": office["session_version"]})
    set_access_cookies(response, token)
    return response


@app.get("/api/auth/me")
@jwt_required()
def current_station():
    row = get_db().execute("SELECT * FROM fire_offices WHERE id=?", (get_jwt_identity(),)).fetchone()
    return jsonify(**public_office(row), practice_only=bool(row["practice_only"]),
                   route_comparison=bool(os.environ.get("GOOGLE_ROUTES_API_KEY")))


@app.post("/api/auth/logout")
@jwt_required()
def logout():
    response = jsonify(message="Signed out.")
    unset_jwt_cookies(response)
    return response


@app.get("/api/offices")
def offices():
    return jsonify([public_office(row) for row in get_db().execute(
        "SELECT * FROM fire_offices WHERE verified=1 ORDER BY name COLLATE NOCASE"
    )])


@app.get("/api/offices/nearest")
def nearest():
    lat, lng = coordinates(request.args)
    office = nearest_office(lat, lng)
    if not office:
        abort(404, "No station is registered yet.")
    return jsonify(**public_office(office), distance_km=round(haversine(lat, lng, office["lat"], office["lng"]), 2))


def stage_upload(storage, kind, *, review=False):
    if not media_slot.acquire(timeout=8):
        abort(503, "The attachment checker is busy. Try again in a moment.")
    try:
        path, info = validate_upload(storage, kind)
        if review:
            try:
                from vision.inference import analyze
                info["analysis"] = analyze(path, kind)
            except Exception:
                # An unavailable or incompatible model must never discard a report.
                app.logger.exception("Attachment review unavailable")
        return path, info
    finally:
        media_slot.release()


def validate_upload(storage, kind):
    extension = Path(storage.filename).suffix.lower() if kind == "video" else ".jpg"
    if kind == "video" and extension not in VIDEO_FORMATS:
        raise InvalidMedia("Use an MP4, WebM, MOV, or AVI video.")
    limit = MAX_VIDEO_BYTES if kind == "video" else MAX_IMAGE_BYTES
    temporary = None
    normalized = None
    try:
        with tempfile.NamedTemporaryFile(dir=UPLOAD_DIR, suffix=extension, delete=False) as file:
            temporary = Path(file.name)
            remaining = limit
            while chunk := storage.stream.read(256 * 1024):
                remaining -= len(chunk)
                if remaining < 0:
                    abort(413, f"The {kind} exceeds the {limit // (1024 * 1024)} MB limit.")
                file.write(chunk)
        if kind == "video":
            info = inspect_video(temporary, extension)
        else:
            with tempfile.NamedTemporaryFile(dir=UPLOAD_DIR, suffix=".jpg", delete=False) as file:
                normalized = Path(file.name)
            info = inspect_image(temporary, normalized)
            temporary.unlink()
            temporary, normalized = normalized, None
        return temporary, info
    except Exception:
        for path in (temporary, normalized):
            if path is not None:
                path.unlink(missing_ok=True)
        raise


def uploaded_file():
    files = [
        (kind, file) for kind in ("image", "video")
        for file in request.files.getlist(kind) if file.filename
    ]
    if len(files) > 1:
        abort(400, "Attach one photo or video per report.")
    return files[0] if files else (None, None)


@app.post("/api/analyze-media")
@limiter.limit("30 per hour")
def check_attachment():
    kind, file = uploaded_file()
    if file is None:
        abort(400, "Choose a photo or video.")
    path, info = stage_upload(file, kind)
    path.unlink()
    return jsonify(info)


def submission_key():
    value = request.form.get("client_request_id")
    if value is None:
        return None
    try:
        key = UUID(value)
        if key.version == 4:
            return str(key)
    except ValueError:
        pass
    abort(400, "Invalid submission ID. Reload the page and try again.")


def saved_receipt(conn, key, practice_station):
    if key is None:
        return None
    row = conn.execute("""
        SELECT r.id, o.name, r.citizen_lat, r.citizen_lng, o.lat, o.lng
        FROM reports r JOIN fire_offices o ON o.id=r.office_id
        WHERE r.client_request_id=?
          AND r.practice=? AND (? IS NULL OR r.office_id=?)
    """, (key, bool(practice_station), practice_station, practice_station)).fetchone()
    if not row and conn.execute("SELECT 1 FROM reports WHERE client_request_id=?", (key,)).fetchone():
        abort(409, "This request ID belongs to a different submission.")
    return row


def receipt(report_id, name, lat, lng, station_lat, station_lng):
    return jsonify(
        report_id=report_id, office_name=name,
        distance_km=round(haversine(lat, lng, station_lat, station_lng), 2),
        message="Report added to the station dashboard.",
    )


@app.post("/api/reports")
@limiter.limit("20 per hour")
def submit_report():
    return receive_report()


@app.post("/api/practice-reports")
@jwt_required()
@limiter.limit("20 per hour")
def practice_report():
    return receive_report(get_jwt_identity())


def receive_report(practice_station=None):
    lat, lng = coordinates(request.form)
    name = clean_text(request.form, "citizen_name", 100)
    contact = phone(request.form, "citizen_phone")
    address_hint = clean_text(request.form, "address", 300)
    key = submission_key()
    conn = get_db()
    if practice_station:
        station = conn.execute("SELECT * FROM fire_offices WHERE id=? AND practice_only=1",
                               (practice_station,)).fetchone()
        if not station:
            abort(403, "Practice is available only to a private practice station.")
    existing = saved_receipt(conn, key, practice_station)
    if existing:
        return receipt(*tuple(existing)), 200
    kind, file = uploaded_file()
    temporary, info = stage_upload(file, kind, review=True) if file else (None, {})
    report_id = str(uuid4())
    saved = None
    committed = False
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = saved_receipt(conn, key, practice_station)
            if existing:
                return receipt(*tuple(existing)), 200
            if practice_station:
                station = conn.execute("SELECT * FROM fire_offices WHERE id=? AND practice_only=1",
                                       (practice_station,)).fetchone()
            else:
                station = nearest_office(lat, lng)
            if not station:
                abort(404, "No approved station can receive this report.")
            if temporary:
                saved = UPLOAD_DIR / (uuid4().hex + temporary.suffix)
                temporary.replace(saved)
            created = utc_now()
            anchor = nearby_incident(conn, station["id"], lat, lng, created, bool(practice_station))
            incident_id = anchor["incident_id"] if anchor else report_id
            review = tuple(anchor[key] if anchor else None for key in
                           ("assessed_size", "growth", "crew_required", "crew_assigned", "resource_plan"))
            analysis = json.dumps(info["analysis"]) if info.get("analysis") else None
            conn.execute("""
                INSERT INTO reports (
                    id, office_id, citizen_lat, citizen_lng, address_hint, image_path, video_path,
                    submitted_at, status, citizen_name, citizen_phone, client_request_id,
                    incident_id, analysis, practice, assessed_size, growth, crew_required, crew_assigned, resource_plan
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (report_id, station["id"], lat, lng, address_hint,
                  saved.name if kind == "image" else None,
                  saved.name if kind == "video" else None,
                  created, "Pending", name, contact, key, incident_id, analysis, bool(practice_station), *review))
            add_history(conn, report_id, "Pending", "Report submitted.", created)
        committed = True
        return receipt(report_id, station["name"], lat, lng, station["lat"], station["lng"]), 201
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
        if saved and not committed:
            saved.unlink(missing_ok=True)


def add_history(conn, report_id, status, note, at=None):
    conn.execute("""
        INSERT INTO report_status_history (id, report_id, status, changed_at, note)
        VALUES (?, ?, ?, ?, ?)
    """, (str(uuid4()), report_id, status, at or utc_now(), note))


def owned_report(report_id):
    row = get_db().execute(
        "SELECT * FROM reports WHERE id=? AND office_id=?", (str(report_id), get_jwt_identity())
    ).fetchone()
    if row is None:
        abort(404, "Report not found.")
    return row


def private_attachment(value):
    if not value:
        return None
    if PRIVATE_NAME.fullmatch(value):
        return UPLOAD_DIR / value
    name = value.removeprefix("uploads/")
    if LEGACY_NAME.fullmatch(name):
        target = UPLOAD_DIR / name
        return target if target.is_file() else LEGACY_UPLOAD_DIR / name
    return None


def report_json(row):
    data = {key: row[key] for key in REPORT_FIELDS}
    plan = normalize_plan(json.loads(row["resource_plan"] or "{}"))
    data.update(resource_plan=plan, resource_totals=totals(plan))
    data["analysis"] = json.loads(row["analysis"]) if row["analysis"] else None
    if data["status"] not in STATUSES:
        data["status"] = "Pending"
    if data["priority"] not in PRIORITIES:
        data["priority"] = "Unreviewed"
    for kind in ("image", "video"):
        path = private_attachment(row[f"{kind}_path"])
        data[f"{kind}_url"] = f"/api/reports/{row['id']}/media/{kind}" if path and path.is_file() else None
    return data


@app.get("/api/reports")
@jwt_required()
def reports():
    conditions = ["office_id=?"]
    parameters = [get_jwt_identity()]
    for name, options in (("status", STATUSES), ("priority", PRIORITIES)):
        value = request.args.get(name)
        if value and value != "All":
            if value not in options:
                abort(400, f"Invalid {name} filter.")
            conditions.append(f"{name}=?")
            parameters.append(value)
    if request.args.get("date"):
        try:
            day = date.fromisoformat(request.args["date"])
            start = datetime.combine(day, datetime.min.time(), INDIA).astimezone(timezone.utc)
            end = start + timedelta(days=1)
        except (ValueError, OverflowError):
            abort(400, "Enter a valid date.")
        conditions.extend(["submitted_at>=?", "submitted_at<?"])
        parameters.extend([start.strftime("%Y-%m-%dT%H:%M:%S"), end.strftime("%Y-%m-%dT%H:%M:%S")])
    query = "SELECT * FROM reports WHERE " + " AND ".join(conditions) + " ORDER BY submitted_at DESC, id DESC"
    return jsonify([report_json(row) for row in get_db().execute(query, parameters)])


@app.get("/api/reports/latest")
@jwt_required()
def latest_report():
    row = get_db().execute("""
        SELECT id, submitted_at FROM reports WHERE office_id=?
        ORDER BY submitted_at DESC, id DESC LIMIT 1
    """, (get_jwt_identity(),)).fetchone()
    version = get_db().execute("SELECT report_version FROM fire_offices WHERE id=?", (get_jwt_identity(),)).fetchone()
    return jsonify(report=dict(row) if row else None, version=version[0] if version else None)


@app.get("/api/reports/events")
@jwt_required()
def report_events():
    """Send only a station revision. All report data still requires a fresh authenticated request."""
    station_id = get_jwt_identity()
    version = get_jwt()["version"]
    expires = get_jwt()["exp"]

    def events():
        previous = None
        conn = connect_db()
        try:
            yield "retry: 2000\n\n"
            heartbeat = time.monotonic()
            while time.time() < expires:
                row = conn.execute("""
                    SELECT report_version FROM fire_offices
                    WHERE id=? AND session_version=? AND (verified=1 OR practice_only=1)
                """, (station_id, version)).fetchone()
                if row is None:
                    break
                if previous != row[0]:
                    previous = row[0]
                    yield f"data: {previous}\n\n"
                elif time.monotonic() - heartbeat > 12:
                    heartbeat = time.monotonic()
                    yield ": connected\n\n"
                time.sleep(0.75)
            yield "event: expired\ndata: session\n\n"
        finally:
            conn.close()

    if not event_slots.acquire(blocking=False):
        return "", 204  # The dashboard switches to revision polling.
    stream = Response(events(), mimetype="text/event-stream", headers={"X-Accel-Buffering": "no"})
    stream.call_on_close(event_slots.release)
    return stream


@app.post("/api/reports/<uuid:report_id>/directions")
@jwt_required()
@limiter.limit("30 per hour")
def compare_routes(report_id):
    report = owned_report(report_id)
    key = os.environ.get("GOOGLE_ROUTES_API_KEY")
    if not key:
        abort(503, "Route comparison is unavailable. Open Google Maps for driving directions.")
    office = get_db().execute("SELECT lat,lng FROM fire_offices WHERE id=?", (get_jwt_identity(),)).fetchone()

    def waypoint(lat, lng):
        return {"location": {"latLng": {"latitude": lat, "longitude": lng}}}

    payload = {
        "origin": waypoint(office["lat"], office["lng"]),
        "destination": waypoint(report["citizen_lat"], report["citizen_lng"]),
        "travelMode": "DRIVE", "requestedReferenceRoutes": ["SHORTER_DISTANCE"],
        "languageCode": "en-IN", "units": "METRIC",
    }
    req = Request("https://routes.googleapis.com/directions/v2:computeRoutes",
                  data=json.dumps(payload).encode(), headers={
                      "Content-Type": "application/json", "X-Goog-Api-Key": key,
                      "X-Goog-FieldMask": "routes.routeLabels,routes.distanceMeters,routes.duration,"
                                          "routes.legs.steps.navigationInstruction.instructions",
                  })
    try:
        with urlopen(req, timeout=8) as response:
            routes = json.load(response).get("routes", [])
        shortest = min((r for r in routes if isinstance(r.get("distanceMeters"), int)),
                       key=lambda r: r["distanceMeters"])
        steps = [step["navigationInstruction"]["instructions"] for leg in shortest["legs"]
                 for step in leg.get("steps", []) if step.get("navigationInstruction", {}).get("instructions")]
        return jsonify(meters=shortest["distanceMeters"], seconds=float(shortest["duration"].removesuffix("s")),
                       steps=steps, alternatives=len(routes))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        abort(502, "Google Routes did not return directions. Open Google Maps to try again.")


@app.get("/api/reports/<uuid:report_id>/media/<kind>")
@jwt_required()
def report_media(report_id, kind):
    row = owned_report(report_id)
    if kind not in ("image", "video"):
        abort(404)
    path = private_attachment(row[f"{kind}_path"])
    if not path or not path.is_file():
        abort(404, "This attachment is unavailable.")
    # Old files were saved from browser-declared types and deserve a download disposition.
    return send_file(path, conditional=True,
                     mimetype=VIDEO_FORMATS.get(path.suffix),
                     as_attachment=not PRIVATE_NAME.fullmatch(path.name))


@app.get("/api/reports/<uuid:report_id>/history")
@jwt_required()
def history(report_id):
    owned_report(report_id)
    rows = get_db().execute("""
        SELECT status, changed_at, note FROM report_status_history
        WHERE report_id=? ORDER BY changed_at, id
    """, (str(report_id),))
    return jsonify([dict(row) for row in rows])


def checked_plan(data):
    try:
        return normalize_plan(data)
    except ValueError as exc:
        abort(400, str(exc))


@app.post("/api/resources/preview")
@jwt_required()
def preview_resources():
    return jsonify(totals(checked_plan(json_body())))


@app.patch("/api/reports/<uuid:report_id>/assessment")
@jwt_required()
def save_assessment(report_id):
    data = json_body()
    size, growth = data.get('assessed_size'), data.get('growth')
    if size not in (None, 'Small', 'Medium', 'Large') or growth not in (None, 'Increasing', 'Stable', 'Decreasing'):
        abort(400, "Choose a valid station assessment.")
    counts = (data.get('crew_required'), data.get('crew_assigned'))
    if any(value is not None and (type(value) is not int or not 0 <= value <= 9999) for value in counts):
        abort(400, "Enter whole firefighter counts from 0 to 9999, or leave them blank.")
    conn = get_db()
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        report = owned_report(report_id)
        if "incident_id" in data and data["incident_id"] != report["incident_id"]:
            abort(409, "This report moved to another incident. Reload the report before saving.")
        plan = report["resource_plan"]
        if "resource_plan" in data:
            plan = json.dumps(checked_plan(data["resource_plan"]))
        conn.execute("""
            UPDATE reports SET assessed_size=?, growth=?, crew_required=?, crew_assigned=?, resource_plan=?
            WHERE office_id=? AND incident_id=?
        """, (size, growth, *counts, plan, get_jwt_identity(), report['incident_id']))
    return jsonify(message="Station assessment saved for this incident.")


@app.post("/api/reports/<uuid:report_id>/separate")
@jwt_required()
def separate_report(report_id):
    conn = get_db()
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = owned_report(report_id)
        count = conn.execute("SELECT COUNT(*) FROM reports WHERE office_id=? AND incident_id=?",
                             (get_jwt_identity(), row["incident_id"])).fetchone()[0]
        if count < 2:
            abort(409, "This report is already separate.")
        conn.execute("""
            UPDATE reports SET incident_id=?, assessed_size=NULL, growth=NULL, crew_required=NULL,
                crew_assigned=NULL, resource_plan=NULL
            WHERE id=? AND office_id=?
        """, (str(uuid4()), str(report_id), get_jwt_identity()))
    return jsonify(message="Moved to a separate incident.")


@app.patch("/api/reports/<uuid:report_id>/status")
@jwt_required()
def set_status(report_id):
    data = json_body()
    status = data.get("status")
    if status not in STATUSES:
        abort(400, "Choose a valid status.")
    note = clean_text(data, "note", 500)
    conn = get_db()
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = owned_report(report_id)
        if row["status"] != status or note:
            conn.execute("UPDATE reports SET status=? WHERE id=?", (status, str(report_id)))
            add_history(conn, str(report_id), status, note)
    return jsonify(status=status)


@app.patch("/api/reports/<uuid:report_id>/notes")
@app.patch("/api/reports/<uuid:report_id>/priority")
@jwt_required()
def update_report_field(report_id):
    data = json_body()
    field = request.path.rsplit("/", 1)[1]
    value = clean_text(data, field, 5000 if field == "notes" else 12)
    if field == "priority" and value not in PRIORITIES:
        abort(400, "Choose a valid priority.")
    conn = get_db()
    with conn:
        updated = conn.execute(
            f"UPDATE reports SET {field}=? WHERE id=? AND office_id=?",
            (value, str(report_id), get_jwt_identity()),
        )
        if not updated.rowcount:
            abort(404, "Report not found.")
    return jsonify({field: value})


def remove_attachments(rows):
    for row in rows:
        for key in ("image_path", "video_path"):
            path = private_attachment(row[key])
            if path and path.parent == UPLOAD_DIR:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    app.logger.exception("Could not remove attachment for report %s", row["id"])


@app.delete("/api/reports/<uuid:report_id>")
@jwt_required()
def delete_report(report_id):
    conn = get_db()
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        report = owned_report(report_id)
        conn.execute("DELETE FROM report_status_history WHERE report_id=?", (str(report_id),))
        conn.execute("DELETE FROM reports WHERE id=? AND office_id=?", (str(report_id), get_jwt_identity()))
    remove_attachments([report])
    return "", 204


@app.delete("/api/offices/me")
@jwt_required()
@limiter.limit("6 per hour")
def delete_station():
    password = password_bytes(json_body().get("password"))
    conn = get_db()
    office_id = get_jwt_identity()
    station = conn.execute("SELECT * FROM fire_offices WHERE id=?", (office_id,)).fetchone()
    if not station or not password or not bcrypt.checkpw(password, station["password"].encode()):
        abort(403, "The station password is incorrect.")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("SELECT session_version FROM fire_offices WHERE id=?", (office_id,)).fetchone()
        if not current or current["session_version"] != get_jwt()["version"]:
            abort(401, "Sign in again to continue.")
        rows = conn.execute("SELECT * FROM reports WHERE office_id=?", (office_id,)).fetchall()
        conn.execute("""
            DELETE FROM report_status_history WHERE report_id IN (SELECT id FROM reports WHERE office_id=?)
        """, (office_id,))
        conn.execute("DELETE FROM reports WHERE office_id=?", (office_id,))
        conn.execute("DELETE FROM fire_offices WHERE id=?", (office_id,))
    remove_attachments(rows)
    response = jsonify(message="Station and its reports were deleted.")
    unset_jwt_cookies(response)
    return response


@app.get("/api/reports/stats")
@jwt_required()
def stats():
    rows = get_db().execute(
        "SELECT status, priority, COUNT(*) AS count FROM reports WHERE office_id=? GROUP BY status, priority",
        (get_jwt_identity(),),
    )
    totals = dict.fromkeys(("total", *(label.lower() for label in (*STATUSES, *PRIORITIES))), 0)
    totals['incidents'] = get_db().execute(
        "SELECT COUNT(DISTINCT incident_id) FROM reports WHERE office_id=?", (get_jwt_identity(),)
    ).fetchone()[0]
    for row in rows:
        totals["total"] += row["count"]
        for field in ("status", "priority"):
            key = row[field].lower() if row[field] else ""
            if key in totals and key != "total":
                totals[key] += row["count"]
    return jsonify(totals)


def report_coordinates(row):
    lat, lng = row["citizen_lat"], row["citizen_lng"]
    if not isinstance(lat, (int, float)) or not isinstance(lng, (int, float)):
        return "Unavailable"
    return f"{lat:.5f}, {lng:.5f}"


@app.get("/api/reports/export-pdf")
@jwt_required()
@limiter.limit("10 per hour")
def export_pdf():
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    conn = get_db()
    office_id = get_jwt_identity()
    office = conn.execute("SELECT name FROM fire_offices WHERE id=?", (office_id,)).fetchone()
    rows = conn.execute("""
        SELECT submitted_at, citizen_lat, citizen_lng, priority, status, practice FROM reports
        WHERE office_id=? ORDER BY submitted_at DESC
    """, (office_id,)).fetchall()
    styles = getSampleStyleSheet()
    elements = [
        Paragraph("FireSense incident reports", styles["Title"]),
        Paragraph(escape(office["name"]), styles["Heading2"]),
        Paragraph(f"{len(rows)} reports | Exported {datetime.now(INDIA):%d %b %Y %H:%M} IST", styles["Normal"]),
        Spacer(1, 15),
    ]
    records = [["Submitted (UTC)", "Location", "Priority", "Status"]]
    for row in rows:
        records.append([
            row["submitted_at"][:19].replace("T", " "),
            report_coordinates(row),
            row["priority"], "Practice" if row["practice"] else row["status"],
        ])
    if not rows:
        records.append(["No reports", "", "", ""])
    table = Table(records, colWidths=[144, 136, 90, 77], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#9e330f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.whitesmoke]),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
    ]))
    buffer = BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4).build([*elements, table])
    buffer.seek(0)
    return send_file(buffer, mimetype="application/pdf", as_attachment=True,
                     download_name=f"FireSense-{datetime.now(INDIA):%Y-%m-%d}.pdf")


@app.cli.command("approve-station")
@click.argument("office_id")
@click.password_option(confirmation_prompt=True)
def approve_station(office_id, password):
    """Approve a station after identity checks or rotate a station password."""
    encoded = password_bytes(password, minimum=12)
    if encoded is None:
        raise click.ClickException("Use at least 12 characters and at most 72 UTF-8 bytes.")
    password_hash = bcrypt.hashpw(encoded, bcrypt.gensalt()).decode()
    conn = get_db()
    with conn:
        updated = conn.execute("""
            UPDATE fire_offices SET verified=1, practice_only=0, password=?, session_version=session_version+1
            WHERE id=? AND lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180
        """, (password_hash, office_id))
        if not updated.rowcount:
            raise click.ClickException("No station with that ID and valid coordinates exists.")
    click.echo("Station approved and password updated.")


@app.cli.command("list-stations")
def list_stations():
    """List station IDs and approval status for administrators."""
    for row in get_db().execute("SELECT id, name, verified FROM fire_offices ORDER BY name"):
        state = "approved" if row["verified"] else "pending approval"
        click.echo(f"{row['id']}  {row['name']!r}  {state}")


@app.cli.command("list-orphan-reports")
def list_orphan_reports():
    """List IDs of reports whose original station record is missing."""
    for row in get_db().execute("""
        SELECT r.id, r.submitted_at FROM reports r
        LEFT JOIN fire_offices o ON o.id=r.office_id WHERE o.id IS NULL
        ORDER BY r.submitted_at
    """):
        click.echo(f"{row['id']}  {row['submitted_at']}")


@app.cli.command("assign-orphan-report")
@click.argument("report_id")
@click.argument("office_id")
def assign_orphan_report(report_id, office_id):
    """Assign one orphaned report to an approved station."""
    conn = get_db()
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT id FROM fire_offices WHERE id=? AND verified=1", (office_id,)).fetchone():
            raise click.ClickException("Choose an approved station ID.")
        updated = conn.execute("""
            UPDATE reports SET office_id=? WHERE id=? AND NOT EXISTS (
                SELECT 1 FROM fire_offices WHERE id=reports.office_id
            )
        """, (office_id, report_id))
        if not updated.rowcount:
            raise click.ClickException("No report with that ID requires reassignment.")
    click.echo("Report reassigned.")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    if os.environ.get("FIRESENSE_OPEN_BROWSER") == "1" and not DEPLOYED:
        import webbrowser
        from threading import Timer

        Timer(1, webbrowser.open, args=(f"http://127.0.0.1:{port}/",)).start()
    app.run(host="0.0.0.0" if DEPLOYED else "127.0.0.1", port=port, threaded=True)

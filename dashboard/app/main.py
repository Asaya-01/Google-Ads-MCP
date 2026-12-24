"""Web service: Google sign-in, Firestore allowlist, and the page snapshots
the refresh job writes, served at /api/page/<tab>.

Sign-in: the page uses Google Identity Services; the ID token is verified
here, the email must be an active document in the Firestore collection
`dashboard_allowlist` (document ID = lower-case email), and the session is a
signed, HTTP-only cookie. The allowlist is re-checked every few minutes, so
removing someone takes effect without a redeploy.
"""

from __future__ import annotations

import json
import re
import time

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from . import secrets, settings
from .store import default_store

COOKIE = "asaya_dash"
SESSION_SECONDS = 12 * 3600
ALLOWLIST_COLLECTION = "dashboard_allowlist"
ALLOWLIST_TTL = 300

app = FastAPI(
    title="Asaya D2C dashboard", docs_url=None, redoc_url=None, openapi_url=None
)
app.add_middleware(GZipMiddleware, minimum_size=1000)
_store = None
_serializer = None
_allow_cache: dict[str, tuple[bool, float]] = {}


def store():
    global _store
    if _store is None:
        _store = default_store()
    return _store


def serializer() -> URLSafeTimedSerializer:
    global _serializer
    if _serializer is None:
        key = secrets.get_secret("dashboard-session-key")
        if not key:
            raise RuntimeError("Secret dashboard-session-key is missing")
        _serializer = URLSafeTimedSerializer(
            key, salt="asaya-dashboard-session"
        )
    return _serializer


def oauth_serializer() -> URLSafeTimedSerializer:
    """Signs the one-time sign-in state; a different salt from the session,
    so one can never stand in for the other."""
    key = secrets.get_secret("dashboard-session-key")
    if not key:
        raise RuntimeError("Secret dashboard-session-key is missing")
    return URLSafeTimedSerializer(key, salt="asaya-dashboard-oauth-state")


def dev_user() -> str | None:
    """Local development only: skips sign-in when serving from a local store."""
    if settings.env("STORE_DIR") and settings.env("DEV_USER_EMAIL"):
        return settings.env("DEV_USER_EMAIL")
    return None


def is_allowed(email: str) -> bool:
    email = email.lower()
    cached = _allow_cache.get(email)
    if cached and time.time() - cached[1] < ALLOWLIST_TTL:
        return cached[0]
    from google.cloud import firestore

    doc = (
        firestore.Client(project=settings.config()["gcp"]["project"])
        .collection(ALLOWLIST_COLLECTION)
        .document(email)
        .get()
    )
    allowed = (
        doc.exists and (doc.to_dict() or {}).get("active", True) is not False
    )
    _allow_cache[email] = (allowed, time.time())
    return allowed


def current_user(request: Request) -> str:
    dev = dev_user()
    if dev:
        return dev
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Sign in required")
    try:
        email = serializer().loads(token, max_age=SESSION_SECONDS)
    except SignatureExpired:
        raise HTTPException(401, "Session expired")
    except BadSignature:
        raise HTTPException(401, "Sign in required")
    if not is_allowed(email):
        raise HTTPException(403, "Not on the dashboard allowlist")
    return email


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if request.url.path.startswith(("/api/", "/auth/")):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/healthz")
def healthz():
    return {"ok": True}


SHELL_HEAD = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'
    "<style>:root{padding-top:env(safe-area-inset-top,0px);padding-bottom:env(safe-area-inset-bottom,0px)}"
    "body{margin:0}img{max-width:100%}[hidden]{display:none!important}</style>"
    '<link rel="icon" type="image/png" sizes="32x32" href="/icons/icon-32.png">'
    '<link rel="apple-touch-icon" href="/icons/icon-180.png">'
    '<meta name="theme-color" content="#683926"></head><body>'
)

# The browser-tab icon (Asaya's "a" on the brand brown, made from the
# brand logo). Public on purpose: browsers fetch it before sign-in.
ICONS = {
    "icon-32.png": "image/png",
    "icon-180.png": "image/png",
    "icon-512.png": "image/png",
    "favicon.ico": "image/x-icon",
}


@app.get("/favicon.ico")
def favicon():
    return icon("favicon.ico")


@app.get("/icons/{name}")
def icon(name: str):
    if name not in ICONS:
        raise HTTPException(404, "Not found")
    return Response(
        (settings.STATIC_DIR / "icons" / name).read_bytes(),
        media_type=ICONS[name],
        headers={"Cache-Control": "public, max-age=604800"},
    )


@app.get("/")
def index():
    # static/app.html is a page fragment; the same file is used for the
    # offline preview, so the document shell is added here.
    fragment = settings.app_fragment()
    return HTMLResponse(
        SHELL_HEAD + fragment + "</body></html>",
        headers={"Cache-Control": "no-cache"},
    )


def visible_tabs() -> list[dict]:
    """The enabled tabs, less any behind a feature flag that is off
    (config.json tabs[].feature, e.g. Creative)."""
    from . import features

    tabs = settings.enabled_tabs()
    if not any(t.get("feature") for t in tabs):
        return tabs
    try:
        on = features.flags(store())
    except Exception:  # no store: flagged tabs stay hidden
        on = {}
    return [t for t in tabs if not t.get("feature") or on.get(t["feature"])]


@app.get("/api/config")
def public_config():
    """What the page needs before sign-in: the OAuth client ID and tab list."""
    return {
        "brand": settings.config()["brand"],
        # which code is running (set by deploy.sh), so an old deploy is easy to spot
        "build": {k: settings.env(f"BUILD_{k.upper()}") for k in ("sha", "branch", "at")},
        "google_client_id": settings.env("GOOGLE_OAUTH_CLIENT_ID"),
        "dev_mode": bool(dev_user()),
        "tabs": [
            {"id": t["id"], "label": t["label"], "report": bool(t.get("report"))}
            for t in visible_tabs()
        ],
        "display": settings.config().get("display", {}),
        "product_map": settings.config().get("product_map", {}).get("products", []),
        "sold_in_packs": settings.config().get("product_map", {}).get("sold_in_packs", []),
        "phase_overrides": settings.config().get("phases", {}).get("overrides", {}),
        "live_flag": settings.config().get("live", {}).get("flag_spend_without_return", {}),
        "today_v2": {"amber": (settings.config().get("today_v2") or {}).get("gokwik", {}).get("amber_minutes"),
                     "red": (settings.config().get("today_v2") or {}).get("gokwik", {}).get("red_minutes")},
        "checkout": {
            k: settings.config().get("pulse", {}).get(k)
            for k in ("watch_drop", "problem_drop", "baseline_days", "min_baseline_days")
        },
    }


def _verified_email(credential: str, nonce: str | None = None) -> str:
    """The allowlisted, verified email in a Google ID token, else an error.
    With `nonce`, the token must carry it (the direct sign-in below)."""
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    client_id = settings.env("GOOGLE_OAUTH_CLIENT_ID")
    try:
        claims = id_token.verify_oauth2_token(credential or "", google_requests.Request(), client_id)
    except ValueError:
        raise HTTPException(401, "Google sign-in could not be verified")
    if nonce is not None and claims.get("nonce") != nonce:
        raise HTTPException(401, "Google sign-in could not be verified (expired or reused); please try again")
    email = (claims.get("email") or "").lower()
    if not email or not claims.get("email_verified"):
        raise HTTPException(401, "Google account email is not verified")
    if not is_allowed(email):
        raise HTTPException(403, f"{email} is not on the dashboard allowlist")
    return email


def _with_session(response: Response, email: str) -> Response:
    response.set_cookie(
        COOKIE,
        serializer().dumps(email),
        max_age=SESSION_SECONDS,
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return response


@app.post("/auth/google")
async def sign_in(request: Request):
    """Sign-in from the pop-up button (desktop browsers)."""
    body = await request.json()
    email = _verified_email(body.get("credential", ""))
    return _with_session(JSONResponse({"email": email}), email)


OAUTH_COOKIE = "asaya_oauth"
OAUTH_SECONDS = 600


def _origin(request: Request) -> str:
    """This site's address as the browser sees it (Cloud Run is https)."""
    host = request.headers.get("host") or request.url.netloc
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    return f"{proto.split(',')[0].strip()}://{host}"


@app.get("/auth/google/start")
def sign_in_start(request: Request):
    """Phones: a plain link to Google's own sign-in page (no Google script in
    the page, which iPhone browsers and in-app browsers break). Google posts
    the ID token back to /auth/google/redirect, the address already
    authorised on the OAuth client. A one-time state and nonce, signed in a
    short-lived cookie, tie the answer to this browser."""
    import secrets as pysecrets
    from urllib.parse import urlencode

    from fastapi.responses import RedirectResponse

    state_, nonce = pysecrets.token_urlsafe(24), pysecrets.token_urlsafe(24)
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": settings.env("GOOGLE_OAUTH_CLIENT_ID"),
        "redirect_uri": _origin(request) + "/auth/google/redirect",
        "response_type": "id_token",
        "response_mode": "form_post",
        "scope": "openid email",
        "state": state_,
        "nonce": nonce,
        "prompt": "select_account",
    })
    response = RedirectResponse(url, status_code=302)
    # SameSite=None: Google's answer is a cross-site POST, which drops Lax cookies
    response.set_cookie(OAUTH_COOKIE, oauth_serializer().dumps({"s": state_, "n": nonce}), max_age=OAUTH_SECONDS,
                        httponly=True, secure=True, samesite="none", path="/auth/google")
    return response


@app.post("/auth/google/redirect")
async def sign_in_redirect(request: Request):
    """Sign-in by redirect. Two senders: the direct sign-in above (an
    `id_token` with our state and nonce) and Google's redirect-mode button
    (a `credential` whose g_csrf_token must match Google's cookie)."""
    from urllib.parse import parse_qs, quote

    from fastapi.responses import RedirectResponse

    form = {k: v[0] for k, v in parse_qs((await request.body()).decode("utf-8", "replace")).items()}
    back = lambda why: RedirectResponse("/?signin_error=" + quote(why), status_code=303)  # noqa: E731
    if "id_token" in form or "error" in form:
        try:
            saved = oauth_serializer().loads(request.cookies.get(OAUTH_COOKIE, ""), max_age=OAUTH_SECONDS)
        except (BadSignature, SignatureExpired):
            saved = None
        if form.get("error"):
            response = back("Google sign-in was cancelled or refused; please try again")
        elif not saved or not form.get("state") or form.get("state") != saved.get("s"):
            response = back("Sign-in took too long or was opened in another browser; please try again")
        else:
            try:
                email = _verified_email(form.get("id_token", ""), nonce=saved.get("n"))
            except HTTPException as exc:
                response = back(str(exc.detail))
            else:
                response = _with_session(RedirectResponse("/", status_code=303), email)
        response.delete_cookie(OAUTH_COOKIE, path="/auth/google")
        return response
    token = form.get("g_csrf_token")
    if not token or token != request.cookies.get("g_csrf_token"):
        return RedirectResponse("/?signin_error=" + quote("Sign-in could not be checked; please try again"), status_code=303)
    try:
        email = _verified_email(form.get("credential", ""))
    except HTTPException as exc:
        return RedirectResponse("/?signin_error=" + quote(str(exc.detail)), status_code=303)
    return _with_session(RedirectResponse("/", status_code=303), email)


@app.post("/auth/logout")
def sign_out():
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE)
    return response


@app.get("/api/me")
def me(user: str = Depends(current_user)):
    return {"email": user}


@app.get("/api/features")
def feature_flags(user: str = Depends(current_user)):
    """The feature flags in force and whether this person is an admin."""
    from . import features

    return {"features": features.flags(store()), "admin": features.is_admin(user)}


MAX_GOKWIK_UPLOAD = 10 * 1024 * 1024


@app.post("/api/gokwik/upload")
async def gokwik_upload(request: Request, user: str = Depends(current_user)):
    """Today fixes (A6): an admin uploads GoKwik's checkout export while the
    automated load is late. Kept as its own snapshot; never mixed in."""
    from . import features, gokwik_csv

    if not features.on("today_fixes_v2", store()):
        raise HTTPException(404, "Not enabled")
    if not features.is_admin(user):
        raise HTTPException(403, "Only admins can upload the GoKwik file")
    data = await request.body()
    if not data:
        raise HTTPException(400, "Empty file")
    if len(data) > MAX_GOKWIK_UPLOAD:
        raise HTTPException(413, "File over 10 MB")
    name = (request.headers.get("x-file-name") or "gokwik.csv").strip()[:200]
    try:
        return gokwik_csv.save(store(), data, name, user)
    except gokwik_csv.UploadError as exc:
        raise HTTPException(422, str(exc))


@app.get("/api/gokwik/csv")
def gokwik_csv_day(date: str, user: str = Depends(current_user)):
    from . import features, gokwik_csv

    if not features.on("today_fixes_v2", store()):
        raise HTTPException(404, "Not enabled")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date or ""):
        raise HTTPException(400, "date must be YYYY-MM-DD")
    return gokwik_csv.summary(store(), date) or {"day": date, "none": True}


@app.get("/api/status")
def status(user: str = Depends(current_user)):
    return store().get_json("status/latest.json") or {}


_census_cache: dict = {"at": 0.0, "text": None}
CENSUS_TTL = 600


@app.get("/api/retention/census")
def retention_census(user: str = Depends(current_user)):
    """The retention census: per-customer purchase timelines, no names, emails
    or phone numbers. A few MB, so it is gzipped and cached for ten minutes."""
    now = time.time()
    if _census_cache["text"] is None or now - _census_cache["at"] > CENSUS_TTL:
        _census_cache["text"] = store().get_text("retention/census.json")
        _census_cache["at"] = now
    if _census_cache["text"] is None:
        return Response(
            content='{"error": "The retention census has not been built yet. It is rebuilt every morning."}',
            status_code=503,
            media_type="application/json",
        )
    return Response(
        content=_census_cache["text"], media_type="application/json"
    )


@app.post("/api/ask")
async def ask_claude(request: Request, user: str = Depends(current_user)):
    """Ask Claude: streams the answer as server-sent events (app/ask.py)."""
    from fastapi.responses import StreamingResponse

    from . import ask

    cfg = ask.config()
    if not cfg.get("enabled"):
        raise HTTPException(404, "Ask Claude is turned off in config.json")
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Expected JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "Expected a JSON object")
    if not ask.allow(user, cfg.get("questions_per_user_per_hour", 40)):
        raise HTTPException(
            429, "That's the hourly limit for questions. Try again later."
        )
    view = body.get("view") if isinstance(body.get("view"), dict) else None

    def events():
        try:
            for ev in ask.answer(
                body.get("question"),
                body.get("history"),
                view,
                cfg,
                store(),
                voice=bool(body.get("voice")),
                images=body.get("images"),
            ):
                yield f"data: {json.dumps(ev, default=str)}\n\n"
        except Exception as exc:  # report, never hang the browser
            print(json.dumps({"ask": "failed", "error": type(exc).__name__}))
            yield 'data: {"t": "error", "text": "Something went wrong while answering. Try again."}\n\n'

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@app.post("/api/transcribe")
async def transcribe(request: Request, user: str = Depends(current_user)):
    """Ask Claude's mic: speech to text (app/voice.py). Returns {"text"}."""
    from . import ask, voice

    vcfg = ask.config().get("voice") or {}
    if not vcfg.get("enabled", True):
        raise HTTPException(503, "Voice input is turned off in config.json")
    body = await request.body()
    if len(body) > 4_000_000:
        raise HTTPException(413, "Recordings are limited to a minute.")
    try:
        data = json.loads(body)
    except ValueError:
        raise HTTPException(400, "Expected JSON")
    if not isinstance(data, dict):
        raise HTTPException(400, "Expected a JSON object")
    if not ask.allow(f"voice:{user}", vcfg.get("per_user_per_hour", 120)):
        raise HTTPException(429, "That's the hourly limit for voice questions.")
    from starlette.concurrency import run_in_threadpool

    try:
        text = await run_in_threadpool(voice.transcribe, data.get("audio"), vcfg)
    except voice.VoiceError as exc:
        print(json.dumps({"voice": "failed", "status": exc.status}))
        raise HTTPException(exc.status, exc.text)
    return {"text": text}


@app.get("/api/region/{key}")
def region_state(key: str, user: str = Depends(current_user)):
    """One state's products by city, for the Region tab (loaded on click)."""
    import re

    if not re.fullmatch(r"[a-z]{2,6}", key):  # a state's key, or "all"
        raise HTTPException(404, "No such state")
    payload = store().get_json(f"pages/region_sku/{key}.json")
    if payload is None:
        return {"rows": [], "na": "no product detail for this state yet"}
    return payload


@app.post("/api/meta/reach")
async def meta_reach(request: Request, user: str = Depends(current_user)):
    """Unique reach and frequency for a period, for every ad in the view or a
    set of ads (a campaign, ad set, SKU or stage rollup). Reach cannot be
    added up from rows, so it is asked of Meta and cached for six hours."""
    import datetime as _dt
    import hashlib
    import re as _re

    from . import meta

    body = await request.json()
    since, until = str(body.get("since", "")), str(body.get("until", ""))
    ads = [str(a) for a in (body.get("ads") or []) if _re.fullmatch(r"\d{5,25}", str(a))][:2000]
    if not (_re.fullmatch(r"\d{4}-\d{2}-\d{2}", since) and _re.fullmatch(r"\d{4}-\d{2}-\d{2}", until)):
        raise HTTPException(400, "since and until must be dates")
    key = hashlib.sha1(f"{since}|{until}|{','.join(sorted(ads))}".encode()).hexdigest()
    st = store()
    hit = st.get_json(f"cache/meta_reach/{key}.json")
    now = _dt.datetime.now(_dt.timezone.utc)
    if hit and now - _dt.datetime.fromisoformat(hit["at"]) < _dt.timedelta(hours=6):
        return hit["value"]
    mcfg = settings.config()["meta"]
    try:
        token = secrets.get_secret(mcfg["token_secret"])
    except Exception:  # Secret Manager unreachable: n/a, never an error page
        token = None
    if not token:
        return {"reach": None, "frequency": None, "na": "the Meta token is not available to the dashboard"}
    try:
        value = meta.reach_for(token, mcfg, since, until, ads or None)
    except Exception as exc:  # shown as n/a with the reason, never zero
        return {"reach": None, "frequency": None, "na": f"Meta: {exc}"}
    st.put_json(f"cache/meta_reach/{key}.json", {"at": now.isoformat(), "value": value})
    return value


def _google_creds() -> dict | None:
    gcfg = settings.config()["google_ads"]
    try:
        creds = {
            "client_id": secrets.get_secret(gcfg["client_id_secret"]),
            "client_secret": secrets.get_secret(gcfg["client_secret_secret"]),
            "refresh_token": secrets.get_secret(gcfg["refresh_token_secret"]),
        }
    except Exception:  # Secret Manager unreachable: n/a, never an error page
        return None
    return creds if all(creds.values()) else None


async def _google_on_demand(request: Request, flag: str, label: str, fetch):
    """Shared by the Google view's on-demand reads (search insights, reach):
    validated ids and dates, the report's switch, a six-hour cache."""
    import datetime as _dt
    import hashlib
    import re as _re

    body = await request.json()
    since, until = str(body.get("since", "")), str(body.get("until", ""))
    ids = sorted({str(c) for c in (body.get("campaigns") or []) if _re.fullmatch(r"\d{5,25}", str(c))})[:50]
    if not (_re.fullmatch(r"\d{4}-\d{2}-\d{2}", since) and _re.fullmatch(r"\d{4}-\d{2}-\d{2}", until)):
        raise HTTPException(400, "since and until must be dates")
    gcfg = settings.config()["google_ads"]
    if not (gcfg.get("reports") or {}).get(flag):
        return {"na": f"{label} is a pipeline addition that is not switched on yet (config google_ads.reports.{flag})"}
    if not ids:
        return {"na": "no campaigns in view"}
    key = hashlib.sha1(f"{flag}|{since}|{until}|{','.join(ids)}".encode()).hexdigest()
    st = store()
    hit = st.get_json(f"cache/google_{flag}/{key}.json")
    now = _dt.datetime.now(_dt.timezone.utc)
    if hit and now - _dt.datetime.fromisoformat(hit["at"]) < _dt.timedelta(hours=6):
        return hit["value"]
    creds = _google_creds()
    if not creds:
        return {"na": "the Google Ads credentials are not available to the dashboard"}
    try:
        value = fetch(gcfg, creds, ids, since, until)
    except Exception as exc:  # shown as n/a with the reason, never zero
        return {"na": f"Google Ads: {exc}"}
    st.put_json(f"cache/google_{flag}/{key}.json", {"at": now.isoformat(), "value": value})
    return value


@app.post("/api/google/insights")
async def google_insights(request: Request, user: str = Depends(current_user)):
    """Performance Max search query categories for a period, per campaign
    (Google gives them only as period totals). Read-only."""
    from . import google_ads

    return await _google_on_demand(
        request, "insights", "Search insights",
        lambda g, c, ids, a, b: {"campaigns": google_ads.fetch_insights(g, c, ids, a, b)},
    )


@app.post("/api/google/reach")
async def google_reach(request: Request, user: str = Depends(current_user)):
    """Unique users and frequency for a period and set of campaigns. Read-only."""
    from . import google_ads

    return await _google_on_demand(request, "reach", "Google reach", google_ads.fetch_reach)


# ---------------------------------------------------------------- Cooee (CRO tab)
@app.get("/auth/cooee/start")
def cooee_start(request: Request, user: str = Depends(current_user)):
    """"Connect Cooee": send the person to Cooee's consent page (read-only
    scopes). Cooee sends them back to /auth/cooee/callback."""
    from urllib.parse import quote

    from fastapi.responses import RedirectResponse

    from .cooee import config as cooee_config
    from .cooee import mcp as cooee_mcp

    try:
        url = cooee_mcp.start(store(), cooee_config()["mcp_url"], _origin(request) + "/auth/cooee/callback", user,
                              client_id=(settings.env("COOEE_OAUTH_CLIENT_ID") or None))
    except cooee_mcp.CooeeError as exc:
        return RedirectResponse("/#cro?cooee_error=" + quote(str(exc)), status_code=303)
    return RedirectResponse(url, status_code=302)


@app.get("/auth/cooee/callback")
def cooee_callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = ""):
    from urllib.parse import quote

    from fastapi.responses import RedirectResponse

    from .cooee import mcp as cooee_mcp

    if error or not code:
        return RedirectResponse("/#cro?cooee_error=" + quote(error_description or error or "Cooee sent no sign-in code"), status_code=303)
    try:
        cooee_mcp.finish(store(), state, code)
    except cooee_mcp.CooeeError as exc:
        return RedirectResponse("/#cro?cooee_error=" + quote(str(exc)), status_code=303)
    return RedirectResponse("/#cro?cooee_connected=1", status_code=303)


_CRO_LIVE_TTL = 3600


@app.get("/api/cro/live")
def cro_live(start: str, end: str, user: str = Depends(current_user)):
    """Distinct visitors, sessions, orders and revenue for exactly start..end,
    from Cooee (visitors do not add across days, so RPV for a range needs
    this call). Cached for an hour per range."""
    import datetime as dt
    import time as _t

    from .cooee import config as cooee_config
    from .cooee import mcp as cooee_mcp

    for v in (start, end):
        try:
            dt.date.fromisoformat(v)
        except ValueError:
            raise HTTPException(400, "dates must be YYYY-MM-DD")
    key = f"cache/cooee/live/{start}_{end}.json"
    hit = store().get_json(key)
    if hit and _t.time() - hit.get("at", 0) < _CRO_LIVE_TTL:
        return hit
    cc = cooee_config()
    try:
        c = cooee_mcp.Client(cc["mcp_url"], lambda force: cooee_mcp.access_token(store(), force=force), retries=2).open()
        out = c.call("get_landing_page_report", {"storeSlug": cc["store_slug"], "fromDate": start, "toDate": end,
                                                 "dimensions": ["ordered"], "limit": 5,
                                                 "metrics": ["sessionCount", "visitorCount", "sessionsWithOrder", "orderCount", "revenue"]})
    except cooee_mcp.NotConnected as exc:
        raise HTTPException(409, str(exc))
    except cooee_mcp.CooeeError as exc:
        raise HTTPException(502, f"Cooee: {exc}")
    s = out.get("summary") or {}
    res = {"start": start, "end": end, "at": _t.time(), "visitors": s.get("visitorCount"), "sessions": s.get("sessionCount"),
           "order_sessions": s.get("sessionsWithOrder"), "orders": s.get("orderCount"), "revenue": s.get("revenue")}
    store().put_json(key, res)
    return res


MAX_PNL_UPLOAD = 25 * 1024 * 1024


@app.post("/api/pnl/upload")
async def pnl_upload(request: Request, user: str = Depends(current_user)):
    """Profitability: import finance's Investor Data Pack (Channel P&L tab), the
    monthly MIS (COGS Master, Sales Dump) or the review's JSON extract. Each
    upload is a new version in the private bucket; nothing is overwritten."""
    from .pnl import build as pnl_build
    from .pnl import importer

    name = (request.headers.get("x-file-name") or "upload").strip()[:200]
    data = await request.body()
    if not data:
        raise HTTPException(400, "Empty file")
    if len(data) > MAX_PNL_UPLOAD:
        raise HTTPException(413, "File over 25 MB")
    try:
        parts = importer.read_upload(data, name)
    except importer.ImportError_ as exc:
        raise HTTPException(422, str(exc))
    saved = [importer.save(store(), kind, payload, name, user) for kind, payload in parts]
    page = pnl_build.build(store())
    return {"saved": saved, "months": page["months"], "findings": len(page["checks"]["arithmetic"])}


@app.post("/api/pnl/rebuild")
def pnl_rebuild(user: str = Depends(current_user)):
    from .pnl import build as pnl_build

    page = pnl_build.build(store())
    return {"months": page["months"], "built_at": page["built_at"]}


_creative_cache: dict = {"at": 0.0, "page": None}
CREATIVE_TTL = 300


def creative_page() -> dict | None:
    """pages/creative.json, kept in memory for five minutes."""
    now = time.time()
    if _creative_cache["page"] is None or now - _creative_cache["at"] > CREATIVE_TTL:
        from .creative import families

        pg = store().get_json("pages/creative.json")
        _creative_cache["page"] = families.apply(pg, settings.config()) if pg else None  # a page built before families existed
        _creative_cache["at"] = now
    return _creative_cache["page"]


def _creative_on() -> None:
    if "creative" not in {t["id"] for t in visible_tabs()}:
        raise HTTPException(404, "The Creative tab is turned off")


_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


_creative_docs: dict = {"at": 0.0, "over": None, "manual": {}, "na": None}
_creative_index: dict = {"at": 0.0, "index": None}
_creative_aud: dict = {"at": 0.0, "page": None}
_creative_views: dict = {}
CREATIVE_DOCS_TTL = 60


def creative_docs(fresh: bool = False) -> dict:
    """The saved Creative settings and manual tags, kept for a minute. If
    they cannot be read the tab still works on the defaults, and says so."""
    from .creative import docs, overrides, tags

    now = time.time()
    if fresh or now - _creative_docs["at"] > CREATIVE_DOCS_TTL:
        try:
            db = docs.backend(store())
            _creative_docs.update(over=overrides.load(db), manual=db.all(tags.COLL), na=None)
        except Exception as exc:
            _creative_docs["na"] = f"Saved tags and settings could not be read ({type(exc).__name__}); showing the {'last ones read' if _creative_docs['over'] is not None else 'defaults'}."
        _creative_docs["at"] = now
        _creative_views.clear()
    return _creative_docs


def creative_cfg() -> dict:
    """config.json -> creative with the saved settings laid over it."""
    from .creative import overrides

    return overrides.apply(settings.config()["creative"], creative_docs()["over"])


def creative_index() -> dict:
    """The enrich job's tags, kept for five minutes."""
    now = time.time()
    if _creative_index["index"] is None or now - _creative_index["at"] > CREATIVE_TTL:
        _creative_index.update(index=store().get_json("cache/creative/enrich.json") or {"items": {}}, at=now)
    return _creative_index["index"]


def creative_tags(pg: dict) -> dict:
    from .creative import tags

    return tags.merged(pg, creative_index(), creative_docs()["manual"], settings.config(), creative_cfg())


def _creative_view(pg: dict, cur: list[str], prev: list[str], group_by: str) -> dict:
    """engine.view, kept for the next question about the same days."""
    from .creative import engine

    ccfg = creative_cfg()  # may clear the kept views when the settings are read again
    key = (pg.get("generated_at"), group_by, tuple(cur), tuple(prev))
    v = _creative_views.get(key)
    if v is None:
        v = engine.view(pg, cur, prev, group_by, ccfg)
        if len(_creative_views) >= 6:
            _creative_views.clear()
        _creative_views[key] = v
    return v


async def _json_body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Expected JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "Expected a JSON object")
    return body


def _days_of(body: dict, key: str) -> list[str]:
    raw = body.get(key)
    return [d for d in raw if isinstance(d, str) and _DAY.match(d)][:400] if isinstance(raw, list) else []


def _creative_ready() -> dict:
    pg = creative_page()
    if pg is None:
        raise HTTPException(503, "The Creative data has not been built yet. Its job runs at 07:30 and 13:30 IST.")
    return pg


@app.post("/api/creative/view")
async def creative_view(request: Request, user: str = Depends(current_user)):
    """The Creative Overview for picked days: quadrants, lines, format table
    (app/creative/engine.py). Body: {cur_days, prev_days, group_by}."""
    _creative_on()
    from .creative import engine

    body = await _json_body(request)
    pg = _creative_ready()
    v = _creative_view(pg, _days_of(body, "cur_days"), _days_of(body, "prev_days"), "ad" if body.get("group_by") == "ad" else "creative")
    return JSONResponse({**v, "formats": {a: engine.format_table(pg, v, a) for a in pg["accounts"]}})


def _creative_scope(body: dict, pg: dict) -> tuple[str, str]:
    account = body.get("account")
    if account not in pg["accounts"]:
        raise HTTPException(400, "Unknown account")
    unit = body.get("unit") or "all"
    if unit != "all" and unit not in pg["units"]:
        raise HTTPException(400, "Unknown stage or campaign")
    return account, unit


@app.post("/api/creative/elemental")
async def creative_elemental(request: Request, user: str = Depends(current_user)):
    """The Elemental sub-tab (app/creative/elemental.py). Body: {cur_days,
    prev_days, account, unit, media, section, metric}."""
    _creative_on()
    from .creative import elemental

    body = await _json_body(request)
    pg = _creative_ready()
    account, unit = _creative_scope(body, pg)
    ccfg = creative_cfg()
    section = body.get("section") or "mix"
    if section not in ccfg["tags"]["sections"]:
        raise HTTPException(400, "Unknown section")
    v = _creative_view(pg, _days_of(body, "cur_days"), _days_of(body, "prev_days"), "creative")
    return JSONResponse(elemental.compute(pg, v, creative_tags(pg), ccfg, account, unit,
                                          "Image" if body.get("media") == "Image" else "Video", section, body.get("metric")))


@app.post("/api/creative/audience")
async def creative_audience(request: Request, user: str = Depends(current_user)):
    """The Audience sub-tab (app/creative/audience.py). Body: {cur_days,
    prev_days, account, unit, metric, ckey}."""
    _creative_on()
    from .creative import audience

    body = await _json_body(request)
    pg = _creative_ready()
    account, unit = _creative_scope(body, pg)
    now = time.time()
    if _creative_aud["page"] is None or now - _creative_aud["at"] > CREATIVE_TTL:
        raw = store().get_json(audience.PAGE)
        _creative_aud.update(page=audience.pack(raw) if raw else None, at=now)
    if _creative_aud["page"] is None:
        raise HTTPException(503, "The Audience data has not been built yet. The Creative job builds it at 07:30 and 13:30 IST.")
    ckey = body.get("ckey")
    if ckey is not None and ckey not in pg["creatives"]:
        raise HTTPException(404, "No such creative")
    return JSONResponse(audience.compute(_creative_aud["page"], pg, creative_cfg(), account, _days_of(body, "cur_days"),
                                         _days_of(body, "prev_days"), unit, body.get("metric"), ckey))


_creative_quads: dict = {"key": None, "quads": None}


@app.post("/api/creative/decay")
async def creative_decay(request: Request, user: str = Depends(current_user)):
    """The Launch Decay sub-tab (app/creative/decay.py). Body: {cur_days,
    prev_days, account, unit, metric, window}. The cohorts use the whole kept
    history; only the cut list follows the picked days."""
    _creative_on()
    from starlette.concurrency import run_in_threadpool

    from .creative import decay

    body = await _json_body(request)
    pg = _creative_ready()
    account, unit = _creative_scope(body, pg)
    window = body.get("window") if body.get("window") in decay.WINDOWS else decay.WINDOWS[-1]
    ccfg = creative_cfg()
    key = (pg.get("generated_at"), json.dumps([ccfg["benchmarks_roas"], ccfg["gates"]], sort_keys=True))
    if _creative_quads["key"] != key:
        _creative_quads.update(quads=await run_in_threadpool(decay.quadrant_days, pg, ccfg), key=key)
    v = _creative_view(pg, _days_of(body, "cur_days"), _days_of(body, "prev_days"), "creative")
    return JSONResponse({**decay.compute(pg, account, unit, body.get("metric"), window),
                         "cohorts": decay.cohorts(pg, _creative_quads["quads"], account, unit),
                         "cut": decay.cut_list(pg, v, account, unit)})


def _ad_media_key() -> str | None:
    """The key that turns on in-page playback of competitors' ads, if set."""
    try:
        return secrets.get_secret(settings.config()["creative"]["ad_media"]["api_key_secret"])
    except Exception as exc:  # never the reason the sub-tab fails to open
        print(f"ad media key could not be read: {type(exc).__name__}", flush=True)
        return None


@app.get("/api/creative/competitors/media/{ad_id}")
def creative_competitor_media(ad_id: str, user: str = Depends(current_user)):
    """One followed ad's video or pictures (app/creative/ad_media.py). Only
    ads in the ledger can be asked for: each new one costs a credit."""
    _creative_on()
    from .creative import ad_media, competitors

    pid = competitors.ad_pages(store().get_json(competitors.LEDGER)).get(ad_id)
    if pid is None:
        raise HTTPException(404, "No such ad in the competitor data")
    key = _ad_media_key()
    if not key:
        raise HTTPException(503, "The video service is not set up")
    try:
        return ad_media.resolve(store(), key, ad_id, pid)
    except ad_media.MediaError as exc:
        raise HTTPException(502, str(exc))


@app.post("/api/creative/competitors/formats")
async def creative_competitor_formats(request: Request, user: str = Depends(current_user)):
    """Looks up which of one brand's live ads are videos, images or
    carousels. Body: {page_id}. Someone pressed the button that says what it
    costs: at most ad_media.MAX_PAGES credits."""
    _creative_on()
    from starlette.concurrency import run_in_threadpool

    from .creative import ad_media, competitors

    body = await _json_body(request)
    led = store().get_json(competitors.LEDGER) or {"pages": {}}
    pid = body.get("page_id")
    if not isinstance(pid, str) or pid not in led["pages"]:
        raise HTTPException(404, "No such brand in the competitor data")
    key = _ad_media_key()
    if not key:
        raise HTTPException(503, "The video service is not set up")
    live = {a["id"] for a in competitors.feed(led, settings.config()["creative"]) if a["state"] == "Live"}
    ids = {a for a, p in competitors.ad_pages(led).items() if p == pid}
    try:
        return await run_in_threadpool(ad_media.scan, store(), key, pid, ids, live & ids)
    except ad_media.MediaError as exc:
        raise HTTPException(502, str(exc))


@app.get("/api/creative/competitors")
def creative_competitors(user: str = Depends(current_user)):
    """The Competitor sub-tab (app/creative/competitors.py)."""
    _creative_on()
    from .creative import competitors, docs

    from .creative import ad_media

    out = competitors.view(store().get_json(competitors.LEDGER), settings.config()["creative"])
    ad_media.annotate(store(), out)
    out["api"] = store().get_json(competitors.STATUS)
    out["media"] = bool(_ad_media_key())
    try:
        out["boards"] = competitors.boards(docs.backend(store()))
    except Exception as exc:
        out["boards"], out["boards_na"] = [], f"Saved boards could not be read ({type(exc).__name__})."
    return JSONResponse(out)


@app.post("/api/creative/competitors/upload")
async def creative_competitors_upload(request: Request, user: str = Depends(current_user)):
    """One sync file from /sync-competitors; checked, kept for good, folded in."""
    _creative_on()
    from .creative import competitors

    data = await request.body()
    if len(data) > competitors.MAX_BYTES:
        raise HTTPException(413, "File over 3 MB")
    try:
        doc = competitors.clean(json.loads(data), settings.config()["creative"])
        competitors.save(store(), doc, user)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(422, "This is not a competitor sync file")
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return {"brands": len(doc["pages"]), "ads": sum(len((p.get("ACTIVE") or {}).get("ads", [])) for p in doc["pages"].values())}


@app.post("/api/creative/boards")
async def creative_boards(request: Request, user: str = Depends(current_user)):
    """Inspiration Boards: {name, ad, on}."""
    _creative_on()
    from .creative import competitors, docs

    body = await _json_body(request)
    try:
        return {"boards": competitors.board_save(docs.backend(store()), body, user)}
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.api_route("/api/creative/tags", methods=["GET", "POST"])
async def creative_tags_route(request: Request, user: str = Depends(current_user)):
    """GET: every creative's tags and what may be picked. POST {ckey, tags:
    {dimension: value or null}}: manual edits (app/creative/tags.py)."""
    _creative_on()
    from .creative import docs, tags

    pg = _creative_ready()
    cfg, ccfg = settings.config(), creative_cfg()
    if request.method == "GET":
        items = creative_index()["items"]
        return JSONResponse({
            "dims": {d: {"label": x["label"], "values": tags.allowed(d, cfg, ccfg), "edit": x["by"] != ["meta"], "video_only": bool(x.get("video_only"))}
                     for d, x in ccfg["tags"]["dimensions"].items()},
            "sections": {k: x["label"] for k, x in ccfg["tags"]["sections"].items()},
            "tags": {k: {d: [t["value"], t["source"], t["confidence"]] for d, t in row.items()} for k, row in creative_tags(pg).items()},
            "evidence": {k: {"used": r.get("evidence") or [], "video": r.get("video"), "state": r.get("state"), "length": r.get("length")}
                         for k, c in pg["creatives"].items() if (r := tags.index_rec(items, k, c))},
            "na": creative_docs()["na"],
        })
    body = await _json_body(request)
    ckey = body.get("ckey")
    try:
        tags.save(docs.backend(store()), pg, ckey if isinstance(ckey, str) else "", body.get("tags"), user, cfg, ccfg)
    except KeyError:
        raise HTTPException(404, "No such creative")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(503, f"The tags could not be saved: {type(exc).__name__}")
    creative_docs(fresh=True)
    return {"tags": {d: [t["value"], t["source"], t["confidence"]] for d, t in creative_tags(pg)[ckey].items()}}


@app.get("/api/creative/transcript")
def creative_transcript(ckey: str, user: str = Depends(current_user)):
    """What was said in one creative's video, when the enrich job could read it."""
    _creative_on()
    from .creative import docs, enrich

    c = _creative_ready()["creatives"].get(ckey)
    if c is None:
        raise HTTPException(404, "No such creative")
    found = (store().get_json(enrich.ASSET.format(docs.key_id(k))) for k in (ckey, *c.get("members", [])))
    return next((x for x in found if x and x.get("transcript")), None) or {"transcript": None}


@app.api_route("/api/creative/settings", methods=["GET", "POST"])
async def creative_settings(request: Request, user: str = Depends(current_user)):
    """Benchmarks, gates, the AI cap and the concept map (app/creative/overrides.py)."""
    _creative_on()
    from .creative import docs, overrides

    base = settings.config()["creative"]
    if request.method == "POST":
        body = await _json_body(request)
        try:
            overrides.save(docs.backend(store()), body, base, user)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        except Exception as exc:
            raise HTTPException(503, f"The settings could not be saved: {type(exc).__name__}")
        creative_docs(fresh=True)
    return {"current": overrides.view(creative_cfg()), "defaults": overrides.view(base), "na": creative_docs()["na"]}


_THUMB_ID = re.compile(r"^\d{1,25}$")


@app.get("/api/creative/thumb/{creative_id}")
def creative_thumb(creative_id: str, user: str = Depends(current_user)):
    """A creative's saved thumbnail (the Creative job saves them)."""
    _creative_on()
    if not _THUMB_ID.match(creative_id):
        raise HTTPException(404, "No such thumbnail")
    from .creative.job import get_bytes

    data = get_bytes(store(), f"cache/creative/thumbs/{creative_id}.jpg")
    if data is None:
        raise HTTPException(404, "No such thumbnail")
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/creative/play/{ad_id}")
def creative_play(ad_id: str, fmt: str | None = None, user: str = Depends(current_user)):
    """Where an ad's video plays from (app/creative/play.py). Only ads in
    the Creative data can be asked for."""
    _creative_on()
    from . import meta
    from .creative import play

    ad = next((a for a in (creative_page() or {}).get("ads", []) if a["id"] == ad_id), None)
    if ad is None or (fmt is not None and fmt not in play.FORMATS):
        raise HTTPException(404, "No such ad in the Creative data")
    cfg = settings.config()
    token = secrets.get_secret(cfg["meta"]["token_secret"])
    if not token:
        raise HTTPException(503, "The Meta token could not be read")
    try:
        return play.resolve(cfg, token, ad, fmt)
    except meta.MetaError as exc:
        raise HTTPException(502, f"Meta did not return this ad's video: {exc}"[:400])


@app.api_route("/api/creative/reports", methods=["GET", "POST"])
@app.api_route("/api/creative/reports/{rid}", methods=["PATCH", "DELETE"])
async def creative_reports(request: Request, rid: str | None = None, user: str = Depends(current_user)):
    """Custom Reports: GET lists, POST {name, settings} creates, PATCH
    {name?, settings?, star?} changes, DELETE removes (app/creative/reports.py)."""
    _creative_on()
    from .creative import reports

    try:
        db = reports.backend(store())
    except Exception as exc:
        raise HTTPException(503, f"Saved reports are unavailable: {type(exc).__name__}")
    if request.method == "GET":
        return {"reports": reports.listing(db, user)}
    if request.method == "DELETE":
        db.delete(rid, user)
        return {"ok": True}
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Expected JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "Expected a JSON object")
    try:
        if request.method == "POST":
            return reports.create(db, user, body.get("name"), body.get("settings"))
        return reports.update(db, user, rid, body)
    except KeyError:
        raise HTTPException(404, "No such report")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/page/{tab}")
def page(tab: str, user: str = Depends(current_user)):
    if tab not in {t["id"] for t in visible_tabs()} | {
        "live_history",
        "awareness_daily",
        "awareness_map",
        "days",
        "campaign_days",
        "product_days",
        "meta_tree",
        "google_tree",
        "channel_days",
        "slab_days",
        "drill_days",
        "region_days",
        "meta_ads",
        "google_ads",
        "google_search",
        "google_products",
        "google_assets",
        "plan_days",
        "live_history_v2",
    }:
        raise HTTPException(404, "No such tab")
    if tab == "creative":  # the day rows stay on the server (/api/creative/view sums them)
        pg = creative_page()
        if pg is not None:
            out = {k: v for k, v in pg.items() if k not in ("rows", "reach")}
            out["job"] = store().get_json("status/creative.json")
            out["enrich"] = store().get_json("status/creative_enrich.json")
            led = store().get_json("creative/competitors/ledger.json") or {}
            out["competitors"] = {**(store().get_json("status/creative_competitors.json") or {}), "synced_at": led.get("synced_at")}
            out["settings"] = {**out["settings"], **{k: creative_cfg()[k] for k in ("benchmarks_roas", "gates")}}
            return out
    payload = store().get_json(f"pages/{tab}.json")
    if tab == "cro":  # the Connect button must show before the first sync
        from .cooee import mcp as cooee_mcp

        payload = payload or {"title": "CRO", "days": [], "experiments": [], "backlog": [],
                              "na": "Cooee is not connected yet: click Connect Cooee."}
        payload["connection"] = cooee_mcp.status(store())
        return payload
    if tab == "profitability" and payload is None:  # the upload button shows before the first import
        return {"title": "Profitability", "months": [], "lines": [], "versions": [], "cost_inputs": [], "checks": {}, "skus": {}}
    if payload is None:
        return Response(
            content='{"error": "This tab has not been built yet. The refresh job runs from 07:00 IST."}',
            status_code=503,
            media_type="application/json",
        )
    return payload

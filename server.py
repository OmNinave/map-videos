import json
import os
import threading
import uuid
import requests
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from video_renderer import render_travel_video

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "public")
CACHE_DIR = os.path.join(BASE_DIR, "cache", "tiles")
OUTPUT_DIR = os.path.join(BASE_DIR, "outputs")
os.makedirs(STATIC_DIR, exist_ok=True)
os.makedirs(CACHE_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

app = FastAPI(title="RouteReel API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

JOBS = {}


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.get("/api/geocode")
def geocode(q: str):
    """Multi-provider free geocoding (Open-Meteo -> Nominatim -> Photon), no API key required."""
    q = (q or "").strip()
    if len(q) < 2:
        return {"results": []}

    errors = []
    # 1. Open-Meteo Geocoding (very fast, reliable on cloud hosts)
    try:
        r = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": q, "count": 6, "language": "en", "format": "json"},
            headers={"User-Agent": "RouteReel/1.0"},
            timeout=8,
        )
        r.raise_for_status()
        data = r.json()
        results = []
        for item in data.get("results", []):
            name = item.get("name") or q
            state = item.get("admin1") or ""
            country = item.get("country") or ""
            cc = (item.get("country_code") or "IN").upper()
            label_parts = [p for p in [name, state, country] if p]
            results.append({
                "name": name,
                "label": ", ".join(dict.fromkeys(label_parts)),
                "lat": item["latitude"],
                "lon": item["longitude"],
                "country_code": cc,
            })
        if results:
            return {"results": results}
    except Exception as e:
        errors.append(f"open-meteo: {e}")

    # 2. OpenStreetMap Nominatim fallback
    try:
        r = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": q, "format": "jsonv2", "limit": 6, "addressdetails": 1},
            headers={"User-Agent": "RouteReel/1.0 (https://map-route-reel.netlify.app)"},
            timeout=8,
        )
        r.raise_for_status()
        data = r.json()
        results = []
        for item in data:
            addr = item.get("address", {})
            name = item.get("name") or addr.get("city") or addr.get("town") or q
            state = addr.get("state") or ""
            country = addr.get("country") or ""
            cc = (addr.get("country_code") or "in").upper()
            label_parts = [p for p in [name, state, country] if p]
            results.append({
                "name": name,
                "label": ", ".join(dict.fromkeys(label_parts)),
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
                "country_code": cc,
            })
        if results:
            return {"results": results}
    except Exception as e:
        errors.append(f"nominatim: {e}")

    # 3. Photon fallback
    try:
        r = requests.get(
            "https://photon.komoot.io/api/",
            params={"q": q, "limit": 6},
            headers={"User-Agent": "RouteReel/1.0"},
            timeout=8,
        )
        r.raise_for_status()
        data = r.json()
        results = []
        for feat in data.get("features", []):
            props = feat.get("properties", {})
            coords = feat.get("geometry", {}).get("coordinates", [0, 0])
            name = props.get("name") or q
            state = props.get("state") or ""
            country = props.get("country") or ""
            cc = (props.get("countrycode") or "IN").upper()
            label_parts = [p for p in [name, state, country] if p]
            results.append({
                "name": name,
                "label": ", ".join(dict.fromkeys(label_parts)),
                "lat": coords[1],
                "lon": coords[0],
                "country_code": cc,
            })
        return {"results": results}
    except Exception as e:
        errors.append(f"photon: {e}")

    return {"results": [], "error": " | ".join(errors)}


def _run_render_job(job_id: str, legs, title, resolution, fps, seconds_per_leg, audio_path):
    out_mp4 = os.path.join(OUTPUT_DIR, f"{job_id}.mp4")

    def on_progress(pct: int, msg: str):
        JOBS[job_id]["progress"] = pct
        JOBS[job_id]["message"] = msg

    try:
        res = render_travel_video(
            legs=legs,
            output_path=out_mp4,
            cache_dir=CACHE_DIR,
            title=title,
            resolution=resolution,
            fps=fps,
            seconds_per_leg=seconds_per_leg,
            audio_path=audio_path,
            progress_cb=on_progress,
        )
        JOBS[job_id]["status"] = "done"
        JOBS[job_id]["progress"] = 100
        JOBS[job_id]["total_km"] = res["total_km"]
        JOBS[job_id]["resolution"] = res["resolution"]
        JOBS[job_id]["download_url"] = f"/api/download/{job_id}"
    except Exception as e:
        JOBS[job_id]["status"] = "error"
        JOBS[job_id]["message"] = str(e)
    finally:
        if audio_path and os.path.exists(audio_path):
            try:
                os.remove(audio_path)
            except OSError:
                pass


@app.post("/api/render")
async def start_render(
    legs_json: str = Form(...),
    title: str = Form("My 2026 Travels:"),
    resolution: str = Form("4k"),
    fps: int = Form(30),
    seconds_per_leg: float = Form(0.42),
    audio: UploadFile = File(None),
):
    try:
        legs = json.loads(legs_json)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid legs JSON.")
    if not isinstance(legs, list) or len(legs) == 0:
        raise HTTPException(status_code=400, detail="Please add at least one trip leg.")

    job_id = uuid.uuid4().hex[:10]
    audio_path = None
    if audio and audio.filename:
        ext = os.path.splitext(audio.filename)[1] or ".mp3"
        audio_path = os.path.join(OUTPUT_DIR, f"{job_id}_audio{ext}")
        with open(audio_path, "wb") as f:
            f.write(await audio.read())

    JOBS[job_id] = {
        "job_id": job_id,
        "status": "running",
        "progress": 0,
        "message": "Starting render...",
        "download_url": None,
    }
    t = threading.Thread(
        target=_run_render_job,
        args=(job_id, legs, title, resolution, int(fps), float(seconds_per_leg), audio_path),
        daemon=True,
    )
    t.start()
    return {"job_id": job_id}


@app.get("/api/status/{job_id}")
def get_status(job_id: str):
    if job_id not in JOBS:
        raise HTTPException(status_code=404, detail="Job not found.")
    return JSONResponse(JOBS[job_id])


@app.get("/api/download/{job_id}")
def download_video(job_id: str):
    path = os.path.join(OUTPUT_DIR, f"{job_id}.mp4")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Video file not found.")
    return FileResponse(path, media_type="video/mp4", filename=f"travel_map_{job_id}.mp4")

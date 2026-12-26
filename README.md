# RouteReel

Turn any travel itinerary into a crisp **4K (`2160×3840`)** animated satellite map video (9:16 vertical Reel/Short).

## Project Structure
- `server.py` — FastAPI backend (geocoding, render jobs, progress polling, MP4 downloads)
- `video_renderer.py` — Multi-zoom 4K / 1080p animated map renderer using Pillow & FFmpeg
- `tile_cache.py` — Concurrent Esri World Imagery satellite tile fetcher with local disk & memory cache
- `public/index.html` — Web UI with autocomplete, drag-and-drop reordering, insert between legs, edit, and export settings
- `public/config.js` — Backend API base URL for split frontend/backend deployments
- `Dockerfile` — Docker image for hosting the backend on Render / Railway / Fly.io
- `netlify.toml` — Netlify config for hosting the frontend (`public/`)

## Run Locally
```powershell
pip install -r requirements.txt
uvicorn server:app --host 127.0.0.1 --port 8000
```
Open http://localhost:8000

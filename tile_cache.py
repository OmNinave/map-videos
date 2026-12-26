import math
import os
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
import requests
from PIL import Image, ImageEnhance

TILE_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
HEADERS = {"User-Agent": "RouteReel/1.0"}


def latlon_to_world_norm(lat: float, lon: float):
    """Return normalized Web Mercator coordinates in [0, 1]."""
    lat = max(-85.0511, min(85.0511, lat))
    lat_rad = math.radians(lat)
    x = (lon + 180.0) / 360.0
    y = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0
    return x, y


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * R * math.asin(math.sqrt(a))


def pick_zoom_for_view(view_w_norm: float, out_w: int) -> int:
    """Choose Web Mercator zoom so tile pixel density >= output resolution."""
    if view_w_norm <= 0:
        return 6
    ideal_z = math.log2(out_w / (256.0 * view_w_norm))
    return max(4, min(9, int(math.ceil(ideal_z))))


class TileManager:
    def __init__(self, cache_dir: str, mem_limit: int = 320):
        self.cache_dir = cache_dir
        self.mem_limit = mem_limit
        self._mem = OrderedDict()
        self._session = requests.Session()
        self._session.headers.update(HEADERS)

    def _tile_path(self, z: int, x: int, y: int) -> str:
        return os.path.join(self.cache_dir, str(z), str(y), f"{x}.jpg")

    def _download_tile(self, z: int, x: int, y: int):
        n = 1 << z
        x = x % n
        if y < 0 or y >= n:
            return None
        path = self._tile_path(z, x, y)
        if os.path.exists(path):
            return path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        url = TILE_URL.format(z=z, y=y, x=x)
        try:
            r = self._session.get(url, timeout=20)
            r.raise_for_status()
            img = Image.open(BytesIO(r.content)).convert("RGB")
            img = ImageEnhance.Contrast(img).enhance(1.10)
            img = ImageEnhance.Color(img).enhance(1.14)
            img = ImageEnhance.Brightness(img).enhance(0.93)
            img.save(path, quality=92)
            return path
        except Exception:
            return None

    def get_tile(self, z: int, x: int, y: int) -> Image.Image:
        n = 1 << z
        x = x % n
        key = (z, x, y)
        if key in self._mem:
            self._mem.move_to_end(key)
            return self._mem[key]
        if y < 0 or y >= n:
            return Image.new("RGB", (256, 256), (12, 24, 42))
        path = self._download_tile(z, x, y)
        if path and os.path.exists(path):
            img = Image.open(path).convert("RGB")
        else:
            img = Image.new("RGB", (256, 256), (12, 24, 42))
        self._mem[key] = img
        if len(self._mem) > self.mem_limit:
            self._mem.popitem(last=False)
        return img

    def prefetch_bbox(self, min_x: float, min_y: float, max_x: float, max_y: float, z: int, progress_cb=None):
        """Download all tiles covering normalized bbox [min_x, min_y, max_x, max_y] at zoom z."""
        n = 1 << z
        tx0 = max(0, int(math.floor(min_x * n)))
        tx1 = min(n - 1, int(math.floor(max_x * n)))
        ty0 = max(0, int(math.floor(min_y * n)))
        ty1 = min(n - 1, int(math.floor(max_y * n)))
        coords = []
        for ty in range(ty0, ty1 + 1):
            for tx in range(tx0, tx1 + 1):
                if not os.path.exists(self._tile_path(z, tx, ty)):
                    coords.append((z, tx, ty))
        if not coords:
            return
        total = len(coords)
        done = 0
        with ThreadPoolExecutor(max_workers=10) as ex:
            futs = [ex.submit(self._download_tile, z, tx, ty) for (z, tx, ty) in coords]
            for _ in as_completed(futs):
                done += 1
                if progress_cb and (done % 4 == 0 or done == total):
                    progress_cb(done, total)

    def render_crop(self, cx_norm: float, cy_norm: float, view_w_norm: float, out_w: int, out_h: int, force_zoom: int = None) -> Image.Image:
        """Composite and crop the exact satellite viewport at crisp resolution using LANCZOS."""
        aspect = out_h / float(out_w)
        view_h_norm = view_w_norm * aspect
        z = force_zoom if force_zoom is not None else pick_zoom_for_view(view_w_norm, out_w)
        world_px = 256.0 * (1 << z)

        left_px = (cx_norm - view_w_norm / 2.0) * world_px
        top_px = (cy_norm - view_h_norm / 2.0) * world_px
        right_px = (cx_norm + view_w_norm / 2.0) * world_px
        bottom_px = (cy_norm + view_h_norm / 2.0) * world_px

        tx0 = int(math.floor(left_px / 256.0))
        tx1 = int(math.floor((right_px - 1e-6) / 256.0))
        ty0 = int(math.floor(top_px / 256.0))
        ty1 = int(math.floor((bottom_px - 1e-6) / 256.0))

        mosaic_w = (tx1 - tx0 + 1) * 256
        mosaic_h = (ty1 - ty0 + 1) * 256
        mosaic = Image.new("RGB", (mosaic_w, mosaic_h), (12, 24, 42))

        for ty in range(ty0, ty1 + 1):
            for tx in range(tx0, tx1 + 1):
                tile = self.get_tile(z, tx, ty)
                mosaic.paste(tile, ((tx - tx0) * 256, (ty - ty0) * 256))

        crop_box = (
            left_px - tx0 * 256.0,
            top_px - ty0 * 256.0,
            right_px - tx0 * 256.0,
            bottom_px - ty0 * 256.0,
        )
        return mosaic.crop(crop_box).resize((out_w, out_h), Image.Resampling.LANCZOS)

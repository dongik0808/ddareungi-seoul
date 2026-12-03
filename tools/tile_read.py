"""개발용: 빌드된 타일 팩(web/data/p_*.bin)을 읽어 길(roads) 목록을 돌려준다 — 화면이 실제로 그리는 높이를 파이썬에서 조사할 때.
  from tile_read import roads_in   # [(cls, fl, name, pts(N×2 절대 좌표), z(N) 또는 None)]
"""
import gzip, json, struct
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
TS, PACK = 1000, 8
EXT = False  # True 면 길마다 6번째 값으로 점별 넓힘(없으면 None)
_cache = {}


def _pack(px, py):
    k = (px, py)
    if k not in _cache:
        f = ROOT / 'web' / 'data' / f'p_{px}_{py}.bin'
        if not f.exists(): _cache[k] = None
        else:
            b = gzip.decompress(f.read_bytes()); hl = struct.unpack_from('<I', b, 0)[0]
            _cache[k] = (json.loads(b[4:4 + hl]), b, 4 + hl)
    return _cache[k]


def tile_roads(tx, ty):
    P = _pack(tx // PACK, ty // PACK)
    if not P: return []
    hdr, b, base = P; e = hdr['tiles'].get(f'{tx}_{ty}')
    if not e: return []
    o = base + e[0]; N = hdr['names']; out = []
    n = struct.unpack_from('<I', b, o)[0]; o += 4
    for _ in range(n):
        cls, fl, nid, np_ = struct.unpack_from('<BBIH', b, o); o += 8
        d = np.frombuffer(b, '<i2', np_ * 2, o).reshape(-1, 2).astype(float); o += np_ * 4
        pts = np.cumsum(d, axis=0) / 10 + [tx * TS, ty * TS]
        z = None
        if fl & 33: z = np.frombuffer(b, '<i2', np_, o) / 10; o += np_ * 2
        e = None
        if fl & 64: e = np.frombuffer(b, 'i1', np_, o) * 0.2; o += np_  # 점별 가운데 쪽 넓힘(왼쪽 +, m)
        out.append((cls, fl, N[nid - 1] if nid else '', pts, z) + ((e,) if EXT else ()))
    return out


def roads_in(x0, y0, x1, y1):
    out = []
    for tx in range(int(np.floor(x0 / TS)), int(np.floor(x1 / TS)) + 1):
        for ty in range(int(np.floor(y0 / TS)), int(np.floor(y1 / TS)) + 1):
            out += tile_roads(tx, ty)
    return out

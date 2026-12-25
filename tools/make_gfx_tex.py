"""리마스터 그래픽(web/gfx.js)용 재질 텍스처 → web/gfx/*.webp
ambientCG(CC0) 1K-JPG 압축을 푼 폴더를 첫 인자로 준다: Asphalt012 Grass004 Concrete034 LeafSet024 Bark007
디테일 한 장 = R,G 노멀 xy · B 밝기 비율(평균 0.5). 색은 게임 데이터 색을 그대로 쓰고 질감만 곱한다. 보도블록은 한국 규격 200×100mm 로 생성.
"""
import sys, pathlib, numpy as np
from PIL import Image, ImageFilter
SRC = pathlib.Path(sys.argv[1]); OUT = pathlib.Path(__file__).resolve().parent.parent / 'web' / 'gfx'; OUT.mkdir(exist_ok=True)
rng = np.random.default_rng(7)
def load(n, k, sz=1024): return np.asarray(Image.open(SRC / n / f'{n}_1K-JPG_{k}.jpg').convert('RGB').resize((sz, sz), Image.LANCZOS), np.float32) / 255
def pack(lum, nrm, name, gain=1.0, q=88):
    low = np.asarray(Image.fromarray((np.clip(lum, 0, 1) * 255).astype(np.uint8)).resize((8, 8), Image.BOX).resize(lum.shape[::-1], Image.BICUBIC), np.float32) / 255
    r = np.clip(0.5 * (1 + (lum / np.maximum(low * 0.7 + lum.mean() * 0.3, 1e-3) - 1) * gain), 0, 1)
    a = np.dstack([nrm[..., 0], nrm[..., 1], r]); Image.fromarray((a * 255 + 0.5).astype(np.uint8)).save(OUT / name, quality=q, method=6)
L = lambda a: a @ np.array([0.3, 0.59, 0.11], np.float32)
a = load('Asphalt012', 'Color'); pack(a[..., 1:].mean(-1), load('Asphalt012', 'NormalGL'), 'asphalt.webp', 0.9)
pack(L(load('Grass004', 'Color')), load('Grass004', 'NormalGL'), 'grass.webp', 0.9)
pack(L(load('Concrete034', 'Color')), load('Concrete034', 'NormalGL'), 'concrete.webp', 1.5)
pack(L(load('Bark007', 'Color', 512)), load('Bark007', 'NormalGL', 512), 'bark.webp', 1.0)
# 보도블록: 2m × 2m 에 200×100mm 벽돌 쌓기 줄눈
n = 1024; px = n / 2.0; y, x = np.mgrid[0:n, 0:n] / px
row = np.floor(y / 0.1).astype(int); xo = (x + (row % 2) * 0.1) % 2.0; colm = np.floor(xo / 0.2).astype(int) % 10
dx = np.minimum(xo % 0.2, 0.2 - xo % 0.2); dy = np.minimum(y % 0.1, 0.1 - y % 0.1); d = np.minimum(dx, dy)
h = np.clip((d - 0.0015) / 0.005, 0, 1); h = h * h * (3 - 2 * h)
tone = rng.normal(1, 0.085, (20, 10))[row, colm]; tilt = rng.normal(0, 0.04, (20, 10, 2))[row, colm]
g = rng.normal(0, 1, (n, n)).astype(np.float32); g = sum(np.roll(g, (i, j), (0, 1)) for i in range(-1, 2) for j in range(-1, 2)) / 3 * 0.1
lum = 0.55 * (tone + g * 0.8) * (0.42 + 0.58 * h); hh = h * 0.9 + g * 0.18
gx = (np.roll(hh, 1, 1) - np.roll(hh, -1, 1)) * 1.1 + tilt[..., 0]; gy = (np.roll(hh, -1, 0) - np.roll(hh, 1, 0)) * 1.1 + tilt[..., 1]; l = np.sqrt(gx**2 + gy**2 + 1)
Image.fromarray((np.clip(np.dstack([gx / l * .5 + .5, gy / l * .5 + .5, lum / lum.mean() * 0.5]), 0, 1) * 255).astype(np.uint8)).save(OUT / 'paving.webp', quality=90, method=6)
# 잎 뭉치 카드: LeafSet024 잎 9장을 오려 가지 둘레에 겹쳐 그린다(RGBA, 색은 밝기 위주)
c = Image.open(SRC / 'LeafSet024/LeafSet024_1K-JPG_Color.jpg').convert('RGB'); o = Image.open(SRC / 'LeafSet024/LeafSet024_1K-JPG_Opacity.jpg').convert('L'); s = c.width // 3
leaves = []
for i in range(9):
    bx = (i % 3 * s, i // 3 * s, i % 3 * s + s, i // 3 * s + s); im = c.crop(bx).convert('RGBA'); im.putalpha(o.crop(bx)); leaves.append(im.crop(im.getbbox()))
S = 1024; card = Image.new('RGBA', (S, S), (70, 105, 40, 0))
for k in range(900):
    t = k / 900; r = S * 0.46 * np.sqrt(rng.random()); th = rng.random() * 6.283; cx, cy = S / 2 + r * np.cos(th), S / 2 + r * np.sin(th) * 0.92
    im = leaves[rng.integers(9)]; z = 0.13 + rng.random() * 0.08; im = im.resize((int(im.width * z), int(im.height * z)), Image.LANCZOS).rotate(rng.random() * 360, expand=True, resample=Image.BICUBIC)
    v = (0.34 + 0.74 * t) * rng.uniform(0.85, 1.12); q = np.asarray(im, np.float32).copy(); q[..., :3] = np.clip(q[..., :3] * v, 0, 255); im = Image.fromarray(q.astype(np.uint8))
    card.alpha_composite(im, (max(0, min(S - im.width, int(cx - im.width / 2))), max(0, min(S - im.height, int(cy - im.height / 2)))))
q = np.asarray(card.resize((512, 512), Image.LANCZOS)).copy(); m = q[..., 3] < 8; q[m, :3] = (62, 92, 36)
Image.fromarray(q).save(OUT / 'leaf.webp', quality=88, method=6, exact=True)
for f in sorted(OUT.glob('*.webp')): print(f.name, f.stat().st_size // 1024, 'KB')

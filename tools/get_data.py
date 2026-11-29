"""DATA_VERSION 이 가리키는 지도 데이터 릴리스를 받아 web/data 에 푼다(직접 빌드하지 않고 실행만 할 때).

  python tools/get_data.py && cd web && python -m http.server 8000
"""
import io, sys, urllib.request, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = 'dongik0808/ddareungi-seoul'
tag = (ROOT / 'DATA_VERSION').read_text(encoding='utf-8').strip()
url = f'https://github.com/{REPO}/releases/download/{tag}/data.zip'
print('받는 중', url)
buf = urllib.request.urlopen(url, timeout=300).read()
dst = ROOT / 'web' / 'data'
dst.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(io.BytesIO(buf)) as z:
    for n in z.namelist():
        if n.startswith('/') or '..' in Path(n).parts: sys.exit('이상한 경로: ' + n)
    z.extractall(dst)
    print('풀었음', len(z.namelist()), '개 →', dst)

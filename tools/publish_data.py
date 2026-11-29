"""web/data 를 압축해 GitHub Release 로 올리고, 그 태그를 DATA_VERSION 에 적는다.
지도 데이터는 git 기록에 쌓지 않는다(다시 만들 때마다 수십 MB씩 저장소가 커져서). 배포 워크플로가 DATA_VERSION 의 데이터를 받아 함께 올린다.

  .venv/Scripts/python tools/build.py          # 데이터 다시 만들기
  .venv/Scripts/python tools/publish_data.py   # 릴리스로 올리고 DATA_VERSION 갱신 → 커밋·push 하면 배포

gh CLI 로그인이 필요하다. 받기만 할 때는 tools/get_data.py.
"""
import datetime, os, subprocess, sys, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'web' / 'data'
tag = 'data-' + datetime.datetime.now().strftime('%Y%m%d-%H%M')
out = ROOT / 'dist' / 'data.zip'
out.parent.mkdir(exist_ok=True)
files = sorted(p for p in DATA.rglob('*') if p.is_file())
if not (DATA / 'meta.json').exists(): sys.exit('web/data 가 비어 있어요. 먼저 tools/build.py 를 실행하세요.')
with zipfile.ZipFile(out, 'w', zipfile.ZIP_STORED) as z:  # .bin 은 이미 gzip
    for p in files:
        z.write(p, p.relative_to(DATA).as_posix())
print('zip', len(files), 'files', out.stat().st_size // 1024, 'KB')
notes = f'지도 데이터 {len(files)}개 파일 ({out.stat().st_size // 1024 // 1024} MB). DATA_VERSION 이 이 태그를 가리키면 배포에 쓰인다.'
subprocess.run(['gh', 'release', 'create', tag, str(out), '--title', f'지도 데이터 {tag[5:]}', '--notes', notes, '--latest=false'], check=True, cwd=ROOT)
(ROOT / 'DATA_VERSION').write_text(tag + '\n', encoding='utf-8')
print('DATA_VERSION =', tag, '(커밋·push 하면 배포에 반영)')

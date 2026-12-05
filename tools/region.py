"""지도 범위 한 곳에서 관리. fetch_*.py, fetch_all.sh, build.py 가 모두 여기서 읽는다.

서울 전체 + 1기 신도시 + 수원·인천(2026-12-05 넓힘, 예전 범위 raw 는 raw/_v2_backup). 넓히면 raw/ 를 다시 받고(fetch_all.sh) 다시 빌드한다.
  서쪽 126.58: 인천 중구(월미도)·송도·청라    남쪽 37.23: 수원 권선·영통·팔달
  동쪽 127.23: 하남(스타필드)·분당 동쪽       북쪽 37.72: 일산 북쪽·의정부 남쪽
  영종도(인천공항)는 아직 밖.
"""
import math

W, S, E, N = 126.58, 37.23, 127.23, 37.72

# 지형(Terrarium) 타일: 줌 13, 범위를 덮는 x·y 번호
DEM_Z = 13
def _tile(lon, lat, z=DEM_Z):
    n = 2 ** z
    lr = math.radians(lat)
    return int((lon + 180) / 360 * n), int((1 - math.log(math.tan(lr) + 1 / math.cos(lr)) / math.pi) / 2 * n)
DEM_X0, DEM_Y0 = _tile(W, N)
DEM_X1, DEM_Y1 = _tile(E, S)  # 포함

if __name__ == '__main__':
    import sys
    # fetch_all.sh 용: "x0 x1 y0 y1" / Overpass 용: "S,W,N,E"
    arg = sys.argv[1:]
    out = (f'{DEM_X0} {DEM_X1} {DEM_Y0} {DEM_Y1}' if arg == ['dem'] else f'{S},{W},{N},{E}' if arg == ['overpass'] else f'{W} {S} {E} {N}')
    # Windows 의 print 는 줄 끝에 CR 을 붙여 bash 의 seq 가 깨지므로 바이트로 LF 만 쓴다.
    sys.stdout.buffer.write(out.encode() + b'\n')

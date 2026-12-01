#!/bin/bash
# Re-download raw source data (Overture Maps + terrain tiles) into raw/. ~180MB, a few minutes.
set -e
mkdir -p "$(dirname "$0")/../raw" && cd "$(dirname "$0")/../raw"
P="${PYTHON:-python} ../tools/fetch_overture.py"
[ -f segment.parquet ] || $P transportation segment segment.parquet
[ -f building.parquet ] || $P buildings building building.parquet id,geometry,bbox,names,height,num_floors,class,subtype,is_underground,min_height,min_floor
[ -f water.parquet ] || $P base water water.parquet
[ -f land_use.parquet ] || $P base land_use land_use.parquet
[ -f land.parquet ] || $P base land land.parquet id,geometry,bbox,subtype,class,names
[ -f land_cover.parquet ] || $P base land_cover land_cover.parquet id,geometry,bbox,subtype
[ -f infra.parquet ] || $P base infrastructure infra.parquet
[ -f place.parquet ] || $P places place place.parquet
[ -f division_area.parquet ] || $P divisions division_area division_area.parquet
[ -f osm_rail.json ] || ${PYTHON:-python} ../tools/fetch_osm_rail.py
[ -f osm_heritage.json ] || ${PYTHON:-python} ../tools/fetch_osm_heritage.py
[ -f osm_exits.json ] || ${PYTHON:-python} ../tools/fetch_osm_exits.py
# 행정동 경계(통계청 SGIS 기반, github.com/vuski/admdongkor, 공공누리 1유형·CC BY 4.0)
ADMV=ver20261001
mkdir -p admdong && [ -f admdong/HangJeongDong_$ADMV.geojson ] || curl -sfL -o admdong/HangJeongDong_$ADMV.geojson https://raw.githubusercontent.com/vuski/admdongkor/master/$ADMV/HangJeongDong_$ADMV.geojson
mkdir -p dem
read X0 X1 Y0 Y1 < <(${PYTHON:-python} ../tools/region.py dem)
for x in $(seq $X0 $X1); do for y in $(seq $Y0 $Y1); do
  [ -f dem/${x}_${y}.png ] || curl -sf -o dem/${x}_${y}.png https://s3.amazonaws.com/elevation-tiles-prod/terrarium/13/$x/$y.png
done; done
echo "raw data ready"

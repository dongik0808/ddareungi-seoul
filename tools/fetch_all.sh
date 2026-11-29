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
mkdir -p dem
for x in $(seq 6980 6990); do for y in $(seq 3167 3176); do
  [ -f dem/${x}_${y}.png ] || curl -sf -o dem/${x}_${y}.png https://s3.amazonaws.com/elevation-tiles-prod/terrarium/13/$x/$y.png
done; done
echo "raw data ready"

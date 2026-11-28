#!/bin/bash
# Re-download raw source data (Overture Maps + terrain tiles) into raw/. ~180MB, a few minutes.
set -e
cd "$(dirname "$0")/../raw"
P="python ../tools/fetch_overture.py"
$P transportation segment segment.parquet
$P buildings building building.parquet id,geometry,bbox,names,height,num_floors,class,subtype
$P base water water.parquet
$P base land_use land_use.parquet
$P base land land.parquet id,geometry,bbox,subtype,class,names
$P base land_cover land_cover.parquet id,geometry,bbox,subtype
$P base infrastructure infra.parquet
$P places place place.parquet
$P divisions division_area division_area.parquet
mkdir -p dem
for x in $(seq 6980 6990); do for y in $(seq 3167 3176); do
  [ -f dem/${x}_${y}.png ] || curl -sf -o dem/${x}_${y}.png https://s3.amazonaws.com/elevation-tiles-prod/terrarium/13/$x/$y.png
done; done
echo "raw data ready"

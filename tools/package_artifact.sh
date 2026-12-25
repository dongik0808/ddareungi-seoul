#!/bin/bash
# Package web/ for publishing as a Claude Artifact (artifacts don't serve .bin, so gzip data is base64-wrapped as .txt).
set -e
cd "$(dirname "$0")/.."
rm -rf dist/artifact && mkdir -p dist/artifact/data
for f in web/data/*.bin; do base64 < "$f" | tr -d '\n' > "dist/artifact/data/$(basename "$f" .bin).txt"; done
if [ -d web/data/shops ]; then mkdir -p dist/artifact/data/shops; for f in web/data/shops/*.bin; do base64 < "$f" | tr -d '\n' > "dist/artifact/data/shops/$(basename "$f" .bin).txt"; done; fi
if [ -d web/data/rtms ]; then
  mkdir -p dist/artifact/data/rtms
  for f in web/data/rtms/*.bin; do base64 < "$f" | tr -d '\n' > "dist/artifact/data/rtms/$(basename "$f" .bin).txt"; done
fi
cp web/data/meta.json web/data/overview.jpg dist/artifact/data/
if [ -f web/music/playlist.json ]; then mkdir -p dist/artifact/music && find web/music -maxdepth 1 -type f ! -name README.md -exec cp {} dist/artifact/music/ \; ; fi
sed "s/const DATA_EXT = '.bin'/const DATA_EXT = '.txt'/" web/index.html > dist/artifact/index.html
cp web/gfx.js web/shops.js dist/artifact/ && cp -r web/gfx dist/artifact/
du -sh dist/artifact

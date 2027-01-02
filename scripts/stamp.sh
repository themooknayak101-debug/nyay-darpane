#!/usr/bin/env bash
# प्रकाशन से पहले ऐप-कोड की छाप index.html और data/version.json में लिखता है (GitHub Actions में; स्थानीय रूप से न चलाएँ)
set -euo pipefail
cd "$(dirname "$0")/.."
v=$(cat index.html poster.js sw.js manifest.webmanifest | sha256sum | cut -c1-12)
sed -i "s/<meta name=\"app-version\" content=\"dev\">/<meta name=\"app-version\" content=\"$v\">/" index.html
grep -q "name=\"app-version\" content=\"$v\"" index.html
mkdir -p data
printf '{"v":"%s"}' "$v" > data/version.json
echo "संस्करण: $v"

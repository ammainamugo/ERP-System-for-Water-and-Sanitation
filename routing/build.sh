#!/usr/bin/env bash
# Our own routing servers (v4.10.1): builds OSRM road graphs for car, foot and bicycle from the OpenStreetMap extract of
# Kenya and switches the running servers to them. Run it once to set up, then monthly (cron) to pick up new roads.
#
#   ./routing/build.sh                 # download the latest extract, build all three, switch, restart
#   OSM_REGION=africa/kenya PROFILES="car foot" ./routing/build.sh
#
# Needs: docker, about 4 GB of free memory while building and ~3 GB of disk. Serving needs well under 1 GB per profile.
set -euo pipefail
cd "$(dirname "$0")"
REGION="${OSM_REGION:-africa/kenya}"                 # any Geofabrik region path, e.g. africa/tanzania
NAME="$(basename "$REGION")"
PROFILES="${PROFILES:-car foot bicycle}"
IMAGE="${OSRM_IMAGE:-ghcr.io/project-osrm/osrm-backend:${OSRM_VERSION:-v26.10.0}}"
URL="${OSM_PBF_URL:-https://download.geofabrik.de/${REGION}-latest.osm.pbf}"
STAMP="$(date +%Y%m%d-%H%M)"
WORK="data/$STAMP"

if ! docker image inspect "$IMAGE" >/dev/null 2>&1 && ! docker pull "$IMAGE"; then
  echo "!! $IMAGE could not be pulled; using ghcr.io/project-osrm/osrm-backend:latest (set OSRM_VERSION to pin one)"
  IMAGE="ghcr.io/project-osrm/osrm-backend:latest"; docker pull "$IMAGE"
fi

mkdir -p "$WORK"
echo "== downloading $URL"
curl -fL --retry 3 -o "$WORK/$NAME.osm.pbf" "$URL"
# Geofabrik publishes an .md5 next to each extract: check the download is whole
if curl -fsL "$URL.md5" -o "$WORK/$NAME.osm.pbf.md5"; then
  (cd "$WORK" && sed "s/ .*\$/  $NAME.osm.pbf/" "$NAME.osm.pbf.md5" | md5sum -c -) || { echo "!! checksum mismatch"; exit 1; }
fi

for P in $PROFILES; do
  D="$WORK/$P"; mkdir -p "$D"; ln -f "$WORK/$NAME.osm.pbf" "$D/$NAME.osm.pbf"
  echo "== $P: extract, partition, customize (MLD)"
  docker run --rm -v "$PWD/$D:/data" "$IMAGE" osrm-extract -p "/opt/$P.lua" --data_version "$STAMP" "/data/$NAME.osm.pbf"
  docker run --rm -v "$PWD/$D:/data" "$IMAGE" osrm-partition "/data/$NAME.osrm"
  docker run --rm -v "$PWD/$D:/data" "$IMAGE" osrm-customize "/data/$NAME.osrm"
  rm -f "$D/$NAME.osm.pbf"
done
rm -f "$WORK/$NAME.osm.pbf"

# smoke test before switching: a short route in Naivasha must come back Ok
for P in $PROFILES; do
  CID=$(docker run -d --rm -v "$PWD/$WORK/$P:/data" -p 127.0.0.1::5000 "$IMAGE" osrm-routed --algorithm mld "/data/$NAME.osrm")
  sleep 4; PORT=$(docker port "$CID" 5000 | head -1 | sed 's/.*://')
  if ! curl -fs "http://127.0.0.1:$PORT/route/v1/x/${TEST_POINTS:-36.4300,-0.7170;36.4420,-0.7240}?overview=false" | grep -q '"code":"Ok"'; then
    docker stop "$CID" >/dev/null; echo "!! $P graph did not answer a test route; the running servers are left as they were"; exit 1
  fi
  docker stop "$CID" >/dev/null
done

echo "$REGION $STAMP" > "$WORK/VERSION"
ln -sfn "$STAMP" data/current.new && mv -T data/current.new data/current
# the compose services read ./routing/data/current/<profile>/<name>.osrm
cd .. && docker compose --profile routing up -d --force-recreate osrm-car osrm-foot osrm-bike
# keep the two newest builds
cd routing && ls -1d data/2* | sort | head -n -2 | xargs -r rm -rf
echo "== routing servers now on $REGION $STAMP"

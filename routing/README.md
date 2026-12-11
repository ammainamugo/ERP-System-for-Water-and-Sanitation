# Our own routing servers (OSRM)

Directions in every app (back office, staff app, customer apps) are worked out by **our own** OSRM servers, one per mode
of travel, built from the OpenStreetMap extract of Kenya. The apps ask the billing server
(`/api/public/maps/route/...`), which asks our OSRM; if ours is down or not built yet, the public FOSSGIS servers answer
(Admin → Settings → Maps decides: *ours, then public* · *ours only* · *public only*).

## Set up (once)

```bash
./routing/build.sh                       # downloads Kenya, builds car / foot / bicycle, starts the servers
```

then in `.env` (already the default in docker-compose.yml when the routing profile runs):

```
OSRM_CAR_URL=http://osrm-car:5000
OSRM_FOOT_URL=http://osrm-foot:5000
OSRM_BIKE_URL=http://osrm-bike:5000
```

and start the app with the profile: `docker compose --profile routing up -d`.
Check **Admin → Settings → Maps → Test the routing servers**: each mode shows *ours ✓* with the map date.

## Keep it fresh

New roads appear in OpenStreetMap every week. Rebuild monthly — the new graph is built and tested beside the running one
and only then switched in (a failed build leaves the servers untouched):

```
# crontab -e   (03:30 on the 1st of each month)
30 3 1 * *  cd /opt/billing-system && ./routing/build.sh >> routing/build.log 2>&1
```

## Options

| Variable | Default | |
|---|---|---|
| `OSM_REGION` | `africa/kenya` | any Geofabrik region path (a smaller or larger area) |
| `PROFILES` | `car foot bicycle` | which graphs to build |
| `OSRM_VERSION` | `v26.10.0` | OSRM image tag (falls back to `latest` if that tag cannot be pulled) |
| `OSM_PBF_URL` | Geofabrik | a different extract source |
| `OSM_NAME` | `kenya` | the extract name the servers load (set in `.env` when `OSM_REGION` is not Kenya) |
| `TEST_POINTS` | two points in Naivasha | the smoke-test route (lon,lat;lon,lat) |

Resources: building Kenya needs about 4 GB of memory for a few minutes per profile; serving needs much less. Improving the
map itself (missing estate roads) is done on openstreetmap.org — the next monthly build picks it up.

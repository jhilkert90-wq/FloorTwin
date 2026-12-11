#!/bin/bash
# FloorTwin add-on entry point: web dashboard (ingress 3001 + direct 8099), legacy dashboard, control loop.
set -u
cd /app
mkdir -p /config/floortwin
echo "[FloorTwin] starting legacy dashboard on :3002 (/legacy)"
streamlit run floortwin/dashboard/app.py --server.port=3002 --server.address=127.0.0.1 \
    --server.baseUrlPath=legacy \
    --server.headless=true --server.enableCORS=false --server.enableXsrfProtection=false \
    --server.maxUploadSize=1024 \
    --browser.gatherUsageStats=false >> /config/floortwin/dashboard.log 2>&1 &
echo "[FloorTwin] starting web dashboard on :3001 (ingress) and :8099"
(
    while true; do
        python3 -m floortwin.web >> /config/floortwin/web.log 2>&1
        echo "[FloorTwin] web dashboard exited (rc=$?) – restart in 10 s"
        sleep 10
    done
) &
while true; do
    echo "[FloorTwin] starting control loop"
    python3 -m floortwin
    echo "[FloorTwin] control loop exited (rc=$?) – restart in 30 s"
    sleep 30
done

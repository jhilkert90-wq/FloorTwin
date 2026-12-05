#!/bin/bash
# FloorTwin add-on entry point: dashboard (ingress) + control loop.
set -u
cd /app
mkdir -p /config/floortwin
echo "[FloorTwin] starting dashboard on :3001"
streamlit run floortwin/dashboard/app.py --server.port=3001 --server.address=0.0.0.0 \
    --server.headless=true --server.enableCORS=false --server.enableXsrfProtection=false \
    --server.maxUploadSize=1024 \
    --browser.gatherUsageStats=false >> /config/floortwin/dashboard.log 2>&1 &
while true; do
    echo "[FloorTwin] starting control loop"
    python3 -m floortwin
    echo "[FloorTwin] control loop exited (rc=$?) – restart in 30 s"
    sleep 30
done

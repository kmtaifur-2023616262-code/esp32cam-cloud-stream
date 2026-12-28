import os
import time
import asyncio
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI()

# Allow CamPulse (AI Studio / PWA / any origin) to read /stats & /stream
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

UPLOAD_TOKEN  = os.environ.get("UPLOAD_TOKEN", "cube_upload_123")
VIEW_PASSWORD = os.environ.get("VIEW_PASSWORD", "1234")

# Shared latest frame in memory (requires uvicorn --workers 1)
latest_frame: bytes | None = None
frame_id: int = 0
last_upload_time: float = 0.0
fps_counter: int = 0
fps_start: float = time.time()
current_fps: float = 0.0
frame_event = asyncio.Event()

HTML_PAGE = """
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ESP32-CAM Live Cloud (WS)</title>
<style>
  body{font-family:sans-serif;margin:0;padding:16px;background:#0f1115;color:#fff;text-align:center}
  .card{max-width:480px;margin:0 auto;background:#1a1d24;padding:16px;border-radius:12px}
  #cam{width:100%;max-width:440px;height:auto;border:2px solid #333;border-radius:8px;background:#000}
  .status{margin-top:10px;font-size:13px;color:#ccc}
  input{padding:8px 10px;border-radius:6px;border:1px solid #444;background:#111;color:#fff}
  button{padding:8px 16px;border:none;border-radius:6px;background:#1c7ed6;color:#fff;cursor:pointer}
</style>
</head>
<body>
<div class="card">
  <h3>ESP32-CAM Cloud (WebSocket Fast)</h3>
  __BODY__
</div>
</body>
</html>
"""

def update_frame(data: bytes):
    global latest_frame, frame_id, last_upload_time, fps_counter, fps_start, current_fps
    now = time.time()
    latest_frame = data
    frame_id += 1
    last_upload_time = now
    fps_counter += 1
    elapsed = now - fps_start
    if elapsed >= 1.5:
        current_fps = fps_counter / elapsed
        fps_counter = 0
        fps_start = now
    frame_event.set()
    frame_event.clear()

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.get("/", response_class=HTMLResponse)
async def index(pw: str = ""):
    if pw == VIEW_PASSWORD:
        body = f"""
        <img id="cam" src="/stream?pw={pw}">
        <div class="status" id="st">LIVE | FPS: 0.0</div>
        <script>
          setInterval(async () => {{
            try {{
              const r = await fetch('/stats?pw={pw}&t=' + Date.now());
              const d = await r.json();
              document.getElementById('st').textContent = (d.online ? 'LIVE' : 'OFFLINE') + ' | FPS: ' + d.fps.toFixed(1);
            }} catch(e) {{}}
          }}, 1200);
        </script>
        """
    else:
        msg = '<p style="color:#ff6b6b">Wrong password!</p>' if pw else ''
        body = f'<form method="GET" action="/"><input type="password" name="pw" placeholder="Password" required> <button type="submit">Watch</button></form>{msg}'
    return HTML_PAGE.replace("__BODY__", body)

# NEW: Ultra-fast binary WebSocket upload endpoint for ESP32-CAM
@app.websocket("/ws/upload")
async def ws_upload(websocket: WebSocket, token: str = ""):
    if token != UPLOAD_TOKEN:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    try:
        while True:
            data = await websocket.receive_bytes()
            if data and len(data) > 100:
                update_frame(data)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass

# Backward compatibility: old HTTP POST upload still works
@app.post("/upload")
async def http_upload(request: Request, token: str = ""):
    hdr_token = request.headers.get("X-Token") or token
    if hdr_token != UPLOAD_TOKEN:
        raise HTTPException(status_code=401, detail="Unauthorized")
    data = await request.body()
    if not data or len(data) < 100:
        raise HTTPException(status_code=400, detail="Empty frame")
    update_frame(data)
    return "OK"

@app.get("/stats")
async def stats(pw: str = ""):
    if pw != VIEW_PASSWORD:
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    online = (time.time() - last_upload_time) < 5.0
    return {"online": online, "fps": round(current_fps, 1) if online else 0.0}

async def mjpeg_generator():
    last_sent = -1
    while True:
        if frame_id == last_sent:
            try:
                await asyncio.wait_for(frame_event.wait(), timeout=1.5)
            except asyncio.TimeoutError:
                continue
        if latest_frame is None or frame_id == last_sent:
            continue
        frame = latest_frame
        last_sent = frame_id
        yield (
            b"--frame\r\n"
            b"Content-Type: image/jpeg\r\n"
            b"Content-Length: " + str(len(frame)).encode() + b"\r\n\r\n" +
            frame + b"\r\n"
        )

@app.get("/stream")
async def stream(pw: str = ""):
    if pw != VIEW_PASSWORD:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return StreamingResponse(
        mjpeg_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )

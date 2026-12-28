import os
import time
import threading
from flask import Flask, Response, request, jsonify, render_template_string

app = Flask(__name__)
@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Token"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response
# Security keys (Render Dashboard -> Environment Variables e change korte parbe)
UPLOAD_TOKEN  = os.environ.get("UPLOAD_TOKEN", "cube_upload_123")
VIEW_PASSWORD = os.environ.get("VIEW_PASSWORD", "1234")

# Shared latest frame in memory (requires gunicorn --workers 1!)
cond = threading.Condition()
latest_frame = None
frame_id = 0
last_upload_time = 0.0
fps_counter = 0
fps_start = time.time()
current_fps = 0.0

HTML_PAGE = """
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ESP32-CAM Live Cloud</title>
<style>
  body{font-family:sans-serif;margin:0;padding:16px;background:#0f1115;color:#fff;text-align:center}
  .card{max-width:480px;margin:0 auto;background:#1a1d24;padding:16px;border-radius:12px;box-shadow:0 4px 18px rgba(0,0,0,0.4)}
  h3{margin:0 0 10px}
  #cam{width:100%;max-width:440px;height:auto;border:2px solid #333;border-radius:8px;background:#000;min-height:180px}
  .status{margin-top:10px;font-size:13px;color:#ccc}
  .dot{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px;background:#e03131}
  .dot.live{background:#2f9e44}
  input{padding:8px 10px;border-radius:6px;border:1px solid #444;background:#111;color:#fff;font-size:14px}
  button{padding:8px 16px;border:none;border-radius:6px;background:#1c7ed6;color:#fff;font-size:14px;cursor:pointer;margin-left:6px}
</style>
</head>
<body>
<div class="card">
  <h3>ESP32-CAM Worldwide Live</h3>
  {% if auth %}
    <img id="cam" src="/stream?pw={{ pw }}" alt="Waiting for camera stream...">
    <div class="status">
      <span class="dot" id="dot"></span>
      <span id="state">Waiting...</span> | FPS: <b id="fps">0.0</b>
    </div>
    <script>
      const dot = document.getElementById('dot');
      const state = document.getElementById('state');
      const fps = document.getElementById('fps');
      const cam = document.getElementById('cam');
      cam.onerror = () => setTimeout(() => { cam.src = '/stream?pw={{ pw }}&t=' + Date.now(); }, 1500);
      setInterval(async () => {
        try {
          const r = await fetch('/stats?pw={{ pw }}&t=' + Date.now());
          const d = await r.json();
          if (d.online) {
            dot.className = 'dot live';
            state.textContent = 'LIVE';
          } else {
            dot.className = 'dot';
            state.textContent = 'OFFLINE (No signal)';
          }
          fps.textContent = d.fps.toFixed(1);
        } catch (e) {}
      }, 1500);
    </script>
  {% else %}
    <form method="GET" action="/" style="margin:20px 0">
      <input type="password" name="pw" placeholder="Enter password" required>
      <button type="submit">Watch</button>
    </form>
    {% if wrong %}<p style="color:#ff6b6b;font-size:13px">Wrong password!</p>{% endif %}
  {% endif %}
</div>
</body>
</html>
"""

@app.route("/health")
def health():
    return "OK", 200

@app.route("/")
def index():
    pw = request.args.get("pw", "")
    if pw == VIEW_PASSWORD:
        return render_template_string(HTML_PAGE, auth=True, pw=pw, wrong=False)
    return render_template_string(HTML_PAGE, auth=False, pw="", wrong=bool(pw))

@app.route("/upload", methods=["POST"])
def upload():
    global latest_frame, frame_id, last_upload_time, fps_counter, fps_start, current_fps

    token = request.headers.get("X-Token") or request.args.get("token", "")
    if token != UPLOAD_TOKEN:
        return "Unauthorized", 401

    data = request.get_data()
    if not data or len(data) < 100:
        return "Empty frame", 400

    now = time.time()
    with cond:
        latest_frame = data
        frame_id += 1
        last_upload_time = now
        fps_counter += 1
        elapsed = now - fps_start
        if elapsed >= 2.0:
            current_fps = fps_counter / elapsed
            fps_counter = 0
            fps_start = now
        cond.notify_all()

    return "OK", 200

@app.route("/stats")
def stats():
    if request.args.get("pw", "") != VIEW_PASSWORD:
        return jsonify({"error": "Unauthorized"}), 401
    online = (time.time() - last_upload_time) < 5.0
    return jsonify({"online": online, "fps": current_fps if online else 0.0})

def gen_frames():
    last_sent = -1
    while True:
        with cond:
            if frame_id == last_sent:
                cond.wait(timeout=1.5)
            if latest_frame is None or frame_id == last_sent:
                continue
            frame = latest_frame
            last_sent = frame_id

        yield (b"--frame\r\n"
               b"Content-Type: image/jpeg\r\n"
               b"Content-Length: " + str(len(frame)).encode() + b"\r\n\r\n" +
               frame + b"\r\n")

@app.route("/stream")
def stream():
    if request.args.get("pw", "") != VIEW_PASSWORD:
        return "Unauthorized", 401
    return Response(
        gen_frames(),
        mimetype="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    )

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, threaded=True)

import cv2
import time
import threading
import requests
import subprocess
import numpy as np
import csv
import os
import bcrypt
import random

from datetime import datetime
from flask import Flask, Response, request, redirect, session
from picamera2 import Picamera2

# =========================
# CONFIG
# =========================

BOT_TOKEN = "8514079832:AAFAIwIiEDwx7WEilbYYVcuz1s7aUJ3C9Fw"
CHAT_ID = "-5264882505"

WIDTH = 1280
HEIGHT = 720
FPS = 20

RECORD_SEC = 8
ALERT_COOLDOWN = 10
THRESHOLD = 1.5

USERNAME = "admin"
PASSWORD_HASH = b"$2b$12$nu7LjuYgPpo7XmJLNYznwupI72rp6eOxgO/s1os5moLGWN9dk.TkK"

SECRET_KEY = "CCTV_SECRET_2026"

VIDEO_DIR = "videos"
os.makedirs(VIDEO_DIR, exist_ok=True)

# =========================
# FLASK
# =========================

app = Flask(__name__)
app.secret_key = SECRET_KEY

# =========================
# CAMERA
# =========================

picam2 = Picamera2()

config = picam2.create_video_configuration(
    main={
        "size": (WIDTH, HEIGHT),
        "format": "RGB888"
    }
)

picam2.configure(config)
picam2.start()

latest_frame = None
frame_lock = threading.Lock()

last_gray = None
last_alert = 0

session_http = requests.Session()

# =========================
# DOUBLE AUTH
# =========================

pending_codes = {}

def send_telegram_code(code):

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    message = (
        "🔐 CODE DOUBLE AUTHENTIFICATION\n\n"
        f"Code : {code}\n\n"
        "Si ce n'est pas vous, ignorez."
    )

    try:

        session_http.post(
            url,
            data={
                "chat_id": CHAT_ID,
                "text": message
            },
            timeout=30
        )

        print("✅ Code 2FA envoyé Telegram")

    except Exception as e:

        print("Telegram 2FA error:", e)

# =========================
# LOGIN CHECK
# =========================

def is_auth():

    return session.get("auth", False)

# =========================
# CAMERA THREAD
# =========================

def camera_thread():

    global latest_frame

    print("🟢 CAMERA STARTED")

    while True:

        try:

            frame = picam2.capture_array()

            with frame_lock:
                latest_frame = frame

        except Exception as e:

            print("Camera error:", e)
            time.sleep(1)

# =========================
# MOTION DETECTION
# =========================

def detect_motion(frame):

    global last_gray

    gray = cv2.cvtColor(
        frame,
        cv2.COLOR_RGB2GRAY
    )

    gray = cv2.GaussianBlur(
        gray,
        (21, 21),
        0
    )

    if last_gray is None:

        last_gray = gray
        return False, 0

    diff = cv2.absdiff(
        last_gray,
        gray
    )

    thresh = cv2.threshold(
        diff,
        25,
        255,
        cv2.THRESH_BINARY
    )[1]

    percent = (
        cv2.countNonZero(thresh)
        /
        (WIDTH * HEIGHT)
    ) * 100

    last_gray = gray

    return percent > THRESHOLD, percent

# =========================
# SAVE HISTORY
# =========================

def save_alert(score, filename):

    with open(
        "historique_alertes.csv",
        "a",
        newline=""
    ) as f:

        writer = csv.writer(f)

        now = datetime.now()

        writer.writerow([
            now.strftime("%Y-%m-%d"),
            now.strftime("%H:%M:%S"),
            round(score, 2),
            filename
        ])

# =========================
# TELEGRAM VIDEO
# =========================

def send_video(path, score):

    def worker():

        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendVideo"

        now = datetime.now().strftime(
            "%Y-%m-%d %H:%M:%S"
        )

        for i in range(3):

            try:

                with open(path, "rb") as f:

                    session_http.post(
                        url,
                        data={
                            "chat_id": CHAT_ID,
                            "caption":
                                f"🚨 Mouvement détecté\n"
                                f"🕒 {now}\n"
                                f"Score: {round(score,2)}%"
                        },
                        files={
                            "video": f
                        },
                        timeout=120
                    )

                print("✅ Telegram video sent")

                return

            except Exception as e:

                print("Telegram error:", e)

                time.sleep(5)

    threading.Thread(
        target=worker,
        daemon=True
    ).start()

# =========================
# RECORD VIDEO
# =========================

def record_video(path, score):

    print("🎥 RECORDING...")

    cmd = [

        "ffmpeg",

        "-y",

        "-f", "rawvideo",

        "-pix_fmt", "rgb24",

        "-s", f"{WIDTH}x{HEIGHT}",

        "-r", str(FPS),

        "-i", "-",

        "-an",

        "-c:v", "libx264",

        "-preset", "ultrafast",

        "-tune", "zerolatency",

        "-b:v", "2500k",

        "-pix_fmt", "yuv420p",

        "-movflags", "+faststart",

        path
    ]

    process = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE
    )

    start = time.time()

    while time.time() - start < RECORD_SEC:

        with frame_lock:
            frame = latest_frame

        if frame is None:
            continue

        try:

            frame = cv2.resize(
                frame,
                (WIDTH, HEIGHT)
            )

            frame = cv2.cvtColor(
                frame,
                cv2.COLOR_BGR2RGB
            )

            frame = np.ascontiguousarray(
                frame,
                dtype=np.uint8
            )

            process.stdin.write(
                frame.tobytes()
            )

        except Exception as e:

            print("FFmpeg error:", e)
            break

        time.sleep(1 / FPS)

    try:
        process.stdin.close()
    except:
        pass

    process.wait()

    print("✅ VIDEO SAVED")

    save_alert(score, path)

    send_video(path, score)

# =========================
# MOTION LOOP
# =========================

def motion_loop():

    global last_alert

    print("🟢 MOTION STARTED")

    while True:

        with frame_lock:
            frame = latest_frame

        if frame is None:

            time.sleep(0.1)
            continue

        motion, score = detect_motion(frame)

        if motion:

            now = time.time()

            if now - last_alert > ALERT_COOLDOWN:

                filename = os.path.join(
                    VIDEO_DIR,
                    "video_" +
                    datetime.now().strftime(
                        "%Y-%m-%d_%H-%M-%S"
                    ) +
                    ".mp4"
                )

                print(
                    f"🚨 MOTION DETECTED {score:.2f}%"
                )

                threading.Thread(
                    target=record_video,
                    args=(filename, score),
                    daemon=True
                ).start()

                last_alert = now

        time.sleep(0.05)

# =========================
# LIVE STREAM
# =========================

def generate():

    while True:

        with frame_lock:
            frame = latest_frame

        if frame is None:
            continue

        _, buffer = cv2.imencode(
            ".jpg",
            frame
        )

        yield (
            b"--frame\r\n"
            b"Content-Type: image/jpeg\r\n\r\n" +
            buffer.tobytes() +
            b"\r\n"
        )

# =========================
# LOGIN PAGE
# =========================

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        username = request.form.get("username")
        password = request.form.get("password")

        if username == USERNAME and bcrypt.checkpw(
            password.encode(),
            PASSWORD_HASH
        ):

            code = str(random.randint(100000, 999999))

            session["pending_2fa"] = code

            send_telegram_code(code)

            return redirect("/verify")

        return "❌ Mauvais identifiants"

    return """
    <html>

    <body style="background:#111;color:white;text-align:center;font-family:Arial;">

        <h2>🔐 CCTV LOGIN</h2>

        <form method="POST">

            <input name="username" placeholder="Username">

            <br><br>

            <input type="password" name="password" placeholder="Password">

            <br><br>

            <button>Login</button>

        </form>

    </body>

    </html>
    """

# =========================
# VERIFY 2FA
# =========================

@app.route("/verify", methods=["GET", "POST"])
def verify():

    if request.method == "POST":

        code = request.form.get("code")

        if code == session.get("pending_2fa"):

            session["auth"] = True

            session.pop("pending_2fa", None)

            return redirect("/")

        return "❌ Mauvais code"

    return """
    <html>

    <body style="background:#111;color:white;text-align:center;font-family:Arial;">

        <h2>📲 DOUBLE AUTHENTIFICATION</h2>

        <p>Un code a été envoyé sur Telegram</p>

        <form method="POST">

            <input name="code" placeholder="6-digit code">

            <br><br>

            <button>Verify</button>

        </form>

    </body>

    </html>
    """

# =========================
# LOGOUT
# =========================

@app.route("/logout")
def logout():

    session.clear()

    return redirect("/login")

# =========================
# DASHBOARD
# =========================

@app.route("/")
def index():

    if not is_auth():
        return redirect("/login")

    return """
    <html>

    <head>

    <style>

    body{
        margin:0;
        background:#0f0f0f;
        color:white;
        font-family:Arial;
        text-align:center;
    }

    header{
        background:#1a1a1a;
        padding:20px;
        font-size:24px;
    }

    .card{
        margin:20px auto;
        background:#1c1c1c;
        width:95%;
        padding:20px;
        border-radius:15px;
        box-shadow:0 0 20px black;
    }

    img{
        border-radius:15px;
        width:90%;
    }

    a{
        color:white;
        text-decoration:none;
    }

    </style>

    </head>

    <body>

        <header>
            📡 CCTV PRO SECURE
        </header>

        <div class="card">

            <h2>🎥 LIVE CAMERA</h2>

            <img src="/video">

        </div>

        <div class="card">

            <a href="/logout">
                🚪 Logout
            </a>

        </div>

    </body>

    </html>
    """

# =========================
# VIDEO STREAM
# =========================

@app.route("/video")
def video():

    if not is_auth():
        return redirect("/login")

    return Response(
        generate(),
        mimetype="multipart/x-mixed-replace; boundary=frame"
    )

# =========================
# START THREADS
# =========================

threading.Thread(
    target=camera_thread,
    daemon=True
).start()

threading.Thread(
    target=motion_loop,
    daemon=True
).start()

# =========================
# START SERVER
# =========================

print("🟢 CCTV SYSTEM READY")

app.run(
    host="0.0.0.0",
    port=5000,
    threaded=True
)

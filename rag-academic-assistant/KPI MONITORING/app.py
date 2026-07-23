from fastapi import FastAPI
from fastapi.responses import HTMLResponse
import psycopg2

app = FastAPI(title="AI Dashboard")

# ===========================
# KONFIGURASI DATABASE
# ===========================

conn = psycopg2.connect(
    host="127.0.0.1",
    port=5432,
    database="asisten_log",
    user="root",
    password="password"
)

# ===========================
# DASHBOARD HTML
# ===========================

@app.get("/", response_class=HTMLResponse)
def dashboard():
    with open("dashboard.html", "r", encoding="utf-8") as f:
        return f.read()

# ===========================
# API DASHBOARD
# ===========================

@app.get("/api/dashboard")
def dashboard_data():

    cur = conn.cursor()

    # ================= KPI =================

    cur.execute("""
        SELECT
            COUNT(*),
            COALESCE(SUM(token_total),0),
            COALESCE(AVG(durasi_ms),0),
            COALESCE(SUM(
                token_prompt*0.002 +
                token_jawaban*0.004 +
                token_nalar*0.001
            ),0)
        FROM log_percakapan
    """)

    total_chat, total_token, avg_duration, cost = cur.fetchone()

    # ================= DAILY =================

    cur.execute("""
        SELECT
            DATE(waktu),
            COUNT(*)
        FROM log_percakapan
        GROUP BY DATE(waktu)
        ORDER BY DATE(waktu)
    """)

    daily = []

    for row in cur.fetchall():
        daily.append({
            "tanggal": str(row[0]),
            "jumlah": row[1]
        })

    # ================= CHANNEL =================

    cur.execute("""
        SELECT
            kanal,
            COUNT(*)
        FROM log_percakapan
        GROUP BY kanal
    """)

    channel = []

    for row in cur.fetchall():
        channel.append({
            "kanal": row[0],
            "jumlah": row[1]
        })

    # ================= TOP QUESTION =================

    cur.execute("""
        SELECT
            pertanyaan,
            COUNT(*)
        FROM log_percakapan
        GROUP BY pertanyaan
        ORDER BY COUNT(*) DESC
        LIMIT 5
    """)

    questions = []

    for row in cur.fetchall():
        questions.append({
            "pertanyaan": row[0],
            "jumlah": row[1]
        })

    cur.close()

    return {
        "summary": {
            "total_chat": total_chat,
            "total_token": total_token,
            "avg_duration": round(avg_duration,2),
            "cost": round(cost,2)
        },
        "daily": daily,
        "channel": channel,
        "questions": questions
    }
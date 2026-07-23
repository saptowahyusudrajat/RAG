# AI Dashboard Monitoring (FastAPI + PostgreSQL)

Dashboard sederhana untuk memonitor penggunaan AI menggunakan **FastAPI**, **PostgreSQL**, dan **HTML**.

Project ini dibuat sebagai media praktikum untuk mempelajari bagaimana mengambil data dari database PostgreSQL, menyajikannya melalui REST API menggunakan FastAPI, kemudian menampilkannya dalam bentuk dashboard berbasis web.

---

# Arsitektur Sistem

```text
                +----------------------+
                |     PostgreSQL       |
                |----------------------|
                | Database             |
                | asisten_log          |
                |                      |
                | log_percakapan       |
                +----------+-----------+
                           |
                           | SQL Query
                           |
                +----------v-----------+
                |       FastAPI        |
                |----------------------|
                | REST API             |
                |                      |
                | /api/dashboard       |
                +----------+-----------+
                           |
                           | JSON
                           |
                +----------v-----------+
                |    dashboard.html    |
                |----------------------|
                | Bootstrap            |
                | Chart.js             |
                +----------------------+
```

---

# Struktur Project

```text
ai-dashboard/
│
├── app.py
├── dashboard.html
├── requirements.txt
└── README.md
```

---

# Teknologi

## Backend

- FastAPI
- Uvicorn
- psycopg2

## Frontend

- HTML5
- Bootstrap 5
- Chart.js
- JavaScript

## Database

- PostgreSQL

---

# Persiapan Database

Pastikan PostgreSQL sudah berjalan.

Gunakan konfigurasi berikut.

| Parameter | Nilai |
|-----------|--------|
| Host | 127.0.0.1 |
| Port | 5432 |
| Database | asisten_log |
| Username | (sesuaikan)|
| Password | (sesuaikan) |

Tabel yang digunakan

```
log_percakapan
```

---

# Instalasi

Clone repository.

```bash
git clone <url_repository>

cd ai-dashboard
```

Install dependency.

```bash
pip install -r requirements.txt
```

---

# Menjalankan Aplikasi

Jalankan FastAPI.

```bash
uvicorn app:app --reload
```

Jika berhasil akan muncul tampilan seperti berikut.

```
INFO:     Started server process
INFO:     Uvicorn running on http://127.0.0.1:8000
```

---

# Membuka Dashboard

Buka browser.

```
http://localhost:8000
```

---

# REST API

Dashboard mengambil data dari endpoint berikut.

```
GET /api/dashboard
```

Contoh response

```json
{
  "summary": {
    "total_chat": 120,
    "total_token": 450000,
    "avg_duration": 1250,
    "cost": 12500
  },
  "daily": [],
  "channel": [],
  "questions": []
}
```

---

# Fitur Dashboard

Dashboard menampilkan beberapa metrik utama.

## KPI

- Total Percakapan
- Total Token
- Estimasi Biaya AI
- Rata-rata Durasi Respon

## Grafik

- Percakapan per Hari
- Distribusi Kanal

## Tabel

- Top 5 Pertanyaan

---

# Perhitungan Biaya AI

Biaya dihitung menggunakan simulasi tarif berikut.

| Jenis Token | Tarif |
|-------------|-------:|
| Prompt | Rp0,002 |
| Completion | Rp0,004 |
| Reasoning | Rp0,001 |

Rumus

```text
Biaya Prompt
=
token_prompt × 0.002

Biaya Completion
=
token_jawaban × 0.004

Biaya Reasoning
=
token_nalar × 0.001

Total Biaya
=
Biaya Prompt
+
Biaya Completion
+
Biaya Reasoning
```

---

# Tujuan Praktikum

Setelah menyelesaikan project ini peserta diharapkan mampu:

- Menghubungkan Python dengan PostgreSQL.
- Mengambil data menggunakan SQL.
- Membuat REST API menggunakan FastAPI.
- Mengakses REST API menggunakan JavaScript (Fetch API).
- Menampilkan data pada halaman HTML.
- Membuat dashboard sederhana menggunakan Chart.js.
- Menghitung estimasi biaya penggunaan AI.

---

# Dependency

Isi file `requirements.txt`

```text
fastapi
uvicorn
psycopg2-binary
```

---

# Menjalankan Project

```bash
pip install -r requirements.txt

uvicorn app:app --reload
```

Buka browser.

```
http://localhost:8000
```

---

# Screenshot (Contoh)

Dashboard akan menampilkan:

- 📊 Total Percakapan
- 🔢 Total Token
- 💰 Total Biaya AI
- ⏱️ Rata-rata Durasi
- 📈 Grafik Percakapan per Hari
- 🥧 Grafik Distribusi Kanal
- 📋 Top 5 Pertanyaan

---

# Pengembangan Selanjutnya

Peserta dapat mengembangkan dashboard dengan menambahkan fitur berikut.

Fitur Dashboard

Dashboard yang akan dibuat meliputi:

Ringkasan
-Total Percakapan
-Total Token
-Prompt Token
-Completion Token
-Reasoning Token
-Total Biaya AI
-Rata-rata Durasi
-Total Error

Grafik
-Percakapan per Hari
-Token per Hari
-Biaya AI per Hari
-Distribusi Kanal
-Distribusi Jalur
-Distribusi Model
-Similarity Score
-Tingkat Keyakinan

Tabel
-Top Pertanyaan
-Error Terbaru
-Token Terbesar
-Durasi Terlama

Filter
-Tanggal
-Kanal
-Model
-Jalur
-Keyakinan

Bisa dikembangkan secara lengkap dengan struktur sebagai berikut:
ai-dashboard/
│
├── app.py                  # Entry point FastAPI
├── database.py             # Koneksi PostgreSQL
├── models.py               # Pydantic Model
├── requirements.txt
├── README.md
│
├── routers/
│   ├── summary.py
│   ├── charts.py
│   ├── tables.py
│   └── filter.py
│
├── templates/
│   └── index.html
│
├── static/
│   ├── css/
│   │   └── style.css
│   └── js/
│       └── dashboard.js
│
└── sql/
    └── query.sql

---

# Lisensi

Project ini dibuat untuk keperluan pembelajaran, praktikum, dan demonstrasi penggunaan FastAPI, PostgreSQL, dan Chart.js dalam membangun dashboard monitoring penggunaan AI.

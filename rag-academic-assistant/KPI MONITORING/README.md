# AI Dashboard Monitoring (FastAPI + PostgreSQL)

Dashboard sederhana untuk memonitor penggunaan AI menggunakan **FastAPI**, **PostgreSQL**, dan **HTML**.

Project ini dirancang sebagai **praktikum pengenalan Dashboard AI** dengan tujuan agar peserta memahami alur pengolahan data, mulai dari membaca data log pada PostgreSQL, membangun REST API menggunakan FastAPI, hingga menyajikan data dalam bentuk dashboard interaktif berbasis web menggunakan Bootstrap dan Chart.js.

Fokus utama praktikum ini adalah memahami arsitektur aplikasi, proses pengambilan data, pembuatan API, serta visualisasi data menggunakan teknologi yang sederhana dan mudah dipahami.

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

Project ini sengaja dibuat sesederhana mungkin agar peserta dapat fokus memahami konsep dasar tanpa harus mempelajari struktur project yang kompleks.

---

# Teknologi yang Digunakan

## Backend

- FastAPI
- Uvicorn
- psycopg2

## Frontend

- HTML5
- Bootstrap 5
- Chart.js
- JavaScript (Fetch API)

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
| Username | (sesuaikan) |
| Password | (sesuaikan) |

Tabel yang digunakan:

```text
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

Jalankan FastAPI menggunakan Uvicorn.

```bash
uvicorn app:app --reload
```

Apabila berhasil akan muncul informasi seperti berikut.

```text
INFO:     Started server process
INFO:     Uvicorn running on http://127.0.0.1:8000
```

---

# Membuka Dashboard

Buka browser kemudian akses.

```text
http://localhost:8000
```

---

# REST API

Dashboard mengambil data dari endpoint berikut.

```text
GET /api/dashboard
```

Contoh respons:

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

# Fitur Dashboard (Versi Praktikum)

Dashboard yang dibuat pada praktikum ini menampilkan beberapa metrik dasar sebagai berikut.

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

Untuk keperluan praktikum, biaya dihitung menggunakan simulasi tarif berikut.

| Jenis Token | Tarif (Simulasi) |
|-------------|-----------------:|
| Prompt Token | Rp0,002 |
| Completion Token | Rp0,004 |
| Reasoning Token | Rp0,001 |

Rumus:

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

> **Catatan:** Tarif di atas hanya digunakan sebagai simulasi pembelajaran dan bukan merupakan tarif resmi dari penyedia layanan AI.

---

# Tujuan Praktikum

Setelah menyelesaikan project ini peserta diharapkan mampu:

- Menghubungkan Python dengan PostgreSQL.
- Mengambil data menggunakan SQL.
- Membuat REST API menggunakan FastAPI.
- Mengakses REST API menggunakan JavaScript (Fetch API).
- Menampilkan data ke halaman HTML.
- Membuat dashboard sederhana menggunakan Bootstrap dan Chart.js.
- Menghitung estimasi biaya penggunaan AI berdasarkan jumlah token.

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

Install dependency.

```bash
pip install -r requirements.txt
```

Jalankan server.

```bash
uvicorn app:app --reload
```

Buka browser.

```text
http://localhost:8000
```

---

# Tampilan Dashboard

Dashboard sederhana akan menampilkan informasi berikut.

### KPI

- 📊 Total Percakapan
- 🔢 Total Token
- 💰 Estimasi Biaya AI
- ⏱️ Rata-rata Durasi Respon

### Grafik

- 📈 Percakapan per Hari
- 🥧 Distribusi Kanal

### Tabel

- 📋 Top 5 Pertanyaan

---

# Pengembangan Selanjutnya

Setelah versi sederhana selesai, dashboard dapat dikembangkan menjadi dashboard operasional yang lebih lengkap.

## KPI

- Total Percakapan
- Total Token
- Prompt Token
- Completion Token
- Reasoning Token
- Total Biaya AI
- Rata-rata Durasi
- Total Error

## Grafik

- Percakapan per Hari
- Penggunaan Token per Hari
- Biaya AI per Hari
- Distribusi Kanal
- Distribusi Jalur
- Distribusi Model AI
- Similarity Score
- Tingkat Keyakinan

## Tabel

- Top Pertanyaan
- Error Terbaru
- Token Terbesar
- Durasi Terlama

## Filter

- Rentang Tanggal
- Kanal
- Model AI
- Jalur Jawaban
- Tingkat Keyakinan

---

# Struktur Project (Versi Lanjutan)

Apabila aplikasi berkembang menjadi lebih besar, struktur project dapat dipisahkan menjadi beberapa modul seperti berikut.

```text
ai-dashboard/
│
├── app.py                  # Entry Point FastAPI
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
```

Struktur tersebut mengikuti praktik yang umum digunakan pada pengembangan aplikasi FastAPI sehingga kode menjadi lebih mudah dipelihara dan dikembangkan.

---

# Lisensi

Project ini dibuat untuk keperluan pembelajaran, praktikum, dan demonstrasi penggunaan **FastAPI**, **PostgreSQL**, dan **Chart.js** dalam membangun dashboard monitoring penggunaan AI.

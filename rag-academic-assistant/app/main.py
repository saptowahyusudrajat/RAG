import os
import json
import time
import uuid
import hashlib
from datetime import datetime
from typing import List, Optional

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import (
    HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse,
)
import ollama
from qdrant_client import QdrantClient
from qdrant_client import models

from app.ingestion import (
    bersihkan_halaman,
    laporan_mutu,
    muat_pdf,
    potong_dokumen,
    teks_untuk_embedding,
)
from app import jawaban, pencarian
from app import rekam as rekaman


def _tebak_kanal(request: Request) -> str:
    """Tebak asal permintaan dari User-Agent, untuk memisahkan angka riset
    antara pemakaian lewat halaman web, lewat n8n, dan lewat skrip."""
    ua = (request.headers.get("user-agent") or "").lower()
    if "mozilla" in ua or "safari" in ua:
        return "web"
    if "axios" in ua or "n8n" in ua or "node" in ua:
        return "n8n"
    return "api"


def muat_env(path: str = ".env") -> None:
    """Baca .env sederhana ke os.environ tanpa dependensi tambahan.

    Nilai yang sudah ada di environment tidak ditimpa, supaya setelan tingkat
    sistem tetap menang. Berkas .env berisi kunci API dan masuk .gitignore -
    kunci tidak boleh pernah tertulis di dalam kode.
    """
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for baris in f:
            baris = baris.strip()
            if not baris or baris.startswith("#") or "=" not in baris:
                continue
            k, v = baris.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


muat_env()

# Inisialisasi FastAPI
app = FastAPI(
    title="PDF Vector Ingestion Tool",
    description="Tool untuk upload dokumen kampus (PDF) ke Qdrant menggunakan Ollama (bge-m3) dengan deteksi duplikat",
    version="1.0.0"
)

# Konfigurasi Environment
QDRANT_HOST = os.getenv("QDRANT_HOST", "localhost")
QDRANT_PORT = int(os.getenv("QDRANT_PORT", "6333"))

# OLLAMA_HOST sering di-set ke alamat bind server (mis. 0.0.0.0:11434). Alamat itu
# valid untuk 'ollama serve' tapi tidak bisa dituju sebagai klien, jadi diarahkan
# ulang ke loopback. Pakai OLLAMA_BASE_URL untuk menimpa secara eksplisit.
def resolve_ollama_host() -> str:
    host = os.getenv("OLLAMA_BASE_URL") or os.getenv("OLLAMA_HOST") or "http://localhost:11434"
    if not host.startswith(("http://", "https://")):
        host = f"http://{host}"
    return host.replace("://0.0.0.0", "://127.0.0.1").replace("://[::]", "://[::1]")

OLLAMA_HOST = resolve_ollama_host()

COLLECTION_NAME = "campus_documents"
EMBEDDING_MODEL = "bge-m3"
EMBEDDING_DIM = 1024  # Dimensi output bge-m3
UPSERT_BATCH_SIZE = 16  # Jumlah chunk yang dikirim sekali upsert ke Qdrant

# Kosakata metadata, SATU sumber kebenaran, dipakai untuk validasi di sini dan
# untuk mengisi dropdown di frontend lewat /api/opsi-metadata.
#
# Sebelumnya form HTML memuat daftarnya sendiri sementara API menerima string
# apa pun. Keduanya sempat berbeda tanpa ketahuan: unggahan dengan status
# "Berlaku" (bukan "Aktif") tersimpan rapi, tapi tidak akan pernah cocok saat
# difilter status, dan justru filter itu yang mencegah chatbot mengutip
# aturan yang sudah dicabut.
OPSI_STATUS = ["Aktif", "Tidak Berlaku"]
OPSI_JENIS = [
    "Kalender Akademik", "SK Rektor", "Panduan Akademik",
    "Surat Edaran", "Peraturan", "Dokumen Lainnya",
]
OPSI_UNIT = [
    "Rektorat", "BAAK", "BAUK", "Fakultas Teknik",
    "Fakultas Ekonomi", "Fakultas Ilmu Komputer", "Unit Kerja Lainnya",
]


def validasi_pilihan(nama: str, nilai: str, sah: List[str]) -> None:
    """Tolak nilai di luar kosakata, sebutkan pilihan yang benar."""
    if nilai not in sah:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Nilai '{nama}' tidak dikenali: '{nilai}'. "
                f"Pilihan yang sah: {', '.join(sah)}."
            )
        )

# Inisialisasi Klien Qdrant & Ollama
client = QdrantClient(host=QDRANT_HOST, port=QDRANT_PORT)
ollama_client = ollama.Client(host=OLLAMA_HOST)

# Inisialisasi Database Qdrant (Memastikan Collection sudah ada)
def init_qdrant_collection():
    try:
        collections = client.get_collections().collections
        exists = any(c.name == COLLECTION_NAME for c in collections)
        if not exists:
            client.create_collection(
                collection_name=COLLECTION_NAME,
                # Dense TANPA nama (kunci ""), sesuai pencarian.VEKTOR_DENSE_KUNCI,
                # supaya klien yang mengasumsikan vektor default (mis. node
                # Qdrant Vector Store bawaan n8n) tetap bisa memakai koleksi ini.
                vectors_config=models.VectorParams(
                    size=EMBEDDING_DIM,
                    distance=models.Distance.COSINE
                ),
                # Sparse BERNAMA, harus didaftarkan eksplisit di sini -
                # beda dari dense, Qdrant tidak menyediakan sparse vector
                # tanpa nama. Kalau ini tidak ada, upsert/query yang memakai
                # pencarian.VEKTOR_SPARSE akan ditolak dengan
                # "Not existing vector name error: teks".
                sparse_vectors_config={
                    pencarian.VEKTOR_SPARSE: models.SparseVectorParams()
                }
            )
            print(f"Collection '{COLLECTION_NAME}' berhasil dibuat.")
        else:
            print(f"Collection '{COLLECTION_NAME}' sudah tersedia.")

        # Index payload untuk field yang dipakai memfilter. Tanpa ini Qdrant
        # memindai seluruh koleksi tiap kali cek duplikat atau filter status.
        for field, tipe in (
            ("file_hash", models.PayloadSchemaType.KEYWORD),
            ("status", models.PayloadSchemaType.KEYWORD),
            ("jenis", models.PayloadSchemaType.KEYWORD),
            ("unit", models.PayloadSchemaType.KEYWORD),
            ("tipe", models.PayloadSchemaType.KEYWORD),
            ("judul", models.PayloadSchemaType.KEYWORD),
        ):
            try:
                client.create_payload_index(COLLECTION_NAME, field, tipe)
            except Exception:
                pass  # sudah ada
    except Exception as e:
        print(f"[Peringatan] Gagal inisialisasi Qdrant. Pastikan service Qdrant sudah aktif di {QDRANT_HOST}:{QDRANT_PORT}. Detail: {e}")

# Jalankan inisialisasi collection saat startup
@app.on_event("startup")
async def startup_event():
    init_qdrant_collection()
    rekaman.siapkan()

# Helper: Menghitung hash SHA-256 dari konten biner file
def calculate_sha256(file_bytes: bytes) -> str:
    return hashlib.sha256(file_bytes).hexdigest()

# Helper: Ekstraksi halaman dari PDF (PyMuPDF)
def extract_pages(file_bytes: bytes) -> List[dict]:
    try:
        return muat_pdf(file_bytes)
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail=f"Gagal mengekstrak teks dari file PDF. Pastikan file tidak rusak. Detail: {str(e)}"
        )

# Helper: Mendapatkan embedding dari Ollama (bge-m3)
def get_embedding(text: str) -> List[float]:
    try:
        # API embed (ollama-python >= 0.4)
        response = ollama_client.embed(model=EMBEDDING_MODEL, input=text)
        return response["embeddings"][0]
    except Exception:
        # Fallback ke endpoint embeddings lama jika versi library berbeda
        try:
            response = ollama_client.embeddings(model=EMBEDDING_MODEL, prompt=text)
            return response["embedding"]
        except Exception as e2:
            raise HTTPException(
                status_code=500,
                detail=(
                    f"Gagal menghubungi Ollama untuk model '{EMBEDDING_MODEL}'. "
                    f"Pastikan Ollama aktif dan Anda telah menjalankan 'ollama pull {EMBEDDING_MODEL}'. "
                    f"Detail error: {str(e2)}"
                )
            )

# Endpoint: Sajikan Halaman Frontend HTML
@app.get("/", response_class=HTMLResponse)
async def read_index():
    # Membaca template html dari file eksternal
    template_path = os.path.join(os.path.dirname(__file__), "templates", "index.html")
    if os.path.exists(template_path):
        with open(template_path, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    else:
        # Fallback jika file templates/index.html belum dibuat
        return HTMLResponse(content="<h1>Frontend HTML sedang dipersiapkan...</h1>")

# Endpoint: Halaman asisten untuk pengguna akhir (mahasiswa/dosen).
# Bedanya dengan /chat: tanpa skor dan istilah teknis, jawaban dirender
# sebagai markdown penuh (tebal, miring, daftar, tabel).
@app.get("/asisten", response_class=HTMLResponse)
async def halaman_asisten():
    p = os.path.join(os.path.dirname(__file__), "templates", "asisten.html")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(content="<h1>Halaman asisten belum tersedia.</h1>", status_code=404)


# Endpoint: Halaman chatbot (tampilan teknis, menampilkan skor dan keyakinan)
@app.get("/chat", response_class=HTMLResponse)
async def halaman_chat():
    p = os.path.join(os.path.dirname(__file__), "templates", "chat.html")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(content="<h1>Halaman chat belum tersedia.</h1>", status_code=404)


BENAR = {"1", "true", "yes", "y", "on", "ya"}


async def baca_permintaan(request: Request) -> dict:
    """Terima badan permintaan sebagai JSON maupun form.

    JSON adalah bentuk yang wajar untuk dipanggil langsung (curl, Python,
    fetch); form dipakai n8n dan halaman HTML. Menerima keduanya menghindari
    422 yang membingungkan hanya karena salah Content-Type.
    """
    tipe = (request.headers.get("content-type") or "").lower()
    if tipe.startswith("application/json"):
        try:
            data = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Badan JSON tidak bisa dibaca.")
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="Badan JSON harus berupa objek.")
        return data
    return dict(await request.form())


def _int(data: dict, nama: str, bawaan: int) -> int:
    try:
        return int(data.get(nama, bawaan))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"'{nama}' harus berupa angka.")


def _bool(data: dict, nama: str, bawaan: bool) -> bool:
    nilai = data.get(nama)
    if nilai is None:
        return bawaan
    if isinstance(nilai, bool):
        return nilai
    return str(nilai).strip().lower() in BENAR


def _pertanyaan(data: dict) -> str:
    q = str(data.get("pertanyaan") or "").strip()
    if not q:
        raise HTTPException(status_code=400, detail="Field 'pertanyaan' wajib diisi.")
    return q


def _sebagai_teks(hasil: dict) -> str:
    """Ubah hasil pencarian jadi teks polos untuk dibaca AI Agent.

    Agent membaca keluaran tool sebagai konteks, jadi JSON mentah berisi skor,
    ambang, dan enam potongan lengkap itu boros token sekaligus membingungkan.
    Bentuk ini hanya memuat yang dipakai menjawab: label sumber + isi.

    Saat tidak ada yang cocok, teksnya berisi INSTRUKSI, bukan sekadar daftar
    kosong. Agent yang menerima "[]" cenderung menambal sendiri dari
    pengetahuan umumnya; agent yang menerima kalimat perintah tidak.
    """
    if not hasil["potongan"] or hasil["keyakinan"] == "diluar_topik":
        return (
            "TIDAK DITEMUKAN. Tidak ada bagian dokumen resmi yang relevan "
            "dengan pertanyaan itu.\n"
            "Sampaikan kepada pengguna bahwa informasi tersebut tidak tersedia "
            "dalam dokumen akademik yang dimiliki. JANGAN menjawab dari "
            "pengetahuan umum Anda."
        )
    baris = [
        f"DITEMUKAN {hasil['jumlah']} bagian dokumen (keyakinan: {hasil['keyakinan']}). "
        f"Jawab HANYA dari kutipan di bawah, dan sertakan label sumbernya."
    ]
    for i, p in enumerate(hasil["potongan"], start=1):
        baris.append(f"\n[{i}] {p['jalur_konteks']}\n{p['teks']}")
    return "\n".join(baris)


# Endpoint: Pencarian saja (tanpa LLM), berguna bila pemanggil ingin
# merangkai promptnya sendiri, dan untuk menelusuri kualitas retrieval.
#
# format="teks" mengembalikan teks polos, dipakai HTTP Request Tool di n8n
# saat endpoint ini dipasang sebagai tool untuk AI Agent.
@app.post("/api/search")
async def api_search(request: Request):
    data = await baca_permintaan(request)
    q = _pertanyaan(data)
    hasil = pencarian.cari(
        client, COLLECTION_NAME, q, get_embedding(q),
        top_k=_int(data, "top_k", 6),
        hanya_aktif=_bool(data, "hanya_aktif", True),
        jenis=data.get("jenis") or None,
        unit=data.get("unit") or None,
        tanpa_tabel=_bool(data, "tanpa_tabel", False),
    )
    if str(data.get("format") or "json").lower() in {"teks", "text", "plain"}:
        return PlainTextResponse(_sebagai_teks(hasil))
    return hasil


# Endpoint: Pencarian + jawaban LLM.
#
# stream=true  -> NDJSON, satu baris per token (dipakai halaman /chat)
# stream=false -> satu objek JSON utuh (dipakai n8n dan pemanggil biasa)
@app.post("/api/chat")
async def api_chat(request: Request):
    data = await baca_permintaan(request)
    q = _pertanyaan(data)
    top_k = _int(data, "top_k", 6)
    jenis = data.get("jenis") or None
    unit = data.get("unit") or None
    stream = _bool(data, "stream", True)
    kanal = str(data.get("kanal") or _tebak_kanal(request))
    mulai = time.monotonic()

    hasil = pencarian.cari(
        client, COLLECTION_NAME, q, get_embedding(q),
        top_k=top_k, jenis=jenis or None, unit=unit or None,
    )

    # Tidak ada potongan yang cocok. Pesannya bisa berupa sapaan, ucapan terima
    # kasih, pertanyaan tentang asisten sendiri, atau memang di luar cakupan.
    # Membedakannya diserahkan ke LLM, bukan ke daftar pola: ragam sapaan
    # Indonesia (termasuk Jawa dan singkatan) terlalu luas untuk didaftar.
    #
    # Potongan yang tidak relevan TIDAK dikirim ke LLM, jadi tidak ada bahan
    # untuk mengarang aturan akademik. Panggilan tambahan ini hanya terjadi di
    # jalur "tidak ditemukan", bukan pada pertanyaan akademik biasa.
    def rekam(teks, jalur, pakai, error=None):
        rekaman.catat(
            pertanyaan=q, jawaban=teks, kanal=kanal, jalur=jalur,
            keyakinan=hasil["keyakinan"], ditemukan=hasil["ditemukan"],
            skor_kemiripan=hasil.get("skor_kemiripan"),
            potongan=hasil["potongan"] if jalur == "rag" else [],
            model=jawaban.GROQ_MODEL, pemakaian=pakai,
            durasi_ms=int((time.monotonic() - mulai) * 1000), error=error,
        )

    if not hasil["potongan"] or hasil["keyakinan"] == "diluar_topik":
        pakai: dict = {}
        pesan = jawaban.balasan_diluar_dokumen(q, pemakaian=pakai)
        if not stream:
            rekam(pesan, "diluar_dokumen", pakai)
            return {**hasil, "jawaban": pesan}

        def kosong():
            yield json.dumps({"event": "sumber", **hasil}, ensure_ascii=False) + "\n"
            yield json.dumps({"event": "token", "isi": pesan}, ensure_ascii=False) + "\n"
            yield json.dumps({"event": "selesai"}, ensure_ascii=False) + "\n"
            rekam(pesan, "diluar_dokumen", pakai)
        return StreamingResponse(kosong(), media_type="application/x-ndjson")

    if not stream:
        pakai = {}
        try:
            teks = "".join(jawaban.jawab_stream(q, hasil["potongan"], pemakaian=pakai))
        except Exception as e:
            rekam(None, "rag", pakai, error=str(e)[:500])
            raise HTTPException(status_code=502, detail=str(e))
        rekam(teks, "rag", pakai)
        return {**hasil, "jawaban": teks}

    def alirkan():
        # Sumber dikirim lebih dulu supaya UI bisa menampilkan rujukan
        # sementara jawaban masih mengalir.
        yield json.dumps({"event": "sumber", **hasil}, ensure_ascii=False) + "\n"
        pakai: dict = {}
        kumpul = []
        try:
            for potong in jawaban.jawab_stream(q, hasil["potongan"], pemakaian=pakai):
                kumpul.append(potong)
                yield json.dumps({"event": "token", "isi": potong}, ensure_ascii=False) + "\n"
            yield json.dumps({"event": "selesai"}, ensure_ascii=False) + "\n"
            # Perekaman dilakukan setelah aliran tuntas, jadi tidak menambah
            # jeda yang dirasakan pengguna.
            rekam("".join(kumpul), "rag", pakai)
        except Exception as e:
            yield json.dumps({"event": "error", "detail": str(e)}, ensure_ascii=False) + "\n"
            rekam("".join(kumpul) or None, "rag", pakai, error=str(e)[:500])

    return StreamingResponse(
        alirkan(), media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


# Endpoint: Ringkasan pemakaian untuk riset dan pemantauan biaya token
@app.get("/api/statistik")
async def api_statistik(hari: int = 7):
    return rekaman.ringkasan(hari=hari)


# Endpoint: Kosakata metadata untuk mengisi dropdown di frontend
@app.get("/api/opsi-metadata")
async def opsi_metadata():
    return {"status": OPSI_STATUS, "jenis": OPSI_JENIS, "unit": OPSI_UNIT}

# Endpoint: Upload PDF, Metadata, dan Custom Chunking ke Vector Store
@app.post("/api/upload")
async def upload_document(
    file: UploadFile = File(...),
    judul: str = Form(...),
    nomor: str = Form(...),
    jenis: str = Form(...),
    unit: str = Form(...),
    tanggal_terbit: str = Form(...),
    status: str = Form(...),
    # Ukuran yang DITUJU, bukan ukuran tetap: batas BAB/Pasal selalu menang,
    # dan daftar bernomor tidak pernah dipotong di tengah. Batas kerasnya
    # dihitung 1,45x dari nilai ini.
    #
    # chunk_overlap masih diterima demi form dan integrasi lama, tapi memang
    # sudah tidak berlaku, pemotongan berbasis struktur tidak memerlukan
    # tumpang-tindih karena potongannya jatuh di batas bagian yang utuh.
    chunk_size: int = Form(1800),
    chunk_overlap: int = Form(0)
):
    # Validasi tipe file
    if not file.filename.lower().endswith('.pdf'):
        raise HTTPException(status_code=400, detail="Hanya file biner PDF (.pdf) yang diperbolehkan.")

    # Validasi kosakata metadata sebelum apa pun disimpan
    validasi_pilihan("status", status, OPSI_STATUS)
    validasi_pilihan("jenis", jenis, OPSI_JENIS)
    validasi_pilihan("unit", unit, OPSI_UNIT)

    # Diperiksa lebih dulu daripada mengurai PDF: memvalidasi satu angka tidak
    # perlu menunggu ekstraksi 281 halaman selesai.
    if not 300 <= chunk_size <= 8000:
        raise HTTPException(
            status_code=400,
            detail=("Ukuran chunk harus antara 300 dan 8000 karakter. "
                    "Di bawah 300 daftar syarat mulai terbelah; di atas 8000 "
                    "mendekati batas token bge-m3.")
        )

    # Membaca konten file ke memori
    file_bytes = await file.read()
    
    # 1. DETEKSI DUPLIKASI KONTEN (SHA-256)
    file_hash = calculate_sha256(file_bytes)
    
    # Cek ke Qdrant apakah hash ini sudah pernah disimpan
    try:
        search_results, _ = client.scroll(
            collection_name=COLLECTION_NAME,
            scroll_filter=models.Filter(
                must=[
                    models.FieldCondition(
                        key="file_hash",
                        match=models.MatchValue(value=file_hash)
                    )
                ]
            ),
            limit=1,
            with_payload=True,
            with_vectors=False
        )
        if search_results:
            existing_meta = search_results[0].payload
            raise HTTPException(
                status_code=400,
                detail=(
                    f"DOKUMEN GANDA TERDETEKSI! Dokumen ini sudah pernah diunggah sebelumnya.\n"
                    f"Judul Tersimpan: '{existing_meta.get('judul')}'\n"
                    f"Nomor Dokumen: '{existing_meta.get('nomor')}'\n"
                    f"Nama File Asli: '{existing_meta.get('sumber_berkas')}'"
                )
            )
    except HTTPException:
        raise
    except Exception as e:
        # Jika collection belum ada atau error koneksi lainnya
        print(f"Error checking duplicates: {e}")
        # Lanjutkan jika collection belum ada (akan dihandle saat insert)

    # 2. EKSTRAKSI HALAMAN + PEMERIKSAAN MUTU
    halaman = extract_pages(file_bytes)
    if not halaman:
        raise HTTPException(
            status_code=400,
            detail="Teks dalam PDF tidak terdeteksi atau kosong. PDF mungkin berupa hasil scan gambar tanpa OCR."
        )

    mutu = laporan_mutu(file_bytes, halaman)
    if mutu["nilai"] == "buruk":
        # Gerbang mutu: dokumen scan dengan OCR rusak lolos dari pengecekan
        # "teks tidak kosong" tapi isinya tidak terpakai. Ditolak di sini
        # daripada diam-diam mencemari vector store.
        raise HTTPException(
            status_code=400,
            detail=(
                f"MUTU EKSTRAKSI BURUK, dokumen tidak diunggah.\n"
                f"{mutu['catatan']}\n"
                f"Halaman berteks {mutu['halaman_berteks']}/{mutu['halaman_pdf']}, "
                f"halaman hasil scan {mutu['halaman_scan']} ({mutu['rasio_scan']:.0%}), "
                f"rata-rata {mutu['karakter_per_halaman']} karakter/halaman, "
                f"karakter kacau {mutu['rasio_kotor']:.2%}.\n"
                f"Contoh teks kacau: {', '.join(mutu['contoh_kotor'][:5])}"
            )
        )

    # 3. PEMOTONGAN MENGIKUTI STRUKTUR DOKUMEN
    halaman_bersih = bersihkan_halaman(halaman)
    chunks = potong_dokumen(halaman_bersih, judul, target_char=chunk_size)

    if not chunks:
        raise HTTPException(status_code=400, detail="Gagal membagi teks dokumen menjadi chunk.")

    # 4. EMBEDDING & UPSERT KE QDRANT (dialirkan sebagai progres NDJSON)
    #
    # Seluruh validasi di atas sudah selesai sebelum titik ini, sehingga error yang
    # umum (file bukan PDF, dokumen ganda, PDF tanpa teks) tetap terkirim sebagai
    # HTTP 4xx biasa. Setelah streaming dimulai, status code sudah terlanjur
    # dikirim, jadi kegagalan sisanya dilaporkan lewat event "error".
    total = len(chunks)
    init_qdrant_collection()

    def progress_stream():
        started = time.monotonic()
        uploaded_at = datetime.utcnow().isoformat() + "Z"
        buffer = []
        done = 0

        def event(**data) -> str:
            return json.dumps(data, ensure_ascii=False) + "\n"

        yield event(
            event="start", total=total, judul=judul, file_hash=file_hash, mutu=mutu
        )

        try:
            for idx, chunk in enumerate(chunks):
                # Yang di-embed adalah jalur konteks + isi, bukan isi telanjang.
                # Chunk seperti deretan tanggal tanpa nama kegiatan tidak bisa
                # dibedakan embedding kalau berdiri sendiri.
                teks_indeks = teks_untuk_embedding(chunk)
                vector = get_embedding(teks_indeks)

                buffer.append(
                    models.PointStruct(
                        id=str(uuid.uuid4()),
                        # Dua vektor sekaligus. Tanpa yang sparse, dokumen baru
                        # akan tak terlihat oleh jalur BM25, pencarian tetap
                        # "berjalan" tapi diam-diam turun jadi dense saja.
                        vector={
                            pencarian.VEKTOR_DENSE_KUNCI: vector,
                            pencarian.VEKTOR_SPARSE: pencarian.vektor_sparse(teks_indeks),
                        },
                        payload={
                            "file_hash": file_hash,
                            "sumber_berkas": file.filename,
                            "judul": judul,
                            "nomor": nomor,
                            "jenis": jenis,
                            "unit": unit,
                            "tanggal_terbit": tanggal_terbit,
                            "status": status,
                            "chunk_index": idx,
                            "total_chunks": total,
                            "text": chunk["teks"],
                            "jalur_konteks": chunk["jalur_konteks"],
                            "bab": chunk["bab"],
                            "bagian": chunk["bagian"],
                            "halaman_awal": chunk["halaman_awal"],
                            "halaman_akhir": chunk["halaman_akhir"],
                            "tipe": chunk["tipe"],
                            "uploaded_at": uploaded_at
                        }
                    )
                )

                # Kirim per batch agar vektor tidak menumpuk di memori
                if len(buffer) >= UPSERT_BATCH_SIZE or idx == total - 1:
                    client.upsert(collection_name=COLLECTION_NAME, points=buffer)
                    buffer = []

                done += 1
                elapsed = time.monotonic() - started
                # Estimasi sisa waktu dari rata-rata durasi per chunk sejauh ini
                eta = (elapsed / done) * (total - done)
                yield event(
                    event="progress",
                    done=done,
                    total=total,
                    percent=round(done / total * 100, 1),
                    elapsed=round(elapsed, 1),
                    eta=round(eta, 1)
                )

            yield event(
                event="done",
                status="success",
                message=f"Dokumen '{judul}' berhasil di-chunk menjadi {total} bagian dan dimasukkan ke Qdrant.",
                file_hash=file_hash,
                chunks_count=total,
                elapsed=round(time.monotonic() - started, 1)
            )

        except Exception as e:
            # Hapus chunk yang terlanjur masuk. Tanpa ini, file_hash sudah
            # tercatat di Qdrant dan upload ulang akan ditolak sebagai duplikat
            # padahal dokumennya belum lengkap.
            try:
                client.delete(
                    collection_name=COLLECTION_NAME,
                    points_selector=models.FilterSelector(
                        filter=models.Filter(
                            must=[models.FieldCondition(
                                key="file_hash",
                                match=models.MatchValue(value=file_hash)
                            )]
                        )
                    )
                )
                rollback = f" {done} chunk yang terlanjur masuk sudah dibersihkan."
            except Exception as cleanup_error:
                rollback = (
                    f" PERINGATAN: gagal membersihkan {done} chunk yang terlanjur masuk "
                    f"({cleanup_error}). Hapus dokumen ini manual sebelum mengunggah ulang."
                )

            detail = getattr(e, "detail", None) or str(e)
            yield event(
                event="error",
                detail=f"Gagal pada chunk ke-{done + 1} dari {total}. {detail}{rollback}"
            )

    return StreamingResponse(
        progress_stream(),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"}
    )

# Endpoint: Mendapatkan daftar dokumen unik beserta metadatanya
@app.get("/api/documents")
async def list_documents():
    try:
        # Memastikan collection ada
        collections = client.get_collections().collections
        exists = any(c.name == COLLECTION_NAME for c in collections)
        if not exists:
            return []

        # Mengambil semua poin dari Qdrant (menggunakan scrolling dengan limit tinggi)
        # Sederhanakan daftar dengan mengelompokkannya berdasarkan hash di sisi backend Python
        offset = None
        unique_docs = {}
        
        while True:
            points, offset = client.scroll(
                collection_name=COLLECTION_NAME,
                limit=100,
                offset=offset,
                with_payload=True,
                with_vectors=False
            )
            
            for point in points:
                payload = point.payload
                if not payload:
                    continue
                
                f_hash = payload.get("file_hash")
                if f_hash:
                    if f_hash not in unique_docs:
                        unique_docs[f_hash] = {
                            "file_hash": f_hash,
                            "sumber_berkas": payload.get("sumber_berkas", ""),
                            "judul": payload.get("judul", ""),
                            "nomor": payload.get("nomor", ""),
                            "jenis": payload.get("jenis", ""),
                            "unit": payload.get("unit", ""),
                            "tanggal_terbit": payload.get("tanggal_terbit", ""),
                            "status": payload.get("status", ""),
                            "uploaded_at": payload.get("uploaded_at", ""),
                            "chunk_count": 0
                        }
                    # Tambah jumlah chunk yang terdeteksi
                    unique_docs[f_hash]["chunk_count"] += 1
            
            if offset is None:
                break
                
        # Urutkan berdasarkan tanggal upload terbaru
        sorted_docs = sorted(
            list(unique_docs.values()), 
            key=lambda x: x.get("uploaded_at", ""), 
            reverse=True
        )
        return sorted_docs

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Gagal mengambil daftar dokumen dari Qdrant. Detail: {str(e)}"
        )

# Endpoint: Menghapus Dokumen beserta semua chunk vector-nya dari Qdrant
@app.delete("/api/documents/{file_hash}")
async def delete_document(file_hash: str):
    try:
        # Validasi eksistensi collection
        collections = client.get_collections().collections
        exists = any(c.name == COLLECTION_NAME for c in collections)
        if not exists:
            raise HTTPException(status_code=404, detail="Collection belum dibuat di Qdrant.")

        # Lakukan penghapusan point berdasarkan file_hash
        delete_result = client.delete(
            collection_name=COLLECTION_NAME,
            points_selector=models.Filter(
                must=[
                    models.FieldCondition(
                        key="file_hash",
                        match=models.MatchValue(value=file_hash)
                    )
                ]
            )
        )
        
        return {
            "status": "success",
            "message": f"Dokumen dengan hash {file_hash} beserta semua potongan vektornya berhasil dihapus."
        }
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Gagal menghapus dokumen dari Qdrant. Detail: {str(e)}"
        )
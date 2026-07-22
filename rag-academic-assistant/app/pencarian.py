"""Pencarian hybrid: vektor dense (bge-m3) + BM25 sparse, difusikan dengan RRF.

Kenapa hybrid, bukan dense saja
-------------------------------
Pencarian semantik lemah untuk istilah eksak, padahal dokumen kampus penuh
dengan itu: SPAN-PTKIN, INK001, "Nomor 6 Tahun 2026", UM-PTKIN. Pada audit
sebelum perubahan ini, pertanyaan "berapa SKS minimal lulus sarjana" justru
mengembalikan tabel mata kuliah Ujian Disertasi S3 di peringkat teratas, dengan
skor yang rapat semua (0,628-0,631), tanda embedding tidak bisa membedakan.

Kenapa RRF, bukan menjumlahkan skor
-----------------------------------
Skor cosine dan skor BM25 hidup di skala yang berbeda dan tidak bisa
dibandingkan langsung. RRF hanya memakai PERINGKAT: tiap hit menyumbang
1/(K + rank), sehingga potongan yang ditemukan oleh KEDUA sistem naik ke atas
dengan sendirinya, tanpa kalibrasi.

Kenapa fusi dilakukan Qdrant, bukan di Python
---------------------------------------------
Qdrant 1.17 punya Prefetch + FusionQuery(RRF) di sisi server, jadi filter
(status='Aktif') berlaku seragam untuk kedua jalur dan tidak ada matriks
embedding yang perlu dimuat ke RAM aplikasi. Proyek pembanding memuat seluruh
matriks ke memori, cepat di ribuan chunk, tapi tidak ikut tumbuh.
"""
import math
import re
import zlib
from typing import List, Optional

from qdrant_client import models

# Nama vektor di koleksi.
# Vektor dense sengaja TANPA NAMA (None), sparse bernama "teks".
#
# Qdrant mengizinkan keduanya bernama, dan itu memang lebih eksplisit. Tapi
# node "Qdrant Vector Store" di n8n mencari tanpa menyebut nama vektor, jadi
# koleksi dengan dense bernama menolaknya:
#     HTTP 400 {"error":"Wrong input: Not existing vector name error: "}
# Membiarkan dense tanpa nama membuat koleksi ini tetap bisa diakses lewat
# node bawaan n8n maupun alat lain yang mengasumsikan vektor default,
# sementara hybrid + RRF di sini tetap berjalan penuh.
#
# Saat upsert, dense memakai kunci "" di dalam dict vektor; saat query,
# parameter using=None.
VEKTOR_DENSE = None
VEKTOR_DENSE_KUNCI = ""
VEKTOR_SPARSE = "teks"

# Ambang relevansi absolut (cosine dense tertinggi).
#
# RRF hanya memakai peringkat, jadi skornya TIDAK menyatakan seberapa relevan
# hasilnya, pertanyaan "berapa harga tiket pesawat ke Jakarta" tetap
# mengembalikan 6 potongan berperingkat rapi, lengkap dengan skor yang terlihat
# meyakinkan. Cosine dense-lah yang tahu bedanya. Diukur pada korpus ini:
#
#     dalam topik : 0,562 - 0,705   (syarat skripsi, cuti, masa studi, sanksi)
#     luar topik  : 0,382 - 0,389   (tiket pesawat, resep rendang, presiden)
#
# 0,45 duduk di tengah jurang itu. Ukur ulang bila model embedding diganti -
# skala cosine tiap model berbeda.
AMBANG_RELEVAN = 0.45

_TOKEN = re.compile(r"[a-z0-9]+")

# Kata yang terlalu umum untuk membedakan dokumen. Sebetulnya modifier IDF di
# Qdrant sudah menekan bobotnya mendekati nol dengan sendirinya; daftar ini
# hanya memperkecil ukuran vektor sparse.
_STOPWORD = {
    "yang", "dan", "di", "ke", "dari", "untuk", "pada", "dengan", "adalah",
    "itu", "ini", "atau", "dalam", "tidak", "akan", "oleh", "sebagai", "juga",
    "dapat", "telah", "sudah", "bagi", "agar", "serta", "para", "the", "of",
}


def tokenkan(teks: str) -> List[str]:
    """Pecah jadi token untuk BM25.

    Angka pendek (1-2 digit) dibuang. Dokumen ini penuh daftar bernomor,
    sehingga token seperti "7" muncul di hampir setiap potongan dan justru
    menyesatkan: pertanyaan "isi Pasal 7" sempat menaikkan potongan Pasal 10
    ke peringkat teratas karena kebetulan memuat banyak angka 7 di daftarnya.
    Angka 3 digit ke atas (144 sks, tahun 2026) tetap dipertahankan.
    """
    keluar = []
    for t in _TOKEN.findall(teks.lower()):
        if t in _STOPWORD or len(t) <= 1:
            continue
        if t.isdigit() and len(t) < 3:
            continue
        keluar.append(t)
    return keluar


def _indeks(token: str) -> int:
    """Ubah token jadi indeks sparse yang stabil antar-proses.

    Sengaja TIDAK memakai hash() bawaan Python: nilainya diacak per proses
    (PYTHONHASHSEED), sehingga token yang sama akan mendapat indeks berbeda
    antara proses ingestion dan proses pencarian, pencarian sparse akan
    tampak "jalan" tapi tidak pernah cocok. crc32 stabil selamanya.
    """
    return zlib.crc32(token.encode("utf-8")) & 0x7FFFFFFF


def vektor_sparse(teks: str) -> models.SparseVector:
    """Bangun vektor sparse berbobot log-tf; IDF-nya dihitung Qdrant.

    Bobot = 1 + log(tf). Normalisasi panjang dokumen ala BM25 sengaja
    dilewati karena chunk kita relatif seragam (target 1800, batas 2600
    karakter), jadi manfaatnya kecil sementara ia menuntut statistik korpus
    yang berubah tiap kali dokumen ditambah.
    """
    tf: dict = {}
    for t in tokenkan(teks):
        tf[t] = tf.get(t, 0) + 1
    if not tf:
        # Vektor kosong tetap sah; jalur sparse hanya tidak menyumbang apa-apa.
        return models.SparseVector(indices=[], values=[])
    indices, values = [], []
    for token, n in tf.items():
        indices.append(_indeks(token))
        values.append(1.0 + math.log(n))
    return models.SparseVector(indices=indices, values=values)


# --- Deteksi penanda eksak ---------------------------------------------------
# Token yang harus muncul apa adanya: kode mata kuliah (INK001, PKS1001), kode
# jalur (SPAN-PTKIN), nomor peraturan. Dipakai sebagai gerbang keyakinan:
# kalau pertanyaan menyebut penanda yang tidak ada di satu pun potongan, lebih
# baik menjawab "tidak ditemukan" daripada membiarkan LLM mengarang dari baris
# yang kebetulan mirip.
_PENANDA = re.compile(
    r"\b(?:"
    r"[A-Z]{2,}[-/][A-Z0-9]{2,}"          # SPAN-PTKIN, UM-PTKIN
    r"|[A-Z]{2,}\d{3,}"                    # INK001, PKS1001, SIITTAS501
    r"|[Nn]omor\s+\d+\s+[Tt]ahun\s+\d{4}"  # Nomor 6 Tahun 2026
    r"|[Pp]asal\s+\d+"                     # Pasal 7
    r")\b"
)


def penanda(teks: str) -> List[str]:
    return [m.group(0) for m in _PENANDA.finditer(teks)]


def _terliput(pertanyaan: str, potongan: List[dict]) -> bool:
    """True bila pertanyaan tidak menyebut penanda eksak, atau penandanya
    benar-benar muncul di potongan yang diambil."""
    tanda = penanda(pertanyaan)
    if not tanda:
        return True
    gabung = " ".join(p["teks"] for p in potongan).lower()
    return any(t.lower() in gabung for t in tanda)


def cari(
    client,
    collection: str,
    pertanyaan: str,
    vektor_pertanyaan: List[float],
    top_k: int = 6,
    kandidat: int = 30,
    hanya_aktif: bool = True,
    jenis: Optional[str] = None,
    unit: Optional[str] = None,
    tanpa_tabel: bool = False,
) -> dict:
    """Jalankan pencarian hybrid dan kembalikan potongan beserta sitasinya."""
    syarat = []
    if hanya_aktif:
        # Penyaring paling penting untuk dokumen kampus: aturan yang sudah
        # dicabut tidak boleh ikut menjawab.
        syarat.append(models.FieldCondition(
            key="status", match=models.MatchValue(value="Aktif")))
    if jenis:
        syarat.append(models.FieldCondition(
            key="jenis", match=models.MatchValue(value=jenis)))
    if unit:
        syarat.append(models.FieldCondition(
            key="unit", match=models.MatchValue(value=unit)))
    if tanpa_tabel:
        syarat.append(models.FieldCondition(
            key="tipe", match=models.MatchValue(value="narasi")))
    saring = models.Filter(must=syarat) if syarat else None

    # Probe dense terpisah untuk mendapat skor kemiripan absolut. Fusi RRF
    # membuang skor asli, padahal justru itu yang membedakan "tidak ada di
    # dokumen" dari "ada tapi peringkatnya rendah". Satu query lokal, murah.
    probe = client.query_points(
        collection_name=collection, query=vektor_pertanyaan,
        using=VEKTOR_DENSE, query_filter=saring, limit=1, with_payload=False,
    ).points
    skor_teratas = probe[0].score if probe else 0.0
    relevan = skor_teratas >= AMBANG_RELEVAN

    hasil = client.query_points(
        collection_name=collection,
        prefetch=[
            models.Prefetch(
                query=vektor_pertanyaan, using=VEKTOR_DENSE,
                filter=saring, limit=kandidat,
            ),
            models.Prefetch(
                query=vektor_sparse(pertanyaan), using=VEKTOR_SPARSE,
                filter=saring, limit=kandidat,
            ),
        ],
        query=models.FusionQuery(fusion=models.Fusion.RRF),
        limit=top_k,
        with_payload=True,
    ).points

    potongan = []
    for h in hasil:
        p = h.payload
        hal = (
            str(p.get("halaman_awal"))
            if p.get("halaman_awal") == p.get("halaman_akhir")
            else f"{p.get('halaman_awal')}-{p.get('halaman_akhir')}"
        )
        potongan.append({
            "teks": p.get("text", ""),
            "jalur_konteks": p.get("jalur_konteks", p.get("judul", "")),
            "judul": p.get("judul", ""),
            "sumber_berkas": p.get("sumber_berkas", ""),
            "halaman": hal,
            "bab": p.get("bab", ""),
            "bagian": p.get("bagian", ""),
            "tipe": p.get("tipe", ""),
            "skor": round(h.score, 5),
        })

    # Angkat potongan yang penanda eksaknya cocok dengan LABEL STRUKTURnya,
    # bukan sekadar muncul di badan teks. "Pasal 7" di jalur_konteks berarti
    # potongan ini MEMANG Pasal 7; "Pasal 7" di dalam teks bisa saja cuma
    # rujukan silang dari pasal lain. Metadata struktur inilah yang membuat
    # pembedaan itu mungkin, pencarian teks biasa tidak bisa melakukannya.
    tanda = penanda(pertanyaan)
    if tanda:
        cocok = [
            p for p in potongan
            if any(t.lower() in f"{p['bab']} {p['bagian']}".lower() for t in tanda)
        ]
        if cocok:
            sisa = [p for p in potongan if p not in cocok]
            for p in cocok:
                # Ditandai supaya urutan yang "melanggar" skor RRF tetap
                # bisa dijelaskan saat menelusuri hasil.
                p["diangkat"] = True
            potongan = cocok + sisa

    # Keyakinan. Skor RRF bukan probabilitas, nilainya bergantung jumlah
    # sistem yang menemukan sebuah potongan, jadi yang dipakai adalah sinyal
    # struktural: ada hasil, dan penanda eksak yang disebut benar-benar ada.
    liput = _terliput(pertanyaan, potongan)
    if not potongan:
        keyakinan = "kosong"
    elif not relevan:
        # Di luar cakupan dokumen. Potongan tetap dikembalikan supaya bisa
        # ditelusuri, tapi pemanggil tidak boleh memakainya untuk menjawab.
        keyakinan = "diluar_topik"
    elif not liput:
        keyakinan = "rendah"
    elif len(potongan) >= 3 and potongan[0]["skor"] >= potongan[-1]["skor"] * 1.15:
        keyakinan = "tinggi"
    else:
        keyakinan = "sedang"

    return {
        "pertanyaan": pertanyaan,
        "ditemukan": bool(potongan) and liput and relevan,
        "keyakinan": keyakinan,
        "skor_kemiripan": round(skor_teratas, 4),
        "ambang": AMBANG_RELEVAN,
        "penanda_diminta": penanda(pertanyaan),
        "jumlah": len(potongan),
        "potongan": potongan,
    }

"""Pipeline ekstraksi & pemotongan dokumen.

Dipisah dari main.py supaya logika ini bisa diuji tanpa menyalakan FastAPI.

Tiga keputusan yang mendasari modul ini, semuanya lahir dari pengukuran pada
dokumen UIN Syekh Wasil (lihat studi-banding/LAPORAN-STUDI-BANDING.md):

1. PyMuPDF, bukan pypdf. Pada Pedoman Akademik 2025, pypdf menghasilkan 426 kata
   terpotong akibat kerning ("A gama", "De kan", "Pro gram") dalam 60 halaman
   pertama; PyMuPDF menghasilkan nol. Kerusakan itu menjangkiti 56% chunk.

2. Potong mengikuti struktur dokumen, bukan hitungan karakter buta. Pemotongan
   per-1000-karakter membelah daftar syarat di tengah: syarat 1-2 masuk satu
   chunk, 3-6 di chunk lain. Jawaban jadi terlihat lengkap padahal tidak.

3. Chunk BOLEH melewati batas halaman, tapi rentang halamannya dicatat. Membatasi
   chunk pada satu halaman memang membuat sitasi sederhana, tapi justru
   menciptakan ulang bug nomor 2, daftar syarat di Pedoman memang menyeberang
   halaman 53-54.
"""
import io
import re
from collections import Counter
from typing import List, Optional

import fitz

# Ambang ukuran chunk dalam karakter.
#
# Estimasi kasar cukup di sini: bge-m3 menerima 8192 token (~24.000 karakter
# Indonesia), jadi batas atas 2600 karakter masih jauh dari risiko pemotongan
# senyap saat embedding. Memakai tokenizer asli hanya untuk ini berarti menarik
# dependensi transformers ratusan MB demi masalah yang tidak kita punya.
TARGET_CHAR = 1800   # ukuran yang dituju saat batas bagian tidak tersedia
MAKS_CHAR = 2600     # batas keras; daftar bernomor boleh melewati TARGET sampai sini
MIN_CHAR = 120       # di bawah ini digabung ke chunk sebelumnya

# --- Pengenal struktur dokumen akademik/regulasi Indonesia -------------------
_BAB = re.compile(r"^BAB\s+([IVXLCDM]+)\b\s*(.*)$", re.I)
_PASAL = re.compile(r"^Pasal\s+(\d+)\b\s*(.*)$", re.I)
# Sub-bagian bergaya "L. Ketentuan Beban Studi" / "GG. Penilaian Tesis".
# Judulnya wajib diawali huruf dan cukup panjang, supaya "A. 2026" atau inisial
# nama tidak ikut tertangkap.
_HURUF = re.compile(r"^([A-Z]{1,2})\.\s+([A-Z][A-Za-z][^.]{4,80})$")
# Baris yang merupakan butir daftar, chunk tidak boleh dipotong di sini.
_BUTIR = re.compile(r"^\s*(\d{1,2}[.)]|[a-z][.)]|[-•])\s+\S")


def _rapikan_baris(teks: str) -> str:
    """Rapatkan spasi dalam baris, pertahankan struktur baris."""
    return "\n".join(" ".join(b.split()) for b in teks.splitlines())


def _cari_header_footer(halaman: List[dict], ambang: float = 0.3) -> set:
    """Kumpulkan baris kepala/kaki yang berulang di banyak halaman.

    Header seperti "PEDOMAN AKADEMIK TAHUN 2025" yang tercetak di tiap halaman
    tidak menambah makna tapi ikut ter-embed dan membuat semua chunk terlihat
    mirip satu sama lain.
    """
    if len(halaman) < 5:
        return set()
    kandidat = Counter()
    for h in halaman:
        baris = [b for b in h["teks"].split("\n") if b.strip()]
        for b in baris[:2] + baris[-2:]:
            if 3 < len(b) < 90:
                kandidat[b.strip()] += 1
    batas = max(3, int(len(halaman) * ambang))
    return {b for b, n in kandidat.items() if n >= batas}


def _buang_nomor_halaman(baris: str) -> bool:
    """True bila baris ini hanya nomor halaman berdiri sendiri."""
    b = baris.strip()
    return bool(b) and len(b) <= 4 and b.isdigit()


def muat_pdf(file_bytes: bytes) -> List[dict]:
    """Ekstrak teks per halaman dengan PyMuPDF.

    sort=True mengurutkan ulang blok teks berdasarkan posisi visual, bukan
    urutan gambar di berkas PDF. Tanpa itu, tabel dan dokumen hasil form
    terbaca kolom-per-kolom sehingga label terlepas dari nilainya.

    Returns:
        [{"halaman": int (mulai 1), "teks": str}, ...]
    """
    doc = fitz.open(stream=io.BytesIO(file_bytes), filetype="pdf")
    try:
        keluar = []
        for i, page in enumerate(doc, start=1):
            teks = _rapikan_baris(page.get_text("text", sort=True)).strip()
            if teks:
                keluar.append({"halaman": i, "teks": teks})
        return keluar
    finally:
        doc.close()


def bersihkan_halaman(halaman: List[dict]) -> List[dict]:
    """Buang header/footer berulang dan nomor halaman berdiri sendiri."""
    berulang = _cari_header_footer(halaman)
    hasil = []
    for h in halaman:
        baris = [
            b for b in h["teks"].split("\n")
            if b.strip() and b.strip() not in berulang and not _buang_nomor_halaman(b)
        ]
        if baris:
            hasil.append({"halaman": h["halaman"], "teks": "\n".join(baris)})
    return hasil


# Token "kotor": mengandung simbol di luar tanda baca lazim, atau campuran
# huruf besar-kecil tidak wajar di tengah kata (ktEkHt, T?,gah). Akronim
# ALL-CAPS sengaja dikecualikan supaya SKS/PDSS/MBKM tidak ikut terhitung.
_KOTOR = re.compile(r"[^\w\s.,;:()\[\]/\-–—%&'\"°+=<>@#*|]")
_CAMPUR = re.compile(r"[a-z][A-Z]")


def laporan_mutu(file_bytes: bytes, halaman: List[dict]) -> dict:
    """Ukur kelayakan hasil ekstraksi sebelum masuk vector store.

    Dokumen scan dengan OCR buruk lolos dari pengecekan "teks tidak kosong"
    tapi isinya tak terpakai, kasus Kalender Akademik, di mana 57% baris
    kehilangan nama kegiatannya dan tetap masuk tanpa peringatan apa pun.

    Dua sinyal yang dipakai, dipilih setelah menguji pada dokumen nyata:

    * rasio_scan, porsi halaman yang tertutup gambar lebih dari separuh
      luasnya. Ini fakta struktural, bukan tebakan: Kalender 100%, Pedoman 12%.
    * rasio_kotor, porsi token yang mengandung simbol aneh atau campuran
      huruf besar-kecil tak wajar. Kalender 1,56%, Pedoman 0,46%.

    Scan tidak otomatis ditolak, scan dengan OCR bagus tetap berguna. Yang
    ditolak adalah scan YANG SEKALIGUS teksnya kotor. Sempat dicoba memakai
    rasio kata tanpa vokal, tapi ternyata yang tertangkap justru tahun (2026)
    dan kode mata kuliah (PKS1001), jadi ditinggalkan.
    """
    doc = fitz.open(stream=io.BytesIO(file_bytes), filetype="pdf")
    try:
        n_hal = doc.page_count
        tertutup = 0
        for i in range(n_hal):
            p = doc[i]
            luas = abs(p.rect)
            if not luas:
                continue
            luas_gambar = sum(
                abs(r) for x in p.get_images(full=True) for r in p.get_image_rects(x[0])
            )
            if luas_gambar / luas > 0.5:
                tertutup += 1
    finally:
        doc.close()

    teks = "\n".join(h["teks"] for h in halaman)
    kata = re.findall(r"\S+", teks) or [""]
    kotor = [
        w for w in kata
        if _KOTOR.search(w) or (_CAMPUR.search(w) and not w.isupper())
    ]

    rasio_scan = tertutup / max(1, n_hal)
    rasio_kotor = len(kotor) / len(kata)
    per_halaman = len(teks) / max(1, len(halaman))

    if not halaman:
        nilai, catatan = "gagal", "Tidak ada teks yang bisa diekstrak dari PDF ini."
    elif per_halaman < 200:
        nilai, catatan = "buruk", (
            "Teks yang terbaca sangat sedikit per halaman. PDF kemungkinan "
            "hasil scan tanpa lapisan OCR."
        )
    elif rasio_scan >= 0.5 and rasio_kotor >= 0.01:
        nilai, catatan = "buruk", (
            "Dokumen ini hasil scan dan lapisan OCR-nya berkualitas rendah "
            "(banyak karakter kacau). Lakukan OCR ulang sebelum diunggah, "
            "tanpa itu jawaban chatbot akan salah tanggal/nama."
        )
    elif rasio_scan >= 0.5:
        nilai, catatan = "sedang", (
            "Dokumen hasil scan dengan OCR yang tampak layak. Disarankan "
            "memeriksa contoh chunk sebelum dipakai untuk layanan."
        )
    elif rasio_kotor >= 0.03:
        nilai, catatan = "sedang", "Cukup banyak karakter tak lazim; periksa contoh chunk."
    else:
        nilai, catatan = "baik", "Teks terbaca bersih."

    return {
        "nilai": nilai,
        "catatan": catatan,
        "halaman_pdf": n_hal,
        "halaman_berteks": len(halaman),
        "halaman_scan": tertutup,
        "rasio_scan": round(rasio_scan, 3),
        "karakter": len(teks),
        "karakter_per_halaman": round(per_halaman),
        "rasio_kotor": round(rasio_kotor, 4),
        "contoh_kotor": sorted({w for w in kotor})[:8],
    }


def _romawi(s: str) -> str:
    return s.upper()


def _jenis_chunk(teks: str) -> str:
    """Klasifikasi isi chunk supaya retrieval bisa memperlakukannya berbeda.

    'daftar_isi' dibuang: isinya titik-titik penuntun dan nomor halaman, tidak
    pernah menjadi jawaban tapi ikut bersaing di pencarian.

    'tabel' ditandai, bukan dibuang. Tabel kurikulum (90 dari 247 chunk) memang
    berisi jawaban sah soal mata kuliah, tapi bentuknya yang berulang membuat
    embedding sulit membedakan satu prodi dari prodi lain, kasus pertanyaan
    "SKS minimal sarjana" yang malah mengembalikan tabel disertasi S3. Dengan
    penanda ini, sisi pencarian bisa menyaring atau menurunkan bobotnya.
    """
    if teks.count("....") >= 3:
        return "daftar_isi"
    if teks.count("SKS") + teks.count("Kode MK") >= 3:
        return "tabel"
    return "narasi"


def potong_dokumen(halaman: List[dict], judul: str,
                   target_char: int = TARGET_CHAR,
                   maks_char: Optional[int] = None) -> List[dict]:
    """Potong dokumen mengikuti strukturnya sendiri.

    target_char hanyalah UKURAN YANG DITUJU saat tidak ada batas bagian di
    dekat situ, bukan ukuran tetap. Batas BAB dan Pasal selalu menang, dan
    daftar bernomor tidak pernah dipotong di tengah meski melewati target.
    maks_char adalah batas keras; bila tidak diisi, dihitung 1,45x target
    (perbandingan yang sama dengan nilai bawaan 1800/2600).

    Batas potong, berurut prioritas:
      1. BAB baru        -> selalu potong
      2. Pasal baru      -> selalu potong
      3. Sub-bagian huruf-> potong bila chunk berjalan sudah melewati MIN_CHAR
      4. Ukuran          -> potong di TARGET_CHAR, TAPI tidak di tengah daftar
                            bernomor; ditahan sampai MAKS_CHAR

    Aturan 4 itu inti perbaikannya: pemotongan per-1000-karakter yang lama
    membelah "syarat pendaftaran munaqosah" jadi butir 1-2 dan butir 3-6.

    Returns:
        [{"teks", "halaman_awal", "halaman_akhir", "bab", "bagian",
          "jalur_konteks"}, ...]
    """
    batas_keras = maks_char or round(target_char * 1.45)

    # Ratakan jadi daftar (nomor_halaman, baris) supaya batas bagian bisa
    # dilacak lintas halaman.
    baris_semua = [
        (h["halaman"], b) for h in halaman for b in h["teks"].split("\n") if b.strip()
    ]

    chunks: List[dict] = []
    buf: List[str] = []
    hal_awal = baris_semua[0][0] if baris_semua else 1
    hal_akhir = hal_awal
    bab = ""
    bagian = ""
    panjang = 0

    def simpan():
        nonlocal buf, panjang
        isi = "\n".join(buf).strip()
        if not isi:
            buf, panjang = [], 0
            return
        # Chunk terlalu pendek (judul bab yang berdiri sendiri, misalnya)
        # digabung ke chunk sebelumnya daripada jadi potongan yatim.
        if len(isi) < MIN_CHAR and chunks:
            chunks[-1]["teks"] += "\n" + isi
            chunks[-1]["halaman_akhir"] = hal_akhir
        else:
            chunks.append({
                "teks": isi,
                "halaman_awal": hal_awal,
                "halaman_akhir": hal_akhir,
                "bab": bab,
                "bagian": bagian,
            })
        buf, panjang = [], 0

    for idx, (hal, baris) in enumerate(baris_semua):
        b = baris.strip()

        m_bab = _BAB.match(b)
        m_pasal = _PASAL.match(b)
        m_huruf = _HURUF.match(b)

        potong_di_sini = False
        if m_bab or m_pasal:
            potong_di_sini = bool(buf)
        elif m_huruf and panjang >= MIN_CHAR:
            potong_di_sini = True
        elif panjang >= target_char:
            # Jangan potong bila baris berikutnya masih butir daftar --
            # inilah yang menyelamatkan daftar syarat agar tetap utuh.
            lanjutan = idx + 1 < len(baris_semua) and _BUTIR.match(baris_semua[idx + 1][1])
            potong_di_sini = not lanjutan or panjang >= batas_keras

        if potong_di_sini:
            simpan()
            hal_awal = hal

        # Perbarui penanda struktur SETELAH memotong, supaya judul bab ikut
        # masuk ke chunk barunya, bukan tertinggal di chunk sebelumnya.
        if m_bab:
            bab = f"BAB {_romawi(m_bab.group(1))}" + (f" {m_bab.group(2).strip()}" if m_bab.group(2).strip() else "")
            bagian = ""
        elif m_pasal:
            bagian = f"Pasal {m_pasal.group(1)}"
        elif m_huruf:
            bagian = f"{m_huruf.group(1)}. {m_huruf.group(2).strip()}"

        if not buf:
            hal_awal = hal
        buf.append(b)
        hal_akhir = hal
        panjang += len(b) + 1

    simpan()

    # Buang daftar isi; tandai sisanya.
    for c in chunks:
        c["tipe"] = _jenis_chunk(c["teks"])
    chunks = [c for c in chunks if c["tipe"] != "daftar_isi"]

    # Jalur konteks: dipasang di depan teks saat embedding supaya potongan
    # tidak pernah kehilangan tempatnya di dokumen, dan supaya jawaban chatbot
    # bisa menyebut sumber yang bisa diverifikasi.
    for c in chunks:
        bagian_jalur = [judul]
        if c["bab"]:
            bagian_jalur.append(c["bab"])
        if c["bagian"]:
            bagian_jalur.append(c["bagian"])
        hal = (
            f"hal. {c['halaman_awal']}"
            if c["halaman_awal"] == c["halaman_akhir"]
            else f"hal. {c['halaman_awal']}-{c['halaman_akhir']}"
        )
        bagian_jalur.append(hal)
        c["jalur_konteks"] = " › ".join(bagian_jalur)

    return chunks


def teks_untuk_embedding(chunk: dict) -> str:
    """Gabungan yang benar-benar di-embed: jalur konteks + isi.

    Chunk telanjang seperti deretan tanggal tanpa nama kegiatan tidak bisa
    dibedakan oleh embedding. Menempelkan jalurnya membuat vektor jauh lebih
    diskriminatif tanpa mengubah isi yang ditampilkan ke pengguna.
    """
    return f"{chunk['jalur_konteks']}\n\n{chunk['teks']}"

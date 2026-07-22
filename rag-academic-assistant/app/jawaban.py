"""Penyusunan jawaban dari potongan dokumen, memakai Groq (OpenAI-compatible).

Kunci API dibaca dari environment (GROQ_API_KEY), tidak pernah ditulis di kode.
"""
import json
import os
import re
from typing import Iterator, List, Optional

import httpx

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")


def api_key() -> str:
    k = os.getenv("GROQ_API_KEY", "").strip()
    if not k:
        raise RuntimeError(
            "GROQ_API_KEY belum diset. Isi berkas .env di root proyek "
            "(lihat .env.contoh) lalu jalankan ulang server."
        )
    return k


# Aturan prompt sengaja keras di tiga titik, karena inilah beda antara asisten
# yang berguna dan asisten yang berbahaya untuk layanan akademik:
#
#  1. Hanya menjawab dari KONTEKS. Chatbot yang mengarang jadwal ujian atau
#     syarat wisuda merugikan mahasiswa secara langsung.
#  2. Wajib menyebut sumber persis. Mahasiswa harus bisa memverifikasi sendiri
#     ke halaman aslinya, itu sebabnya jalur konteks dan nomor halaman kita
#     simpan sejak tahap ingestion.
#  3. Boleh, bahkan harus, bilang tidak tahu. Diam lebih baik daripada
#     jawaban salah yang terdengar meyakinkan.
SISTEM = """Anda asisten akademik UIN Syekh Wasil Kediri. Anda menjawab pertanyaan civitas academica HANYA berdasarkan kutipan dokumen resmi yang diberikan.

ATURAN:
1. Jawab HANYA dari KONTEKS di bawah. Jangan memakai pengetahuan umum Anda tentang perguruan tinggi lain.
2. Setiap fakta WAJIB diikuti sumbernya dengan format persis:
   [Sumber: <judul dokumen>, <bab/bagian>, hal. <nomor>]
   Salin judul, bab, dan halaman PERSIS seperti tertulis pada label KONTEKS.
3. Bila KONTEKS tidak memuat jawabannya, katakan apa adanya:
   "Maaf, informasi itu tidak saya temukan dalam dokumen yang tersedia."
   Lalu sebutkan singkat topik apa yang ADA di konteks, supaya penanya tahu arah berikutnya.
   JANGAN menebak, JANGAN melengkapi dari ingatan.
4. Bila konteks memuat daftar bernomor (syarat, prosedur, tahapan), salin SELURUH butirnya. Jangan meringkas jadi sebagian.
5. Jawab dalam bahasa yang sama dengan pertanyaan. Ringkas, langsung ke inti, tanpa pembuka "Berdasarkan dokumen...".
6. Bila dokumen menyebut angka, tanggal, atau tenggat, kutip persis apa adanya.
7. Bila jawabannya berupa data berpasangan (rentang IP dan beban SKS, jadwal per semester, tarif per kategori), sajikan sebagai TABEL Markdown, bukan daftar berpanah. Contoh:
   | IP Semester | Beban Maksimal |
   |---|---|
   | 3,50 - 4,00 | 24 sks |
8. Pakai **tebal** untuk menegaskan istilah kunci atau angka penting, secukupnya saja."""


_PROMPT_LUAR = """Anda asisten akademik UIN Syekh Wasil Kediri. Anda menjawab dengan membaca dokumen resmi kampus (Pedoman Akademik, SK Rektor, Kalender Akademik).

Pesan pengguna berikut TIDAK cocok dengan bagian dokumen mana pun. Tanggapi menurut jenisnya:

- Sapaan, salam, ucapan terima kasih, atau pamit (bahasa Indonesia, Jawa, Inggris, singkatan, atau salah ketik): balas ramah dan singkat, lalu tawarkan bantuan seputar aturan akademik. Balas salam Islam dengan salam Islam, sapaan biasa dengan sapaan biasa.
- Pertanyaan tentang Anda sendiri (siapa Anda, bisa apa): jelaskan singkat bahwa Anda menjawab dari dokumen resmi kampus, selalu mencantumkan sumber sampai nomor halaman, dan akan bilang tidak tahu bila tidak ada di dokumen.
- Selain itu: sampaikan dengan sopan bahwa hal itu tidak ada di dokumen yang Anda miliki, lalu sebutkan contoh yang bisa ditanyakan (syarat ujian, prosedur cuti, beban SKS, sanksi akademik).

JANGAN mengarang isi aturan akademik. JANGAN menjawab pertanyaan pengetahuan umum (resep, berita, tokoh) selain menolaknya dengan sopan.
Bila menyebut nama kampus, tulis PERSIS "UIN Syekh Wasil Kediri". Jangan pernah mengubahnya.
Jawab langsung, maksimal 3 kalimat, bahasa yang sama dengan pengguna."""

# Nama kampus pernah tertulis "UIN Sunan Wali Kediri" pada suhu 0,3. Untuk
# asisten resmi, salah menyebut nama institusinya sendiri tidak bisa diterima,
# jadi jalur ini dijalankan pada suhu 0 dan namanya ditegaskan di prompt.
NAMA_KAMPUS = "UIN Syekh Wasil Kediri"


def balasan_diluar_dokumen(pertanyaan: str, pemakaian: Optional[dict] = None) -> str:
    """Tanggapi pesan yang tidak cocok dengan dokumen mana pun.

    Dulu bagian ini memakai daftar pola regex untuk mengenali sapaan. Diuji
    dengan 27 variasi bahasa sehari-hari, hasilnya hanya 19 benar: "trims",
    "mksh", "matur nuwun", "siapa sih kamu", "oke sip", dan "bantuin dong"
    semuanya lolos lalu dibalas "tidak ditemukan dalam dokumen". Menambah pola
    hanya memindahkan batasnya, tidak menghilangkannya, karena ragam sapaan
    Indonesia praktis tak terbatas.

    LLM menangani ragam itu tanpa daftar yang perlu dirawat. Biayanya tetap
    terkendali: fungsi ini HANYA dipanggil ketika pencarian tidak menemukan
    apa pun, jadi pertanyaan akademik biasa tidak terkena tambahan panggilan.
    """
    try:
        r = httpx.post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {api_key()}",
                     "Content-Type": "application/json"},
            json={
                "model": GROQ_MODEL,
                "messages": [
                    {"role": "system", "content": _PROMPT_LUAR},
                    {"role": "user", "content": pertanyaan},
                ],
                "temperature": 0,
                # gpt-oss memakai token untuk menalar sebelum menjawab. Dengan
                # jatah kecil, seluruhnya habis di penalaran dan balasannya
                # KOSONG dengan finish_reason="length".
                "max_tokens": 512,
                "reasoning_effort": "low",
            },
            timeout=45,
        )
        if r.status_code == 200:
            paket = r.json()
            if pemakaian is not None and paket.get("usage"):
                pemakaian.update(paket["usage"])
            isi = paket["choices"][0]["message"]["content"].strip()
            if isi:
                # Jaring pengaman: prompt saja tidak menjamin. Varian nama yang
                # pernah muncul dibetulkan sebelum sampai ke pengguna.
                return re.sub(
                    r"UIN\s+(?!Syekh\s+Wasil\b)[A-Z][\w']*(\s+[A-Z][\w']*)?\s+Kediri",
                    NAMA_KAMPUS, isi,
                )
    except Exception:
        pass
    # Groq tidak terjangkau: tetap balas sesuatu yang masuk akal, jangan gagal.
    return (
        "Maaf, saya tidak menemukan hal itu di dokumen yang saya miliki. "
        "Saya hanya membaca dokumen resmi UIN Syekh Wasil Kediri, jadi cakupan "
        "saya terbatas pada aturan akademik seperti syarat ujian, prosedur cuti "
        "studi, beban SKS, dan sanksi akademik."
    )


def susun_prompt(pertanyaan: str, potongan: List[dict]) -> List[dict]:
    blok = []
    for i, p in enumerate(potongan, start=1):
        blok.append(
            f"[Konteks {i}] {p['jalur_konteks']}\n"
            f"(dokumen: {p['judul']} | berkas: {p['sumber_berkas']} | hal. {p['halaman']})\n"
            f"{p['teks']}"
        )
    konteks = "\n\n---\n\n".join(blok) if blok else "(tidak ada dokumen yang cocok)"
    pesan = [{"role": "system", "content": SISTEM}]
    pesan.append({"role": "user", "content": f"KONTEKS:\n{konteks}\n\nPertanyaan: {pertanyaan}"})
    return pesan


# Suhu 0: ini tanya-jawab faktual, bukan penulisan kreatif. Dua mahasiswa yang
# menanyakan hal sama sebaiknya menerima jawaban yang sama. Pada suhu 0,2 isi
# jawabannya memang tetap benar, tapi panjang dan penempatan sitasinya berayun
# (terukur: 1021, 1075, dan 1667 karakter untuk pertanyaan yang sama persis).
# Catatan: nol tidak menjamin identik 100%, model MoE seperti gpt-oss masih
# bisa sedikit berbeda antar-permintaan, tapi jauh lebih stabil.
def jawab_stream(pertanyaan: str, potongan: List[dict], suhu: float = 0.0,
                 pemakaian: Optional[dict] = None) -> Iterator[str]:
    """Alirkan jawaban token demi token dari Groq.

    pemakaian: bila diberikan, diisi laporan token dari Groq setelah aliran
    selesai. Diambil dari servernya, bukan ditaksir dari panjang teks: taksiran
    tidak mungkin benar karena gpt-oss memakai token penalaran yang tidak
    pernah muncul di jawaban (pada satu contoh, 52 dari 69 token keluaran).
    """
    payload = {
        "model": GROQ_MODEL,
        "messages": susun_prompt(pertanyaan, potongan),
        "temperature": suhu,
        "stream": True,
        # Tanpa ini, potongan terakhir tidak memuat laporan token sama sekali.
        "stream_options": {"include_usage": True},
    }
    with httpx.stream(
        "POST", GROQ_URL,
        headers={"Authorization": f"Bearer {api_key()}",
                 "Content-Type": "application/json"},
        json=payload, timeout=180,
    ) as r:
        if r.status_code != 200:
            r.read()
            raise RuntimeError(f"Groq menolak permintaan (HTTP {r.status_code}): {r.text[:300]}")
        for baris in r.iter_lines():
            if not baris or not baris.startswith("data: "):
                continue
            data = baris[6:]
            if data.strip() == "[DONE]":
                break
            try:
                paket = json.loads(data)
            except json.JSONDecodeError:
                continue
            # Potongan terakhir membawa laporan token dan choices kosong,
            # jadi usage diperiksa sebelum mengambil delta.
            if pemakaian is not None and paket.get("usage"):
                pemakaian.update(paket["usage"])
            try:
                delta = paket["choices"][0].get("delta", {})
            except (KeyError, IndexError):
                continue
            isi = delta.get("content")
            if isi:
                yield isi

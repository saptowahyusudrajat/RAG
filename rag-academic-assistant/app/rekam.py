"""Perekaman percakapan ke PostgreSQL untuk riset dan perbaikan.

Dua aturan yang memandu modul ini:

1. Merekam TIDAK BOLEH bikin layanan mati. Setiap kegagalan koneksi database
   ditelan dan dicatat ke stdout. Mahasiswa yang bertanya tidak peduli log
   Anda gagal ditulis; ia peduli jawabannya keluar.

2. Jumlah token diambil dari laporan Groq, bukan dikira-kira. Groq mengembalikan
   prompt_tokens (SUDAH termasuk system message dan seluruh potongan dokumen),
   completion_tokens, dan reasoning_tokens khusus gpt-oss. Mengira-ngira dari
   jumlah karakter akan meleset jauh, terutama karena token penalaran tidak
   terlihat di teks jawaban sama sekali.
"""
import json
import os
import threading
from typing import Optional

try:
    import psycopg2
    from psycopg2.pool import ThreadedConnectionPool
    from psycopg2.extras import Json
    ADA_DRIVER = True
except ImportError:  # perekaman mati, aplikasi tetap jalan
    ADA_DRIVER = False

AKTIF = os.getenv("REKAM_AKTIF", "1").strip().lower() not in {"0", "false", "no"}

SKEMA = """
CREATE TABLE IF NOT EXISTS log_percakapan (
    id              BIGSERIAL PRIMARY KEY,
    waktu           TIMESTAMPTZ NOT NULL DEFAULT now(),
    kanal           TEXT,
    pertanyaan      TEXT NOT NULL,
    jawaban         TEXT,
    jalur           TEXT,
    keyakinan       TEXT,
    ditemukan       BOOLEAN,
    skor_kemiripan  REAL,
    jumlah_potongan SMALLINT,
    sumber          JSONB,
    model           TEXT,
    token_prompt    INTEGER,
    token_jawaban   INTEGER,
    token_nalar     INTEGER,
    token_total     INTEGER,
    durasi_ms       INTEGER,
    error           TEXT
);
CREATE INDEX IF NOT EXISTS idx_log_waktu     ON log_percakapan (waktu DESC);
CREATE INDEX IF NOT EXISTS idx_log_keyakinan ON log_percakapan (keyakinan);
CREATE INDEX IF NOT EXISTS idx_log_ditemukan ON log_percakapan (ditemukan);
"""

_pool = None
_kunci = threading.Lock()
_siap = False


def _dsn() -> dict:
    return dict(
        host=os.getenv("PG_HOST", "localhost"),
        port=int(os.getenv("PG_PORT", "5432")),
        user=os.getenv("PG_USER", "root"),
        password=os.getenv("PG_PASSWORD", "password"),
        dbname=os.getenv("PG_DB", "asisten_log"),
        connect_timeout=5,
    )


def siapkan() -> bool:
    """Buat connection pool dan tabelnya. Aman dipanggil berkali-kali."""
    global _pool, _siap
    if not (AKTIF and ADA_DRIVER):
        return False
    with _kunci:
        if _siap:
            return True
        try:
            _pool = ThreadedConnectionPool(1, 4, **_dsn())
            con = _pool.getconn()
            try:
                with con.cursor() as cur:
                    cur.execute(SKEMA)
                con.commit()
            finally:
                _pool.putconn(con)
            _siap = True
            print(f"[rekam] siap: {_dsn()['dbname']}@{_dsn()['host']}:{_dsn()['port']}")
        except Exception as e:
            print(f"[rekam] TIDAK aktif, gagal menyiapkan database: {e}")
            _pool, _siap = None, False
    return _siap


def catat(
    pertanyaan: str,
    jawaban: Optional[str] = None,
    kanal: str = "api",
    jalur: str = "rag",
    keyakinan: Optional[str] = None,
    ditemukan: Optional[bool] = None,
    skor_kemiripan: Optional[float] = None,
    potongan: Optional[list] = None,
    model: Optional[str] = None,
    pemakaian: Optional[dict] = None,
    durasi_ms: Optional[int] = None,
    error: Optional[str] = None,
) -> None:
    """Tulis satu baris log. Tidak pernah melempar error ke pemanggil."""
    if not _siap and not siapkan():
        return

    u = pemakaian or {}
    rincian = u.get("completion_tokens_details") or {}
    sumber = [
        {"jalur": p.get("jalur_konteks"), "halaman": p.get("halaman"),
         "tipe": p.get("tipe"), "skor": p.get("skor")}
        for p in (potongan or [])
    ]

    con = None
    try:
        con = _pool.getconn()
        with con.cursor() as cur:
            cur.execute(
                """
                INSERT INTO log_percakapan (
                    kanal, pertanyaan, jawaban, jalur, keyakinan, ditemukan,
                    skor_kemiripan, jumlah_potongan, sumber, model,
                    token_prompt, token_jawaban, token_nalar, token_total,
                    durasi_ms, error
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    kanal, pertanyaan, jawaban, jalur, keyakinan, ditemukan,
                    skor_kemiripan, len(sumber), Json(sumber), model,
                    u.get("prompt_tokens"), u.get("completion_tokens"),
                    rincian.get("reasoning_tokens"), u.get("total_tokens"),
                    durasi_ms, error,
                ),
            )
        con.commit()
    except Exception as e:
        print(f"[rekam] gagal menulis log: {e}")
        if con is not None:
            try:
                con.rollback()
            except Exception:
                pass
    finally:
        if con is not None:
            try:
                _pool.putconn(con)
            except Exception:
                pass


def ringkasan(hari: int = 7) -> dict:
    """Angka ringkas untuk keperluan riset dan pemantauan biaya."""
    if not _siap and not siapkan():
        return {"aktif": False}
    con = None
    try:
        con = _pool.getconn()
        with con.cursor() as cur:
            cur.execute(
                """
                SELECT count(*),
                       count(*) FILTER (WHERE ditemukan IS TRUE),
                       count(*) FILTER (WHERE keyakinan = 'diluar_topik'),
                       coalesce(sum(token_total), 0),
                       coalesce(sum(token_prompt), 0),
                       coalesce(sum(token_nalar), 0),
                       coalesce(round(avg(token_total)), 0),
                       coalesce(round(avg(durasi_ms)), 0)
                FROM log_percakapan
                WHERE waktu > now() - (%s || ' days')::interval
                """,
                (hari,),
            )
            n, ketemu, luar, tok, tok_p, tok_n, rata, durasi = cur.fetchone()

            cur.execute(
                """
                SELECT pertanyaan, count(*) AS n
                FROM log_percakapan
                WHERE waktu > now() - (%s || ' days')::interval
                  AND ditemukan IS NOT TRUE
                GROUP BY pertanyaan ORDER BY n DESC, pertanyaan LIMIT 15
                """,
                (hari,),
            )
            tak_terjawab = [{"pertanyaan": p, "jumlah": c} for p, c in cur.fetchall()]
        return {
            "aktif": True,
            "rentang_hari": hari,
            "total_pertanyaan": n,
            "terjawab": ketemu,
            "diluar_topik": luar,
            "token_total": int(tok),
            "token_prompt": int(tok_p),
            "token_nalar": int(tok_n),
            "token_rata_per_pertanyaan": int(rata),
            "durasi_rata_ms": int(durasi),
            # Daftar ini yang paling berguna untuk memperbaiki korpus: inilah
            # yang ditanyakan orang tapi tidak ada dokumennya.
            "sering_tak_terjawab": tak_terjawab,
        }
    except Exception as e:
        return {"aktif": True, "error": str(e)}
    finally:
        if con is not None:
            try:
                _pool.putconn(con)
            except Exception:
                pass

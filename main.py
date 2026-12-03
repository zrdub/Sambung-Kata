
from bisect import bisect_left
from itertools import islice
from pathlib import Path
import re
import unicodedata
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CREATOR = "By Neexy"
MAX_TEXT_LENGTH = 100

WORD_PATTERN = re.compile(
    r"^[^\W\d_]+(?:[-'’][^\W\d_]+)*$",
    re.UNICODE
)
SEARCHABLE_WORD_PATTERN = re.compile(r"^[a-z]+$")

limiter = Limiter(key_func=get_remote_address)

app = FastAPI(
    title="Kamus API",
    description="API pengecekan kata untuk permainan sambung kata",
    version="1.1.0"
)

app.state.limiter = limiter
app.add_exception_handler(
    RateLimitExceeded,
    _rate_limit_exceeded_handler
)


def normalize_word(value: str) -> str:
    value = unicodedata.normalize("NFC", value).strip()
    value = value.casefold()
    return unicodedata.normalize("NFC", value)


def load_words() -> set[str]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    words = set()

    for file_path in DATA_DIR.glob("*.txt"):
        with file_path.open(
            "r",
            encoding="utf-8-sig",
            errors="replace"
        ) as file:
            for line in file:
                word = normalize_word(line)

                if WORD_PATTERN.fullmatch(word):
                    words.add(word)

    return words


WORDS = load_words()
WORD_LIST = sorted(WORDS)


@app.get("/")
def home():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/api/health")
def health():
    return {
        "status": "ok" if WORDS else "warning",
        "kamus_tersedia": bool(WORDS),
        "total_kata": len(WORDS)
    }


@app.get("/api/kamus")
@limiter.limit("60/minute")
def check_word(request: Request, text: str | None = None):
    if text is None or not text.strip():
        raise HTTPException(
            status_code=400,
            detail="Parameter text wajib diisi"
        )

    if len(text) > MAX_TEXT_LENGTH:
        raise HTTPException(
            status_code=400,
            detail="Panjang kata maksimal 100 karakter"
        )

    kata = normalize_word(text)

    if not WORD_PATTERN.fullmatch(kata):
        raise HTTPException(
            status_code=400,
            detail="Masukkan satu kata tanpa spasi, angka, atau simbol lain"
        )

    hasil = "ADA" if kata in WORDS else "TIDAK ADA"

    return {
        "kata": text.strip(),
        "hasil": hasil,
        "creator": CREATOR
    }


@app.get("/api/kamus/cari")
@limiter.limit("30/minute")
def search_words(
    request: Request,
    text: str,
    mode: Literal["prefix", "suffix", "contains", "both"] = "prefix",
    sort: Literal["az", "shortest", "longest"] = "az",
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    if not text.strip():
        raise HTTPException(
            status_code=400,
            detail="Masukkan huruf atau kata untuk mencari"
        )

    if len(text) > MAX_TEXT_LENGTH:
        raise HTTPException(
            status_code=400,
            detail="Panjang pencarian maksimal 100 karakter"
        )

    query = normalize_word(text)

    if not WORD_PATTERN.fullmatch(query):
        raise HTTPException(
            status_code=400,
            detail="Gunakan huruf tanpa spasi, angka, atau simbol lain"
        )

    if mode == "prefix":
        start = bisect_left(WORD_LIST, query)
        matches = []
        for word in islice(WORD_LIST, start, None):
            if not word.startswith(query):
                break
            if SEARCHABLE_WORD_PATTERN.fullmatch(word):
                matches.append(word)
    elif mode == "suffix":
        matches = [
            word for word in WORD_LIST
            if SEARCHABLE_WORD_PATTERN.fullmatch(word) and word.endswith(query)
        ]
    elif mode == "both":
        matches = [
            word for word in WORD_LIST
            if SEARCHABLE_WORD_PATTERN.fullmatch(word)
            and word.startswith(query)
            and word.endswith(query)
        ]
    else:
        matches = [
            word for word in WORD_LIST
            if SEARCHABLE_WORD_PATTERN.fullmatch(word) and query in word
        ]

    if sort == "shortest":
        matches.sort(key=lambda word: (len(word), word))
    elif sort == "longest":
        matches.sort(key=lambda word: (-len(word), word))

    return {
        "kata": query,
        "mode": mode,
        "sort": sort,
        "total": len(matches),
        "limit": limit,
        "offset": offset,
        "hasil": matches[offset:offset + limit]
    }


@app.get("/api/stats")
def stats():
    return {
        "total_kata": len(WORDS),
        "creator": CREATOR
    }

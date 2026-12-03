
import gzip
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
SOURCE_DIR = DATA_DIR / "source"
WORDS_FILE = DATA_DIR / "words.txt"

KAIKKI_URL = (
    "https://kaikki.org/idwiktionary/"
    "raw-wiktextract-data.jsonl.gz"
)
HUNSPELL_URL = (
    "https://raw.githubusercontent.com/shuLhan/hunspell-id/"
    "main/id_ID.dic"
)
WORDNET_URL = (
    "https://raw.githubusercontent.com/omwn/omw-data/"
    "main/wns/msa/wn-data-ind.tab"
)
WIKIDATA_URL = (
    "https://www.wikidata.org/w/api.php?action=wbgetentities"
    "&ids=Q2717258&props=labels&languages=id&format=json"
)

KAIKKI_FILE = SOURCE_DIR / "kaikki-indonesia.jsonl.gz"
HUNSPELL_FILE = SOURCE_DIR / "hunspell-id.dic"
WORDNET_FILE = SOURCE_DIR / "wordnet-bahasa-indonesia.tab"
WIKIDATA_FILE = SOURCE_DIR / "wikidata-ixora.json"

WORD_PATTERN = re.compile(
    r"[^\W\d_]+(?:[-'’][^\W\d_]+)*",
    re.UNICODE
)
ASCII_WORD_PATTERN = re.compile(r"[a-z]+")


def normalize_word(value: str) -> str:
    return unicodedata.normalize(
        "NFC",
        value.strip()
    ).casefold()


def add_word(words: set[str], value) -> bool:
    if not isinstance(value, str):
        return False

    word = normalize_word(value)

    if not WORD_PATTERN.fullmatch(word):
        return False

    old_size = len(words)
    words.add(word)
    return len(words) > old_size


def download_source(source_file: Path, source_url: str) -> Path:
    SOURCE_DIR.mkdir(parents=True, exist_ok=True)

    if source_file.exists() and source_file.stat().st_size > 0:
        print(f"Menggunakan sumber yang sudah diunduh: {source_file.name}")
        return source_file

    temporary_file = source_file.with_suffix(source_file.suffix + ".part")

    request = Request(
        source_url,
        headers={"User-Agent": "KamusAPI/1.0"}
    )

    print(f"Mengunduh {source_file.name}...")

    try:
        with urlopen(request, timeout=180) as response:
            with temporary_file.open("wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)

        temporary_file.replace(source_file)

    except Exception as error:
        if temporary_file.exists():
            temporary_file.unlink()

        raise RuntimeError(
            f"Gagal mengunduh sumber kosakata: {error}"
        ) from error

    print("Unduhan sumber selesai.")
    return source_file


def main():
    if not WORDS_FILE.exists():
        raise FileNotFoundError(
            "data/words.txt tidak ditemukan. "
            "Jalankan impor kamus awal terlebih dahulu."
        )

    words = set()

    with WORDS_FILE.open(
        "r",
        encoding="utf-8-sig"
    ) as file:
        for line in file:
            add_word(words, line)

    initial_total = len(words)
    print(f"Kata unik sebelum penambahan: {initial_total:,}")

    kaikki_path = download_source(KAIKKI_FILE, KAIKKI_URL)
    hunspell_path = download_source(HUNSPELL_FILE, HUNSPELL_URL)
    wordnet_path = download_source(WORDNET_FILE, WORDNET_URL)
    wikidata_path = download_source(WIKIDATA_FILE, WIKIDATA_URL)
    source_stats = {
        "kaikki": {"entries": 0, "added": 0},
        "hunspell": {"entries": 0, "added": 0},
        "wordnet": {"entries": 0, "added": 0},
        "wikidata": {"entries": 0, "added": 0},
    }
    invalid_lines = 0

    print("Memproses Kaikki / Wiktionary...")

    with gzip.open(
        kaikki_path,
        "rt",
        encoding="utf-8",
        errors="replace"
    ) as file:
        for line in file:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                invalid_lines += 1
                continue

            if not isinstance(entry, dict):
                continue

            language_code = entry.get("lang_code")

            if language_code and language_code != "id":
                continue

            source_stats["kaikki"]["entries"] += 1

            candidates = [entry.get("word")]

            forms = entry.get("forms", [])

            if isinstance(forms, list):
                for form in forms:
                    if isinstance(form, dict):
                        candidates.append(form.get("form"))
                    elif isinstance(form, str):
                        candidates.append(form)

            for candidate in candidates:
                if add_word(words, candidate):
                    source_stats["kaikki"]["added"] += 1

    print("Memproses Hunspell-ID...")

    with hunspell_path.open(
        "r",
        encoding="utf-8-sig",
        errors="replace"
    ) as file:
        next(file, None)
        for line in file:
            source_stats["hunspell"]["entries"] += 1
            lemma = line.strip().split("/", 1)[0].casefold()
            if not ASCII_WORD_PATTERN.fullmatch(lemma):
                continue
            if add_word(words, lemma):
                source_stats["hunspell"]["added"] += 1

    print("Memproses WordNet Bahasa...")

    with wordnet_path.open(
        "r",
        encoding="utf-8",
        errors="replace"
    ) as file:
        for line in file:
            if line.startswith("#"):
                continue
            columns = line.rstrip("\n").split("\t")
            if len(columns) < 3 or columns[1] != "ind:lemma":
                continue
            source_stats["wordnet"]["entries"] += 1
            lemma = columns[2].strip().casefold()
            if not ASCII_WORD_PATTERN.fullmatch(lemma):
                continue
            if add_word(words, lemma):
                source_stats["wordnet"]["added"] += 1

    print("Memproses istilah Wikidata...")

    wikidata = json.loads(wikidata_path.read_text(encoding="utf-8"))
    ixora_label = (
        wikidata.get("entities", {})
        .get("Q2717258", {})
        .get("labels", {})
        .get("id", {})
        .get("value")
    )
    if ixora_label != "Ixora":
        raise ValueError("Label bahasa Indonesia untuk Wikidata Q2717258 berubah.")
    source_stats["wikidata"]["entries"] = 1
    if add_word(words, ixora_label):
        source_stats["wikidata"]["added"] = 1

    WORDS_FILE.write_text(
        "\n".join(sorted(words)) + "\n",
        encoding="utf-8"
    )

    entries_processed = sum(
        stats["entries"] for stats in source_stats.values()
    )
    new_words = sum(
        stats["added"] for stats in source_stats.values()
    )
    attribution = f"""# Sumber Data Kosakata

- **Kaikki.org / Wiktionary Indonesia** — [data kamus](https://kaikki.org/idwiktionary/Bahasa%20Indonesia/index.html), diekstrak dari dump Wiktionary 2026-11-01. Lisensi CC BY-SA dan GFDL; pertahankan atribusi saat mendistribusikan turunannya.
- **Hunspell-ID** — [`id_ID.dic`](https://github.com/shuLhan/hunspell-id/blob/main/id_ID.dic), [LGPL-3.0-or-later](https://github.com/shuLhan/hunspell-id/blob/main/COPYING). Sumber menyebut daftar lema diperiksa menggunakan KBBI edisi 3. Hanya lema satu kata yang seluruhnya terdiri dari huruf `a-z` yang diimpor.
- **WordNet Bahasa Indonesia** — [`wn-data-ind.tab`](https://github.com/omwn/omw-data/blob/main/wns/msa/wn-data-ind.tab), [MIT](https://github.com/omwn/omw-data/blob/main/wns/msa/LICENSE). Hanya lema `ind:lemma` satu kata yang seluruhnya terdiri dari huruf `a-z` yang diimpor. Lihat juga sitasi WordNet Bahasa oleh Noor, Sapuan, dan Bond (2011) di repositori sumber.
- **Wikidata** — label Indonesia untuk [Ixora (Q2717258)](https://www.wikidata.org/wiki/Q2717258), digunakan sebagai nama genus tumbuhan; data Wikidata tersedia di bawah [CC0](https://www.wikidata.org/wiki/Wikidata:Copyright).

Tanggal pemrosesan: {datetime.now(timezone.utc).date().isoformat()}
Entri Kaikki diproses: {source_stats["kaikki"]["entries"]}
Entri Hunspell-ID diproses: {source_stats["hunspell"]["entries"]}
Entri WordNet Bahasa diproses: {source_stats["wordnet"]["entries"]}
Entri Wikidata diproses: {source_stats["wikidata"]["entries"]}
Total entri sumber diproses: {entries_processed}
Jumlah kata unik hasil gabungan: {len(words)}

Kamus awal juga memuat data dari sumber yang tercatat dalam `import_kamus.py`.
Periksa lisensi sumber-sumber tersebut sebelum penggunaan atau distribusi lebih lanjut.
"""

    (BASE_DIR / "DATA_SOURCES.md").write_text(
        attribution,
        encoding="utf-8"
    )

    print("\n========== HASIL PENAMBAHAN ==========")
    print(f"Entri Kaikki diproses : {source_stats['kaikki']['entries']:,}")
    print(f"Kata baru Kaikki      : {source_stats['kaikki']['added']:,}")
    print(f"Entri Hunspell diproses: {source_stats['hunspell']['entries']:,}")
    print(f"Kata baru Hunspell    : {source_stats['hunspell']['added']:,}")
    print(f"Entri WordNet diproses: {source_stats['wordnet']['entries']:,}")
    print(f"Kata baru WordNet     : {source_stats['wordnet']['added']:,}")
    print(f"Entri Wikidata diproses: {source_stats['wikidata']['entries']:,}")
    print(f"Kata baru Wikidata    : {source_stats['wikidata']['added']:,}")
    print(f"Total entri diproses  : {entries_processed:,}")
    print(f"Kata unik sebelumnya  : {initial_total:,}")
    print(f"Kata baru ditambahkan : {new_words:,}")
    print(f"TOTAL KATA UNIK       : {len(words):,}")
    print(f"Baris JSON rusak      : {invalid_lines:,}")
    print("File kamus            : data/words.txt")
    print("Catatan sumber         : DATA_SOURCES.md")
    print("======================================")

    if len(words) > 108000:
        print("BERHASIL: Target lebih dari 108.000 kata tercapai.")
    else:
        print(
            "Target belum tercapai. "
            "Perlu sumber tambahan yang sesuai."
        )


if __name__ == "__main__":
    main()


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
WORDFREQ_URL = (
    "https://raw.githubusercontent.com/rspeer/wordfreq/"
    "master/wordfreq/data/large_en.msgpack.gz"
)

KAIKKI_FILE = SOURCE_DIR / "kaikki-indonesia.jsonl.gz"
HUNSPELL_FILE = SOURCE_DIR / "hunspell-id.dic"
WORDNET_FILE = SOURCE_DIR / "wordnet-bahasa-indonesia.tab"
WIKIDATA_FILE = SOURCE_DIR / "wikidata-ixora.json"
WORDFREQ_FILE = SOURCE_DIR / "wordfreq-large-en.msgpack.gz"

WORD_PATTERN = re.compile(
    r"[^\W\d_]+(?:[-'’][^\W\d_]+)*",
    re.UNICODE
)
ASCII_WORD_PATTERN = re.compile(r"[a-z]+")
MIN_ENGLISH_ZIPF = 1.3
TARGET_WORD_COUNT = 300_000
NONCANONICAL_ROMAN_NUMERALS = {"iix"}
ROMAN_VALUES = (
    (1000, "m"), (900, "cm"), (500, "d"), (400, "cd"),
    (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
    (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"),
)


class MessagePackReader:
    def __init__(self, data: bytes):
        self.data = data
        self.offset = 0

    def _take(self, size: int) -> bytes:
        end = self.offset + size
        if end > len(self.data):
            raise ValueError("File wordfreq terpotong.")
        value = self.data[self.offset:end]
        self.offset = end
        return value

    def _read_size(self, size: int) -> int:
        return int.from_bytes(self._take(size), "big")

    def _read_string(self, size: int) -> str:
        return self._take(size).decode("utf-8")

    def read(self) -> object:
        marker = self._read_size(1)

        if marker <= 0x7F:
            return marker
        if marker >= 0xE0:
            return marker - 0x100
        if 0x80 <= marker <= 0x8F:
            return {
                self.read(): self.read()
                for _ in range(marker & 0x0F)
            }
        if 0x90 <= marker <= 0x9F:
            return [self.read() for _ in range(marker & 0x0F)]
        if 0xA0 <= marker <= 0xBF:
            return self._read_string(marker & 0x1F)

        if marker == 0xC0:
            return None
        if marker == 0xC2:
            return False
        if marker == 0xC3:
            return True
        if marker in (0xCC, 0xCD, 0xCE, 0xCF):
            return self._read_size({0xCC: 1, 0xCD: 2, 0xCE: 4, 0xCF: 8}[marker])
        if marker in (0xD0, 0xD1, 0xD2, 0xD3):
            size = {0xD0: 1, 0xD1: 2, 0xD2: 4, 0xD3: 8}[marker]
            return int.from_bytes(self._take(size), "big", signed=True)

        string_sizes = {0xD9: 1, 0xDA: 2, 0xDB: 4}
        if marker in string_sizes:
            return self._read_string(self._read_size(string_sizes[marker]))

        array_sizes = {0xDC: 2, 0xDD: 4}
        if marker in array_sizes:
            size = self._read_size(array_sizes[marker])
            return [self.read() for _ in range(size)]

        map_sizes = {0xDE: 2, 0xDF: 4}
        if marker in map_sizes:
            size = self._read_size(map_sizes[marker])
            return {self.read(): self.read() for _ in range(size)}

        raise ValueError(f"Format wordfreq tidak didukung: 0x{marker:02x}")


def load_wordfreq_bins(source_file: Path) -> list[list[str]]:
    with gzip.open(source_file, "rb") as file:
        reader = MessagePackReader(file.read())

    packed_data = reader.read()
    if reader.offset != len(reader.data):
        raise ValueError("Ada data tambahan di file wordfreq.")
    if not isinstance(packed_data, list) or not packed_data:
        raise ValueError("Format data wordfreq tidak valid.")

    header = packed_data[0]
    if not isinstance(header, dict) or header.get("format") != "cB" or header.get("version") != 1:
        raise ValueError("Versi format wordfreq tidak didukung.")

    bins = packed_data[1:]
    if not all(isinstance(words, list) for words in bins):
        raise ValueError("Bin wordfreq tidak valid.")
    return bins


def roman_numeral(number: int) -> str:
    result = []
    for value, numeral in ROMAN_VALUES:
        count, number = divmod(number, value)
        result.extend([numeral] * count)
    return "".join(result)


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
    wordfreq_path = download_source(WORDFREQ_FILE, WORDFREQ_URL)
    source_stats = {
        "kaikki": {"entries": 0, "added": 0},
        "hunspell": {"entries": 0, "added": 0},
        "wordnet": {"entries": 0, "added": 0},
        "wikidata": {"entries": 0, "added": 0},
        "english": {"entries": 0, "added": 0},
        "roman": {"entries": 0, "added": 0},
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

    print("Memproses kata Inggris berdasarkan frekuensi...")

    for bin_index, english_words in enumerate(load_wordfreq_bins(wordfreq_path)):
        if 9 - bin_index / 100 < MIN_ENGLISH_ZIPF:
            continue
        for candidate in english_words:
            if not isinstance(candidate, str):
                continue
            word = candidate.casefold()
            if (
                not ASCII_WORD_PATTERN.fullmatch(word)
                or word in NONCANONICAL_ROMAN_NUMERALS
            ):
                continue
            source_stats["english"]["entries"] += 1
            if add_word(words, word):
                source_stats["english"]["added"] += 1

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

    print("Menambahkan angka Romawi baku...")

    for number in range(1, 4000):
        source_stats["roman"]["entries"] += 1
        if add_word(words, roman_numeral(number)):
            source_stats["roman"]["added"] += 1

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
- **wordfreq (Inggris)** — [daftar frekuensi `large_en`](https://github.com/rspeer/wordfreq/blob/master/wordfreq/data/large_en.msgpack.gz), snapshot penggunaan bahasa hingga 2021. Dipilih kata dengan frekuensi Zipf minimal {MIN_ENGLISH_ZIPF}; datanya CC BY-SA 4.0. Beri atribusi kepada Robyn Speer dan penulis SUBTLEX, serta pertahankan pemberitahuan sumber pada [NOTICE](https://github.com/rspeer/wordfreq/blob/master/NOTICE.md).
- **Angka Romawi** — dibangkitkan dengan notasi baku untuk bilangan 1–3999. Bentuk tidak baku seperti `iix` tidak ditambahkan sebagai angka Romawi.

Tanggal pemrosesan: {datetime.now(timezone.utc).date().isoformat()}
Entri Kaikki diproses: {source_stats["kaikki"]["entries"]}
Entri Hunspell-ID diproses: {source_stats["hunspell"]["entries"]}
Entri WordNet Bahasa diproses: {source_stats["wordnet"]["entries"]}
Entri Wikidata diproses: {source_stats["wikidata"]["entries"]}
Kata Inggris lolos frekuensi diproses: {source_stats["english"]["entries"]}
Angka Romawi baku diproses: {source_stats["roman"]["entries"]}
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
    print(f"Kata Inggris frekuensi: {source_stats['english']['entries']:,}")
    print(f"Kata baru Inggris     : {source_stats['english']['added']:,}")
    print(f"Angka Romawi diproses : {source_stats['roman']['entries']:,}")
    print(f"Angka Romawi baru     : {source_stats['roman']['added']:,}")
    print(f"Total entri diproses  : {entries_processed:,}")
    print(f"Kata unik sebelumnya  : {initial_total:,}")
    print(f"Kata baru ditambahkan : {new_words:,}")
    print(f"TOTAL KATA UNIK       : {len(words):,}")
    print(f"Baris JSON rusak      : {invalid_lines:,}")
    print("File kamus            : data/words.txt")
    print("Catatan sumber         : DATA_SOURCES.md")
    print("======================================")

    if len(words) >= TARGET_WORD_COUNT:
        print(f"BERHASIL: Target {TARGET_WORD_COUNT:,} kata tercapai.")
    else:
        print(f"Target belum tercapai: {len(words):,}/{TARGET_WORD_COUNT:,} kata.")


if __name__ == "__main__":
    main()

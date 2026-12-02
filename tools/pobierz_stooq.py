"""
Dociaga biezace notowania ze stooq i DOPISUJE je do data/ - bez paczki i bez CAPTCHA.

Zamiast pobierac paczke `d_us_txt`/`d_uk_txt` ze strony chronionej CAPTCHA, pyta o
kazdy ticker osobno (`stooq.com/q/d/l/?s=...`). To ten SAM dostawca, co pliki w
repo, wiec nowe sesje doklejaja sie do historii bez zadnego skalowania - inaczej
niz przy Yahoo (patrz tools/fetch_prices.py i jego trzy sita).

URUCHAMIAJ TO U SIEBIE, nie w GitHub Actions. Z adresow chmurowych stooq nie
oddaje CSV, tylko strone z zagadka weryfikujaca przegladarke - skrypt to
rozpoznaje i konczy z komunikatem, zamiast zapisac smieci. Z domowego lacza
endpoint per-ticker odpowiada normalnie.

ZASADY, ktore skrypt trzyma:
  1. Istniejacych wierszy NIE rusza. Dopisuje wylacznie daty, ktorych w pliku nie ma.
  2. Przed dopisaniem porownuje pokrywajacy sie koniec historii z feedem. To ten sam
     dostawca, wiec liczby musza sie zgadzac; jesli nie, ticker jest POMIJANY z
     glosnym komunikatem. Lepiej nie dopisac nic, niz dokleic inny szereg.
  3. Rusza tylko pliki, ktore juz sa w data/.
  4. Bez --zapisz nic nie zapisuje.

    python3 tools/pobierz_stooq.py                  # podglad
    python3 tools/pobierz_stooq.py --zapisz         # dopisuje nowe sesje
    python3 tools/pobierz_stooq.py --zapisz --push  # i wypycha na githuba
    python3 tools/pobierz_stooq.py --wszystkie      # nie tylko 17 sygnalowych
    python3 tools/pobierz_stooq.py --zrodlo kat     # z plikow lokalnych, do testow
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
UA = "momentum-invest"

SYGNALOWE = [f"{t}.us" for t in ("xlk", "ivv", "vt", "iau", "dbc")] + [
    f"{t}.uk" for t in ("cspx", "cndx", "eimi", "xres", "cmod", "igln",
                        "ihya", "lqda", "dtla", "iues", "cbu0", "ibta")
]
OKNO_KONTROLI = 15      # ile ostatnich wspolnych sesji porownujemy
TOLERANCJA = 0.0005     # 0.05% - ten sam dostawca, wiec roznice to zaokraglenia


def plik_tickera(ticker: str) -> Path | None:
    for wzor in (f"{ticker}.txt", f"*/{ticker}.txt", f"*/*/{ticker}.txt"):
        trafienia = list(DATA.glob(wzor))
        if trafienia:
            return trafienia[0]
    return None


def to_csv(raw: str) -> str:
    """Pusty string = to jest CSV. Inaczej powod, dlaczego nie - sprawdzane TAK SAMO
    dla sieci i dla --zrodlo, bo o to wlasnie chodzi w tescie."""
    if not raw.strip():
        return "pusta odpowiedz"
    if "date" in raw.splitlines()[0].lower():
        return ""
    if "javascript" in raw.lower() or "__verify" in raw:
        return "stooq zada weryfikacji przegladarki (nie CSV)"
    tekst = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw)).strip()
    return f"nie CSV: {tekst[:80]!r}"


def pobierz(ticker: str, zrodlo: Path | None, timeout: int) -> tuple[str, str]:
    """(tresc CSV, blad). Pusty blad = jest CSV."""
    if zrodlo is not None:
        p = zrodlo / f"{ticker}.csv"
        if not p.is_file():
            return "", "brak pliku w zrodle"
        raw = p.read_text(errors="replace")
        return ("", blad) if (blad := to_csv(raw)) else (raw, "")
    url = f"https://stooq.com/q/d/l/?s={ticker}&i=d"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return "", f"HTTP {e.code}"
    except Exception as e:                                   # noqa: BLE001
        return "", f"{type(e).__name__}: {e}"
    return ("", blad) if (blad := to_csv(raw)) else (raw, "")


def z_csv(raw: str) -> dict[str, list[str]]:
    """data YYYYMMDD -> [open, high, low, close, vol]."""
    out: dict[str, list[str]] = {}
    for linia in raw.splitlines()[1:]:
        p = [x.strip() for x in linia.split(",")]
        if len(p) < 5 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", p[0]):
            continue
        if any(x in ("", "N/A") for x in p[1:5]):
            continue
        wol = p[5] if len(p) > 5 and p[5] not in ("", "N/A") else "0"
        out[p[0].replace("-", "")] = [p[1], p[2], p[3], p[4], wol]
    return out


def z_pliku(sciezka: Path) -> tuple[str, list[str], dict[str, float]]:
    """(naglowek, wiersze, data -> close). Konce linii czytamy osobno, patrz `koniec`."""
    linie = sciezka.read_text(errors="replace").splitlines()
    naglowek, wiersze = linie[0], [w for w in linie[1:] if w.strip()]
    zamkniecia: dict[str, float] = {}
    for w in wiersze:
        p = w.split(",")
        if len(p) > 7 and p[2].isdigit():
            try:
                zamkniecia[p[2]] = float(p[7])
            except ValueError:
                pass
    return naglowek, wiersze, zamkniecia


def koniec(sciezka: Path) -> str:
    """Koniec linii, jakiego uzywa plik. Pliki ze stooq maja CRLF i tak zostawia je
    odswiez_dane.py, kopiujac je z paczki w calosci. Zapis z LF przepisalby KAZDA
    linie - diff na trzy tysiace wierszy zamiast na dwa i wieczna szarpanina z
    paczka, ktora przy nastepnym odswiezeniu wroci do CRLF."""
    with sciezka.open("rb") as f:
        return "\r\n" if b"\r\n" in f.read(4096) else "\n"


def sprawdz_zgodnosc(nasze: dict[str, float], feed: dict[str, list[str]]) -> str:
    """Pusty string = historia sie zgadza. Inaczej opis pierwszej rozbieznosci."""
    wspolne = sorted(set(nasze) & set(feed))[-OKNO_KONTROLI:]
    if len(wspolne) < 3:
        return f"za malo wspolnych sesji ({len(wspolne)}) zeby sprawdzic zgodnosc"
    for d in wspolne:
        a, b = nasze[d], float(feed[d][3])
        if b and abs(a - b) / b > TOLERANCJA:
            return f"rozbieznosc {d}: w repo {a}, z feedu {b}"
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zapisz", action="store_true", help="bez tego tylko podglad")
    ap.add_argument("--push", action="store_true", help="commit i push po zapisie")
    ap.add_argument("--wszystkie", action="store_true",
                    help="wszystkie pliki z data/, nie tylko 17 sygnalowych")
    ap.add_argument("--zrodlo", help="katalog z <ticker>.csv zamiast sieci (do testow)")
    ap.add_argument("--pauza", type=float, default=1.5, help="przerwa miedzy zapytaniami")
    ap.add_argument("--timeout", type=int, default=30)
    a = ap.parse_args()

    zrodlo = Path(a.zrodlo).expanduser().resolve() if a.zrodlo else None
    if a.wszystkie:
        tickery = sorted(p.name[:-4] for p in DATA.rglob("*.txt"))
    else:
        tickery = SYGNALOWE
    if not tickery:
        raise SystemExit("nie znalazlem zadnych plikow w data/")

    print(f"{'ticker':14} {'decyzja':10} szczegoly")
    print("-" * 78)
    dopisane = bez_zmian = pominiete = 0
    zmienione: list[Path] = []
    for i, ticker in enumerate(tickery):
        sciezka = plik_tickera(ticker)
        if sciezka is None:
            print(f"{ticker:14} {'pomijam':10} nie ma takiego pliku w data/")
            pominiete += 1
            continue
        if zrodlo is None and i:
            time.sleep(a.pauza)
        raw, blad = pobierz(ticker, zrodlo, a.timeout)
        if blad:
            print(f"{ticker:14} {'BLAD':10} {blad}")
            pominiete += 1
            continue
        feed = z_csv(raw)
        if not feed:
            print(f"{ticker:14} {'BLAD':10} CSV bez uzytecznych wierszy")
            pominiete += 1
            continue
        naglowek, wiersze, nasze = z_pliku(sciezka)
        niezgoda = sprawdz_zgodnosc(nasze, feed)
        if niezgoda:
            print(f"{ticker:14} {'POMIJAM':10} {niezgoda}")
            pominiete += 1
            continue
        nowe = sorted(d for d in feed if d not in nasze and (not nasze or d > max(nasze)))
        if not nowe:
            print(f"{ticker:14} {'bez zmian':10} ostatnia sesja {max(nasze) if nasze else '-'}")
            bez_zmian += 1
            continue
        etykieta = sciezka.name.split(".txt")[0].upper()
        for d in nowe:
            o, h, l, c, v = feed[d]
            wiersze.append(f"{etykieta},D,{d},000000,{o},{h},{l},{c},{v},0")
        if a.zapisz:
            wiersze.sort(key=lambda w: w.split(",")[2])
            nl = koniec(sciezka)
            sciezka.write_bytes((nl.join([naglowek, *wiersze]) + nl).encode())
            zmienione.append(sciezka)
        dopisane += len(nowe)
        print(f"{ticker:14} {'DOPISZ' if not a.zapisz else 'zrobione':10} "
              f"+{len(nowe)} sesji, do {nowe[-1]}")

    print("-" * 78)
    print(f"nowych sesji: {dopisane}, bez zmian: {bez_zmian}, pominietych: {pominiete}")
    if pominiete and dopisane == 0 and bez_zmian == 0:
        print("\nNic sie nie udalo pobrac. Jesli w powodach jest 'weryfikacja przegladarki',\n"
              "to stooq nie oddaje CSV temu laczu - pobierz paczke recznie przez przegladarke\n"
              "i uzyj tools/odswiez_dane.py.", file=sys.stderr)
        return 1
    if not a.zapisz:
        print("\nTo byl podglad. Zeby naprawde dopisac: --zapisz")
        return 0
    if not zmienione:
        return 0
    if not a.push:
        print("\nZapisane. Zeby wyslac na githuba: git add data && git commit && git push\n"
              "albo uruchom ponownie z --push")
        return 0

    dzien = max(max(z_pliku(p)[2]) for p in zmienione)
    data_iso = f"{dzien[:4]}-{dzien[4:6]}-{dzien[6:]}"
    for cmd in (["git", "add", "data"],
                ["git", "commit", "-m", f"Dane: {data_iso}"],
                ["git", "push"]):
        w = subprocess.run(cmd, cwd=ROOT)
        if w.returncode:
            print(f"\n'{' '.join(cmd)}' zwrocilo {w.returncode} - reszte dokoncz recznie.",
                  file=sys.stderr)
            return w.returncode
    print(f"\nWypchniete. Workflow 'Sygnal' ma trigger na data/** i odpali sie sam.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

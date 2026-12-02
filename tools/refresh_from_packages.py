"""
Refreshes data/ from stooq ZIP packages sitting next to this script - one command.

The package has to be downloaded with a browser: stooq.com/db/h is behind a CAPTCHA
and the per-ticker endpoint answers scripts with a proof-of-work challenge instead of
CSV (measured from a home line and from CI alike). Everything AFTER the download is
done here: read the archives, replace the files, commit, push. The "Sygnal" workflow
triggers on data/** and runs by itself.

Put d_us_txt.zip and d_uk_txt.zip next to this script and run it. Any number of
archives works and none of them has to be unpacked by hand.

NOTHING IS FULLY EXTRACTED. The US package holds tens of thousands of files and
hundreds of megabytes while data/ holds about ninety, so the script reads the archive
index and pulls out only the files the repository already has.

Rules, the same ones tools/odswiez_dane.py follows:
  1. Only files ALREADY present in data/ are touched. The package carries thousands of
     tickers that have no business in the repository.
  2. "Newer" means NEWER QUOTES, not a newer file - what counts is the last date
     inside. A package from last year will not overwrite fresh data.
  3. Without --write nothing is saved.
  4. File contents are copied byte for byte, so line endings (CRLF) stay exactly as
     the provider wrote them.

    python3 tools/refresh_from_packages.py                 # preview
    python3 tools/refresh_from_packages.py --write         # replace
    python3 tools/refresh_from_packages.py --write --push  # and push to github
    python3 tools/refresh_from_packages.py ~/Downloads     # packages elsewhere
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
HERE = Path(__file__).resolve().parent


def last_session(text: str) -> str | None:
    """Last date (YYYYMMDD) in a stooq file. None means a format we do not guess at."""
    for line in reversed(text.splitlines()[1:]):
        parts = line.split(",")
        if len(parts) > 2 and parts[2].isdigit() and len(parts[2]) == 8:
            return parts[2]
    return None


def target_files() -> dict[str, Path]:
    """File name -> where it lives in data/. On a duplicate name the first one wins."""
    out: dict[str, Path] = {}
    for p in sorted(DATA.rglob("*.txt")):
        out.setdefault(p.name.lower(), p)
    return out


def find_packages(directory: Path) -> list[Path]:
    return sorted(p for p in directory.glob("*.zip") if p.is_file())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("directory", nargs="?", default=None,
                    help="where the packages are (default: next to this script, then cwd)")
    ap.add_argument("--write", action="store_true", help="without it, preview only")
    ap.add_argument("--push", action="store_true", help="commit and push after writing")
    a = ap.parse_args()

    candidates = [Path(a.directory).expanduser().resolve()] if a.directory \
        else [HERE, Path.cwd().resolve()]
    packages: list[Path] = []
    for d in candidates:
        if d.is_dir() and (packages := find_packages(d)):
            print(f"paczki z {d}")
            break
    if not packages:
        where = " ani w ".join(str(d) for d in candidates)
        raise SystemExit(f"nie znalazlem zadnego .zip w {where}\n"
                         "Sciagnij d_us_txt.zip i d_uk_txt.zip ze stooq.com/db/h "
                         "i poloz je obok skryptu.")

    targets = target_files()
    if not targets:
        raise SystemExit(f"w {DATA} nie ma zadnego pliku .txt")
    print(f"w data/ jest {len(targets)} plikow do ewentualnego odswiezenia\n")

    # file name -> (which archive, contents, last session). With several archives the
    # one carrying newer quotes wins, so the order they are read in decides nothing.
    best: dict[str, tuple[str, bytes, str]] = {}
    for zp in packages:
        try:
            with zipfile.ZipFile(zp) as z:
                hits = 0
                for info in z.infolist():
                    if info.is_dir():
                        continue
                    name = Path(info.filename).name.lower()
                    if name not in targets:
                        continue
                    raw = z.read(info)
                    date = last_session(raw.decode("utf-8", "replace"))
                    if date is None:
                        continue
                    hits += 1
                    known = best.get(name)
                    if known is None or date > known[2]:
                        best[name] = (zp.name, raw, date)
        except zipfile.BadZipFile:
            print(f"{zp.name}: to nie jest poprawne archiwum ZIP - pomijam", file=sys.stderr)
            continue
        print(f"{zp.name}: {hits} plikow pasuje do data/")

    if not best:
        raise SystemExit("\nZadna paczka nie zawiera plikow, ktore mamy w data/.\n"
                         "Sprawdz, czy to na pewno paczki d_us_txt / d_uk_txt ze stooq.")

    print(f"\n{'plik':22} {'decyzja':10} szczegoly")
    print("-" * 78)
    replaced = skipped = 0
    changed: list[Path] = []
    for name in sorted(best):
        source, raw, fresh = best[name]
        target = targets[name]
        current = last_session(target.read_text(errors="replace"))
        if current is not None and fresh <= current:
            skipped += 1
            print(f"{name:22} {'pomijam':10} "
                  + (f"to samo ({current})" if fresh == current
                     else f"PACZKA STARSZA ({fresh} < {current})"))
            continue
        if a.write:
            target.write_bytes(raw)
            changed.append(target)
        replaced += 1
        print(f"{name:22} {'zrobione' if a.write else 'PODMIEN':10} "
              f"{current or '?'} -> {fresh}  [{source}]")

    missing = len(targets) - len(best)
    print("-" * 78)
    print(f"do podmiany: {replaced}, bez zmian: {skipped}, nie ma w paczkach: {missing}")
    if not a.write:
        print("\nTo byl podglad. Zeby naprawde podmienic: --write")
        return 0
    if not changed:
        print("\nNic sie nie zmienilo - dane sa juz aktualne.")
        return 0
    if not a.push:
        print("\nZapisane. Zeby wyslac: git add data && git commit && git push\n"
              "albo uruchom ponownie z --push")
        return 0

    day = max(best[n][2] for n in best)
    stamp = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    for cmd in (["git", "add", "data"],
                ["git", "commit", "-m", f"Dane: {stamp}"],
                ["git", "push"]):
        done = subprocess.run(cmd, cwd=ROOT)
        if done.returncode:
            print(f"\n'{' '.join(cmd)}' zwrocilo {done.returncode} - reszte dokoncz recznie.",
                  file=sys.stderr)
            return done.returncode
    print("\nWypchniete. Workflow 'Sygnal' ma trigger na data/** i odpali sie sam.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

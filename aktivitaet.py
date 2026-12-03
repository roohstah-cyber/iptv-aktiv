"""Prüft M3U-Kandidaten lokal. Benötigt PyAV (python -m pip install av)."""

import argparse
import csv
import importlib.util
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import urlopen


POSITIVE_SOURCE = "https://raw.githubusercontent.com/AdeelWajid/iptv_validated_list/main/"


def positive_list():
    def load(filename):
        with urlopen(POSITIVE_SOURCE + filename, timeout=20) as response:
            return json.load(response)

    before = load("validation_stats.json")
    streams = load("validated_streams.json")
    after = load("validation_stats.json")
    stamp = datetime.fromisoformat(before["generated_at"])
    age = datetime.now(timezone.utc) - stamp
    if before != after or len(streams) != before["working_streams"]:
        raise ValueError("Die externe Quelle wurde während des Abrufs aktualisiert")
    if not timedelta(minutes=-5) <= age <= timedelta(hours=24):
        raise ValueError(f"Externer Prüfstand außerhalb des 24-Stunden-Fensters: {stamp.isoformat()}")
    return {entry["url"] for entry in streams}, stamp.isoformat()


def decode(url):
    import av

    with av.open(url, timeout=(5, 5)) as stream:
        for frame in stream.decode(video=0):
            return 0 if frame.width and frame.height else 1
    return 1


def candidates(path):
    name = None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line.startswith("#EXTINF:"):
            name = re.split(r',(?=(?:[^"]*"[^"]*")*[^"]*$)', line, maxsplit=1)[-1]
        elif line and not line.startswith("#") and name is not None:
            yield path.stem, name, line
            name = None


def probe(url):
    for attempt in (1, 2):
        try:
            result = subprocess.run(
                [sys.executable, __file__, "--decode", url],
                capture_output=True,
                timeout=15,
            )
        except subprocess.TimeoutExpired:
            reason = "Zeitlimit"
        else:
            if result.returncode == 0:
                return "aktiv", attempt, ""
            reason = "Kein Videobild dekodiert"
    return "inaktiv", 2, reason


def export_playlists(paths, destination, rows, results):
    destination.mkdir()
    for path in paths:
        language = {"deu": "de", "pol": "pl"}.get(path.stem, path.stem)
        active = {url for source, _, url in rows if source == path.stem and results[url][0] == "aktiv"}
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        playlist = [lines[0]]
        entry = []
        for line in lines[1:]:
            value = line.strip()
            if value.startswith("#EXTINF:"):
                entry = [line]
            elif entry:
                entry.append(line)
                if value and not value.startswith("#"):
                    if value in active:
                        playlist.extend(entry)
                    entry = []
        folder = destination / language
        folder.mkdir()
        (folder / "playlist.m3u").write_text("\n".join(playlist) + "\n", encoding="utf-8")


def already_processed(report, stamp):
    if not report.is_file():
        return False
    with report.open(encoding="utf-8-sig", newline="") as previous:
        row = next(csv.DictReader(previous, delimiter=";"), {})
    previous_stamp = row.get("Externer Prüfstand")
    return bool(previous_stamp and datetime.fromisoformat(previous_stamp) >= datetime.fromisoformat(stamp))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("listen", type=Path, nargs="+")
    parser.add_argument("--bericht", type=Path, required=True)
    parser.add_argument("--playlist-ordner", type=Path, help="Neuer lokaler Ausgabeordner")
    parser.add_argument("--positivliste", action="store_true", help="Externe Positivliste verwenden")
    parser.add_argument("--nur-neuer-pruefstand", type=Path, help="Mit vorhandenem Abgleichbericht vergleichen")
    parser.add_argument("--sender", nargs="+", help="Nur Namen mit diesen Suchbegriffen prüfen")
    args = parser.parse_args()
    if args.nur_neuer_pruefstand and not args.positivliste:
        parser.error("--nur-neuer-pruefstand benötigt --positivliste")
    if not args.positivliste and importlib.util.find_spec("av") is None:
        parser.error("PyAV fehlt. Installation: python -m pip install av")

    rows = [row for path in args.listen for row in candidates(path)]
    if args.sender:
        rows = [row for row in rows if any(term.casefold() in row[1].casefold() for term in args.sender)]
    if not rows:
        parser.error("Keine passenden Stream-Einträge gefunden")

    urls = list(dict.fromkeys(url for _, _, url in rows))
    stamp = ""
    if args.positivliste:
        try:
            active, stamp = positive_list()
        except (OSError, ValueError, KeyError, TypeError) as error:
            parser.exit(1, f"Positivliste konnte nicht verwendet werden: {error}\n")
        if args.nur_neuer_pruefstand and already_processed(args.nur_neuer_pruefstand, stamp):
            print(f"Kein neuer externer Prüfstand ({stamp}). Keine neuen Playlists.")
            return
        results = {
            url: ("aktiv", "", "") if url in active else ("ohne Treffer", "", "Fehlt in der Positivliste")
            for url in urls
        }
    else:
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = dict(zip(urls, executor.map(probe, urls)))
    with args.bericht.open("x", encoding="utf-8-sig", newline="") as output:
        writer = csv.writer(output, delimiter=";")
        writer.writerow(["Liste", "Sender", "Stream-URL", "Status", "Versuche", "Grund", "Externer Prüfstand"])
        for language, name, url in rows:
            writer.writerow([language, name, url, *results[url], stamp])
    if args.playlist_ordner:
        export_playlists(args.listen, args.playlist_ordner, rows, results)
    print(f"{len(urls)} URLs geprüft, {sum(r[0] == 'aktiv' for r in results.values())} aktiv")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--decode":
        try:
            sys.exit(decode(sys.argv[2]))
        except Exception:
            sys.exit(1)
    main()

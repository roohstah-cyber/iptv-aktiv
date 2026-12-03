import json
import re
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"
WORK = ROOT / "work"

QUALITY = json.loads(
    (CONFIG / "quality.json").read_text(encoding="utf-8")
)


def download(url):
    request = Request(
        url,
        headers={"User-Agent": "IPTV-Aktiv/1.0"}
    )
    timeout = QUALITY["healthcheck"]["timeout_seconds"]

    with urlopen(request, timeout=timeout) as response:
        data = response.read(10_000_001)

    if len(data) > 10_000_000:
        raise ValueError("Source too large")

    return data.decode("utf-8-sig")


def parse_m3u(content):
    if not content.lstrip().startswith("#EXTM3U"):
        raise ValueError("Invalid M3U source")

    channels = []
    current = None

    for raw in content.splitlines():
        line = raw.strip()

        if line.startswith("#EXTINF:"):
            parts = re.split(
                r',(?=(?:[^"]*"[^"]*")*[^"]*$)',
                line,
                maxsplit=1
            )

            attrs = dict(re.findall(
                r'([\w-]+)="([^"]*)"', parts[0]
            ))

            current = {
                "name": parts[-1].strip(),
                "id": attrs.get("tvg-id", ""),
                "logo": attrs.get("tvg-logo", ""),
                "group": attrs.get("group-title", "")
            }

        elif current and line and not line.startswith("#"):
            url = urlsplit(line)

            if (
                url.scheme in ("http", "https")
                and url.hostname
                and not url.username
                and not url.password
            ):
                current["url"] = line
                channels.append(current)

            current = None

    return channels


def discover(language):
    config = json.loads(
        (CONFIG / f"sources_{language}.json")
        .read_text(encoding="utf-8")
    )

    if not config.get("enabled"):
        return

    candidates = []
    seen = set()

    for source in config["sources"]:
        if not source.get("enabled"):
            continue

        content = download(source["url"])

        for channel in parse_m3u(content):
            key = (channel["id"], channel["url"])

            if key in seen:
                continue

            seen.add(key)

            channel["source"] = source["name"]
            channel["priority"] = source["priority"]
            channel["language"] = language
            channel["status"] = "unreviewed"

            candidates.append(channel)

    WORK.mkdir(exist_ok=True)

    target = WORK / f"candidates_{language}.json"
    temporary = target.with_suffix(".tmp")

    temporary.write_text(
        json.dumps(
            candidates,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    temporary.replace(target)

    print(f"{language.upper()}: {len(candidates)} candidates")


if __name__ == "__main__":
    failed = []

    for language in QUALITY["languages"]:
        try:
            discover(language)
        except Exception as error:
            failed.append(language)
            print(f"{language}: ERROR: {error}")

    if failed:
        raise SystemExit(1)

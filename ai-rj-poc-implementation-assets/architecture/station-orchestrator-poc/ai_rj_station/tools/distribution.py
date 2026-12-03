#!/usr/bin/env python3
"""Third-party distribution kit (ENG-095): playlists, directory payloads and a submission checklist,
all generated from ONE source of station metadata so every directory shows the same thing.

Metadata comes from content/station.yaml (name, plus an optional `directory:` block - see
docs/distribution.md), overridable on the command line. Outputs (--out, default dist/):

  listen.pls / listen.m3u / listen.xspf   playlists for desktop players and directory "listen" links
  radio-browser.json                      payload for radio-browser.info POST /json/add
  directories.md                          TuneIn / Radio Garden / Alexa / Icecast YP checklist, pre-filled
  icecast.env                             ICECAST_YP + ICECAST_STREAM_* lines for icecast/entrypoint.sh
  readiness.json                          what is still missing before submitting anywhere

    python tools/distribution.py --public-url https://radio.example.com --out dist/
    python tools/distribution.py --public-url https://radio.example.com --probe      # ffprobe every stream URL
    python tools/distribution.py --submit-radio-browser --yes                        # really submits (public!)

Playlist builders (pls/m3u/xspf) are dependency-free. The API serves its own equivalents at
/listen.{pls,m3u,xspf} (api/api_distribution.py, same station.yaml keys); this tool is the offline kit.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

POC_DIR = Path(__file__).resolve().parent.parent
RADIO_BROWSER_API = "https://all.api.radio-browser.info"

# (mount, MIME type, bitrate kbps, codec label) - must match liquidsoap/station.liq outputs.
DEFAULT_STREAMS = [("live.mp3", "audio/mpeg", 128, "MP3"), ("live.aac", "audio/aac", 64, "AAC")]
LANG_CODES = {"english": "en", "tamil": "ta", "hindi": "hi", "telugu": "te", "malayalam": "ml", "kannada": "kn",
              "tanglish": "ta"}
LANG_NAMES = {"en": "English", "ta": "Tamil", "hi": "Hindi", "te": "Telugu", "ml": "Malayalam", "kn": "Kannada"}


@dataclass
class Stream:
    url: str
    mime: str
    bitrate: int
    codec: str


@dataclass
class StationMeta:
    name: str
    public_url: str = "http://localhost"
    description: str = ""
    genre: str = ""
    tags: list[str] = field(default_factory=list)
    homepage: str = ""
    logo: str = ""
    languages: list[str] = field(default_factory=list)
    country: str = ""
    countrycode: str = ""
    state: str = ""
    geo_lat: float | None = None
    geo_long: float | None = None
    contact_email: str = ""
    streams: list[Stream] = field(default_factory=list)
    hls_url: str = ""

    @property
    def primary(self) -> Stream:
        return self.streams[0]


def load_meta(content_dir: Path | None = None, public_url: str | None = None, **overrides) -> StationMeta:
    """station.yaml (+ its optional `directory:` block) -> StationMeta. CLI overrides win."""
    import yaml
    path = Path(content_dir or POC_DIR / "content") / "station.yaml"
    st = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    st = st or {}
    # Top-level keys are the ones the API's /listen.* routes read (api/api_distribution.py: description,
    # genre, language, country, website, logo, tags); an optional `directory:` block overrides them and
    # adds the directory-only fields (public_url, state, geo, contact).
    d = {**{k: st[k] for k in ("description", "genre", "tags", "logo") if st.get(k)}, **(st.get("directory") or {})}
    base = (public_url or os.environ.get("PUBLIC_BASE_URL") or os.environ.get("PUBLIC_URL") or d.get("public_url")
            or "http://localhost").rstrip("/")
    langs = d.get("languages") or st.get("languages") or st.get("language") or []
    if isinstance(langs, str):
        langs = [x.strip() for x in langs.split(",") if x.strip()]
    langs = [LANG_NAMES.get(x.lower(), x) for x in langs]              # "ta" -> "Tamil"
    tags = d.get("tags") or []
    if isinstance(tags, str):
        tags = [x.strip() for x in tags.split(",") if x.strip()]
    country = d.get("country") or st.get("country") or ""
    countrycode = d.get("countrycode") or (country if len(str(country)) == 2 else "")
    logo = d.get("logo") or ""
    if logo and not logo.startswith(("http://", "https://")):
        logo = base + "/" + logo.lstrip("/")
    meta = StationMeta(
        name=st.get("name") or "AI-RJ Radio", public_url=base,
        description=(d.get("description") or "").strip(), genre=d.get("genre") or "", tags=[str(t) for t in tags],
        homepage=d.get("homepage") or st.get("website") or base + "/", logo=logo, languages=list(langs),
        country=country if len(str(country)) != 2 else "", countrycode=str(countrycode),
        state=d.get("state") or "", geo_lat=d.get("geo_lat"), geo_long=d.get("geo_long"),
        contact_email=d.get("contact_email") or "")
    for k, v in overrides.items():
        if v not in (None, "", []):
            setattr(meta, k, v)
    if not meta.description:
        meta.description = (f"{meta.name}: an AI-hosted radio station. "
                            "Every song and fact is checked by our team; the host voice is synthetic.")
    mounts = d.get("streams") or [{"mount": m, "mime": t, "bitrate": b, "codec": c} for m, t, b, c in DEFAULT_STREAMS]
    meta.streams = [Stream(urllib.parse.urljoin(meta.public_url + "/", s["mount"]), s.get("mime", "audio/mpeg"),
                           int(s.get("bitrate", 128)), s.get("codec", "MP3")) for s in mounts]
    meta.hls_url = d.get("hls_url") or meta.public_url + "/hls/live.m3u8"
    return meta


# --------------------------------------------------------------------------- #
# Playlists (pure functions: the API can serve these)
# --------------------------------------------------------------------------- #

def _title(meta: StationMeta, s: Stream) -> str:
    return f"{meta.name} ({s.codec} {s.bitrate} kbps)"


def pls(meta: StationMeta) -> str:
    lines = ["[playlist]"]
    for i, s in enumerate(meta.streams, 1):
        lines += [f"File{i}={s.url}", f"Title{i}={_title(meta, s)}", f"Length{i}=-1"]
    lines += [f"NumberOfEntries={len(meta.streams)}", "Version=2", ""]
    return "\n".join(lines)


def m3u(meta: StationMeta) -> str:
    lines = ["#EXTM3U"]
    for s in meta.streams:
        lines += [f"#EXTINF:-1,{_title(meta, s)}", s.url]
    return "\n".join(lines) + "\n"


def xspf(meta: StationMeta) -> str:
    tracks = "".join(
        f"    <track>\n      <location>{escape(s.url)}</location>\n      <title>{escape(_title(meta, s))}</title>\n"
        f"      <annotation>{escape(meta.description)}</annotation>\n"
        + (f"      <image>{escape(meta.logo)}</image>\n" if meta.logo else "")
        + f"      <info>{escape(meta.homepage)}</info>\n    </track>\n" for s in meta.streams)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<playlist version="1" xmlns="http://xspf.org/ns/0/">\n'
            f"  <title>{escape(meta.name)}</title>\n  <info>{escape(meta.homepage)}</info>\n"
            + (f"  <image>{escape(meta.logo)}</image>\n" if meta.logo else "")
            + f"  <trackList>\n{tracks}  </trackList>\n</playlist>\n")


PLAYLIST_TYPES = {"pls": ("audio/x-scpls", pls), "m3u": ("audio/x-mpegurl", m3u), "xspf": ("application/xspf+xml", xspf)}


# --------------------------------------------------------------------------- #
# Directory payloads / checklist
# --------------------------------------------------------------------------- #

def radio_browser_payload(meta: StationMeta) -> dict:
    """Fields of radio-browser.info `POST /json/add` (https://api.radio-browser.info/)."""
    langs = [lang.lower() for lang in meta.languages]
    payload = {"name": meta.name, "url": meta.primary.url, "homepage": meta.homepage, "favicon": meta.logo,
               "countrycode": meta.countrycode.upper(), "state": meta.state, "language": ",".join(langs),
               "languagecodes": ",".join(dict.fromkeys(LANG_CODES.get(x, "") for x in langs if LANG_CODES.get(x))),
               "tags": ",".join(dict.fromkeys(t.lower() for t in ([meta.genre] if meta.genre else []) + meta.tags))}
    if meta.geo_lat is not None and meta.geo_long is not None:
        payload.update(geo_lat=meta.geo_lat, geo_long=meta.geo_long)
    return payload


def icecast_env(meta: StationMeta, yp: bool = False) -> str:
    q = lambda v: '"' + str(v).replace('"', "'") + '"'
    return "\n".join([
        "# icecast/entrypoint.sh directory settings (ENG-095), generated by tools/distribution.py",
        f"ICECAST_YP={'1' if yp else '0'}",
        "ICECAST_YP_URLS=http://dir.xiph.org/cgi-bin/yp-cgi",
        f"ICECAST_STREAM_NAME={q(meta.name)}",
        f"ICECAST_STREAM_DESCRIPTION={q(meta.description[:250])}",
        f"ICECAST_STREAM_GENRE={q(meta.genre or 'Various')}",
        f"ICECAST_STREAM_URL={q(meta.homepage)}", ""])


def readiness(meta: StationMeta) -> list[str]:
    """Problems every directory will reject or penalise. Empty == ready to submit."""
    p = []
    host = urllib.parse.urlparse(meta.public_url).hostname or ""
    if host in ("localhost", "127.0.0.1") or host.endswith((".local", ".example.com")) or "change-me" in host.lower():
        p.append(f"public_url {meta.public_url!r} is not a public hostname")
    if not meta.public_url.startswith("https://"):
        p.append("streams are not HTTPS (TuneIn, Alexa and most web players need HTTPS)")
    if not meta.genre:
        p.append("genre missing (station.yaml directory.genre)")
    if not meta.logo:
        p.append("logo missing (square PNG/JPG >= 600x600 at a public HTTPS URL: directory.logo)")
    elif not meta.logo.startswith("https://"):
        p.append("logo must be a public HTTPS URL")
    if not meta.languages:
        p.append("languages missing (directory.languages)")
    if not meta.countrycode or len(meta.countrycode) != 2:
        p.append("countrycode missing (ISO 3166-1 alpha-2, e.g. IN)")
    if len(meta.description) > 250:
        p.append("description longer than 250 characters (TuneIn truncates)")
    if not meta.contact_email:
        p.append("contact_email missing (TuneIn / Radio Garden ask for a station contact)")
    return p


def checklist(meta: StationMeta) -> str:
    rb = radio_browser_payload(meta)
    probs = readiness(meta)
    streams = "\n".join(f"| {s.codec} {s.bitrate} kbps | `{s.url}` | {s.mime} |" for s in meta.streams)
    ready = "\n".join(f"- [ ] {x}" for x in probs) or "- [x] nothing missing"
    return f"""# Directory submission checklist: {meta.name}

Generated by `tools/distribution.py` from `content/station.yaml`. Same metadata everywhere.

| field | value |
|---|---|
| name | {meta.name} |
| description | {meta.description} |
| genre / tags | {meta.genre or '-'} / {', '.join(meta.tags) or '-'} |
| languages | {', '.join(meta.languages) or '-'} |
| country | {meta.country or '-'} ({meta.countrycode or '-'}) {meta.state} |
| homepage | {meta.homepage} |
| logo | {meta.logo or '-'} |
| contact | {meta.contact_email or '-'} |

| stream | URL | type |
|---|---|---|
{streams}
| HLS | `{meta.hls_url}` | application/vnd.apple.mpegurl |

Playlists: `{meta.public_url}/listen.pls`, `.m3u`, `.xspf` (served by the API; or the files in this folder).

## Before submitting anywhere
{ready}
- [ ] Rights: music licensing covers the territories the directory distributes to (IPRS/PPL in India,
      plus each listener country for global directories) - see docs/decisions.
- [ ] AI disclosure line/page is live (station.yaml disclosure_*; ENG-111) and linked from the homepage.
- [ ] Stream survives a 1-hour listen from outside the network (`python tools/soak.py --stream URL --hours 1`).

## 1. Icecast YP (dir.xiph.org) - automatic
- [ ] Copy `icecast.env` into the deployment `.env` with `ICECAST_YP=1` and restart icecast.
- [ ] Check `https://dir.xiph.org/search?q={urllib.parse.quote(meta.name)}` after ~10 minutes.

## 2. radio-browser.info - API (feeds VLC, Kodi, many Android/iOS apps)
- [ ] Review `radio-browser.json`, then `python tools/distribution.py --submit-radio-browser --yes`
      (POST {RADIO_BROWSER_API}/json/add). Keep the returned station uuid in the ops notes.
- [ ] Verify: `{RADIO_BROWSER_API}/json/stations/byname/{urllib.parse.quote(meta.name)}`.
- Payload: `{json.dumps(rb, ensure_ascii=False)}`

## 3. TuneIn - manual (broadcasters.tunein.com)
- [ ] Create a broadcaster account, "Add station": name, description, genre, language, location, logo
      (>= 600x600), homepage, contact.
- [ ] Stream URL: the MP3 mount above (TuneIn prefers direct Icecast URLs, not playlists; HTTPS).
- [ ] Optional: now-playing via TuneIn AIR API (partnerId/partnerKey from TuneIn) - push from the
      `/internal/now-playing` hook (not built).
- [ ] TuneIn powers Alexa/Google/Sonos "play <station> on TuneIn": test once listed.

## 4. Radio Garden - manual (radio.garden/settings/contact -> "add a station")
- [ ] Needs: station name, city + country (they place it on the globe: use the studio city), homepage,
      HTTPS stream URL, logo. Listing is curated; expect weeks.

## 5. Alexa skill - optional, own skill
- [ ] Simplest path is TuneIn (step 3): "Alexa, play {meta.name} on TuneIn".
- [ ] Own skill: Alexa Skills Kit "AudioPlayer" interface, an HTTPS stream (valid certificate, port 443,
      MP3/AAC/HLS), skill name + invocation name, 108x108 and 512x512 icons, privacy policy URL.
      The skill's launch intent returns `AudioPlayer.Play` with the MP3 URL above.
- [ ] Certification checklist: stream starts < 5 s, handles PauseIntent/ResumeIntent/StopIntent.

## 6. Others (same metadata)
- [ ] Streema, Online Radio Box, myTuner: web forms; reuse the fields above.
- [ ] Google Assistant / Sonos: via TuneIn listing.
"""


def probe(url: str, timeout: int = 20) -> dict:
    """ffprobe a stream URL: codec, sample rate, bitrate; error text if it does not play."""
    if not shutil.which("ffprobe"):
        return {"url": url, "ok": False, "error": "ffprobe not installed"}
    cmd = ["ffprobe", "-v", "error", "-rw_timeout", str(timeout * 1_000_000), "-show_entries",
           "stream=codec_name,sample_rate,channels,bit_rate", "-of", "json", url]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 10)
    except subprocess.TimeoutExpired:
        return {"url": url, "ok": False, "error": "timeout"}
    if p.returncode != 0:
        return {"url": url, "ok": False, "error": (p.stderr.strip().splitlines() or ["ffprobe failed"])[-1]}
    streams = json.loads(p.stdout or "{}").get("streams") or []
    return {"url": url, "ok": bool(streams), "streams": streams}


def submit_radio_browser(payload: dict, api: str = RADIO_BROWSER_API, opener=urllib.request.urlopen) -> dict:
    data = urllib.parse.urlencode({k: v for k, v in payload.items() if v not in ("", None)}).encode()
    req = urllib.request.Request(f"{api}/json/add", data=data, headers={"User-Agent": "ai-rj-station/1.0"})
    with opener(req, timeout=20) as r:
        return json.loads(r.read() or b"{}")


def write_kit(meta: StationMeta, out: Path, yp: bool = False) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    files = {"listen.pls": pls(meta), "listen.m3u": m3u(meta), "listen.xspf": xspf(meta),
             "radio-browser.json": json.dumps(radio_browser_payload(meta), indent=2, ensure_ascii=False) + "\n",
             "directories.md": checklist(meta), "icecast.env": icecast_env(meta, yp),
             "readiness.json": json.dumps({"ready": not readiness(meta), "missing": readiness(meta),
                                           "meta": asdict(meta)}, indent=2, ensure_ascii=False) + "\n"}
    written = []
    for name, text in files.items():
        p = out / name
        p.write_text(text, encoding="utf-8", newline="\n")
        written.append(p)
    return written


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--content", type=Path, default=POC_DIR / "content")
    ap.add_argument("--public-url", help="public base URL of the web/stream host (env PUBLIC_BASE_URL)")
    ap.add_argument("--genre")
    ap.add_argument("--logo")
    ap.add_argument("--description")
    ap.add_argument("--countrycode")
    ap.add_argument("--out", type=Path, default=Path("dist"))
    ap.add_argument("--yp", action="store_true", help="icecast.env with ICECAST_YP=1")
    ap.add_argument("--probe", action="store_true", help="ffprobe every stream URL (is it playable?)")
    ap.add_argument("--submit-radio-browser", action="store_true", help="POST the payload to radio-browser.info")
    ap.add_argument("--yes", action="store_true", help="confirm a public submission")
    a = ap.parse_args(argv)
    meta = load_meta(a.content, a.public_url, genre=a.genre, logo=a.logo, description=a.description,
                     countrycode=a.countrycode)
    for p in write_kit(meta, a.out, a.yp):
        print(f"wrote {p}")
    missing = readiness(meta)
    print(f"readiness: {'READY' if not missing else str(len(missing)) + ' item(s) missing'}")
    for m in missing:
        print(f"  - {m}")
    rc = 0
    if a.probe:
        for s in meta.streams:
            r = probe(s.url)
            print(f"probe {s.url}: {'OK ' + json.dumps(r['streams']) if r['ok'] else 'FAIL ' + r.get('error', '')}")
            rc |= 0 if r["ok"] else 1
    if a.submit_radio_browser:
        if missing or not a.yes:
            print("refusing to submit: " + ("fix the readiness items first" if missing else "add --yes to confirm"))
            return 2
        print(json.dumps(submit_radio_browser(radio_browser_payload(meta)), indent=2))
    return rc


if __name__ == "__main__":
    sys.exit(main())

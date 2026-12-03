# Third-party distribution (ENG-095)

Goal: the station is listed and playable on third-party directories (TuneIn, radio-browser.info,
Radio Garden, the Icecast directory, smart speakers) with the **same** name, description, genre and
logo everywhere, all generated from one source of truth.

What is built in the repo and what still needs a human:

| Piece | Where | Status |
|---|---|---|
| Station metadata for directories | `content/station.yaml` top-level keys shared with the API + optional `directory:` block (below) | keys defined; values not filled in yet (content owner) |
| Playlists `.pls` / `.m3u` / `.xspf` | `tools/distribution.py` (`pls()`, `m3u()`, `xspf()`) | built + tested |
| API routes serving the playlists | `GET /listen.{pls,m3u,xspf}` + `directory` in `GET /api/station` (`api/api_distribution.py`, web nginx proxies `/listen.*`) | built by the API owner |
| Icecast YP (dir.xiph.org) listing | `icecast/icecast.xml.tmpl` + `entrypoint.sh` (`ICECAST_YP=1`) | built, off by default; render tested |
| radio-browser.info submission | `tools/distribution.py --submit-radio-browser --yes` | payload built; **not submitted** (needs a public HTTPS host) |
| TuneIn / Radio Garden / Alexa | `dist/directories.md` (generated, pre-filled checklist) | manual web forms |
| Playability check | `tools/distribution.py --probe` (ffprobe each stream URL) | built |

The AC ("listed and playable on at least one 3rd-party platform") needs a public deployment with a
real hostname and TLS; nothing here can be submitted from a laptop on `localhost`.

## 1. Metadata: `content/station.yaml`

The API (`api/api_distribution.py`) and `tools/distribution.py` read the same top-level keys; the tool
also reads an optional `directory:` block for directory-only fields (and lets it override the shared
ones). `tools/distribution.py` reports anything missing.

```yaml
# shared with the API's /listen.* and /api/station "directory"
description: >-
  Chennai's AI-hosted radio station: indie and film music with an AI host. Every song and fact
  is checked by our team; the host voice is synthetic.
genre: Pop                                  # one main genre; Icecast YP + radio-browser tag
language: ta                                # code or name; tool maps ta -> Tamil
country: IN                                 # ISO 3166-1 alpha-2
website: https://radio.example.in/
logo: https://radio.example.in/logo-600.png # square, >= 600x600, public HTTPS (relative = under public_url)
tags: [tamil, indie, ai radio]
# directory-only (tools/distribution.py)
directory:
  public_url: https://radio.example.in      # web/stream host (also env PUBLIC_BASE_URL / PUBLIC_URL / --public-url)
  languages: [English, Tamil]               # overrides `language` when several
  state: Tamil Nadu
  geo_lat: 13.0827                          # Radio Garden / radio-browser map position (studio city)
  geo_long: 80.2707
  contact_email: radio@example.in
  # streams: defaults to live.mp3 (MP3 128k) and live.aac (AAC 64k) under public_url; HLS /hls/live.m3u8
```

Keep the description truthful about AI hosting (ENG-111): directories show it next to the stream.

## 2. Generate the kit

```bash
cd <POC>
python tools/distribution.py --public-url https://radio.example.in --out dist/
python tools/distribution.py --public-url https://radio.example.in --probe     # every stream must play
```

Output in `dist/`: `listen.pls`, `listen.m3u`, `listen.xspf`, `radio-browser.json`, `directories.md`
(checklist with every field filled in), `icecast.env`, `readiness.json`. `readiness` lists blockers:
non-public host, no HTTPS, missing genre/logo/languages/countrycode/contact.

## 3. Icecast directory (YP) listing

Off by default. To turn on, put the generated `icecast.env` lines in the deployment `.env` and pass
them to the `icecast` service (compose/k8s env), with `ICECAST_YP=1`:

| Variable | Default | Meaning |
|---|---|---|
| `ICECAST_YP` | `0` | `1` adds one `<directory>` per YP URL and sets `<public>1</public>` on `/live.mp3` and `/live.aac` |
| `ICECAST_YP_URLS` | `http://dir.xiph.org/cgi-bin/yp-cgi` | space-separated YP endpoints |
| `ICECAST_YP_TIMEOUT` | `15` | seconds per YP call |
| `ICECAST_STREAM_NAME` / `_DESCRIPTION` / `_GENRE` / `_URL` | station defaults | what directories show (XML-escaped by the entrypoint) |

With `ICECAST_YP=0` the mounts carry `<public>0</public>`, which also overrides Liquidsoap's
`public=true` default, so nothing is listed by accident. Standby mounts are never listed.
`bash ops/check_configs.sh` (check `icecast`) renders the template with YP off and on, validates the
XML and starts `icecast2` with it.

Docker compose needs these variables passed through to the `icecast` service (compose owner):

```yaml
  icecast:
    environment:
      ICECAST_YP: ${ICECAST_YP:-0}
      ICECAST_STREAM_NAME: ${ICECAST_STREAM_NAME:-AI-RJ Radio}
      ICECAST_STREAM_DESCRIPTION: ${ICECAST_STREAM_DESCRIPTION:-AI-hosted radio}
      ICECAST_STREAM_GENRE: ${ICECAST_STREAM_GENRE:-Various}
      ICECAST_STREAM_URL: ${ICECAST_STREAM_URL:-}
```

## 4. Playlists served by the API

Built by the API owner in `api/api_distribution.py` (same station.yaml keys as above):

| Route | Content-Type |
|---|---|
| `GET /listen.pls` | `audio/x-scpls` |
| `GET /listen.m3u` | `audio/x-mpegurl` |
| `GET /listen.xspf` | `application/xspf+xml` |
| `GET /api/station` → `directory` | directory metadata (streams, playlists, logo, tags) |

`web/nginx.conf` proxies `^/listen\.(pls|m3u|xspf)$` to the API, so the k8s ingress (`/` → web) needs
no change. Directories get the API URLs; `tools/distribution.py` produces the same playlists offline
(for submission forms that want a file) plus the directory payloads and checklist.

## 5. Directories

The generated `directories.md` has the step-by-step for each; summary:

- **Icecast YP (dir.xiph.org)**: automatic once `ICECAST_YP=1` and the host is public.
- **radio-browser.info**: API submission (`POST /json/add`); feeds VLC, Kodi and many mobile apps.
  `tools/distribution.py --submit-radio-browser --yes` refuses to run while anything in `readiness` is
  missing. Record the returned station UUID in the ops notes.
- **TuneIn**: broadcasters.tunein.com form (needs HTTPS MP3 URL, 600x600 logo, contact). TuneIn
  powers "Alexa / Google / Sonos, play <station> on TuneIn".
- **Radio Garden**: curated, contact form; give the studio city for the globe position.
- **Alexa skill** (optional): AudioPlayer skill pointing at the HTTPS MP3 URL; TuneIn is the cheaper path.

## 6. Before submitting

- Music licensing covers every territory the directory distributes to (global directories mean global
  listeners); AI disclosure page is live.
- `python tools/soak.py --stream https://radio.example.in/live.mp3 --hours 1` from outside the network.
- Streams go straight to Icecast (k8s ingress `/live.mp3`, `/live.aac`), not through a CDN cache.

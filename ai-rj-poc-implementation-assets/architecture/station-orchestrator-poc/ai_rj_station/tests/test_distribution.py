"""Third-party distribution kit (ENG-095): playlists, directory payloads, Icecast YP rendering.
python -m pytest -q tests/test_distribution.py   (no network)."""
import configparser
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

POC = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(POC / "tools"))
import distribution as dist  # noqa: E402

FULL = """name: Nila FM & Friends
directory:
  public_url: https://radio.nilafm.in
  genre: Pop
  tags: [tamil, indie, ai]
  description: Chennai's AI-hosted radio.
  logo: https://radio.nilafm.in/logo-600.png
  languages: [English, Tamil]
  country: India
  countrycode: in
  state: Tamil Nadu
  geo_lat: 13.08
  geo_long: 80.27
  contact_email: hello@nilafm.in
"""


def content_dir(tmp, text):
    d = Path(tmp)
    (d / "station.yaml").write_text(text, encoding="utf-8")
    return d


class MetaTests(unittest.TestCase):
    def test_full_directory_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = dist.load_meta(content_dir(tmp, FULL))
        self.assertEqual(m.name, "Nila FM & Friends")
        self.assertEqual([s.url for s in m.streams], ["https://radio.nilafm.in/live.mp3", "https://radio.nilafm.in/live.aac"])
        self.assertEqual(m.hls_url, "https://radio.nilafm.in/hls/live.m3u8")
        self.assertEqual(dist.readiness(m), [])

    def test_current_station_yaml_loads_and_lists_what_is_missing(self):
        m = dist.load_meta(POC / "content")
        self.assertTrue(m.name)
        missing = " ".join(dist.readiness(m))
        # station.yaml has description/genre/language/country/tags; host, logo and contact are placeholders
        for word in ("public hostname", "HTTPS", "logo", "contact_email"):
            self.assertIn(word, missing)
        self.assertNotIn("genre", missing)
        self.assertEqual((m.genre, m.countrycode), ("Various", "IN"))

    def test_top_level_keys_shared_with_the_api(self):
        """Same keys api/api_distribution.py reads: description, genre, language, country, website, logo, tags."""
        text = ("name: Nila FM\ndescription: AI radio.\ngenre: Pop\nlanguage: ta\ncountry: IN\n"
                "website: https://nila.example.in/\nlogo: /icon.svg\ntags: [ai, tamil]\n")
        with tempfile.TemporaryDirectory() as tmp:
            m = dist.load_meta(content_dir(tmp, text), "https://radio.nila.in")
        self.assertEqual((m.description, m.genre, m.languages, m.countrycode, m.homepage, m.logo, m.tags),
                         ("AI radio.", "Pop", ["Tamil"], "IN", "https://nila.example.in/",
                          "https://radio.nila.in/icon.svg", ["ai", "tamil"]))
        self.assertEqual(dist.radio_browser_payload(m)["languagecodes"], "ta")

    def test_cli_overrides_and_public_url_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["PUBLIC_BASE_URL"] = "https://env.example.org/"
            try:
                m = dist.load_meta(content_dir(tmp, "name: X\n"), genre="Jazz")
            finally:
                del os.environ["PUBLIC_BASE_URL"]
        self.assertEqual((m.genre, m.primary.url), ("Jazz", "https://env.example.org/live.mp3"))


class PlaylistTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.meta = dist.load_meta(content_dir(self.tmp.name, FULL))

    def test_pls_is_valid_v2(self):
        cp = configparser.ConfigParser(interpolation=None)
        cp.read_string(dist.pls(self.meta))
        sec = cp["playlist"]
        self.assertEqual((sec["NumberOfEntries"], sec["Version"]), ("2", "2"))
        self.assertEqual(sec["File1"], "https://radio.nilafm.in/live.mp3")
        self.assertIn("MP3 128 kbps", sec["Title1"])

    def test_m3u(self):
        lines = dist.m3u(self.meta).splitlines()
        self.assertEqual(lines[0], "#EXTM3U")
        self.assertTrue(lines[1].startswith("#EXTINF:-1,Nila FM & Friends"))
        self.assertEqual(lines[2], "https://radio.nilafm.in/live.mp3")

    def test_xspf_is_well_formed_and_escaped(self):
        root = ET.fromstring(dist.xspf(self.meta).encode())
        ns = {"x": "http://xspf.org/ns/0/"}
        self.assertEqual(root.find("x:title", ns).text, "Nila FM & Friends")
        locs = [e.text for e in root.findall("x:trackList/x:track/x:location", ns)]
        self.assertEqual(locs, [s.url for s in self.meta.streams])
        self.assertEqual(root.find("x:image", ns).text, self.meta.logo)

    def test_playlist_types_have_mime(self):
        self.assertEqual(dist.PLAYLIST_TYPES["pls"][0], "audio/x-scpls")
        self.assertEqual(dist.PLAYLIST_TYPES["m3u"][0], "audio/x-mpegurl")


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.meta = dist.load_meta(content_dir(self.tmp.name, FULL))

    def test_radio_browser_payload(self):
        p = dist.radio_browser_payload(self.meta)
        self.assertEqual(p["url"], "https://radio.nilafm.in/live.mp3")
        self.assertEqual((p["countrycode"], p["language"], p["languagecodes"]), ("IN", "english,tamil", "en,ta"))
        self.assertEqual(p["tags"], "pop,tamil,indie,ai")
        self.assertEqual((p["geo_lat"], p["geo_long"]), (13.08, 80.27))

    def test_submit_posts_form_encoded(self):
        seen = {}

        def opener(req, timeout):
            seen["url"], seen["body"] = req.full_url, urllib.parse.parse_qs(req.data.decode())
            return io.BytesIO(b'{"ok": true, "uuid": "abc"}')
        r = dist.submit_radio_browser(dist.radio_browser_payload(self.meta), api="https://rb.test", opener=opener)
        self.assertEqual(r["uuid"], "abc")
        self.assertEqual(seen["url"], "https://rb.test/json/add")
        self.assertEqual(seen["body"]["name"], ["Nila FM & Friends"])

    def test_cli_refuses_public_submission_without_yes_or_when_not_ready(self):
        out = Path(self.tmp.name) / "out"
        self.assertEqual(dist.main(["--content", self.tmp.name, "--out", str(out), "--submit-radio-browser"]), 2)
        self.assertEqual(dist.main(["--content", str(POC / "content"), "--out", str(out), "--submit-radio-browser",
                                    "--yes"]), 2)

    def test_kit_files_and_checklist(self):
        out = Path(self.tmp.name) / "kit"
        names = {p.name for p in dist.write_kit(self.meta, out, yp=True)}
        self.assertEqual(names, {"listen.pls", "listen.m3u", "listen.xspf", "radio-browser.json", "directories.md",
                                 "icecast.env", "readiness.json"})
        md = (out / "directories.md").read_text(encoding="utf-8")
        for section in ("TuneIn", "Radio Garden", "Alexa", "radio-browser", "Icecast YP"):
            self.assertIn(section, md)
        self.assertIn("ICECAST_YP=1", (out / "icecast.env").read_text(encoding="utf-8"))
        self.assertTrue(json.loads((out / "readiness.json").read_text(encoding="utf-8"))["ready"])


@unittest.skipUnless(shutil.which("envsubst") and shutil.which("sh"), "needs sh + envsubst (gettext)")
class IcecastTemplateTests(unittest.TestCase):
    """Render icecast/icecast.xml.tmpl through the real entrypoint.sh (ICECAST_RENDER_ONLY=1)."""

    def render(self, **env):
        e = {k: v for k, v in os.environ.items() if not k.startswith("ICECAST_")}
        e.update(ICECAST_RENDER_ONLY="1", ICECAST_CONF_OUT="-", ICECAST_TMPL=str(POC / "icecast" / "icecast.xml.tmpl"),
                 **env)
        p = subprocess.run(["sh", str(POC / "icecast" / "entrypoint.sh")], capture_output=True, text=True, env=e,
                           encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("${", p.stdout)
        return ET.fromstring(p.stdout.encode("utf-8"))

    def test_yp_off_by_default(self):
        root = self.render()
        self.assertEqual(root.findall("directory"), [])
        self.assertEqual({m.findtext("public") for m in root.findall("mount") if m.findtext("public")}, {"0"})

    def test_yp_on_adds_directories_and_metadata(self):
        root = self.render(ICECAST_YP="1", ICECAST_YP_URLS="http://dir.xiph.org/cgi-bin/yp-cgi http://yp.example/cgi",
                           ICECAST_STREAM_NAME="Nila FM & <Friends>", ICECAST_STREAM_GENRE="Pop")
        self.assertEqual([d.findtext("yp-url") for d in root.findall("directory")],
                         ["http://dir.xiph.org/cgi-bin/yp-cgi", "http://yp.example/cgi"])
        live = {m.findtext("mount-name"): m for m in root.findall("mount")}
        for mount in ("/live.mp3", "/live.aac"):
            self.assertEqual(live[mount].findtext("public"), "1")
            self.assertEqual(live[mount].findtext("stream-name"), "Nila FM & <Friends>")
            self.assertEqual(live[mount].findtext("genre"), "Pop")


if __name__ == "__main__":
    unittest.main()

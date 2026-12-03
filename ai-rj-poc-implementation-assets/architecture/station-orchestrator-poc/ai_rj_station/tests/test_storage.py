"""Media storage (ENG-098) and stored-embedding similarity (ENG-103). No network: the S3 backend is
exercised with an in-memory stub client that mimics the boto3 calls storage.py uses."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ORCH = Path(__file__).resolve().parent.parent / "orchestrator"
sys.path.insert(0, str(ORCH))

import rj_poc as rj  # noqa: E402
import storage as st  # noqa: E402
from library import scan_library_storage  # noqa: E402
from models import db  # noqa: E402
from models.store import Store  # noqa: E402
from selector import similarity as sim  # noqa: E402
from selector.rules import RuleSelector  # noqa: E402


class FakeClientError(Exception):
    def __init__(self, code="404"):
        super().__init__(code)
        self.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": 404 if code == "404" else 500}}


class FakeS3:
    """The subset of the boto3 S3 client used by storage.S3Storage."""

    def __init__(self):
        self.objects: dict[tuple[str, str], bytes] = {}
        self.downloads = 0

    def upload_file(self, filename, bucket, key):
        self.objects[(bucket, key)] = Path(filename).read_bytes()

    def put_object(self, Bucket, Key, Body):
        self.objects[(Bucket, Key)] = Body

    def download_file(self, bucket, key, filename):
        if (bucket, key) not in self.objects:
            raise FakeClientError("404")
        self.downloads += 1
        Path(filename).write_bytes(self.objects[(bucket, key)])

    def head_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            raise FakeClientError("404")
        return {"ContentLength": len(self.objects[(Bucket, Key)])}

    def delete_object(self, Bucket, Key):
        self.objects.pop((Bucket, Key), None)

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return self

    def paginate(self, Bucket, Prefix=""):
        keys = sorted(k for b, k in self.objects if b == Bucket and k.startswith(Prefix))
        for i in range(0, max(len(keys), 1), 2):                     # 2 per page: exercises pagination
            yield {"Contents": [{"Key": k} for k in keys[i:i + 2]]} if keys else {}


class TmpDir(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        st.set_storage(None)
        shutil.rmtree(self.tmp, ignore_errors=True)


class LocalStorageTests(TmpDir):
    def test_put_get_exists_delete_list(self):
        s = st.LocalStorage(self.tmp / "data")
        src = self.tmp / "x.wav"
        src.write_bytes(b"abc")
        self.assertEqual(s.put("rendered/x.wav", src), "rendered/x.wav")
        self.assertEqual(s.put("/music/a/b.flac", b"song"), "music/a/b.flac")
        self.assertEqual(s.get_local_path("rendered/x.wav").read_bytes(), b"abc")
        self.assertTrue(s.exists("music/a/b.flac"))
        self.assertEqual(s.list(), ["music/a/b.flac", "rendered/x.wav"])
        self.assertEqual(s.list("music"), ["music/a/b.flac"])
        self.assertEqual(s.list("nope"), [])
        s.delete("rendered/x.wav")
        self.assertFalse(s.exists("rendered/x.wav"))
        with self.assertRaises(FileNotFoundError):
            s.get_local_path("rendered/x.wav")
        for bad in ("../etc/passwd", "", "a/../../b"):
            with self.assertRaises(ValueError):
                s.put(bad, b"x")

    def test_publish_in_place_and_key_for(self):
        s = st.LocalStorage(self.tmp)
        f = self.tmp / "rendered" / "1_link_a.flac"
        f.parent.mkdir()
        f.write_bytes(b"seg")
        self.assertEqual(s.key_for(f), "rendered/1_link_a.flac")
        self.assertEqual(s.publish(f), f)                            # already in place: no copy
        with self.assertRaises(ValueError):
            s.key_for(Path(tempfile.gettempdir()).parent / "elsewhere.wav")

    def test_from_env_defaults_to_local(self):
        with mock.patch.dict(os.environ, {"DATA_DIR": str(self.tmp)}, clear=False):
            os.environ.pop("STORAGE_BACKEND", None)
            os.environ.pop("STORAGE_ROOT", None)
            s = st.from_env()
        self.assertEqual((s.name, s.root), ("local", self.tmp))
        with self.assertRaises(ValueError):
            st.from_env({"STORAGE_BACKEND": "ftp"})


class S3StorageTests(TmpDir):
    def make(self, **kw):
        self.client = FakeS3()
        return st.S3Storage("airj-media", cache_dir=self.tmp / "cache", client=self.client,
                            bucket_overrides={"RENDERED": "airj-rendered"}, **kw)

    def test_station_publishes_rendered_segments(self):
        from playout import PlannedItem
        from station import Station
        s = self.make()
        data = self.tmp / "data"
        seg = data / "rendered" / "1_link_a.flac"
        seg.parent.mkdir(parents=True)
        seg.write_bytes(b"segment")
        song = data / "music" / "a.flac"
        song.parent.mkdir()
        song.write_bytes(b"song")
        fake = types.SimpleNamespace(storage=s, cfg=types.SimpleNamespace(data_dir=data),
                                     published=0, publish_failures=0)
        it = PlannedItem(seg, "t", "a", "link", 5.0)
        __import__("asyncio").run(Station._publish(fake, it))
        self.assertEqual(self.client.objects[("airj-rendered", "rendered/1_link_a.flac")], b"segment")
        self.assertEqual((it.path, it.info["object_key"]), (self.tmp / "cache" / "rendered" / "1_link_a.flac",
                                                             "rendered/1_link_a.flac"))
        plain = PlannedItem(song, "t", "a", "plain", 5.0)             # library song: not re-uploaded
        __import__("asyncio").run(Station._publish(fake, plain))
        self.assertEqual((plain.path, fake.published), (song, 1))

        def broken(*a, **k):
            raise OSError("bucket unreachable")
        s.client.upload_file = broken                                # upload failure never blocks air
        seg2 = data / "rendered" / "2_link_b.flac"
        seg2.write_bytes(b"segment 2")
        it2 = PlannedItem(seg2, "t", "a", "link", 5.0)
        __import__("asyncio").run(Station._publish(fake, it2))
        self.assertEqual((it2.path, fake.publish_failures), (seg2, 1))
        self.assertNotIn("object_key", it2.info)

    def test_put_get_cache_and_buckets(self):
        s = self.make()
        f = self.tmp / "seg.flac"
        f.write_bytes(b"segment")
        local = s.publish(f, "rendered/1_link.flac")
        self.assertEqual(self.client.objects[("airj-rendered", "rendered/1_link.flac")], b"segment")
        self.assertEqual(local, self.tmp / "cache" / "rendered" / "1_link.flac")
        self.assertEqual(local.read_bytes(), b"segment")
        self.assertEqual(self.client.downloads, 0)                   # put keeps a cached copy
        s.put("music/a.flac", b"song")
        self.assertIn(("airj-media", "music/a.flac"), self.client.objects)
        (self.tmp / "cache" / "music" / "a.flac").unlink()           # evicted -> fetched again on demand
        p = s.get_local_path("music/a.flac")
        self.assertEqual((p.read_bytes(), self.client.downloads), (b"song", 1))
        s.get_local_path("music/a.flac")
        self.assertEqual(self.client.downloads, 1)                   # cache hit
        self.assertTrue(s.exists("music/a.flac"))
        self.assertFalse(s.exists("music/zzz.flac"))
        with self.assertRaises(FileNotFoundError):
            s.get_local_path("music/zzz.flac")
        self.assertEqual(list((self.tmp / "cache" / "music").glob("*.part")), [])
        s.delete("music/a.flac")
        self.assertFalse(s.exists("music/a.flac"))
        self.assertFalse((self.tmp / "cache" / "music" / "a.flac").exists())

    def test_list_with_prefix_and_pagination(self):
        s = self.make(prefix="station1")
        for k in ("music/a.flac", "music/a.json", "music/sub/b.flac", "safe/s.flac"):
            s.put(k, b"x")
        self.assertIn(("airj-media", "station1/music/a.flac"), self.client.objects)
        self.assertEqual(s.list("music"), ["music/a.flac", "music/a.json", "music/sub/b.flac"])
        self.assertEqual(s.list("rendered"), [])

    def test_error_other_than_not_found_propagates(self):
        s = self.make()
        self.client.head_object = mock.Mock(side_effect=FakeClientError("AccessDenied"))
        with self.assertRaises(FakeClientError):
            s.exists("music/a.flac")

    def test_prune_cache_keeps_queued(self):
        s = self.make()
        for i in range(4):
            s.put(f"rendered/{i}.flac", b"x" * 100)
            os.utime(s.get_local_path(f"rendered/{i}.flac"), (1000 + i, 1000 + i))
        removed = s.prune_cache(150, keep=["rendered/0.flac"])
        self.assertEqual(removed, 3)
        left = sorted(p.name for p in (self.tmp / "cache" / "rendered").iterdir())
        self.assertEqual(left, ["0.flac"])                           # oldest but queued -> kept
        self.assertTrue(s.exists("rendered/1.flac"))                 # the object itself is untouched

    def test_scan_library_from_bucket(self):
        s = self.make()
        s.put("music/song.wav", b"RIFF....")
        s.put("music/song.json", json.dumps({"title": "Neon", "artist": "Sparrows", "intro_ms": 8000}).encode())
        shutil.rmtree(self.tmp / "cache")
        (self.tmp / "cache").mkdir()
        tracks = scan_library_storage(s)
        self.assertEqual([(t.title, t.artist) for t in tracks], [("Neon", "Sparrows")])
        self.assertEqual(tracks[0].path, self.tmp / "cache" / "music" / "song.wav")
        self.assertTrue(tracks[0].path.is_file())

    def test_from_env_s3_uses_secret_files(self):
        calls = {}
        fake_boto3 = types.SimpleNamespace(client=lambda *a, **kw: calls.update(args=a, kw=kw) or FakeS3())
        secret = self.tmp / "s3_secret"
        secret.write_text("sekret\n")
        env = {"STORAGE_BACKEND": "s3", "S3_ENDPOINT_URL": "http://minio:9000", "S3_BUCKET": "media",
               "S3_BUCKET_RENDERED": "rendered-bucket", "STORAGE_CACHE_DIR": str(self.tmp / "c"),
               "S3_ACCESS_KEY_ID": "airj", "S3_SECRET_ACCESS_KEY_FILE": str(secret)}
        with mock.patch.dict(sys.modules, {"boto3": fake_boto3}), mock.patch.dict(os.environ, env):
            s = st.from_env(env)
        self.assertEqual((s.name, s.bucket, s.bucket_overrides), ("s3", "media", {"rendered": "rendered-bucket"}))
        self.assertEqual(calls["kw"]["endpoint_url"], "http://minio:9000")
        self.assertEqual((calls["kw"]["aws_access_key_id"], calls["kw"]["aws_secret_access_key"]), ("airj", "sekret"))

    @unittest.skipIf(__import__("importlib").util.find_spec("boto3") is not None, "boto3 installed")
    def test_s3_without_boto3_is_a_clear_error(self):
        with self.assertRaises(RuntimeError) as cm:
            st.S3Storage("b", cache_dir=self.tmp)
        self.assertIn("boto3", str(cm.exception))


class StoredSimilarityTests(TmpDir):
    def test_dim_matches_schema(self):
        self.assertEqual(sim.DIM, db.EMBEDDING_DIM)

    def test_selector_scores_with_stored_embeddings(self):
        store = Store(self.tmp / "s.db")
        try:
            tracks = [rj.Track("A", "X", Path("/m/a.flac"), 8000, energy=0.9, bpm=120, genre="pop"),
                      rj.Track("B", "Y", Path("/m/b.flac"), 8000, energy=0.85, bpm=118, genre="pop"),
                      rj.Track("C", "Z", Path("/m/c.flac"), 8000, energy=0.1, bpm=70, genre="ambient", mood="calm")]
            for t in tracks:
                tid = store.upsert_track({"path": str(t.path), "title": t.title, "artist": t.artist})
                store.upsert_embedding(tid, sim.embed(t))
            fn = sim.StoreSimilarity(store)
            self.assertAlmostEqual(fn(tracks[0], tracks[1]), sim.similarity(tracks[0], tracks[1]), places=3)
            self.assertGreater(fn(tracks[0], tracks[1]), fn(tracks[0], tracks[2]))
            self.assertEqual([p for p, _ in fn.similar(tracks[0], k=1)], [str(tracks[1].path)])
            other = rj.Track("D", "W", Path("/m/d.flac"), 8000)          # no stored embedding -> metadata
            self.assertAlmostEqual(fn(other, tracks[0]), sim.similarity(other, tracks[0]))
            sel = RuleSelector(tracks[1:], similarity_fn=fn)
            picked = sel.pick(like=tracks[0])
            self.assertAlmostEqual(sel.last_pick["parts"]["similarity"], fn(tracks[0], picked))
        finally:
            store.close()


class IngestStorageTests(TmpDir):
    def test_ingest_writes_embedding_and_uploads(self):
        music = self.tmp / "in"
        music.mkdir()
        wav = music / "song.wav"
        rj.synth_demo_song(wav, music / "song.json", bpm=100, intro_bars=2, body_bars=2)
        from ingest import ingest_dir
        store = Store(self.tmp / "s.db")
        client = FakeS3()
        bucket = st.S3Storage("airj-media", cache_dir=self.tmp / "cache", client=client)
        try:
            (r,) = ingest_dir(music, store=store, storage=bucket, allow_unlicensed=True)
            self.assertEqual(r["key"], "music/song.wav")
            self.assertIn(("airj-media", "music/song.json"), client.objects)
            vec = store.embedding(str(wav))
            self.assertEqual(len(vec), sim.DIM)
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()

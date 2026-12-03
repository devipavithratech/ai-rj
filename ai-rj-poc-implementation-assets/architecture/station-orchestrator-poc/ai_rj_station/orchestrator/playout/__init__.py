"""Liquidsoap telnet client + on-air buffer accounting.

The orchestrator never needs to *hear* the stream to know how far ahead it is. It records
the duration of every file it pushes, then polls two telnet commands:

    radio.queue      rids still waiting in the queue
    request.on_air   rids currently playing

An item becomes "started" the first time it shows up in on_air; from then on its remaining
time counts down in real time. buffered_seconds() = full length of every unstarted item
+ remaining time of the one on air. An item that disappears without ever airing (Liquidsoap
could not decode it) is logged loudly.

After an orchestrator restart, adopt() takes over what the previous process left in the queue
(`request.metadata <rid>`), so the buffer is not filled twice.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("playout")


@dataclass
class PlannedItem:
    path: Path
    title: str
    artist: str
    kind: str                        # plain | link | break
    duration_s: float
    script: str | None = None
    track_path: str | None = None    # set for items that contain a library song
    info: dict = field(default_factory=dict)


@dataclass
class Pending:
    rid: int
    item: PlannedItem
    pushed_at: float
    started_at: float | None = None
    queue: str = "radio"


def _clean(s: str) -> str:
    return re.sub(r"[\"\\\r\n]+", " ", s).strip()


def _ints(lines) -> list[int]:
    return [int(t) for line in lines for t in line.split() if t.lstrip("-").isdigit()]


_MD_LINE = re.compile(r'^([\w.]+)="((?:[^"\\]|\\.)*)"$')


def parse_metadata(lines) -> dict:
    """`request.metadata <rid>` output (key="value" lines, quotes backslash-escaped) -> dict."""
    out = {}
    for line in lines:
        m = _MD_LINE.match(line.strip())
        if m:
            out[m.group(1)] = re.sub(r"\\(.)", r"\1", m.group(2))
    return out


def _file_duration(path: str) -> float:
    try:
        import rj_poc
        return float(rj_poc.duration_s(Path(path)))
    except Exception as e:                    # unknown length: count it as 0 (the buffer refills sooner)
        log.warning("could not read the duration of %s: %s", path, e)
        return 0.0


def parse_status(text: str) -> dict:
    """`role=primary safe_mode=false emergency=true delay_s=7. ...` -> typed dict."""
    out: dict = {}
    for tok in text.split():
        k, sep, v = tok.partition("=")
        if not sep:
            continue
        if v in ("true", "false"):
            out[k] = v == "true"
        else:
            try:
                out[k] = float(v)
            except ValueError:
                out[k] = v
    return out


class Playout:
    def __init__(self, host: str, port: int, queue_id: str = "radio", clock=time.monotonic, timeout: float = 5.0):
        self.host, self.port, self.queue_id = host, port, queue_id
        self.clock, self.timeout = clock, timeout
        self.pending: dict[int, Pending] = {}
        self.aired_total = 0
        self.vanished_total = 0
        self.lost_total = 0               # dropped with Liquidsoap's queue when it restarted
        # Optional hooks (play log / segment lifecycle, ENG-045): called with (rid, item).
        self.on_start = None
        self.on_end = None
        self.on_lost = None               # queued item that will never air (vanished or lost)

    async def command(self, line: str) -> list[str]:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), self.timeout)
        try:
            writer.write((line + "\n").encode())
            await writer.drain()
            out = []
            while True:
                raw = await asyncio.wait_for(reader.readline(), self.timeout)
                if not raw:
                    break
                text = raw.decode(errors="replace").strip()
                if text == "END":
                    break
                out.append(text)
            writer.write(b"quit\n")
            await writer.drain()
            return out
        finally:
            writer.close()

    async def push(self, item: PlannedItem, queue: str | None = None) -> int:
        """Queue a finished file. `queue="urgent"` uses Liquidsoap's priority queue (airs at the next
        track boundary, ahead of everything in `radio`)."""
        queue = queue or self.queue_id
        uri = (f'annotate:title="{_clean(item.title)}",artist="{_clean(item.artist)}",'
               f'rj_kind="{item.kind}":{item.path}')
        resp = await self.command(f"{queue}.push {uri}")
        rids = _ints(resp)
        if not rids:
            raise RuntimeError(f"liquidsoap rejected push: {resp}")
        rid = rids[0]
        self.pending[rid] = Pending(rid, item, self.clock(), queue=queue)
        return rid

    async def adopt(self, lookup=None) -> list[int]:
        """Take over the requests a previous orchestrator process pushed and Liquidsoap still holds
        (orchestrator restart / crash, ENG-123). Without this the new process sees an empty buffer and
        queues another TARGET_BUFFER_S behind the old items (time and weather lines then air that much
        late), the old items never reach the play log and the janitor may delete their files.
        `lookup(path) -> PlannedItem | None` restores the original item (e.g. from the schedule log);
        otherwise it is rebuilt from the request metadata with the file's own duration. The item on
        air keeps its real start time (on_air_timestamp); its play-log row was written by the old
        process, so on_start is not fired again. Returns the adopted rids."""
        queued = _ints(await self.command(f"{self.queue_id}.queue"))
        on_air = _ints(await self.command("request.on_air"))
        adopted = []
        for rid in on_air + queued:
            if rid in self.pending:
                continue
            md = parse_metadata(await self.command(f"request.metadata {rid}"))
            path = md.get("filename")
            if md.get("source") != self.queue_id or not path:
                continue                            # safe playlist / jingle rotation, not ours
            item = None
            if lookup is not None:
                try:
                    item = lookup(path)
                except Exception:
                    log.exception("adopt: lookup failed for %s", path)
            if item is None:
                item = PlannedItem(Path(path), md.get("title", ""), md.get("artist", ""),
                                   md.get("rj_kind") or "plain", _file_duration(path))
            p = Pending(rid, item, self.clock(), queue=self.queue_id)
            if rid in on_air:
                try:
                    since = max(0.0, time.time() - float(md.get("on_air_timestamp", "")))
                except ValueError:
                    since = 0.0
                p.started_at = self.clock() - since
            self.pending[rid] = p
            adopted.append(rid)
        if adopted:
            log.warning("adopted %d item(s) already queued in Liquidsoap (%.0fs of audio) from a previous run",
                        len(adopted), sum(self.pending[r].item.duration_s for r in adopted))
        return adopted

    async def remove(self, rids) -> list[tuple[int, PlannedItem]]:
        """Drop queued (not yet playing) items via `airj.remove` (station.liq). Returns the (rid, item)
        pairs that are really gone from Liquidsoap's queue; an item Liquidsoap already prepared, or a
        script without airj.remove, keeps the rest queued as before."""
        rids = [r for r in rids if r in self.pending and self.pending[r].started_at is None]
        if not rids:
            return []
        await self.command("airj.remove " + " ".join(map(str, rids)))
        still = set(_ints(await self.command(f"{self.queue_id}.queue"))) | set(_ints(await self.command("request.on_air")))
        return [(r, self.pending.pop(r).item) for r in rids if r not in still]

    async def skip(self) -> list[str]:
        """Skip the item on air (admin control)."""
        return await self.command(f"{self.queue_id}.skip")

    # ---- operator controls registered by liquidsoap/station.liq (namespace "airj") ---------- #

    async def emergency(self, on: bool = True) -> str:
        """Force (or release) the emergency rotation: station-ID jingles + safe playlist (ENG-059)."""
        return " ".join(await self.command(f"airj.emergency {'on' if on else 'off'}")).strip()

    async def inputs(self) -> dict:
        """Mirror flow / studio input state for the takeover (airj.inputs): relay_ready, relay_silent,
        live_connected, live_silent. Keys Liquidsoap does not report are left out."""
        out = {}
        for part in " ".join(await self.command("airj.inputs")).split():
            k, _, v = part.partition("=")
            if v in ("true", "false"):
                out[k] = v == "true"
        return out

    async def relay(self, on: bool = True) -> str:
        """Mirror flow: put the live stream on air (on) or our own station (off)."""
        return " ".join(await self.command(f"airj.relay {'on' if on else 'off'}")).strip()

    async def dump(self) -> str:
        """Cut the delayed live audio before it airs (ENG-085)."""
        return " ".join(await self.command("airj.dump")).strip()

    async def rearm(self) -> str:
        """Allow the live input on air again after a dump."""
        return " ".join(await self.command("airj.rearm")).strip()

    async def operator_status(self) -> dict:
        """`airj.status` parsed into a dict: {"role": "primary", "emergency": True, ...}."""
        return parse_status(" ".join(await self.command("airj.status")))

    def _fire(self, hook, rid: int, item: PlannedItem) -> None:
        if hook:
            try:
                hook(rid, item)
            except Exception:
                log.exception("playout hook failed")

    async def refresh(self) -> None:
        queues = {self.queue_id} | {p.queue for p in self.pending.values()}
        queued: set[int] = set()
        for q in sorted(queues):
            queued |= set(_ints(await self.command(f"{q}.queue")))
        on_air = set(_ints(await self.command("request.on_air")))
        now = self.clock()
        gone: list[int] = []
        for rid, p in list(self.pending.items()):
            if rid in on_air:
                if p.started_at is None:
                    p.started_at = now
                    self._fire(self.on_start, rid, p.item)
                continue
            if rid in queued:
                continue
            if p.started_at is not None:
                self.aired_total += 1
                del self.pending[rid]
                self._fire(self.on_end, rid, p.item)
            elif now - p.pushed_at > 3:
                gone.append(rid)
        if len(gone) > 1 and not queued:
            # Several items gone at once and the queue is empty: Liquidsoap restarted and lost its queue
            # (not a decode problem). One warning; the station refills the buffer on this tick.
            self.lost_total += len(gone)
            log.warning("Liquidsoap lost %d queued item(s) (%.0fs of audio): restarted? refilling",
                        len(gone), sum(self.pending[r].item.duration_s for r in gone))
            for rid in gone:
                self._fire(self.on_lost, rid, self.pending.pop(rid).item)
            return
        for rid in gone:
            self.vanished_total += 1
            log.error("item never aired (undecodable?): %s", self.pending[rid].item.path)
            self._fire(self.on_lost, rid, self.pending.pop(rid).item)

    def buffered_seconds(self) -> float:
        now, total = self.clock(), 0.0
        for p in self.pending.values():
            total += p.item.duration_s if p.started_at is None else max(0.0, p.item.duration_s - (now - p.started_at))
        return total

    def now_playing(self) -> PlannedItem | None:
        now = self.clock()
        cur = [p for p in self.pending.values()
               if p.started_at is not None and p.item.duration_s - (now - p.started_at) > 0]
        return max(cur, key=lambda p: p.started_at).item if cur else None

    def queued_items(self) -> list[PlannedItem]:
        return [p.item for p in self.pending.values() if p.started_at is None]

    def protected_paths(self) -> set[str]:
        return {str(p.item.path) for p in self.pending.values()}

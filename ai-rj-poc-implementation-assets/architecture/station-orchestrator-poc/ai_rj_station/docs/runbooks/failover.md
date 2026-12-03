# Playout failover (active / standby, ENG-097)

## Design
- **Primary** Liquidsoap pushes `/live.mp3` and `/live.aac` to Icecast and receives the
  orchestrator queue.
- **Standby** Liquidsoap is the same `station.liq` with `PLAYOUT_ROLE=standby`. It plays its own
  safe playlist and emergency jingles and pushes `/standby.mp3` and `/standby.aac`. It has no
  harbor, no API posts and no HLS. Compose: `--profile ha`. k8s: `15-liquidsoap-standby.yaml`,
  scheduled on another node.
- Icecast (`icecast.xml.tmpl`) declares `/standby.*` as the `fallback-mount` of `/live.*` with
  `fallback-override`. When the primary's source connection drops, connected listeners move to
  the standby within seconds. When the primary reconnects, they move back. No DNS or floating IP
  is involved, and recovery is well under the 30 s target. **Verified: no** (not yet exercised;
  run the drill below in staging).

### Honest limits
- The standby does **not** mirror the orchestrator queue. During failover, listeners hear safe
  music and jingles, not the AI programme. Mirroring would mean the orchestrator pushing every item
  to both instances, with rid bookkeeping (not implemented).
- Icecast itself remains a single point of failure, as does the host in compose. Mitigations: HLS
  via a CDN (cached segments keep playing), a second Icecast as a relay (`<relay>` with the relay
  password) on another host behind DNS or LB health checks, or two full stacks with DNS failover.
- HLS is written only by the primary. During failover the HLS playlist stalls, and HLS players
  rebuffer until the primary is back.

## Drill (staging, quarterly)
```bash
docker compose --profile ha up -d
curl -s localhost:8000/status-json.xsl | grep -o '"listenurl":"[^"]*"'   # live.* and standby.* both present
ffplay -nodisp http://localhost:8000/live.mp3 &                           # keep a listener connected
docker compose kill liquidsoap        # simulate primary death
# expect: the listener keeps hearing audio (standby) within ~5 s, and ListenerProbeFailed does NOT fire
docker compose up -d liquidsoap       # primary back: the listener returns to the AI programme
```
k8s: `kubectl -n ai-rj delete pod -l app=liquidsoap` and watch the same.

## Real failure: primary Liquidsoap down
1. Confirm that listeners are on the standby: Icecast status shows listeners on `/standby.mp3`,
   or you hear jingles and filler.
2. `docker compose logs --tail 200 liquidsoap`. Script error, OOM or auth?
3. `docker compose up -d liquidsoap` (k8s: the Deployment restarts it automatically; check
   `kubectl -n ai-rj describe pod -l app=liquidsoap`).
4. If it crash-loops after a deploy, roll back `station.liq` ([release-rollback.md](release-rollback.md)).
5. If the node is gone (k8s), the primary reschedules onto another node. The RWX volume makes
   `/data` available there.

## Real failure: whole host down (compose, single VM)
No automatic failover. Restore service on a new VM: `ops/cloud-init.yaml`, then
[restore.md](restore.md) with the latest off-site backup. Point DNS at the new VM. Expect 30–60 min.
For a tighter RTO, run a warm second VM (same compose stack in safe mode) and use DNS failover with
health checks.

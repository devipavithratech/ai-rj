# Safe mode (music only, AI host off air)

Use it when the RJ output is wrong (bad voice, offensive or incorrect content, a provider
outage), during maintenance, or when instructed by legal or management. **When in doubt, use
safe mode first and ask questions afterwards.**

## Turn on
1. **Admin console**: Safe mode toggle (audited). This sets the SAFE_MODE flag file in `/data`.
   The orchestrator stops producing RJ segments and the station runs music only. Already-queued RJ
   items may still air, so skip them via Admin. From a shell:
   ```bash
   curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
        -d '{"on": true}' http://localhost:8080/api/admin/safe-mode
   ```
2. **Direct to playout** (the orchestrator itself is the problem, or the API is down): telnet
   `airj.safe_mode on` (see README). Liquidsoap ignores the whole orchestrator queue from the next
   track boundary and plays the client feed or the safe playlist. To cut the current item
   right away, also send `airj.skip`.
3. **Something offensive is on air right now**: `airj.emergency on` switches to the jingle and
   filler rotation immediately (mid-item). Then `airj.safe_mode on`, then `airj.emergency off`.

What plays: the client programme feed if configured, otherwise the safe playlist. Urgent
announcements (`urgent` queue) still air. Live harbor input still has priority. Use `airj.dump`
and `live.stop` to cut a live source.

## While in safe mode
- The orchestrator may keep rendering. Rendered items wait in the queue and expire per the review
  horizon. Clear bad items via Admin, then Segments (reject).
- Keep at least 20 songs in `data/safe/` so the rotation doesn't repeat audibly
  (`scripts/make_station_assets.py` tops it up).

## Turn off
1. Fix the cause, then listen to one freshly rendered segment in Admin, then Segments.
2. Toggle safe mode off in Admin and/or `airj.safe_mode off`, whichever you turned on. The AI programme resumes at the next
   track boundary.
3. Watch the first two RJ breaks live.

Note: the playout flag (`airj.safe_mode`) does not persist across a Liquidsoap restart, which
comes back with safe mode off. The admin flag (a file in `/data`) does persist. Re-apply the
playout flag after a restart if you need it.

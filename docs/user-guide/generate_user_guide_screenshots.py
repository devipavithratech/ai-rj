import os
import matplotlib.pyplot as plt
import matplotlib.patches as patches
import numpy as np

SCREENSHOT_DIR = r"c:\Users\DeviPavithraR\Documents\arffy-ai-rj\docs\user-guide\screenshots"
os.makedirs(SCREENSHOT_DIR, exist_ok=True)

# -------------------------------------------------------------
# 1. Web Player UI Screenshot
# -------------------------------------------------------------
fig, ax = plt.subplots(figsize=(10, 6.5))
fig.patch.set_facecolor('#0f172a') # Dark slate theme
ax.set_facecolor('#0f172a')
ax.axis('off')

# Browser chrome bar
chrome = patches.FancyBboxPatch((0.02, 0.88), 0.96, 0.10, boxstyle='round,pad=0.01', ec='#334155', fc='#1e293b', lw=1.5)
ax.add_patch(chrome)
# Window buttons
ax.plot(0.05, 0.93, marker='o', markersize=8, color='#ef4444')
ax.plot(0.07, 0.93, marker='o', markersize=8, color='#eab308')
ax.plot(0.09, 0.93, marker='o', markersize=8, color='#22c55e')
# URL bar
url_bar = patches.FancyBboxPatch((0.14, 0.90), 0.65, 0.06, boxstyle='round,pad=0.005', ec='#475569', fc='#0f172a', lw=1)
ax.add_patch(url_bar)
ax.text(0.16, 0.93, 'http://localhost:3000/player.html  [SECURE]', fontsize=9, va='center', color='#94a3b8', fontfamily='monospace')

# Main Card
main_card = patches.FancyBboxPatch((0.04, 0.05), 0.92, 0.80, boxstyle='round,pad=0.02', ec='#1e3a8a', fc='#1e293b', lw=2)
ax.add_patch(main_card)

# Station Header
ax.text(0.08, 0.78, 'ARFFY AI-RJ RADIO', fontsize=18, fontweight='bold', color='#38bdf8', fontfamily='sans-serif')
ax.text(0.08, 0.73, 'Autonomous 24x7 Live Broadcast | Bangalore, IN', fontsize=10, color='#94a3b8')

# Live Badge
live_badge = patches.FancyBboxPatch((0.78, 0.74), 0.14, 0.05, boxstyle='round,pad=0.005', ec='#16a34a', fc='#15803d', lw=1)
ax.add_patch(live_badge)
ax.plot(0.81, 0.765, marker='o', markersize=6, color='#86efac')
ax.text(0.85, 0.765, 'ON AIR', fontsize=10, fontweight='bold', va='center', color='#ffffff')

# Now Playing Section
np_card = patches.FancyBboxPatch((0.08, 0.44), 0.84, 0.25, boxstyle='round,pad=0.01', ec='#334155', fc='#0f172a', lw=1.5)
ax.add_patch(np_card)

ax.text(0.11, 0.64, 'NOW PLAYING', fontsize=9, fontweight='bold', color='#38bdf8')
ax.text(0.11, 0.58, 'Neon Monsoon', fontsize=16, fontweight='bold', color='#ffffff')
ax.text(0.11, 0.53, 'The Synthetic Sparrows - Album: Cybernetic Rhythms (2026)', fontsize=10, color='#cbd5e1')

# Simulated Audio Visualizer bars
x_bars = np.linspace(0.60, 0.88, 20)
np.random.seed(42)
for x in x_bars:
    h = np.random.uniform(0.03, 0.12)
    ax.plot([x, x], [0.52, 0.52 + h], color='#38bdf8', lw=3, solid_capstyle='round')

# Audio Controls
ax.text(0.11, 0.47, 'PAUSE  |  VOL [======|==] 75%  |  TIME [ 01:24 / 03:45 ]', fontsize=9, color='#94a3b8', fontfamily='monospace')

# On-Air RJ Script Card
rj_card = patches.FancyBboxPatch((0.08, 0.24), 0.84, 0.16, boxstyle='round,pad=0.01', ec='#0284c7', fc='#082f49', lw=1.5)
ax.add_patch(rj_card)
ax.text(0.11, 0.36, 'LIVE ON-AIR AI RJ NILA (SPOKEN INTRO LINK)', fontsize=9, fontweight='bold', color='#38bdf8')
ax.text(0.11, 0.28, '"Good morning! 29 degrees and partly cloudy here in Bangalore. Up next, get ready for Neon Monsoon by The Synthetic Sparrows!"',
        fontsize=9.5, fontstyle='italic', color='#e0f2fe', wrap=True)

# Upcoming Queue Preview
ax.text(0.08, 0.17, 'UPCOMING IN QUEUE:', fontsize=9, fontweight='bold', color='#94a3b8')
ax.text(0.08, 0.12, '1. Sunday Tangerine — Aria Lumen  |  2. On-Air Break (Weather & Dedications)  |  3. Paper Lanterns — The Synthetic Sparrows', fontsize=8.5, color='#cbd5e1')

plt.tight_layout()
plt.savefig(os.path.join(SCREENSHOT_DIR, 'web_player_ui.png'), dpi=200)
plt.close()

# -------------------------------------------------------------
# 2. Icecast 2 Status Screenshot
# -------------------------------------------------------------
fig, ax = plt.subplots(figsize=(10, 6.0))
fig.patch.set_facecolor('#ffffff')
ax.set_facecolor('#ffffff')
ax.axis('off')

# Header
header = patches.Rectangle((0.02, 0.86), 0.96, 0.12, ec='#cbd5e1', fc='#0b3d91')
ax.add_patch(header)
ax.text(0.05, 0.93, 'Icecast 2 Server — Station Mount Point Status', fontsize=16, fontweight='bold', color='#ffffff')
ax.text(0.05, 0.88, 'http://localhost:8000/ • Stream Mount: /live.mp3', fontsize=10, color='#93c5fd')

# Server Stats Box
box = patches.FancyBboxPatch((0.04, 0.10), 0.92, 0.72, boxstyle='round,pad=0.01', ec='#cbd5e1', fc='#f8fafc', lw=1.5)
ax.add_patch(box)

ax.text(0.08, 0.76, 'Mountpoint /live.mp3', fontsize=14, fontweight='bold', color='#0f172a')
ax.plot([0.08, 0.92], [0.73, 0.73], color='#cbd5e1', lw=1)

labels = [
    ('Stream Name:', 'Arffy AI-RJ Live Radio'),
    ('Stream Description:', 'Autonomous 24×7 AI Radio Jockey Broadcast'),
    ('Content Type:', 'audio/mpeg'),
    ('Mount Started:', 'Thu, 01 Oct 2026 09:15:00 +0530'),
    ('Bitrate / Sample Rate:', '192 kbps / 44100 Hz Stereo'),
    ('Current Listeners:', '3 (Peak: 18)'),
    ('Audio Ducking:', 'Active (-14 dB speech sidechain)'),
    ('Currently Playing:', 'Neon Monsoon — The Synthetic Sparrows'),
    ('Direct Stream URL:', 'http://localhost:8000/live.mp3')
]

y = 0.67
for lbl, val in labels:
    ax.text(0.10, y, lbl, fontsize=9.5, fontweight='bold', color='#475569')
    ax.text(0.36, y, val, fontsize=9.5, color='#0f172a', fontfamily='monospace' if 'http' in val or '192' in val else 'sans-serif')
    y -= 0.058

plt.tight_layout()
plt.savefig(os.path.join(SCREENSHOT_DIR, 'icecast_stream_status.png'), dpi=200)
plt.close()

# -------------------------------------------------------------
# 3. Listener Dedication Workflow
# -------------------------------------------------------------
fig, ax = plt.subplots(figsize=(10, 5.0))
fig.patch.set_facecolor('#ffffff')
ax.set_facecolor('#f8fafc')
ax.axis('off')

box = patches.FancyBboxPatch((0.02, 0.05), 0.96, 0.90, boxstyle='round,pad=0.02', ec='#0b3d91', fc='#ffffff', lw=2)
ax.add_patch(box)
ax.text(0.05, 0.88, 'Live Listener Dedication & Request Flow', fontsize=14, fontweight='bold', color='#0b3d91')

# Step 1
s1 = patches.FancyBboxPatch((0.05, 0.20), 0.26, 0.58, boxstyle='round,pad=0.01', ec='#0284c7', fc='#e0f2fe', lw=1.5)
ax.add_patch(s1)
ax.text(0.18, 0.70, '1. Dedication Ingestion', fontsize=11, fontweight='bold', ha='center', color='#0369a1')
ax.text(0.18, 0.45, 'Listener or Producer submits:\n\n{"name": "Priya",\n "message": "Happy Birthday",\n "status": "approved"}\n\nStored in:\ndata/requests.jsonl',
        fontsize=8.5, ha='center', color='#0c4a6e', fontfamily='monospace')

# Step 2
s2 = patches.FancyBboxPatch((0.37, 0.20), 0.26, 0.58, boxstyle='round,pad=0.01', ec='#7c3aed', fc='#ede9fe', lw=1.5)
ax.add_patch(s2)
ax.text(0.50, 0.70, '2. AI Moderation & RAG', fontsize=11, fontweight='bold', ha='center', color='#6d28d9')
ax.text(0.50, 0.45, 'moderation_agent\nchecks text safety:\n\n• Zero profanity\n• Zero hate speech\n• Verified policy rules\n\nListener MCP pops\napproved entry.',
        fontsize=8.5, ha='center', color='#4c1d95', fontfamily='sans-serif')

# Step 3
s3 = patches.FancyBboxPatch((0.69, 0.20), 0.26, 0.58, boxstyle='round,pad=0.01', ec='#16a34a', fc='#dcfce7', lw=1.5)
ax.add_patch(s3)
ax.text(0.82, 0.70, '3. On-Air Broadcast', fontsize=11, fontweight='bold', ha='center', color='#15803d')
ax.text(0.82, 0.45, 'break_agent reads live:\n\n"We have a special shout-out\nfrom Priya sending warm\nbirthday wishes to Anna!"\n\nAirs during next\nscheduled break slot.',
        fontsize=8.5, ha='center', color='#14532d', fontfamily='sans-serif')

# Arrows
ax.annotate('', xy=(0.36, 0.49), xytext=(0.32, 0.49), arrowprops=dict(arrowstyle='->', lw=2, color='#0b3d91'))
ax.annotate('', xy=(0.68, 0.49), xytext=(0.64, 0.49), arrowprops=dict(arrowstyle='->', lw=2, color='#0b3d91'))

plt.tight_layout()
plt.savefig(os.path.join(SCREENSHOT_DIR, 'listener_dedication_workflow.png'), dpi=200)
plt.close()

# -------------------------------------------------------------
# 4. CLI Station Dashboard Screenshot
# -------------------------------------------------------------
fig, ax = plt.subplots(figsize=(10, 6.0))
fig.patch.set_facecolor('#090d16') # Terminal dark
ax.set_facecolor('#090d16')
ax.axis('off')

term = patches.FancyBboxPatch((0.02, 0.05), 0.96, 0.90, boxstyle='round,pad=0.01', ec='#1e293b', fc='#090d16', lw=1.5)
ax.add_patch(term)

# Terminal header
ax.plot(0.05, 0.90, marker='o', markersize=6, color='#ef4444')
ax.plot(0.07, 0.90, marker='o', markersize=6, color='#eab308')
ax.plot(0.09, 0.90, marker='o', markersize=6, color='#22c55e')
ax.text(0.12, 0.90, 'PowerShell 7 — ./airj status', fontsize=9, color='#94a3b8', fontfamily='monospace', va='center')

term_text = """
PS C:\\arffy-ai-rj> .\\airj.ps1 status
==========================================================
 AI-RJ SERVICE STATUS
==========================================================
SERVICE              PORT       STATUS       PID
-------              ----       ------       ---
orchestrator         8000       RUNNING      14280
icecast              8000       RUNNING      (Docker)
liquidsoap           1234       RUNNING      (Docker)

--- Station Playout Status (data\\status.json) ---
{
  "updated": "2026-10-01T15:46:54",
  "buffered_s": 612.0,
  "target_buffer_s": 600.0,
  "safe_mode": false,
  "now_playing": {
    "title": "Sunday Tangerine",
    "artist": "Aria Lumen"
  },
  "upcoming_queue_depth": 24,
  "uptime_s": 3345
}
==========================================================
==========================================
       AI-RJ COMMAND STATUS REPORT        
==========================================
 Command:   airj status
 Status:    SUCCESS
 Exit code: 0
 Duration:  00:00
==========================================
"""

ax.text(0.05, 0.84, term_text, fontsize=8, color='#38bdf8', fontfamily='monospace', va='top')

plt.tight_layout()
plt.savefig(os.path.join(SCREENSHOT_DIR, 'cli_station_dashboard.png'), dpi=200)
plt.close()

print('All screenshots generated successfully')

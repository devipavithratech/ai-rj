# AI-RJ station: integration questionnaire (AIRJ-128)

**For:** the station's IT and broadcast engineering team.
**From:** the AI-RJ team.
**Why:** before we connect the AI-RJ station to your air chain, we need to know how your studio,
streaming and transmitter set-up works today. Your answers decide which of the three ways of
connecting (A, B or C, explained below) we use.

Please fill in the **Answer** column. "Don't know" and "we don't have this" are useful answers.
If a question doesn't apply to you, write "n/a".

**Please do not write passwords or keys in this document.** Where we ask how credentials are
shared, describe the method only (for example "phone call to the engineer on duty" or "password
manager share"). We will agree a secure way to exchange the actual values.

When you have answered, the provisional plan in [INTEGRATION.md](INTEGRATION.md) is confirmed or changed.

---

## 1. The three ways we can connect

The AI-RJ station is a small server (or a set of containers) that produces a finished radio
programme: an AI presenter (the "AI RJ") talking between songs, with jingles, links and breaks. It
can also take a live feed from your studio and put it on air. There are three ways to fit it into
your chain.

### Mode A: our output feeds your playout

The AI-RJ station produces its programme as an internet audio stream. Your existing playout or
automation system picks that stream up as one of its sources, for the hours you choose, and your
air chain carries on as it does today.

| | |
|---|---|
| **Pros** | Least change on your side. Your playout stays in charge of what goes to air, and you keep your current fallback and logging. Easy to try for one programme slot. |
| **Cons** | Two systems decide what plays, so timing between them (news on the hour, ad breaks) has to be lined up by hand. Our now-playing information may not reach your RDS or website unless your playout passes it on. Adds a little delay. |
| **What we need from you** | A playout system that can play a network stream (an Icecast/HTTP MP3 or AAC URL) as a source or "line". Outbound network access from your playout machine to our stream. A schedule of which hours the AI RJ covers. |
| **What works today** | Our stream is available for you to pull: `http://<station-server>:8000/live.mp3` (MP3 128 kbps) and `/live.aac` (AAC-LC 64 kbps) from our Icecast server, the same streams through our web server on port 80, and HLS at `/hls/live.m3u8`. |
| **Not supported yet** | Pushing our audio *into* your streaming server as a source (we only send to our own Icecast). A sound-card / AES / AoIP output from our server into your console. Sending now-playing data to your playout or RDS. |

### Mode B (recommended): we are the on-air chain, your studio feeds our live input

The AI-RJ station becomes the programme source for air. When a human presenter is live in your
studio, your studio encoder sends that audio to our "live input" and it goes to air straight away,
ahead of the AI programme. When the presenter stops (the encoder disconnects, or 10 seconds of
silence), the AI RJ carries on by itself. Your transmitter and your listeners take our output.

| | |
|---|---|
| **Pros** | One system decides what plays, so there are no clashes. Live presenters always win over the AI. Built-in safety: a broadcast delay (7 seconds by default) with a "dump" button to cut something before it airs, automatic fallback to a safe music playlist if anything fails, silence detection, loudness control. Now-playing information comes from one place. |
| **Cons** | Biggest change for you: our server becomes part of your on-air chain, so it needs proper power, network and monitoring. Your studio needs an encoder that can send an Icecast-style stream. Your transmitter site needs to receive our stream (see section 5). |
| **What we need from you** | A studio encoder that can send to an Icecast server (see section 4). A fixed public IP or VPN for the studio, so we only open our live input to you. A way to get our stream to the transmitter. A test window (section 11). |
| **What works today** | Live input on port **8005**, mount **`/live`**, protected by a password we give you. Broadcast delay and dump. Automatic return to the AI programme after the encoder disconnects or after 10 s of silence. A second mount **`/client`** for a backup programme feed from you, which airs only when our own programme has nothing ready (it is off unless we switch it on). Our output on Icecast port 8000 and the web server. Automatic takeover: see [runbooks/takeover.md](runbooks/takeover.md). |
| **Not supported yet** | Direct AoIP (Dante, Livewire, AES67) or sound-card input and output on our server. RDS output. Program grid import from your scheduling software (we use our own schedule format). |

### Mode C: mirror / relay (the current set-up)

We read your existing internet stream. While the admin console switch "Listeners & RJ see" is on
**Live stream**, our station relays your stream unchanged to our listeners. When the switch is
on **On air**, our listeners hear our own station instead: the AI RJ and our own local songs,
following your stream. When your presenter talks, our AI RJ talks. When you play a song, we
play one of our songs. If your stream drops, we fall back to our own station.

| | |
|---|---|
| **Pros** | Nothing changes in your studio or air chain. Only needs your public stream URL. Good for trials and for a separate online-only AI station. |
| **Cons** | We can only follow what your stream's "now playing" title tells us, so timing is approximate (a few seconds behind). It does not put the AI RJ on your FM transmitter. If your stream sends no titles, we cannot tell talk from music. |
| **What we need from you** | Your stream URL (Shoutcast or Icecast). Your stream must send song titles in its metadata ("Artist - Title"), and ideally a fixed title such as "RJ <name>" while a presenter talks. Permission to relay your stream. |
| **What works today** | Reading your stream's titles (Shoutcast v1/v2 or Icecast that sends ICY metadata). The Live stream / On air switch. Fallback to our station when your stream drops. |
| **Not supported yet** | Following anything other than the stream title (for example a playout log, or a talk/music signal from your console). |

---

## 2. Playout and automation

| # | Question | Answer |
|---|---|---|
| 2.1 | Which playout / automation software do you use, and which version? | |
| 2.2 | Can it play a network stream (HTTP/Icecast URL) as a source or line input? How? | |
| 2.3 | Can it send now-playing data out (to a URL, a file, a serial port, RDS)? In which format? | |
| 2.4 | What does it do if a source goes silent or drops? | |
| 2.5 | Who looks after it day to day (name and role, no phone numbers here)? | |
| 2.6 | Is it on a separate network or VLAN from the office network? | |

## 3. Streaming server

| # | Question | Answer |
|---|---|---|
| 3.1 | Do you run your own streaming server? Shoutcast, Icecast, or a hosted service (which one)? | |
| 3.2 | Version of the streaming server software. | |
| 3.3 | Current public stream URL(s), including the mount names (for example `/live`, `/stream`). | |
| 3.4 | Formats and bitrates of each mount (MP3 128 kbps, AAC 64 kbps, ...). | |
| 3.5 | Does the stream send song titles in its metadata? What does the title show while a presenter is talking? | |
| 3.6 | Is there a spare or test mount we can use for a shadow test (see section 11)? | |
| 3.7 | How are source passwords shared with people who need them? (Describe the method only.) | |
| 3.8 | Roughly how many listeners at peak? | |

## 4. Studio encoder

This is the box or software that turns your studio mix into an internet stream.

| # | Question | Answer |
|---|---|---|
| 4.1 | What do you use (hardware model, or software such as BUTT, Mixxx, OBS, an encoder built into your playout)? | |
| 4.2 | Can it send to an Icecast server with a host, port, mount and password? | |
| 4.3 | Can it send to two destinations at the same time (your server and ours)? | |
| 4.4 | Which formats can it send (MP3, AAC, Opus)? At what bitrate? | |
| 4.5 | Where does its audio come from (console programme bus, a dedicated mix)? | |
| 4.6 | Is there a profanity delay already in the chain? Where? | |

## 5. Studio-to-transmitter link (STL) and transmitter chain

| # | Question | Answer |
|---|---|---|
| 5.1 | How does programme audio get from the studio to the transmitter site (IP codec, microwave STL, leased line, satellite)? | |
| 5.2 | Make and model of the STL equipment at each end. | |
| 5.3 | Can the transmitter site receive an internet stream (MP3/AAC over HTTP)? Is there a stream decoder or an IP codec that can do this? | |
| 5.4 | What audio processor is used before the transmitter? Where is it? | |
| 5.5 | What happens at the transmitter if the programme feed is lost (backup audio, silence sensor)? | |
| 5.6 | Is there internet access at the transmitter site? How reliable is it? | |

## 6. Audio interface or audio-over-IP

| # | Question | Answer |
|---|---|---|
| 6.1 | Do you use AoIP in the studio (Dante, Livewire, AES67, Ravenna) or analogue / AES3? | |
| 6.2 | If we had to take audio in or out at the studio, what connection would you offer (sound card, AoIP node, stream)? | |
| 6.3 | Could you provide a machine or node that turns an internet stream into studio audio (or the other way round)? | |

Note: our server takes and gives audio as internet streams only. Direct Dante, Livewire, AES67 or
sound-card connection is **not supported yet**. If you need it, a stream-to-AoIP gateway on your
side is the current route.

## 7. RDS and now-playing metadata

| # | Question | Answer |
|---|---|---|
| 7.1 | Do you have an RDS encoder? Make and model. | |
| 7.2 | How does it get the now-playing text today (from playout, a serial or network feed, fixed text)? | |
| 7.3 | Which fields do you show (PS, RadioText, RT+)? | |
| 7.4 | Does your website or app show now-playing? Where does it get it from? | |

What we have today: our station knows what is on air at every moment and serves it as a web feed
(`/api/now-playing`, a live event stream at `/api/now-playing/stream`, and a WebSocket at
`/ws/nowplaying`); song titles also travel inside our Icecast stream. Driving an RDS encoder
directly is **not supported yet**.

## 8. Program grid (schedule)

| # | Question | Answer |
|---|---|---|
| 8.1 | Where is your weekly programme grid kept (scheduling software, spreadsheet, document)? | |
| 8.2 | Can you export it? In which format (CSV, Excel, XML, PDF)? Please send a sample. | |
| 8.3 | For each programme: name, days, start and end time, presenter, language. Is all of that in the export? | |
| 8.4 | Which hours should the AI RJ cover, and which stay with human presenters? | |
| 8.5 | Fixed items we must respect (news on the hour, ad breaks, time signals)? | |

What we have today: we keep the schedule in our own admin console (Programs tab), or load it from
our own file format. Importing your export directly (CSV, Excel, XML) is **not supported yet**; we
would convert it for you at first.

## 9. Music library

| # | Question | Answer |
|---|---|---|
| 9.1 | Where is the music library stored (playout server, network share, cloud)? | |
| 9.2 | File formats (MP3, WAV, FLAC, AAC)? | |
| 9.3 | Are the files tagged with title and artist? Or is that information in the file name, or only in the playout database? | |
| 9.4 | How is it organised (folders by genre, mood, era)? | |
| 9.5 | Roughly how many songs and how much disk space? | |
| 9.6 | Can we get a copy, or read access to a share? Who approves that? | |
| 9.7 | Which licences cover playing these songs online and on air? | |

What we can read today: MP3, M4A, AAC, FLAC, WAV, OGG and Opus files in one folder, with
sub-folders treated as moods (for example `love/`, `hits/`, `melody/`). Title and artist come from
the file tags, or from a file name like `Artist - Title.mp3`.

## 10. Network and firewall

These are the ports our station uses. Please tell us what your firewall allows.

| Port | Direction | What for | Default exposure |
|---|---|---|---|
| 8005 / TCP | Your studio encoder -> our server | Live input (mounts `/live` and `/client`) | Closed to the outside; we open it **only to your studio's IP address** |
| 8000 / TCP | Listeners or your playout -> our server | Our Icecast stream (`/live.mp3`, `/live.aac`) | Open |
| 80 / TCP | Listeners and staff -> our server | Player web page, admin console, the same streams, HLS | Open (HTTPS is added by a reverse proxy or our Kubernetes ingress) |
| Your stream's port | Our server -> your streaming server | Reading your stream (Mode C, and Mode B fallback feed) | Outbound |
| 443 / TCP | Our server -> internet | Cloud AI voice and script services, when used | Outbound |

| # | Question | Answer |
|---|---|---|
| 10.1 | Where would our server sit: in your building, at a data centre, or in the cloud? | |
| 10.2 | Fixed public IP address of the studio (needed to open port 8005 only to you). | |
| 10.3 | Can you allow outbound traffic from the studio encoder to our server on TCP 8005? | |
| 10.4 | Is a site-to-site VPN preferred instead of opening a port? | |
| 10.5 | Any proxy, deep packet inspection or bandwidth cap that might affect a constant audio stream? | |
| 10.6 | Upload bandwidth at the studio (one MP3 stream at 128 kbps needs about 0.13 Mbit/s, plus headroom). | |
| 10.7 | Who approves firewall changes, and how long does it usually take? | |

## 11. Test window and shadow-mount plan

We never go straight to air. The plan is:

1. **Shadow test.** Your studio encoder sends a copy of the live feed to our live input (or we
   read your stream), and our output is heard only by your engineers and ours (a test mount on
   your streaming server, or our own stream before it is published). Nothing changes on air.
2. **Supervised slot.** One agreed programme hour goes to air from the AI-RJ station, with an
   engineer listening and the old chain ready to switch back.
3. **Cutover.** Following our go-live checklist ([runbooks/go-live.md](runbooks/go-live.md)).

| # | Question | Answer |
|---|---|---|
| 11.1 | Preferred dates and times for the shadow test (low-audience hours are best). | |
| 11.2 | Can you provide a test mount on your streaming server? (A separate test mount on our server is not supported yet; we would keep our own stream private during the test instead.) | |
| 11.3 | Who on your side will listen and sign off each stage? | |
| 11.4 | How long should the shadow test run before a supervised slot (we suggest at least a few days)? | |
| 11.5 | How do you switch back to your old chain if needed, and how long does it take? | |
| 11.6 | Change-freeze dates we should avoid (festivals, elections, big events). | |

## 12. Your preference

| # | Question | Answer |
|---|---|---|
| 12.1 | Which mode do you prefer (A, B or C), and why? | |
| 12.2 | Anything in your set-up we haven't asked about? | |
| 12.3 | Main technical contact for this project (name and role). | |

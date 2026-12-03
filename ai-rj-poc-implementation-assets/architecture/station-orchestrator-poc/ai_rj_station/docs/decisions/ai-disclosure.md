# AI disclosure statement and on-air line (ENG-111)

**Status:** DRAFT – requires sign-off by the product owner and counsel (and the client for its station).

## Principles

1. Listeners are never led to believe the host is a human. The host may have a name and a personality,
   but says it is an AI whenever asked and in a periodic on-air line.
2. The disclosure is in the listener's language (Tamil and English at minimum for Mukil Mathi FM).
3. The voice is synthetic and does not imitate a real person (ENG-112). Any custom/cloned voice requires a
   signed consent record and is disclosed as such.
4. AI-generated content is checked: facts come only from verified data; automated safety checks run on
   every script; humans review where the program requires it.

## Station page / player text (proposed)

> **About our host.** The radio jockey you hear on this program is an artificial-intelligence host.
> Its scripts are written by an AI model using only verified information — song details, the time,
> weather and approved listener messages — and pass automated safety checks (and, for some programs,
> a human producer) before they air. The voice is a synthetic voice and does not belong to any real
> person. Music selection follows rules set by our programming team. Questions or complaints:
> <contact address>.

Tamil (draft — needs native review):
> **எங்கள் தொகுப்பாளர் பற்றி.** இந்த நிகழ்ச்சியில் நீங்கள் கேட்கும் ரேடியோ ஜாக்கி ஒரு செயற்கை நுண்ணறிவு (AI)
> தொகுப்பாளர். சரிபார்க்கப்பட்ட தகவல்களை மட்டுமே பயன்படுத்தி AI உருவாக்கும் உரைகள், ஒலிபரப்புக்கு முன்
> தானியங்கி பாதுகாப்பு சோதனைகளைக் கடக்கின்றன. இந்தக் குரல் செயற்கையானது; எந்த உண்மையான நபருடையதும் அல்ல.

## On-air disclosure lines (rotate; ≤ 12 s each)

- EN: "You're listening to Mukil Mathi FM. I'm Nila, your AI host — our team picks the music and checks what I say."
- EN: "Quick reminder: I'm an AI voice, not a person. Thanks for spending your morning with me!"
- TA: "நீங்கள் கேட்டுக்கொண்டிருப்பது முகில் மதி எஃப்எம். நான் நிலா, உங்கள் AI தொகுப்பாளர்."
- TA: "ஒரு சிறிய நினைவூட்டல்: நான் ஒரு AI குரல். எங்கள் குழு இசையைத் தேர்ந்தெடுத்து, நான் சொல்வதைச் சரிபார்க்கிறது."
- Live calls (before consent prompt): "Hi, you've reached Nila, the station's AI host."

## Where it is implemented

| Item | Location | State |
|---|---|---|
| Disclosure line + page text | `content/station.yaml` (`disclosure_line`, `disclosure_page`) | Exists (generic AI-RJ Radio wording — replace with the text above once approved) |
| Periodic on-air slot | `content/clocks/*.yaml` → `kind: disclosure` with `every_n_hours` | Exists (every 2–3 h) |
| Prompt rule "never claim to be human" | `rj_poc.PERSONA`, persona YAML, `realtime/llm_stream.CALLER_SYSTEM` | Exists |
| Player page | web player (Agent E) | Verify it shows `disclosure_page` |

## Frequency (proposed)

At least once per program hour for AI-hosted programs, at program start, and whenever a listener asks.

## Sign-off

| Role | Name | Date |
|---|---|---|
| Product owner | | |
| Counsel | | |
| Client | | |

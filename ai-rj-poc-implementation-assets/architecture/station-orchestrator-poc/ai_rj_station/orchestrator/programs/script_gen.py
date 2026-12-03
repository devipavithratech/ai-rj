"""Script generator for the admin "Generate script" button: turns a short idea ("midnight melodies, talk
about the stars and old memories") into a draft the producer can edit before saving.

Works offline (no LLM, no paid API): phrase banks per talk kind (intro / link / outro) and language style
(tamil / english / tanglish), with the idea woven in. Two modes:
  * word for word (read_as_written): a spoken script with inline emotion tags ([excited] ... [pause] ...)
    and the usual {variables} ({program_name}, {rj_name}, {time}, {station_name}, {song_title}, {artist}),
    which are filled in when it airs;
  * guidance: instructions for the AI writer (what to talk about, mood, how to end).
`seed` makes a draft repeatable; a new seed gives another wording."""
from __future__ import annotations

import random
import re

from tts.prosody import EMOTIONS

KINDS = ("intro", "link", "outro")
STYLES = ("tamil", "english", "tanglish")
LENGTHS = {"short": 0, "medium": 1, "long": 2}
# Emotions that suit a soft delivery all the way through; the rest open with the emotion and settle to warm.
SOFT = {"calm", "romantic", "nostalgic", "sad", "devotional", "serious", "news", "mysterious", "whisper"}
SECONDS = {"intro": "60-120", "link": "15-30", "outro": "20-40"}

# Each bank: part -> list of variants. {topic} is the producer's idea; the other {...} are air-time variables.
BANKS: dict[str, dict[str, dict[str, list[str]]]] = {
    "tamil": {
        "intro": {
            "open": ["வணக்கம் வணக்கம் வணக்கம்! {station_name} நேயர்கள் எல்லாருக்கும் என் அன்பான வணக்கம்!",
                     "ஹலோ நேயர்களே, வணக்கம்! எல்லாரும் எப்படி இருக்கீங்க?",
                     "வணக்கம் நண்பர்களே! இப்போ நேரம் {time}."],
            "welcome": ["{program_name} நிகழ்ச்சிக்கு உங்களை அன்போட வரவேற்கிறேன். நான் உங்க {rj_name}.",
                        "இது {program_name}, உங்களோட நான் {rj_name}."],
            "topic": ["இன்னைக்கு நம்ம நிகழ்ச்சியில நாம பேசப்போறது {topic} பத்தி.",
                      "இன்னைக்கு நம்ம ஸ்பெஷல்: {topic}."],
            "engage": ["நீங்க இதைப் பத்தி என்ன நினைக்கிறீங்க? உங்க கருத்துக்களை எங்களோட பகிர்ந்துக்கோங்க.",
                       "நீங்க எங்க இருந்தாலும், பயணத்துல இருந்தாலும் வீட்டுல இருந்தாலும், {program_name} உங்களுக்குத் துணையா இருக்கும்.",
                       "ஒரு கப் டீ அல்லது காபியோட ரிலாக்ஸா உட்கார்ந்து கேளுங்க."],
            "extra": ["அழகான பாடல்கள், இனிமையான நினைவுகள், கொஞ்சம் பேச்சு, நிறைய சந்தோஷம், இதுதான் இன்னைக்கு நம்ம பிளான்.",
                      "வாழ்க்கையில சின்ன சின்ன சந்தோஷங்கள் தான் பெரிய நினைவுகளா மாறுது, இல்லையா?"],
            "close": ["சரி, இப்போ ஒரு அழகான பாடல் கேட்கலாம். தொடர்ந்து இணைந்திருங்கள்!",
                      "வாங்க, முதல் பாடலோட நம்ம பயணத்தை ஆரம்பிக்கலாம்!"],
        },
        "link": {
            "open": ["இப்போ நீங்க கேட்டது {artist} குரலில் {song_title}.",
                     "{song_title}, என்ன ஒரு அருமையான பாடல் இல்லையா?"],
            "topic": ["{program_name}-ல நாம {topic} பத்தி பேசிட்டு இருக்கோம்.",
                      "{topic}, இதைப் பத்தி யோசிக்கும்போதே மனசுக்கு ஒரு சந்தோஷம் வருது."],
            "engage": ["உங்களுக்குப் பிடிச்ச பாடல் எதுன்னு எங்களுக்குச் சொல்லுங்க.",
                       "நீங்க {station_name} கேட்டுட்டு இருக்கீங்க."],
            "extra": ["இசை இருந்தா எந்த நேரமும் இனிமையான நேரம் தான்."],
            "close": ["அடுத்ததா இன்னொரு அழகான பாடல் உங்களுக்காக!", "இதோ அடுத்த பாடல், கேட்டு ரசிங்க!"],
        },
        "outro": {
            "open": ["இவ்வளவு நேரம் {program_name} நிகழ்ச்சியோட இணைந்திருந்த உங்க எல்லாருக்கும் மனமார்ந்த நன்றி.",
                     "நம்ம {program_name} நிகழ்ச்சி இப்போ நிறைவுக்கு வருது."],
            "topic": ["{topic} பத்தி நாம பேசினது உங்களுக்குப் பிடிச்சிருக்கும்னு நம்பறேன்."],
            "engage": ["உங்க நாள் இனிமையா அமையட்டும்."],
            "extra": ["உங்க அன்புக்கும் ஆதரவுக்கும் ரொம்ப நன்றி."],
            "close": ["{station_name}-ல இசை தொடரும். மீண்டும் சந்திப்போம், நான் உங்க {rj_name}!",
                      "அடுத்த நிகழ்ச்சியில மீண்டும் சந்திப்போம். பை பை!"],
        },
    },
    "english": {
        "intro": {
            "open": ["Hello hello hello! A very warm welcome to everyone listening to {station_name}!",
                     "Hey there, lovely listeners! How is everyone doing?",
                     "Good to have you with us! It's {time} right now."],
            "welcome": ["Welcome to {program_name}. I'm your {rj_name}.",
                        "This is {program_name}, and I'm {rj_name}, right here with you."],
            "topic": ["Today on the show, we're talking about {topic}.",
                      "Here's what's special today: {topic}."],
            "engage": ["What do you think about it? Share your thoughts with us.",
                       "Wherever you are, travelling, working or relaxing at home, {program_name} is right here with you.",
                       "Grab a cup of tea or coffee, sit back and relax."],
            "extra": ["Beautiful songs, sweet memories, a little chat and lots of happiness, that's our plan for today.",
                      "Isn't it the little moments in life that turn into the biggest memories?"],
            "close": ["So let's begin with a beautiful song. Stay tuned!",
                      "Come on, let's start our journey with the first song!"],
        },
        "link": {
            "open": ["That was {song_title} by {artist}.", "{song_title}, what a lovely song, isn't it?"],
            "topic": ["On {program_name} we're talking about {topic}.",
                      "{topic}, just thinking about it makes me smile."],
            "engage": ["Tell us your favourite song.", "You're listening to {station_name}."],
            "extra": ["With music around, every moment is a happy moment."],
            "close": ["Here's another beautiful song, just for you!", "Up next, another one to enjoy!"],
        },
        "outro": {
            "open": ["Thank you so much for spending this time with {program_name}.",
                     "We've come to the end of {program_name}."],
            "topic": ["I hope you enjoyed our chat about {topic}."],
            "engage": ["Have a wonderful day ahead."],
            "extra": ["Thank you for all your love and support."],
            "close": ["The music continues on {station_name}. See you next time, this is {rj_name}!",
                      "Catch you on the next show. Bye bye!"],
        },
    },
    "tanglish": {
        "intro": {
            "open": ["Hello hello hello! {station_name} நேயர்கள் எல்லாருக்கும் ஒரு super வணக்கம்!",
                     "Hey friends, வணக்கம்! எல்லாரும் எப்படி இருக்கீங்க?",
                     "Good to have you here! இப்போ time {time}."],
            "welcome": ["{program_name}-க்கு welcome! நான் உங்க {rj_name}.",
                        "இது {program_name}, உங்களோட நான் {rj_name}."],
            "topic": ["இன்னைக்கு நம்ம topic: {topic}.", "Today ஸ்பெஷல் என்னன்னா, {topic}."],
            "engage": ["நீங்க என்ன நினைக்கிறீங்க? உங்க thoughts-ஐ share பண்ணுங்க.",
                       "Travel பண்ணிட்டு இருந்தாலும் வீட்டுல relax பண்ணிட்டு இருந்தாலும், {program_name} உங்களோட இருக்கும்.",
                       "ஒரு cup coffee எடுத்துக்கோங்க, relax-ஆ கேளுங்க."],
            "extra": ["அழகான songs, sweet memories, கொஞ்சம் பேச்சு, நிறைய fun, இதுதான் இன்னைக்கு plan.",
                      "Life-ல small moments தான் big memories-ஆ மாறுது, right?"],
            "close": ["சரி, ஒரு அழகான song-ஓட ஆரம்பிக்கலாம். Stay tuned!", "Let's go, first song-ஓட journey-ஐ start பண்ணலாம்!"],
        },
        "link": {
            "open": ["இப்போ நீங்க கேட்டது {artist}-ஓட {song_title}.", "{song_title}, what a song, இல்லையா?"],
            "topic": ["{program_name}-ல நாம {topic} பத்தி பேசிட்டு இருக்கோம்."],
            "engage": ["உங்க favourite song எதுன்னு சொல்லுங்க.", "நீங்க கேட்டுட்டு இருக்கீங்க {station_name}."],
            "extra": ["Music இருந்தா every moment ஒரு happy moment தான்."],
            "close": ["Next, இன்னொரு super song உங்களுக்காக!", "இதோ next song, enjoy பண்ணுங்க!"],
        },
        "outro": {
            "open": ["இவ்வளவு நேரம் {program_name}-ஓட இருந்ததுக்கு romba thanks.",
                     "நம்ம {program_name} இப்போ முடியுது."],
            "topic": ["{topic} பத்தி நாம பேசினது உங்களுக்குப் பிடிச்சிருக்கும்னு நம்பறேன்."],
            "engage": ["Have a lovely day!"],
            "extra": ["உங்க love-க்கும் support-க்கும் thanks."],
            "close": ["{station_name}-ல music தொடரும். See you soon, நான் உங்க {rj_name}!", "Next show-ல பார்ப்போம். Bye bye!"],
        },
    },
}

# Parts used per length (short / medium / long) and per kind.
PLAN = {
    "intro": (["open", "welcome", "topic", "close"],
              ["open", "welcome", "topic", "engage", "engage", "close"],
              ["open", "welcome", "topic", "engage", "extra", "engage", "extra", "close"]),
    "link": (["open", "close"], ["open", "topic", "close"], ["open", "topic", "engage", "extra", "close"]),
    "outro": (["open", "extra", "close"], ["open", "topic", "extra", "engage", "close"],
              ["open", "topic", "extra", "engage", "close"]),     # "extra" = the thank-you
}


# Topic content: what the RJ actually says ABOUT the idea. The offline writer recognises common radio themes
# by keyword and talks about them in the chosen language (a Tamil script names the theme in Tamil, not in the
# producer's English). Lines never mention stars, rain or memories unless that is the theme itself, so an
# avoid list ("no talk about rain") is honoured by skipping themes whose keywords it names.
THEMES: list[dict] = [
    {"keys": ("childhood", "child", "kid", "school", "chinna vayasu"),
     "title": {"tamil": "குழந்தைப் பருவ நினைவுகள்", "tanglish": "childhood நினைவுகள்"},
     "tamil": ["சின்ன வயசுல பள்ளிக்கூடம் போன நாட்கள், மதிய இடைவேளையில பகிர்ந்து சாப்பிட்ட சாப்பாடு, தெருவுல விளையாடின விளையாட்டு, இதெல்லாம் நினைச்சாலே முகத்துல ஒரு சிரிப்பு வருது இல்லையா?",
               "அப்போ நம்மகிட்ட பெருசா எதுவும் இல்லை, ஆனா சந்தோஷத்துக்கு மட்டும் குறைவே இல்லை.",
               "உங்க சின்ன வயசுல மறக்கவே முடியாத ஒரு நிகழ்வு எது? எங்களோட பகிர்ந்துக்கோங்க."],
     "english": ["School days, sharing lunch boxes, playing on the street till someone called us home, just thinking about it brings a smile, doesn't it?",
                 "We didn't have much back then, but we were never short of happiness.",
                 "What's one moment from your childhood you can never forget? Share it with us."],
     "tanglish": ["School days, lunch box share பண்ணது, தெருவுல evening வரைக்கும் விளையாடினது, நினைச்சாலே ஒரு smile வருது இல்லையா?",
                  "அப்போ நம்மகிட்ட பெருசா எதுவும் இல்லை, ஆனா happiness-க்கு மட்டும் குறைவே இல்லை.",
                  "உங்க childhood-ல மறக்கவே முடியாத ஒரு moment எது? எங்களோட share பண்ணுங்க."]},
    {"keys": ("memor", "nostalg", "old days", "throwback", "ninaivu"),
     "title": {"tamil": "பழைய நினைவுகள்", "tanglish": "பழைய நினைவுகள்"},
     "tamil": ["ஒரு பழைய பாட்டு கேட்கும்போது, அந்தப் பாட்டை முதல் முறையா கேட்ட நாளே கண் முன்னாடி வந்து நிக்குது.",
               "நினைவுகள் தான் நம்மளோட பெரிய சொத்து, யாராலயும் அதை எடுத்துக்க முடியாது.",
               "உங்களுக்கு ஒரு பாட்டு கேட்டா ஞாபகம் வர்ற ஒரு நினைவு இருக்கா? சொல்லுங்க."],
     "english": ["When an old song plays, the day we first heard it comes right back in front of our eyes.",
                 "Memories are our biggest treasure, nobody can take them away from us.",
                 "Is there a song that takes you straight back to a special moment? Tell us."],
     "tanglish": ["ஒரு old song கேட்கும்போது, அதை first time கேட்ட நாளே கண் முன்னாடி வந்து நிக்குது.",
                  "Memories தான் நம்மளோட biggest treasure, யாராலயும் அதை எடுத்துக்க முடியாது.",
                  "ஒரு பாட்டு கேட்டா ஞாபகம் வர்ற special memory உங்களுக்கு இருக்கா? சொல்லுங்க."]},
    {"keys": ("rain", "monsoon", "mazhai", "shower"),
     "title": {"tamil": "மழை", "tanglish": "மழை"},
     "tamil": ["ஜன்னல் வழியா மழையைப் பார்த்துக்கிட்டே ஒரு சூடான டீ குடிக்கிறது, அதுக்கு இணையான சுகம் வேற எதுவும் இல்லை.",
               "மண் வாசனை வந்ததுமே மனசு தானா ஒரு பாட்டை முணுமுணுக்க ஆரம்பிச்சுடுது.",
               "மழை நாள்ல நீங்க கேட்க விரும்பற பாட்டு எது?"],
     "english": ["Watching the rain through the window with a hot cup of tea, nothing quite beats that feeling.",
                 "The moment that smell of wet earth arrives, the heart starts humming a tune on its own.",
                 "What's your favourite song for a rainy day?"],
     "tanglish": ["Window வழியா மழையைப் பார்த்துக்கிட்டே ஒரு hot tea, அதுக்கு இணையான feeling வேற இல்லை.",
                  "மண் வாசனை வந்ததுமே மனசு தானா ஒரு பாட்டை hum பண்ண ஆரம்பிச்சுடுது.",
                  "Rainy day-க்கு உங்க favourite song எது?"]},
    {"keys": ("love", "romance", "romantic", "kadhal", "heart"),
     "title": {"tamil": "காதல்", "tanglish": "love"},
     "tamil": ["காதல்னா பெரிய வார்த்தைகள் இல்லை, ஒருத்தருக்காக காத்திருக்கிற அந்த சின்ன சின்ன நிமிஷங்கள் தான்.",
               "சொல்லாம விட்ட ஒரு வார்த்தையை கூட ஒரு பாட்டு அழகா சொல்லிடும்.",
               "உங்க மனசுக்குப் பிடிச்ச காதல் பாட்டு எது? எங்களுக்குச் சொல்லுங்க."],
     "english": ["Love isn't about big words, it's those little moments of waiting for someone.",
                 "Sometimes a song says the words we never could.",
                 "Which love song is closest to your heart? Tell us."],
     "tanglish": ["Love-னா பெரிய words இல்லை, ஒருத்தருக்காக wait பண்ற அந்த சின்ன சின்ன moments தான்.",
                  "சொல்லாம விட்ட ஒரு வார்த்தையை கூட ஒரு song அழகா சொல்லிடும்.",
                  "உங்க heart-க்கு நெருக்கமான love song எது? சொல்லுங்க."]},
    {"keys": ("friend", "nanban", "natpu", "buddy"),
     "title": {"tamil": "நட்பு", "tanglish": "friendship"},
     "tamil": ["நல்ல நண்பர்கள் கூட இருந்தா எந்தக் கஷ்டமும் பெருசா தெரியாது.",
               "டீ கடையில மணிக்கணக்கா பேசின அந்த நாட்கள் தான் வாழ்க்கையோட அழகான பக்கங்கள்.",
               "இந்த நிகழ்ச்சியை உங்க நெருங்கிய நண்பருக்கு டெடிகேட் பண்ணுங்க!"],
     "english": ["With good friends around, no trouble ever feels too big.",
                 "Those hours of chatting at the tea shop are some of life's best pages.",
                 "Dedicate this show to your closest friend!"],
     "tanglish": ["Good friends கூட இருந்தா எந்த problem-உம் பெருசா தெரியாது.",
                  "Tea kadai-ல மணிக்கணக்கா பேசின அந்த days தான் life-ஓட best pages.",
                  "இந்த show-வை உங்க best friend-க்கு dedicate பண்ணுங்க!"]},
    {"keys": ("mother", "amma", "family", "kudumbam", "father", "appa"),
     "title": {"tamil": "குடும்பம்", "tanglish": "family"},
     "tamil": ["அம்மா கையால சாப்பாடு, அப்பாவோட அந்த அமைதியான அக்கறை, இதுக்கு ஈடு இணை எதுவும் இல்லை.",
               "எவ்வளவு தூரம் போனாலும், வீடு தான் நம்ம மனசுக்கு நிம்மதி தர்ற இடம்.",
               "இன்னைக்கு உங்க குடும்பத்துல யாருக்காவது ஒரு பாட்டை டெடிகேட் பண்ணலாமே?"],
     "english": ["Food made by Amma's hands, Appa's quiet care, nothing in the world comes close.",
                 "However far we go, home is where the heart finds its peace.",
                 "Why not dedicate a song to someone in your family today?"],
     "tanglish": ["அம்மா கையால சாப்பாடு, அப்பாவோட அந்த silent care, இதுக்கு ஈடு எதுவும் இல்லை.",
                  "எவ்வளவு தூரம் போனாலும், home தான் நம்ம மனசுக்கு peace தர்ற இடம்.",
                  "இன்னைக்கு உங்க family-ல யாருக்காவது ஒரு song dedicate பண்ணலாமே?"]},
    {"keys": ("night", "midnight", "late-night", "nalliravu", "iravu", "moon"),
     "title": {"tamil": "இரவு நேரம்", "tanglish": "late night"},
     "tamil": ["ஊரே அமைதியா தூங்கும்போது, ஒரு மெல்லிய பாட்டு மனசுக்கு ஒரு துணையா இருக்கு.",
               "இரவு நேரத்துல கேட்கும் பாட்டுக்கு ஒரு தனி அர்த்தம் இருக்கு, இல்லையா?",
               "இந்த நேரத்துல வேலை பார்க்கிறவங்க, பயணம் பண்றவங்க, எல்லாருக்கும் இந்த நிகழ்ச்சி."],
     "english": ["When the whole town is asleep, a soft song is the best company.",
                 "Songs heard late at night just mean something more, don't they?",
                 "This one is for everyone working late or travelling right now."],
     "tanglish": ["ஊரே அமைதியா தூங்கும்போது, ஒரு soft song தான் best company.",
                  "Late night-ல கேட்கும் பாட்டுக்கு ஒரு special meaning இருக்கு, இல்லையா?",
                  "இந்த நேரத்துல work பண்றவங்க, travel பண்றவங்க, எல்லாருக்கும் இந்த show."]},
    {"keys": ("melod", "music", "song", "paadal", "paattu", "hits"),
     "title": {"tamil": "இனிமையான பாடல்கள்", "tanglish": "melody songs"},
     "tamil": ["நல்ல மெலடி பாட்டு ஒரு நல்ல நண்பன் மாதிரி, எப்போ கேட்டாலும் மனசை லேசாக்கிடும்.",
               "இன்னைக்கு உங்களுக்காக மனசைத் தொடும் பாடல்களா தேர்ந்தெடுத்து வச்சிருக்கோம்.",
               "உங்களுக்குப் பிடிச்ச பாட்டை கேளுங்க, அடுத்ததா அதையே போடலாம்."],
     "english": ["A good melody is like a good friend, it lightens the heart every time.",
                 "We've picked songs today that will really touch your heart.",
                 "Tell us your favourite song and we might play it next."],
     "tanglish": ["ஒரு நல்ல melody ஒரு நல்ல friend மாதிரி, எப்போ கேட்டாலும் மனசை light ஆக்கிடும்.",
                  "இன்னைக்கு உங்களுக்காக heart-ஐ touch பண்ற songs select பண்ணி வச்சிருக்கோம்.",
                  "உங்க favourite song-ஐ சொல்லுங்க, அடுத்ததா அதையே play பண்ணலாம்."]},
    {"keys": ("travel", "journey", "trip", "payanam", "road"),
     "title": {"tamil": "பயணம்", "tanglish": "travel"},
     "tamil": ["ஜன்னல் ஓர சீட்டு, ஓடுற மரங்கள், காதுல ஒரு பாட்டு, பயணம்னாலே ஒரு தனி சந்தோஷம்.",
               "போய்ச் சேர்ற இடத்தை விட, போற வழி தான் பல நேரம் அழகா இருக்கும்.",
               "நீங்க இப்போ பயணத்துல இருந்தா, இந்தப் பாடல்கள் உங்களுக்குத் துணையா இருக்கும்."],
     "english": ["A window seat, trees rushing past and a song in your ears, travel has its own joy.",
                 "Often the road is more beautiful than where it takes us.",
                 "If you're on the move right now, let these songs keep you company."],
     "tanglish": ["Window seat, ஓடுற மரங்கள், காதுல ஒரு song, travel-னாலே ஒரு தனி happiness.",
                  "Destination-ஐ விட journey தான் பல நேரம் அழகா இருக்கும்.",
                  "நீங்க இப்போ travel-ல இருந்தா, இந்த songs உங்களுக்கு company."]},
    {"keys": ("festival", "pongal", "diwali", "deepavali", "celebrat", "pandigai"),
     "title": {"tamil": "பண்டிகை கொண்டாட்டம்", "tanglish": "festival celebration"},
     "tamil": ["புது டிரஸ், வீடு முழுக்க இனிப்பு வாசனை, சொந்தக்காரங்க சத்தம், பண்டிகைன்னா இதுதான்.",
               "சந்தோஷத்தை பகிர்ந்துக்கும்போது அது இரண்டு மடங்கா ஆகுது.",
               "உங்க வீட்டு கொண்டாட்டம் எப்படி போயிட்டு இருக்கு? எங்களுக்குச் சொல்லுங்க."],
     "english": ["New clothes, the smell of sweets in every corner, relatives everywhere, that's what a festival is.",
                 "Happiness doubles when we share it.",
                 "How are the celebrations going at your place? Tell us."],
     "tanglish": ["புது dress, வீடு முழுக்க sweets வாசனை, relatives சத்தம், festival-னா இதுதான்.",
                  "Happiness-ஐ share பண்ணும்போது அது double ஆகுது.",
                  "உங்க வீட்டு celebration எப்படி போயிட்டு இருக்கு? சொல்லுங்க."]},
    {"keys": ("morning", "sunrise", "kaalai", "wake"),
     "title": {"tamil": "காலை நேரம்", "tanglish": "morning"},
     "tamil": ["ஒரு நல்ல காலை, ஒரு நல்ல பாட்டு, நாள் முழுக்க நல்லா போகும்.",
               "இன்னைக்கு என்ன நடந்தாலும், சிரிச்ச முகத்தோட ஆரம்பிப்போம்.",
               "காலையில நீங்க முதல்ல கேட்க விரும்பற பாட்டு எது?"],
     "english": ["A good morning and a good song, and the whole day goes well.",
                 "Whatever today brings, let's start it with a smile.",
                 "What's the first song you love to hear in the morning?"],
     "tanglish": ["ஒரு good morning, ஒரு good song, day முழுக்க superb-ஆ போகும்.",
                  "இன்னைக்கு என்ன நடந்தாலும், ஒரு smile-ஓட start பண்ணலாம்.",
                  "Morning-ல first கேட்க விரும்பற song எது?"]},
]

# Unrecognised topic: still talk about it, using the producer's words.
GENERIC_BODY = {
    "tamil": ["{topic}, இதைப் பத்தி யோசிச்சாலே மனசுக்குள்ள ஒரு இனிமை வருது.",
              "நம்ம ஒவ்வொருத்தருக்கும் இதைப் பத்தி சொல்ல ஒரு கதை இருக்கும்.",
              "உங்க அனுபவத்தை எங்களோட பகிர்ந்துக்கோங்க, அடுத்த நிகழ்ச்சியில அதைப் பத்தி பேசலாம்."],
    "english": ["{topic}, just thinking about it brings a warm feeling.",
                "Every one of us has a story to tell about it.",
                "Share your experience with us, and we might talk about it on the next show."],
    "tanglish": ["{topic}, இதைப் பத்தி யோசிச்சாலே மனசுக்குள்ள ஒரு sweet feeling.",
                 "நம்ம ஒவ்வொருத்தருக்கும் இதைப் பத்தி சொல்ல ஒரு story இருக்கும்.",
                 "உங்க experience-ஐ share பண்ணுங்க, next show-ல அதைப் பத்தி பேசலாம்."],
}
# How many topic lines per kind and length (short, medium, long).
BODY_LINES = {"intro": (1, 2, 3), "link": (0, 1, 1), "outro": (0, 1, 1)}


def match_themes(topic: str, avoid: str = "") -> list[dict]:
    """Themes the topic is about (at most two), skipping any the avoid list names."""
    t, a = (topic or "").lower(), (avoid or "").lower()
    return [th for th in THEMES if any(k in t for k in th["keys"]) and not any(k in a for k in th["keys"])][:2]


def _has_tamil(text: str) -> bool:
    return any("஀" <= ch <= "௿" for ch in text or "")


def topic_lines(topic: str, *, style: str, avoid: str = "", n: int = 2, rng: random.Random | None = None) -> list[str]:
    """`n` sentences about the topic in the language style (theme lines, else generic lines naming the topic)."""
    if n <= 0 or not topic:
        return []
    rng = rng or random.Random()
    themes = match_themes(topic, avoid)
    if not themes:
        return [line.replace("{topic}", topic) for line in GENERIC_BODY[style][:n]]
    # talk first (alternating between the themes), then at most one question to the listeners, as the last line
    pools = [[s for s in th[style] if "?" not in s] for th in themes]
    questions = [s for th in themes for s in th[style] if "?" in s]
    out: list[str] = []
    want_q = n >= 2 and bool(questions)
    while len(out) < n - want_q and any(pools):
        for pool in pools:
            if pool and len(out) < n - want_q:
                out.append(pool.pop(rng.randrange(len(pool))))
    if len(out) < n and questions:
        out.append(rng.choice(questions))
    return out


def say_topic(topic: str, style: str, avoid: str = "") -> str:
    """How the topic is named on air: a Tamil script says the theme in Tamil instead of the producer's English."""
    if style == "english" or _has_tamil(topic):
        return topic
    themes = match_themes(topic, avoid)
    if not themes or not re.search(r"[A-Za-z]", topic):
        return topic
    if style == "tamil":
        titles: list[str] = []
        for th in themes:                        # "childhood memories": one name, not "...நினைவுகள் - ...நினைவுகள்"
            title = th["title"]["tamil"]
            if not any(title.split()[-1] in t for t in titles):
                titles.append(title)
        return ", ".join(titles)
    return topic


def clean_topic(text: str) -> str:
    """One line, no brackets (they would read as emotion tags), no braces (variables), no trailing dot."""
    t = re.sub(r"[\[\]{}]", "", text or "")
    # producer instructions ("talk about the stars") are not words to say on air: keep only the subject
    t = re.sub(r"\b(?:please\s+)?(?:talk|speak|chat|discuss|mention|say something)\s+(?:about|on|of)?\s*", "",
               t, flags=re.I)
    t = re.sub(r"\s*[;|/]\s*", ", ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"(,\s*)+", ", ", t)
    return t.strip(".!?;, ")[:300]


_NEG = re.compile(r"^(?:but\s+|and\s+)?(?:please\s+)?(?:no|not|avoid|avoiding|don'?t|do\s+not|never|without|skip|nothing)\b"
                  r"(?:\s+(?:talk(?:ing)?|speak(?:ing)?|mention(?:ing)?|discuss(?:ing)?|say(?:ing)?|chat(?:ting)?)\b)?"
                  r"(?:\s+(?:about|on|of|anything\s+about))?\s*", re.I)


def split_brief(text: str) -> tuple[str, str]:
    """The producer's idea -> (topic, avoid). "late-night melodies; no talk about stars, rain and old memories"
    -> ("late-night melodies", "stars, rain and old memories"): a clause that starts with no / avoid / don't
    (talk about) / without is something NOT to talk about, never part of the topic."""
    topic, avoid = [], []
    for clause in re.split(r"[;\n.]+|\s+but\s+", text or ""):
        clause = clause.strip(" ,")
        if not clause:
            continue
        m = _NEG.match(clause)
        if m and clause[m.end():].strip():
            avoid.append(clause[m.end():])
        else:
            topic.append(clause)
    return clean_topic(", ".join(topic)), clean_topic(", ".join(avoid))


def _tags(emotion: str) -> tuple[str, str, str]:
    """(opening, body, closing) emotion tags for a word-for-word script."""
    if emotion in SOFT:
        return emotion, emotion, emotion
    return emotion, "warm", "happy" if emotion != "warm" else "warm"


def draft_script(kind: str, *, topic: str = "", language_style: str = "tamil", emotion: str = "warm",
                 length: str = "medium", seed: int | None = None) -> str:
    """A word-for-word script with emotion tags and {variables}."""
    kind = kind if kind in KINDS else "intro"
    style = language_style if language_style in STYLES else "tamil"
    emotion = emotion if emotion in EMOTIONS else "warm"
    topic, avoid = split_brief(topic)             # "no talk about X" is never read out as the topic
    bank = BANKS[style][kind]
    rng = random.Random(seed)
    level = LENGTHS.get(length, 1)
    parts = [p for p in PLAN[kind][level] if p != "topic" or topic]
    body = topic_lines(topic, style=style, avoid=avoid, n=BODY_LINES[kind][level], rng=rng)
    if body:                                      # real talk about the topic replaces the generic chat lines
        parts = [p for p in parts if p not in ("engage", "extra") or kind == "outro"]   # outro keeps its thanks
        parts[parts.index("topic") + 1:parts.index("topic") + 1] = ["body"] * len(body)
    named = say_topic(topic, style, avoid)
    used: dict[str, set[int]] = {}
    lines: list[tuple[str, str]] = []
    for part in parts:
        if part == "body":
            lines.append((part, body.pop(0)))
            continue
        options = bank.get(part) or []
        free = [i for i in range(len(options)) if i not in used.setdefault(part, set())] or list(range(len(options)))
        if not free:
            continue
        i = rng.choice(free)
        used[part].add(i)
        lines.append((part, options[i].replace("{topic}", named)))
    open_tag, body_tag, close_tag = _tags(emotion)
    out, current = [], None
    for n, (part, line) in enumerate(lines):
        tag = open_tag if n == 0 else close_tag if n == len(lines) - 1 else body_tag
        prefix = f"[{tag}] " if tag != current else ""
        current = tag
        pause = " [pause]" if part == "welcome" and len(lines) > 4 else ""
        out.append(prefix + line + pause)
    return "\n\n".join(out)




# Guidance for the AI writer, written IN the program's language style so the producer reads (and edits) it in
# the language the RJ will speak. {variables} stay as they are (filled in at air time); {t} = topic,
# {a} = what not to talk about, {s} = seconds.
GUIDE: dict[str, dict[str, str]] = {
    "english": {
        "intro": "Welcome the listeners to {program_name} on {station_name} as {rj_name}. Greet them for the time of "
                 "day and say the time ({time}).",
        "intro_topic": " The main topic is: {t}. Share one or two relatable thoughts about it and ask the listeners "
                       "one question, then invite them to stay.",
        "intro_none": " Share one or two relatable thoughts and ask the listeners one question, then invite them to stay.",
        "intro_end": " Finish by saying that a song is coming up next.",
        "link": "Back-announce the song that just played ({song_title} by {artist}) in one line.",
        "link_topic": " The main topic is: {t}.",
        "link_none": "",
        "link_end": " Add one quick thought for the listeners of {program_name}. End by handing over to the next song.",
        "outro": "Thank the listeners for spending this time with {program_name}.",
        "outro_topic": " Recap in one line what we talked about: {t}.",
        "outro_none": "",
        "outro_end": " Mention that {station_name} continues with more music. Sign off warmly as {rj_name}.",
        "avoid": " Do not talk about: {a}.",
        "short": " Keep it brief.", "medium": "", "long": " Take your time and add a short personal touch.",
        "style": " Mood: {emotion}. Tone: {tone}. Speak in English. Talk for about {s} seconds.",
    },
    "tamil": {
        "intro": "{rj_name} ஆக {station_name}-ல {program_name} நிகழ்ச்சிக்கு நேயர்களை அன்போட வரவேற்கவும். நேரத்துக்கு "
                 "ஏற்ற வணக்கம் சொல்லி, இப்போ நேரம் {time} என்று சொல்லவும்.",
        "intro_topic": " இன்னைக்கு பேச வேண்டிய முக்கிய விஷயம்: {t}. அதைப் பத்தி ஒன்று இரண்டு மனசுக்கு நெருக்கமான "
                       "எண்ணங்களைப் பகிர்ந்து, நேயர்களிடம் ஒரு கேள்வி கேட்டு, தொடர்ந்து இணைந்திருக்கச் சொல்லவும்.",
        "intro_none": " ஒன்று இரண்டு மனசுக்கு நெருக்கமான எண்ணங்களைப் பகிர்ந்து, நேயர்களிடம் ஒரு கேள்வி கேட்டு, "
                      "தொடர்ந்து இணைந்திருக்கச் சொல்லவும்.",
        "intro_end": " கடைசியில அடுத்து ஒரு பாடல் வருதுன்னு சொல்லி முடிக்கவும்.",
        "link": "இப்போ ஒலித்த பாடலை ({artist} பாடிய {song_title}) ஒரு வரியில் சொல்லவும்.",
        "link_topic": " பேச வேண்டிய விஷயம்: {t}.",
        "link_none": "",
        "link_end": " {program_name} நேயர்களுக்காக ஒரு சின்ன எண்ணத்தைச் சேர்த்து, அடுத்த பாடலுக்கு வழிவிட்டு முடிக்கவும்.",
        "outro": "{program_name} நிகழ்ச்சியோட இவ்வளவு நேரம் இருந்ததுக்கு நேயர்களுக்கு நன்றி சொல்லவும்.",
        "outro_topic": " இன்னைக்கு பேசின {t} பத்தி ஒரு வரியில் நினைவுபடுத்தவும்.",
        "outro_none": "",
        "outro_end": " {station_name}-ல இசை தொடரும்னு சொல்லி, {rj_name} ஆக அன்போட விடைபெறவும்.",
        "avoid": " இதைப் பத்தி பேச வேண்டாம்: {a}.",
        "short": " சுருக்கமா பேசவும்.", "medium": "",
        "long": " நிதானமா பேசி, ஒரு சின்ன தனிப்பட்ட அனுபவத்தையும் சேர்க்கவும்.",
        "style": " மனநிலை: {emotion}. தொனி: {tone}. இயல்பான பேச்சுத் தமிழில், தமிழ் எழுத்தில் மட்டும் பேசவும் (natural "
                 "spoken Tamil); எண்களையும் நேரத்தையும் தமிழ் சொற்களில் சொல்லவும். சுமார் {s} விநாடிகள் பேசவும்.",
    },
    "tanglish": {
        "intro": "{station_name}-ல {program_name}-க்கு listeners-ஐ {rj_name}-ஆ warm-ஆ welcome பண்ணுங்க. Time of day-க்கு "
                 "ஏத்த greeting சொல்லி, time ({time}) சொல்லுங்க.",
        "intro_topic": " Main topic: {t}. அதைப் பத்தி ஒன்னு ரெண்டு relatable thoughts share பண்ணி, listeners-கிட்ட ஒரு "
                       "question கேளுங்க, அப்புறம் stay பண்ண சொல்லுங்க.",
        "intro_none": " ஒன்னு ரெண்டு relatable thoughts share பண்ணி, listeners-கிட்ட ஒரு question கேளுங்க, அப்புறம் "
                      "stay பண்ண சொல்லுங்க.",
        "intro_end": " Next song வருதுன்னு சொல்லி finish பண்ணுங்க.",
        "link": "இப்போ play ஆன song-ஐ ({song_title} by {artist}) ஒரு line-ல back-announce பண்ணுங்க.",
        "link_topic": " Main topic: {t}.",
        "link_none": "",
        "link_end": " {program_name} listeners-க்கு ஒரு quick thought சொல்லி, next song-க்கு hand over பண்ணுங்க.",
        "outro": "{program_name}-ல இவ்வளவு நேரம் இருந்ததுக்கு listeners-க்கு thanks சொல்லுங்க.",
        "outro_topic": " இன்னைக்கு பேசின {t} பத்தி ஒரு line-ல recap பண்ணுங்க.",
        "outro_none": "",
        "outro_end": " {station_name}-ல music continue ஆகும்னு சொல்லி, {rj_name}-ஆ warm-ஆ sign off பண்ணுங்க.",
        "avoid": " இதைப் பத்தி பேச வேண்டாம்: {a}.",
        "short": " Short-ஆ வைங்க.", "medium": "", "long": " Time எடுத்து, ஒரு சின்ன personal touch சேர்க்கவும்.",
        "style": " Mood: {emotion}. Tone: {tone}. Chennai radio style Tanglish-ல பேசுங்க: Tamil words Tamil script-ல, "
                 "English words English-ல; numbers, time Tamil words-ல. சுமார் {s} seconds பேசுங்க.",
    },
}


def draft_guidance(kind: str, *, topic: str = "", tone: str = "warm, friendly", emotion: str = "warm",
                   language_style: str = "tamil", length: str = "medium") -> str:
    """Instructions for the AI writer (it writes fresh words from these each time), in the chosen language style.
    `topic` is the producer's idea: "no talk about X" parts become a do-not-talk-about line, never the topic."""
    kind = kind if kind in KINDS else "intro"
    style = language_style if language_style in STYLES else "tamil"
    length = length if length in LENGTHS else "medium"
    g = GUIDE[style]
    t, a = split_brief(topic)
    tone = (tone or "warm, friendly").strip()
    emotion = emotion if emotion in EMOTIONS else "warm"
    text = g[kind] + (g[f"{kind}_topic"].replace("{t}", t) if t else g[f"{kind}_none"])
    if a:
        text += g["avoid"].replace("{a}", a)
    text += g[f"{kind}_end"] + g[length]
    return text + g["style"].replace("{emotion}", emotion).replace("{tone}", tone).replace("{s}", SECONDS[kind])


# --------------------------------------------------------------------------- #
# Whole program: intro, a talk after every song (continuing the topic), thank-you outro
# --------------------------------------------------------------------------- #
# A link script read word for word may hold several talks separated by a line "---": after each song the
# station reads the next one in order (and starts again from the first when they run out).
PART_SEP = "\n\n---\n\n"
_PART_SPLIT = re.compile(r"^\s*-{3,}\s*$", re.MULTILINE)
AVG_SONG_MIN = 4.5                      # an average film song
LINK_PLAN = {                           # parts of one talk after a song, by length (~30 s / ~60 s / ~90 s)
    "short": ["back", "bridge", "topic", "next"],
    "medium": ["back", "reflect", "bridge", "topic", "topic", "topic", "engage", "ident", "next"],
    "long": ["back", "reflect", "bridge", "topic", "topic", "topic", "engage", "reflect", "ident", "next"],
}
TALK_SECONDS_BY_LENGTH = {"short": 30, "medium": 60, "long": 90}

LINK_BANKS: dict[str, dict[str, list[str]]] = {
    "tamil": {
        "back": ["இப்போ நீங்க கேட்டது {artist} குரலில் {song_title}.",
                 "{song_title}, எப்போ கேட்டாலும் புதுசா இருக்கிற ஒரு பாட்டு.",
                 "அருமையான பாடல், {song_title}. பாடினது {artist}.",
                 "{artist} குரல்ல {song_title} கேட்டீங்க, எவ்வளவு இனிமையா இருந்துச்சு இல்லையா?",
                 "இதுவரைக்கும் ஒலிச்சது {song_title}, {artist} குரலில்.",
                 "{song_title}, இந்தப் பாட்டோட வரிகள் மனசுல அப்படியே தங்கிடுது."],
        "reflect": ["சில பாடல்கள் கேட்கும்போது நேரம் போறதே தெரியாது.",
                    "இசைக்கு ஒரு சக்தி இருக்கு, மனசு எவ்வளவு கனமா இருந்தாலும் லேசாக்கிடும்.",
                    "ஒரு நல்ல பாட்டு எப்பவும் நம்ம கூடவே இருக்கும்.",
                    "இந்த மாதிரி பாட்டு கேட்கும்போது கண்ணை மூடி ரசிக்கணும்னு தோணுது.",
                    "பாட்டு முடிஞ்சாலும் அதோட இசை மனசுக்குள்ள ஓடிக்கிட்டே இருக்கு.",
                    "இசை இருந்தா எந்த நேரமும் இனிமையான நேரம் தான்."],
        "bridge": ["சரி, நாம பேசிக்கிட்டு இருந்த {topic} பத்தி தொடர்ந்து பேசலாம்.",
                   "{topic} பத்தி இன்னும் கொஞ்சம் பேசலாமா?",
                   "நம்ம இன்னைக்கு விஷயமான {topic} பத்தி இன்னொரு எண்ணம்.",
                   "{topic}னு சொன்னதுமே எனக்கு இன்னொரு விஷயம் ஞாபகம் வருது.",
                   "இன்னைக்கு நம்ம பேச்சு {topic} பத்தி தான், அதைத் தொடரலாம்.",
                   "{topic} பத்தி யோசிக்க யோசிக்க சொல்ல நிறைய இருக்கு."],
        "topic": ["{topic} பத்தி ஒவ்வொருத்தருக்கும் ஒரு தனி அனுபவம் இருக்கும், அதுதான் இதோட அழகு.",
                  "காலம் எவ்வளவு மாறினாலும், இந்த மாதிரி விஷயங்கள் நம்ம மனசுல அப்படியே இருக்கு.",
                  "சின்ன சின்ன விஷயங்கள்ல தான் பெரிய சந்தோஷம் இருக்கு, இதுவும் அப்படித்தான்.",
                  "இதைப் பத்தி பேசும்போது நம்ம வீட்டுப் பெரியவங்க சொன்ன கதைகள் ஞாபகம் வருது.",
                  "அவசர வாழ்க்கையில கொஞ்சம் நின்னு இதைப் பத்தி யோசிக்கிறதே ஒரு சுகம் தான்.",
                  "இதை வார்த்தைகள்ல சொல்றதை விட உணர்ந்து பார்க்கிறது தான் அழகு."],
        "engage": ["உங்க அனுபவத்தை எங்களோட பகிர்ந்துக்கோங்க.",
                   "உங்க நண்பர்களுக்கும் இந்த நிகழ்ச்சியைப் பத்தி சொல்லுங்க.",
                   "நீங்க எங்க இருந்தாலும், {program_name} உங்க கூடவே இருக்கும்.",
                   "வேலை பார்த்துக்கிட்டு இருந்தாலும் பயணத்துல இருந்தாலும், கொஞ்சம் ரிலாக்ஸ் பண்ணிக்கோங்க.",
                   "உங்களுக்குப் பிடிச்ச பாடல் எதுன்னு எங்களுக்குச் சொல்லுங்க.",
                   "இந்த நேரத்தை எங்களோட செலவிடுறதுக்கு நன்றி."],
        "ident": ["நீங்க கேட்டுட்டு இருக்கிறது {station_name}, இது {program_name}.",
                  "இப்போ நேரம் {time}, நீங்க {station_name} கேட்டுட்டு இருக்கீங்க.",
                  "{program_name}, உங்களோட நான் {rj_name}.",
                  "{station_name}-ல {program_name} தொடருது."],
        "next": ["அடுத்ததா இன்னொரு அழகான பாடல் உங்களுக்காக!",
                 "இதோ அடுத்த பாடல், கேட்டு ரசிங்க!",
                 "வாங்க, அடுத்த பாட்டைக் கேட்கலாம்.",
                 "இப்போ ஒரு இனிமையான பாடல், தொடர்ந்து இணைந்திருங்கள்.",
                 "அடுத்த பாட்டு உங்க மனசைத் தொடும், கேளுங்க."],
    },
    "english": {
        "back": ["That was {song_title} by {artist}.",
                 "{song_title}, a song that feels new every time you hear it.",
                 "Beautiful song, {song_title}, sung by {artist}.",
                 "You just heard {artist} with {song_title}, wasn't that lovely?",
                 "Playing till now was {song_title}, in the voice of {artist}.",
                 "{song_title}, those lyrics just stay with you, don't they?"],
        "reflect": ["Some songs make you lose track of time.",
                    "Music has a power, it lightens the heaviest heart.",
                    "A good song stays with us forever.",
                    "Songs like this make you want to close your eyes and just listen.",
                    "The song is over, but the music keeps playing in the heart.",
                    "With music around, every moment is a sweet one."],
        "bridge": ["Now, let's carry on with {topic}.",
                   "Shall we talk a little more about {topic}?",
                   "One more thought on today's topic, {topic}.",
                   "The moment I say {topic}, something else comes to mind.",
                   "Today is all about {topic}, so let's continue.",
                   "The more you think about {topic}, the more there is to say."],
        "topic": ["Everyone has their own story about {topic}, and that's the beauty of it.",
                  "However much time changes, things like this stay in our hearts.",
                  "The biggest joys hide in the smallest things, and this is one of them.",
                  "Talking about this reminds me of the stories our elders used to tell.",
                  "In this busy life, just pausing to think about it is a joy in itself.",
                  "It's something you feel more than something you can put into words."],
        "engage": ["Share your experience with us.",
                   "Tell your friends about this show too.",
                   "Wherever you are, {program_name} is right here with you.",
                   "Working or travelling, take a moment to relax.",
                   "Tell us which song you love the most.",
                   "Thank you for spending this time with us."],
        "ident": ["You're listening to {station_name}, and this is {program_name}.",
                  "It's {time}, and you're tuned in to {station_name}.",
                  "This is {program_name}, I'm {rj_name}.",
                  "{program_name} continues on {station_name}."],
        "next": ["Up next, another beautiful song for you!",
                 "Here's the next song, enjoy!",
                 "Come on, let's listen to the next one.",
                 "Now a sweet melody, stay with us.",
                 "The next song will touch your heart, listen in."],
    },
    "tanglish": {
        "back": ["இப்போ நீங்க கேட்டது {artist} voice-ல {song_title}.",
                 "{song_title}, எப்போ கேட்டாலும் fresh-ஆ இருக்கிற ஒரு song.",
                 "Superb song, {song_title}. பாடினது {artist}.",
                 "{artist} voice-ல {song_title} கேட்டீங்க, semma-ஆ இருந்துச்சு இல்லையா?",
                 "இதுவரைக்கும் play ஆனது {song_title}, {artist} voice-ல.",
                 "{song_title}, இந்த song-ஓட lyrics மனசுல அப்படியே stay ஆகிடுது."],
        "reflect": ["சில songs கேட்கும்போது time போறதே தெரியாது.",
                    "Music-க்கு ஒரு power இருக்கு, மனசு எவ்வளவு heavy-ஆ இருந்தாலும் light ஆக்கிடும்.",
                    "ஒரு நல்ல song எப்பவும் நம்ம கூடவே இருக்கும்.",
                    "இந்த மாதிரி song கேட்கும்போது கண்ணை மூடி enjoy பண்ணணும்னு தோணுது.",
                    "Song முடிஞ்சாலும் அதோட music மனசுக்குள்ள ஓடிக்கிட்டே இருக்கு.",
                    "Music இருந்தா எந்த time-உம் sweet time தான்."],
        "bridge": ["சரி, நாம பேசிக்கிட்டு இருந்த {topic} பத்தி continue பண்ணலாம்.",
                   "{topic} பத்தி இன்னும் கொஞ்சம் பேசலாமா?",
                   "இன்னைக்கு topic {topic} பத்தி இன்னொரு thought.",
                   "{topic}னு சொன்னதுமே எனக்கு இன்னொரு விஷயம் ஞாபகம் வருது.",
                   "இன்னைக்கு நம்ம பேச்சு {topic} பத்தி தான், continue பண்ணலாம்.",
                   "{topic} பத்தி யோசிக்க யோசிக்க சொல்ல நிறைய இருக்கு."],
        "topic": ["{topic} பத்தி ஒவ்வொருத்தருக்கும் ஒரு தனி experience இருக்கும், அதுதான் இதோட beauty.",
                  "Time எவ்வளவு மாறினாலும், இந்த மாதிரி விஷயங்கள் நம்ம மனசுல அப்படியே இருக்கு.",
                  "சின்ன சின்ன things-ல தான் பெரிய happiness இருக்கு, இதுவும் அப்படித்தான்.",
                  "இதைப் பத்தி பேசும்போது வீட்டுப் பெரியவங்க சொன்ன stories ஞாபகம் வருது.",
                  "Busy life-ல கொஞ்சம் நின்னு இதைப் பத்தி யோசிக்கிறதே ஒரு சுகம் தான்.",
                  "இதை words-ல சொல்றதை விட feel பண்றது தான் அழகு."],
        "engage": ["உங்க experience-ஐ எங்களோட share பண்ணுங்க.",
                   "உங்க friends-க்கும் இந்த show பத்தி சொல்லுங்க.",
                   "நீங்க எங்க இருந்தாலும், {program_name} உங்க கூடவே இருக்கும்.",
                   "Work பண்ணிட்டு இருந்தாலும் travel-ல இருந்தாலும், கொஞ்சம் relax பண்ணிக்கோங்க.",
                   "உங்க favourite song எதுன்னு எங்களுக்குச் சொல்லுங்க.",
                   "இந்த time-ஐ எங்களோட spend பண்றதுக்கு thanks."],
        "ident": ["நீங்க கேட்டுட்டு இருக்கிறது {station_name}, இது {program_name}.",
                  "இப்போ time {time}, நீங்க {station_name} கேட்டுட்டு இருக்கீங்க.",
                  "{program_name}, உங்களோட நான் {rj_name}.",
                  "{station_name}-ல {program_name} continue ஆகுது."],
        "next": ["Next-ஆ இன்னொரு அழகான song உங்களுக்காக!",
                 "இதோ next song, enjoy பண்ணுங்க!",
                 "வாங்க, next song கேட்கலாம்.",
                 "இப்போ ஒரு sweet melody, stay tuned.",
                 "Next song உங்க heart-ஐ touch பண்ணும், கேளுங்க."],
    },
}


def split_parts(text: str) -> list[str]:
    """A link script -> its talks (separated by a line of three or more dashes); empty ones dropped."""
    return [p.strip() for p in _PART_SPLIT.split(text or "") if p.strip()]


def join_parts(parts: list[str]) -> str:
    return PART_SEP.join(p.strip() for p in parts if p and p.strip())


def talks_for_slot(minutes: float, *, talk_s: float = 60, every: int = 1) -> int:
    """How many talks after songs fit in a slot of `minutes` (minus ~3 min of intro and thank-you)."""
    cycle = AVG_SONG_MIN * max(1, every) + talk_s / 60.0
    return max(1, min(24, round(max(0.0, minutes - 3) / cycle)))


class _Deck:
    """Draw lines without repeating until every line has been used (then reshuffle, avoiding the last one)."""

    def __init__(self, items: list[str], rng: random.Random):
        self.items, self.rng, self.left, self.last = list(items), rng, [], None

    def draw(self) -> str:
        if not self.left:
            self.left = [x for x in self.items if x != self.last] or list(self.items)
            self.rng.shuffle(self.left)
        self.last = self.left.pop()
        return self.last


def draft_link_series(*, topic: str = "", language_style: str = "tamil", emotion: str = "warm",
                      length: str = "medium", count: int = 10, seed: int | None = None) -> list[str]:
    """`count` word-for-word talks for after each song: back-announce the song, carry the topic on (theme
    lines first, then general ones), talk to the listeners, say the station and time, lead into the next song."""
    style = language_style if language_style in STYLES else "tamil"
    emotion = emotion if emotion in EMOTIONS else "warm"
    topic, avoid = split_brief(topic)
    named = say_topic(topic, style, avoid)
    rng = random.Random(seed)
    bank = LINK_BANKS[style]
    themes = match_themes(topic, avoid)
    theme_plain = [s for th in themes for s in th[style] if "?" not in s]
    theme_q = [s for th in themes for s in th[style] if "?" in s]
    decks = {k: _Deck(v, rng) for k, v in bank.items()}
    decks["topic"] = _Deck(theme_plain + bank["topic"] if topic else bank["reflect"], rng)
    decks["engage"] = _Deck(bank["engage"] + theme_q, rng)
    plan = LINK_PLAN.get(length, LINK_PLAN["medium"])
    if not topic:
        plan = [p for p in plan if p != "bridge"]
    open_tag, body_tag, _ = _tags(emotion)
    out = []
    for _ in range(max(1, count)):
        lines, seen = [], set()
        for part in plan:
            line = decks[part].draw()
            if line in seen:                         # the same line twice in one talk: draw once more
                line = decks[part].draw()
            seen.add(line)
            lines.append(line.replace("{topic}", named))
        tag = f"[{open_tag}] " if open_tag == body_tag else f"[{body_tag}] "
        out.append(tag + " ".join(lines))
    return out


def draft_show(*, topic: str = "", language_style: str = "tamil", emotion: str = "warm", length: str = "medium",
               count: int = 10, seed: int | None = None) -> dict:
    """The whole program, word for word: intro, `count` talks after songs, and a thank-you outro."""
    rng = random.Random(seed)
    kw = {"topic": topic, "language_style": language_style, "emotion": emotion}
    return {"intro": draft_script("intro", length="long" if length == "long" else "medium", seed=rng.randrange(1 << 30), **kw),
            "links": draft_link_series(length=length, count=count, seed=rng.randrange(1 << 30), **kw),
            "outro": draft_script("outro", length="long", seed=rng.randrange(1 << 30), **kw)}

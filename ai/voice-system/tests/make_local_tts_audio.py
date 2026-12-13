import json, time
import numpy as np, soundfile as sf
from kokoro import KPipeline

SR = 24000
OUT = "tests/audio_local"
PIPES = {}
def say(text, voice):
    if voice[0] not in PIPES:
        PIPES[voice[0]] = KPipeline(lang_code=voice[0])
    return np.concatenate([a for _, _, a in PIPES[voice[0]](text, voice=voice)])

ENROLL = {
    "ami": ("af_heart", "Hello, my name is ami. I am the person who lives here, and I am "
            "using this recorder so that my family and my carers can help me remember what "
            "was said during the day. I like to walk in the garden in the morning, I drink "
            "tea with two sugars, and my daughter Mira calls me every Wednesday evening."),
    "nik": ("am_michael", "Hello, my name is nik and I am a friend of ami. I visit most "
            "weekends, I help with the shopping, and I keep an eye on the doctor "
            "appointments. I usually bring fresh bread from the bakery on the corner, "
            "and we sit in the kitchen and talk about the old photographs."),
}
SCRIPT = [
    ("ami", "af_heart", "Good morning, Nik. I slept well last night and I feel ready for the day."),
    ("nik", "am_michael", "That is good to hear. Your daughter Mira is coming to visit on Sunday afternoon."),
    ("ami", "af_heart", "Sunday afternoon, with Mira. I should bake the apple cake she likes."),
    ("nik", "am_michael", "She would love that. Do you remember what time she usually arrives?"),
    ("ami", "af_heart", "Around two in the afternoon, after her church meeting, I think."),
    ("stranger", "bm_george", "Excuse me, I am looking for the community centre. Is it on this street?"),
    ("nik", "am_michael", "Yes, it is just past the bakery, on the left."),
    ("ami", "af_heart", "Thank you for asking. Have a good day."),
]
GAP = 0.6
t0 = time.perf_counter()
for name, (voice, text) in ENROLL.items():
    sf.write(f"{OUT}/enroll_{name}.wav", say(text, voice), SR, subtype="PCM_16")
convo, cursor, turns = np.zeros(int(0.5 * SR), np.float32), 0.5, []
for i, (spk, voice, text) in enumerate(SCRIPT):
    a = say(text, voice)
    sf.write(f"{OUT}/turn_{i}_{spk}.wav", a, SR, subtype="PCM_16")
    convo = np.concatenate([convo, a, np.zeros(int(GAP * SR), np.float32)])
    turns.append({"turn": i, "speaker": spk, "start_s": round(cursor, 2),
                  "end_s": round(cursor + len(a) / SR, 2), "text": text})
    cursor += len(a) / SR + GAP
sf.write(f"{OUT}/convo.wav", convo, SR, subtype="PCM_16")
gt = {"generated_by": "hexgrad/Kokoro-82M via kokoro 0.9.4, local CPU", "gap_s": GAP,
      "duration_s": round(len(convo) / SR, 2), "turns": turns}
json.dump(gt, open(f"{OUT}/ground_truth.json", "w"), indent=2)
print(json.dumps({k: v for k, v in gt.items() if k != "turns"}, indent=2))
for t in turns:
    print(f"  {t['start_s']:6.2f}-{t['end_s']:6.2f}  {t['speaker']:8s} {t['text']}")
print("total synthesis time %.1f s" % (time.perf_counter() - t0))

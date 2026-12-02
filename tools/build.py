"""Build the game's data files and word audio.

Reads data/words.json, data/rules.json and data/voices.json. For every word and
rule item it synthesises one short clip per voice with Meta's MMS Malay model
(classifier items are spoken as a phrase, e.g. "seekor kucing"), encodes it as a
small mono MP3 under audio/<voice id>/, and writes js/words.js and js/rules.js,
which the page loads with plain <script> tags.

Usage:
  python tools/build.py [--force] [--prune]
  python tools/build.py --no-audio      only regenerate js/words.js and js/rules.js

Requires: torch, transformers, av, numpy (see tools/requirements.txt).
The MMS model is downloaded from Hugging Face on first use.
"""
import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "words.json"
RULES = ROOT / "data" / "rules.json"
VOICES = ROOT / "data" / "voices.json"
AUDIO_DIR = ROOT / "audio"
OUT_JS = ROOT / "js" / "words.js"
OUT_RULES_JS = ROOT / "js" / "rules.js"
LEAD, TAIL = 0.12, 0.20   # seconds of silence around each clip
BITRATE = 48000
NOISE_SCALE = 0.33        # MMS default 0.667
SPEAKING_RATE = 0.85      # MMS default 1.0; below 1 is slower
# MMS outputs 16 kHz audio, which sounds dull. A gentle high-shelf lift makes consonants clearer:
# gain ramps from 0 dB at SHELF_START to SHELF_GAIN_DB at SHELF_FULL Hz and above.
SHELF_START, SHELF_FULL, SHELF_GAIN_DB = 1500.0, 4000.0, 6.0


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def rule_items(rules):
    for lesson in rules["lessons"]:
        for item in lesson["examples"] + lesson["tests"]:
            yield lesson, item


class MmsVoice:
    def __init__(self, model_name):
        import torch
        from transformers import AutoTokenizer, VitsModel
        self.torch = torch
        self.model = VitsModel.from_pretrained(model_name)
        self.tokenizer = AutoTokenizer.from_pretrained(model_name)
        self.rate = self.model.config.sampling_rate
        # Chosen by ear over the defaults (0.667 noise, normal speed), which sounded muffled:
        # less sampling noise gives steadier articulation, and 15% slower speech is clearer for learners.
        self.model.noise_scale = NOISE_SCALE
        self.model.speaking_rate = SPEAKING_RATE

    def _render(self, text, seed):
        # VITS samples noise; a fixed seed makes every rebuild produce the same clip.
        self.torch.manual_seed(seed)
        inputs = self.tokenizer(text.lower(), return_tensors="pt")
        with self.torch.no_grad():
            return self.model(**inputs).waveform[0].numpy()

    def _onset(self, wave):
        """Loudness of the first 30 ms relative to the loudest 30 ms. High = speech starts abruptly."""
        import numpy as np
        frame = int(self.rate * 0.03)
        e = [float(np.sqrt(np.mean(wave[i:i + frame] ** 2))) for i in range(0, max(1, len(wave) - frame), frame)]
        return e[0] / (max(e) or 1.0)

    def synthesize(self, text):
        import numpy as np
        wave = self._render(text, 0)
        # Now and then the model starts speaking on the very first sample, which can clip the
        # first consonant (seen with "bapa", "roti"). Try a few other seeds and keep the cleanest start.
        if self._onset(wave) > 0.15:
            wave = min((self._render(text, s) for s in range(1, 6)), key=self._onset, default=wave)
        spec = np.fft.rfft(wave)
        freqs = np.fft.rfftfreq(len(wave), 1 / self.rate)
        ramp = np.clip((freqs - SHELF_START) / (SHELF_FULL - SHELF_START), 0, 1)
        wave = np.fft.irfft(spec * 10 ** (SHELF_GAIN_DB * ramp / 20), len(wave))
        peak = float(np.abs(wave).max()) or 1.0
        pcm = (wave / peak * 0.9 * 32767).astype(np.int16)
        return self.rate, pcm


def encode_mp3(rate, samples, path):
    import av
    import numpy as np
    silence = lambda sec: np.zeros(int(rate * sec), dtype=np.int16)
    samples = np.concatenate([silence(LEAD), samples, silence(TAIL)])
    with av.open(str(path), "w", format="mp3") as container:
        stream = container.add_stream("libmp3lame", rate=rate, layout="mono")
        stream.bit_rate = BITRATE
        fifo = av.AudioFifo()
        frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = rate
        fifo.write(frame)
        size = stream.codec_context.frame_size or 1152
        while fifo.samples >= size:
            for packet in stream.encode(fifo.read(size)):
                container.mux(packet)
        rest = fifo.read()
        if rest is not None:
            for packet in stream.encode(rest):
                container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="re-synthesise clips that already exist")
    parser.add_argument("--prune", action="store_true", help="delete clips no longer used by any word")
    parser.add_argument("--no-audio", action="store_true", help="only rebuild js/words.js and js/rules.js")
    args = parser.parse_args()

    data = json.loads(DATA.read_text(encoding="utf-8"))
    rules = json.loads(RULES.read_text(encoding="utf-8")) if RULES.exists() else None
    voices = json.loads(VOICES.read_text(encoding="utf-8"))
    if not voices or len({v["id"] for v in voices}) != len(voices):
        raise SystemExit("data/voices.json must list at least one voice, with unique ids")
    label = {o["value"]: o["label"] for o in data["klass"]["options"]}

    ids = [w["id"] for w in data["words"]]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate word ids in data/words.json")
    meanings = [w["zh"] for w in data["words"]]
    if len(meanings) != len(set(meanings)):
        raise SystemExit("two words share the same Chinese meaning; the two options could look identical")
    for w in data["words"]:
        if w.get("cls") and w["cls"] not in label:
            raise SystemExit(f'unknown classifier for {w["word"]}: {w["cls"]}')

    # Every clip as (file name, text to speak). Item "audio" fields hold the file name only;
    # the page puts audio/<voice id>/ in front of it.
    clips = {}
    for word in data["words"]:
        word["audio"] = f'{word["id"]}.mp3'
        clips[word["audio"]] = word["word"]
    if rules:
        lesson_ids = [l["id"] for l in rules["lessons"]]
        if len(lesson_ids) != len(set(lesson_ids)):
            raise SystemExit("duplicate lesson ids in data/rules.json")
        for lesson, item in rule_items(rules):
            if item.get("cls") and item["cls"] not in label:
                raise SystemExit(f'unknown classifier in lesson {lesson["id"]}: {item["word"]}')
            spoken = f'{label[item["cls"]]} {item["word"]}' if item.get("cls") else item["word"]
            item["audio"] = f"r-{slug(spoken)}.mp3"
            clips[item["audio"]] = spoken

    made = 0
    if not args.no_audio:
        for v in voices:
            out_dir = AUDIO_DIR / v["id"]
            out_dir.mkdir(parents=True, exist_ok=True)
            todo = [(name, text) for name, text in clips.items() if args.force or not (out_dir / name).exists()]
            if todo:
                if v.get("engine", "mms") != "mms":
                    raise SystemExit(f'unsupported engine for voice {v["id"]}: {v["engine"]}')
                voice = MmsVoice(v["model"])
                for name, text in todo:
                    rate, pcm = voice.synthesize(text)
                    encode_mp3(rate, pcm, out_dir / name)
                    made += 1
            unused = [f for f in out_dir.glob("*.mp3") if f.name not in clips]
            if unused and args.prune:
                for f in unused:
                    f.unlink()
            elif unused:
                print(f'voice {v["id"]}: {len(unused)} unused clips (run with --prune to delete)')

    data["voices"] = [{"id": v["id"], "label": v["label"]} for v in voices]
    OUT_JS.parent.mkdir(exist_ok=True)
    OUT_JS.write_text("// Generated by tools/build.py from data/words.json. Do not edit by hand.\n"
                      "window.WORDLIST = " + json.dumps(data, ensure_ascii=False, indent=1) + ";\n",
                      encoding="utf-8")
    if rules:
        OUT_RULES_JS.write_text("// Generated by tools/build.py from data/rules.json. Do not edit by hand.\n"
                                "window.RULES = " + json.dumps(rules, ensure_ascii=False, indent=1) + ";\n",
                                encoding="utf-8")
    total = sum(f.stat().st_size for f in AUDIO_DIR.rglob("*.mp3"))
    print(f"{len(data['words'])} words, {len(clips)} distinct clips x {len(voices)} voices, "
          f"{made} synthesised, audio total {total / 1024:.0f} KB")


if __name__ == "__main__":
    main()

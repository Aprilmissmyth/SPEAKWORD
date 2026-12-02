"""Build one language of the game: check its data, synthesise missing audio, write the page.

Each language lives in its own folder (de/, ms/, ...) with:
  data/lang.json    language settings: names, the three-way question, voices
  data/words.json   everyday words
  data/rules.json   pattern lessons
  data/scenes.json  optional: the story mode (《误会镇长》), see docs/story.md
The build writes <lang>/words.js, <lang>/rules.js and <lang>/index.html (from engine/template.html),
and audio to <lang>/audio/<voice id>/. Asset URLs carry a fingerprint of the file contents,
so browsers never use a stale copy.

Usage:
  python tools/build.py de|ms [--voices-dir DIR] [--force] [--prune] [--redo "word1,word2"]
  python tools/build.py de|ms --no-audio     check data and rebuild the page only

Speech engines, chosen per voice in lang.json:
  piper  local Piper voice; needs --voices-dir with <model>.onnx (pip: piper-tts)
  mms    Meta MMS via transformers (pip: torch, transformers); model downloaded on first use
  qwen   Alibaba Cloud Qwen-Audio-TTS (pip: websocket-client); needs an API key, see tools/qwen_tts.py
"""
import argparse
import hashlib
import io
import json
import re
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "engine" / "template.html"
LEAD, TAIL = 0.12, 0.20   # seconds of silence around each locally synthesised clip
BITRATE = 48000
TEST_TYPES = {
    "cognate": ("en", "word", "wrong", "zh"),
    "compound": ("word", "parts", "zh", "wrong"),
    "form": ("q", "word", "wrong", "zh"),
    "class": ("word", "zh"),
    "cclass": ("word", "zh", "parts"),
    # grammar ladders
    "sentence": ("text", "zh", "wrong"),   # hear/read a sentence, pick its meaning
    "judge": ("text", "ok", "zh"),         # is the sentence grammatical? (needs "fix" when not)
    "fill": ("q", "word", "wrong", "zh"),  # pick the word for the ___ in q
}


def item_label(x):
    return x.get("word") or x.get("text") or x.get("q") or "?"


def spoken_sentence(x):
    """Text to speak for a grammar item, always the correct sentence."""
    if x.get("type") == "fill" or ("q" in x and "___" in x.get("q", "")):
        return x["q"].replace("___", x["word"])
    if "text" in x:
        return x.get("fix") or x["text"]
    return None


def is_sentence(text):
    """Grammar sentences end with punctuation; word clips ("der Tisch", "seekor kucing") never do."""
    return text.rstrip()[-1:] in ".!?"


def slug(text):
    text = text.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def load(code):
    folder = ROOT / code
    if not (folder / "data" / "lang.json").exists():
        raise SystemExit(f"unknown language folder: {code}/ (expected {code}/data/lang.json)")
    read = lambda name: json.loads((folder / "data" / name).read_text(encoding="utf-8"))
    scenes = read("scenes.json") if (folder / "data" / "scenes.json").exists() else None
    return folder, read("lang.json"), read("words.json"), read("rules.json"), scenes


# ------------------------------------------------------------------ story mode
# Lines may hold both forms of a word that depends on the player's gender: "{der neue Bürgermeister|die neue
# Bürgermeisterin}" (male form first). Target-language lines may be mixed with Chinese while the learner is new;
# only the target-language words are spoken (field "say") and every one of them must have a gloss for the hint.
GENDERED = re.compile(r"\{([^{}|]*)\|([^{}|]*)\}")
LATIN_WORD = re.compile(r"[A-Za-zÄÖÜäöüß]+")
CJK = re.compile(r"[　-〿一-鿿＀-￯]")


def variants(text):
    """Both gendered versions of a line (the same string twice when it has no {m|f} part)."""
    return [GENDERED.sub(lambda m: m.group(i), text) for i in (1, 2)]


def scene_lines(card):
    """The card and its later versions ("visits" for the 2nd, 3rd ... meeting, or one "again"), each as a dict."""
    yield card
    for later in card.get("visits") or ([card["again"]] if card.get("again") else []):
        yield dict(card, **later)


def spoken_texts(scenes):
    """Every target-language text the story speaks: NPC lines, the player's replies, NPC answers."""
    for card in scenes["cards"]:
        for c in scene_lines(card):
            if c.get("line"):
                yield c.get("say") or (None if CJK.search(c["line"]) else c["line"])
            for ch in c.get("choices", []):
                yield None if CJK.search(ch["text"]) else ch["text"]
                if ch.get("reply"):
                    yield ch["reply"]["text"]


def gloss_lookup(words, scenes):
    """Same order as the page: card gloss, story glossary (exact, then lower case), word list, plurals."""
    table = {}
    for w in words["words"]:
        table.setdefault(w["word"], w["zh"])
        if w.get("plural"):
            table.setdefault(w["plural"], w["zh"] + "（复数）")
    glossary = scenes.get("glossary", {})

    def find(token, card):
        for key in (token, token.lower()):
            for source in (card.get("gloss", {}), glossary):
                if key in source:
                    return source[key]
        return table.get(token) or table.get(token.lower()) or table.get(token[:1].upper() + token[1:])
    return find


def validate_scenes(scenes, words):
    errors = []
    ids = [c.get("id") for c in scenes["cards"]]
    known = set(ids)
    ending_ids = {e["id"] for e in scenes["endings"]}
    meters = {m["id"] for m in scenes["meters"]}
    for i in {x for x in ids if ids.count(x) > 1}:
        errors.append(f'scenes.json: duplicate card id "{i}"')
    order = scenes["firstLoop"] + [x for key in ("head", "shuffle", "tail") for x in scenes["loop"].get(key, [])]
    if scenes["loop"].get("draw", 0) > len(scenes["loop"].get("shuffle", [])):
        errors.append("scenes.json: loop.draw is larger than the shuffle pool")
    for i in order:
        if i not in known:
            errors.append(f'scenes.json: loop names unknown card "{i}"')
    find = gloss_lookup(words, scenes)
    for card in scenes["cards"]:
        where = f'scenes.json card "{card.get("id")}"'
        if card.get("end") and card["end"] not in ending_ids:
            errors.append(f'{where}: unknown ending {card["end"]}')
        for c in scene_lines(card):
            if c.get("line"):
                if "zh" not in c:
                    errors.append(f"{where}: a line needs zh (shown after the choice)")
                if c.get("say") and CJK.search(c["say"]):
                    errors.append(f'{where}: "say" must be in the target language only')
                for text in variants(c["line"]):
                    for token in LATIN_WORD.findall(text):
                        if not find(token, c):
                            errors.append(f'{where}: no gloss for "{token}" (add it to the glossary or the card\'s "gloss")')
                if c.get("who") and c.get("sex") not in scenes["voices"]:
                    errors.append(f'{where}: "sex" must be one of {sorted(scenes["voices"])} (picks the voice)')
            for ch in c.get("choices", []):
                if ch.get("next") and ch["next"] not in known:
                    errors.append(f'{where}: choice "{ch["text"]}" goes to unknown card {ch["next"]}')
                for key in ch.get("fx", {}):
                    if key not in meters and key != "patience":
                        errors.append(f'{where}: choice "{ch["text"]}" changes unknown meter {key}')
                if not CJK.search(ch["text"]) and "zh" not in ch:
                    errors.append(f'{where}: choice "{ch["text"]}" needs zh')
    for e in scenes["endings"]:
        if e.get("meter") and e["meter"] not in meters:
            errors.append(f'scenes.json ending "{e["id"]}": unknown meter {e["meter"]}')
    return errors


def scene_clips(scenes):
    """{file name: text} for the story. The page derives the same names from the text, so nothing is stored."""
    clips = {}
    for text in spoken_texts(scenes):
        for t in (variants(text) if text else []):
            name = f"s-{slug(t)}.mp3"
            if clips.get(name, t) != t:
                raise SystemExit(f'scenes.json: "{clips[name]}" and "{t}" would share the clip {name}; reword one of them')
            clips[name] = t
    return clips


def validate(lang, words, rules):
    """Return a list of problems in the data; an empty list means the data is consistent."""
    k = lang["klass"]
    field, values = k["field"], {o["value"] for o in k["options"]}
    errors = []
    if sorted(o["dir"] for o in k["options"]) != ["left", "right", "up"]:
        errors.append("lang.json: klass.options must have exactly one each of left, right, up")
    ids, meanings = set(), set()
    for w in words["words"]:
        where = f'words.json "{w.get("word", w.get("id"))}"'
        for key in ("id", "word", "zh", "cat", "pos"):
            if key not in w:
                errors.append(f"{where}: missing {key}")
        if w.get("id") in ids:
            errors.append(f"{where}: duplicate id")
        if w.get("zh") in meanings:
            errors.append(f"{where}: Chinese meaning also used by another word (the two options could look identical)")
        ids.add(w.get("id"))
        meanings.add(w.get("zh"))
        if w.get("cat") not in words.get("categories", {}):
            errors.append(f"{where}: unknown category {w.get('cat')}")
        if field in w and w[field] not in values:
            errors.append(f"{where}: {field} must be one of {sorted(values)}")
    groups = {g["id"] for g in rules["groups"]}
    lesson_ids = set()
    for l in rules["lessons"]:
        where = f'rules.json lesson "{l.get("id")}"'
        if l.get("id") in lesson_ids:
            errors.append(f"{where}: duplicate lesson id")
        lesson_ids.add(l.get("id"))
        if l.get("group") not in groups:
            errors.append(f"{where}: unknown group {l.get('group')}")
        if l.get("kind") == "grammar" and l.get("review") is not False:
            errors.append(f'{where}: grammar lessons must set "review": false (their items are sentences, not words)')
        for t in l.get("tests", []):
            name = item_label(t)
            need = TEST_TYPES.get(t.get("type"))
            if need is None:
                errors.append(f'{where} "{name}": unknown type {t.get("type")}')
                continue
            missing = [key for key in need if key not in t]
            if t["type"] in ("class", "cclass") and field not in t:
                missing.append(field)
            if missing:
                errors.append(f'{where} "{name}": missing {", ".join(missing)}')
            if field in t and t[field] not in values:
                errors.append(f'{where} "{name}": {field} must be one of {sorted(values)}')
            if t["type"] == "fill" and t.get("q", "").count("___") != 1:
                errors.append(f'{where} "{name}": q must contain exactly one ___')
            if t["type"] == "judge" and t.get("ok") is False and not t.get("fix"):
                errors.append(f'{where} "{name}": a wrong sentence needs "fix" (the corrected sentence)')
    for l in rules["lessons"]:
        if l.get("requires") and l["requires"] not in lesson_ids:
            errors.append(f'rules.json lesson "{l.get("id")}": requires unknown lesson {l["requires"]}')
    # Level exams draw grammar items (8 traps, 4 heard sentences by default) from the listed ladders.
    by_id = {l.get("id"): l for l in rules["lessons"]}
    for x in rules.get("exams", []):
        where = f'rules.json exam "{x.get("id")}"'
        missing = [i for i in x.get("lessons", []) if by_id.get(i, {}).get("kind") != "grammar"]
        if missing:
            errors.append(f"{where}: not grammar lessons: {missing}")
            continue
        tests = [t for i in x["lessons"] for t in by_id[i]["tests"]]
        mix = {"traps": 8, "grammar": 16, "listenSentences": 4, **x.get("mix", {})}
        if sum(1 for t in tests if t.get("trap")) < mix["traps"]:
            errors.append(f'{where}: needs {mix["traps"]} traps in its lessons')
        if sum(1 for t in tests if not t.get("trap")) < mix["grammar"]:
            errors.append(f'{where}: needs {mix["grammar"]} non-trap items in its lessons')
    return errors


def clip_list(lang, words, rules):
    """Fill in every item's "audio" file name and return {file name: text to speak}."""
    k = lang["klass"]
    label = {o["value"]: o["label"] for o in k["options"]}
    clips = {}
    for w in words["words"]:
        value = w.get(k["field"])
        spoken = f"{label[value]} {w['word']}" if k.get("prefix") and w["pos"] == "noun" and value else w["word"]
        w["audio"] = f"{w['id']}.mp3"
        clips[w["audio"]] = spoken
    for lesson in rules["lessons"]:
        for x in lesson["examples"] + lesson["tests"]:
            value = x.get(k["field"])
            if spoken_sentence(x):           # grammar: the correct sentence
                spoken = spoken_sentence(x)
            elif x.get("article"):           # plural forms: "die Blumen"
                spoken = f"{x['article']} {x['word']}"
            elif value:                       # "der Tisch", "seekor kucing"
                spoken = f"{label[value]} {x['word']}"
            else:
                spoken = x["word"]
            x["audio"] = f"r-{slug(spoken)}.mp3"
            clips[x["audio"]] = spoken
    return clips


# ------------------------------------------------------------------ speech engines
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


class PiperEngine:
    def __init__(self, voice, voices_dir):
        from piper import PiperVoice
        if not voices_dir:
            raise SystemExit("--voices-dir is required for Piper voices")
        model = Path(voices_dir) / f'{voice["model"]}.onnx'
        if not model.exists():
            raise SystemExit(f"voice model not found: {model}")
        self.voice = PiperVoice.load(str(model))

    def make(self, text, path, speed=1.0):
        import numpy as np
        from piper import SynthesisConfig
        buffer = io.BytesIO()
        spoken = text if is_sentence(text) else text + "."
        with wave.open(buffer, "wb") as out:
            self.voice.synthesize_wav(spoken, out, syn_config=SynthesisConfig(length_scale=1.0 / speed))
        buffer.seek(0)
        with wave.open(buffer, "rb") as src:
            rate, pcm = src.getframerate(), src.readframes(src.getnframes())
        encode_mp3(rate, np.frombuffer(pcm, dtype=np.int16), path)


class MmsEngine:
    """Meta MMS (VITS). Settings per voice: noiseScale, speakingRate, shelfDb, onsetRetry."""

    def __init__(self, voice, _voices_dir):
        import torch
        from transformers import AutoTokenizer, VitsModel
        self.torch = torch
        self.model = VitsModel.from_pretrained(voice["model"])
        self.tokenizer = AutoTokenizer.from_pretrained(voice["model"])
        self.rate = self.model.config.sampling_rate
        if "noiseScale" in voice:
            self.model.noise_scale = voice["noiseScale"]
        if "speakingRate" in voice:
            self.model.speaking_rate = voice["speakingRate"]
        self.shelf_db = voice.get("shelfDb", 0.0)
        self.onset_retry = voice.get("onsetRetry", False)

    def _render(self, text, seed):
        # VITS samples noise; a fixed seed makes every rebuild produce the same clip.
        self.torch.manual_seed(seed)
        with self.torch.no_grad():
            return self.model(**self.tokenizer(text.lower(), return_tensors="pt")).waveform[0].numpy()

    def _onset(self, wave):
        """Loudness of the first 30 ms relative to the loudest 30 ms. High = speech starts abruptly."""
        import numpy as np
        frame = int(self.rate * 0.03)
        e = [float(np.sqrt(np.mean(wave[i:i + frame] ** 2))) for i in range(0, max(1, len(wave) - frame), frame)]
        return e[0] / (max(e) or 1.0)

    def make(self, text, path, speed=1.0):
        import numpy as np
        base = self.model.speaking_rate
        self.model.speaking_rate = base * speed
        try:
            self._make(text, path)
        finally:
            self.model.speaking_rate = base

    def _make(self, text, path):
        import numpy as np
        wave = self._render(text, 0)
        # Now and then MMS starts speaking on the very first sample, clipping the first consonant
        # (seen with "bapa", "roti"). Try a few other seeds and keep the cleanest start.
        if self.onset_retry and self._onset(wave) > 0.15:
            wave = min((self._render(text, s) for s in range(1, 6)), key=self._onset, default=wave)
        if self.shelf_db:
            # MMS outputs 16 kHz audio, which sounds dull: lift 1.5 kHz and up (full gain from 4 kHz).
            spec = np.fft.rfft(wave)
            freqs = np.fft.rfftfreq(len(wave), 1 / self.rate)
            ramp = np.clip((freqs - 1500.0) / 2500.0, 0, 1)
            wave = np.fft.irfft(spec * 10 ** (self.shelf_db * ramp / 20), len(wave))
        peak = float(np.abs(wave).max()) or 1.0
        encode_mp3(self.rate, (wave / peak * 0.9 * 32767).astype(np.int16), path)


class QwenEngine:
    """Alibaba Cloud Qwen-Audio-TTS. Settings per voice: model, voice, language, rate, aigcTag."""

    def __init__(self, voice, _voices_dir):
        sys.path.insert(0, str(Path(__file__).parent))
        import qwen_tts
        self.qwen = qwen_tts
        self.voice = voice
        self.characters = 0

    def make(self, text, path, speed=1.0):
        import time
        v = self.voice
        for attempt in range(3):
            try:
                data, usage = self.qwen.synthesize(text, model=v["model"], voice=v["voice"], language=v.get("language"),
                                                   rate=v.get("rate", 1.0) * speed, aigc_tag=v.get("aigcTag", False))
                break
            except Exception as e:  # network hiccups and rate limits: wait and try again
                if attempt == 2:
                    raise SystemExit(f"Qwen failed for {text!r}: {e}")
                time.sleep(2 + attempt * 3)
        if len(data) < 1000:
            raise SystemExit(f"Qwen returned almost no audio for {text!r} ({len(data)} bytes)")
        self.characters += int(usage.get("characters", 0) or 0)
        Path(path).write_bytes(data)


# A voice may set "sentenceRate" (e.g. 0.8 = 80 % speed) to read grammar sentences more slowly
# than single words. It only enters the manifest signature of sentence clips, so adding it
# remakes the sentences and leaves the word clips alone.
ENGINES = {"piper": PiperEngine, "mms": MmsEngine, "qwen": QwenEngine}


# ------------------------------------------------------------------ page
def fingerprint(path):
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()[:10]


def write_page(folder, lang, words, scenes):
    k = lang["klass"]
    swipe = {"left": "左划", "right": "右划", "up": "上划"}
    howto = k["badge"] + "题：" + "，".join(
        f'{swipe[o["dir"]]} <b class="g-{o["dir"]}" lang="{lang["code"]}">{o["label"]}</b>' + (f'（{o["gloss"]}）' if o.get("gloss") else "")
        for o in sorted(k["options"], key=lambda o: ["left", "right", "up"].index(o["dir"]))) + "。"
    values = {
        "code": lang["code"], "name": lang["name"], "title": lang["title"], "tagline": lang["tagline"],
        "word_count": str(len(words["words"])), "klass_howto": howto, "klass_badge": k["badge"],
        "audio_credit": lang.get("audioCredit", ""),
        "v_css": fingerprint(ROOT / "engine" / "style.css"), "v_app": fingerprint(ROOT / "engine" / "app.js"),
        "v_words": fingerprint(folder / "words.js"), "v_rules": fingerprint(folder / "rules.js"),
        "scene_scripts": "" if not scenes else
            f'<script src="scenes.js?v={fingerprint(folder / "scenes.js")}"></script>\n'
            f'<script src="../engine/scene.js?v={fingerprint(ROOT / "engine" / "scene.js")}"></script>',
    }
    page = TEMPLATE.read_text(encoding="utf-8")
    page = page.replace("<!-- Template for every language page. tools/build.py fills in the {{placeholders}} and writes <lang>/index.html. -->\n",
                        "<!-- Generated by tools/build.py from engine/template.html. Do not edit by hand. -->\n")
    for key, value in values.items():
        page = page.replace("{{" + key + "}}", value)
    leftover = re.findall(r"\{\{\w+\}\}", page)
    if leftover:
        raise SystemExit(f"template placeholders not filled: {leftover}")
    (folder / "index.html").write_text(page, encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("lang", help="language folder, e.g. de or ms")
    parser.add_argument("--voices-dir", help="folder with Piper models (<model>.onnx)")
    parser.add_argument("--force", action="store_true", help="re-synthesise clips that already exist")
    parser.add_argument("--redo", default="", help="comma-separated words (as written in the data, e.g. "
                        "\"kopi,seekor nyamuk\") whose clips should be synthesised again, e.g. after a bad take")
    parser.add_argument("--prune", action="store_true", help="delete clips no longer used by any word")
    parser.add_argument("--no-audio", action="store_true", help="do not synthesise; only check data and rebuild the page")
    args = parser.parse_args()

    folder, lang, words, rules, scenes = load(args.lang)
    errors = validate(lang, words, rules) + (validate_scenes(scenes, words) if scenes else [])
    if errors:
        print(f"{len(errors)} problem(s) in {args.lang}/data:")
        for e in errors:
            print("  -", e)
        raise SystemExit(1)

    clips = clip_list(lang, words, rules)
    if scenes:
        clips.update(scene_clips(scenes))
    # --redo matches a word as written or the exact spoken text ("seekor nyamuk", "der Tisch").
    redo_words = {w.strip() for w in args.redo.split(",") if w.strip()}
    redo = {w["audio"] for w in words["words"] if w["word"] in redo_words or w["id"] in redo_words}
    redo |= {name for name, text in clips.items() if text in redo_words}
    for lesson in rules["lessons"]:
        redo |= {x["audio"] for x in lesson["examples"] + lesson["tests"] if x.get("word") in redo_words}
    if redo_words and not redo:
        raise SystemExit(f"--redo matched no clip: {sorted(redo_words)}")
    made, missing = 0, []
    for v in lang["voices"]:
        out_dir = folder / "audio" / v["id"]
        out_dir.mkdir(parents=True, exist_ok=True)
        # manifest.json records what each clip was made from (text + voice settings). A clip is
        # remade only when that changes, so paid engines are never billed twice for the same clip.
        # Clips that exist without an entry (made before the manifest existed) are adopted as they are.
        manifest_path = out_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
        settings = {key: value for key, value in v.items() if key not in ("label", "sentenceRate")}
        speed = lambda text: v.get("sentenceRate", 1.0) if is_sentence(text) else 1.0

        def signature(text):
            used = dict(settings, sentenceRate=speed(text)) if speed(text) != 1.0 else settings
            return hashlib.sha1(json.dumps({"text": text, "voice": used}, sort_keys=True,
                                           ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
        todo = []
        for name, text in clips.items():
            exists = (out_dir / name).exists()
            if args.force or name in redo or not exists or manifest.get(name, signature(text)) != signature(text):
                todo.append((name, text))
            elif name not in manifest:
                manifest[name] = signature(text)
        if todo and args.no_audio:
            missing += [f'{v["id"]}/{name}' for name, _ in todo]
        elif todo:
            engine = ENGINES[v.get("engine", "piper")](v, args.voices_dir)
            for i, (name, text) in enumerate(todo, 1):
                engine.make(text, out_dir / name, speed(text))
                manifest[name] = signature(text)
                made += 1
                if i % 25 == 0:  # keep progress if a long run is interrupted
                    manifest_path.write_text(json.dumps(dict(sorted(manifest.items())), indent=1) + "\n", encoding="utf-8", newline="\n")
                    print(f'voice {v["id"]}: {i}/{len(todo)}', flush=True)
            if isinstance(engine, QwenEngine):
                print(f'voice {v["id"]}: Qwen billed {engine.characters} characters')
        unused = [f for f in out_dir.glob("*.mp3") if f.name not in clips]
        if unused and args.prune:
            for f in unused:
                f.unlink()
                manifest.pop(f.name, None)
        elif unused:
            print(f'voice {v["id"]}: {len(unused)} unused clips (run with --prune to delete)')
        manifest = {name: sig for name, sig in manifest.items() if (out_dir / name).exists()}
        manifest_path.write_text(json.dumps(dict(sorted(manifest.items())), indent=1) + "\n", encoding="utf-8", newline="\n")

    words_out = dict(words, lang=lang)
    (folder / "words.js").write_text("// Generated by tools/build.py from data/. Do not edit by hand.\n"
                                     "window.WORDLIST = " + json.dumps(words_out, ensure_ascii=False, indent=1) + ";\n",
                                     encoding="utf-8", newline="\n")
    (folder / "rules.js").write_text("// Generated by tools/build.py from data/rules.json. Do not edit by hand.\n"
                                     "window.RULES = " + json.dumps(rules, ensure_ascii=False, indent=1) + ";\n",
                                     encoding="utf-8", newline="\n")
    if scenes:
        (folder / "scenes.js").write_text("// Generated by tools/build.py from data/scenes.json. Do not edit by hand.\n"
                                          "window.SCENES = " + json.dumps(scenes, ensure_ascii=False, indent=1) + ";\n",
                                          encoding="utf-8", newline="\n")
    write_page(folder, lang, words, scenes)

    n_rules = sum(len(l["examples"]) + len(l["tests"]) for l in rules["lessons"])
    print(f'{args.lang}: {len(words["words"])} words, {len(rules["lessons"])} lessons ({n_rules} items), '
          + (f'{len(scenes["cards"])} story cards, ' if scenes else "")
          + f'{len(clips)} clips x {len(lang["voices"])} voice(s), {made} synthesised')
    if missing:
        print(f"{len(missing)} clip(s) missing or due to be remade (run without --no-audio to synthesise): " + ", ".join(missing[:8]) +
              (" ..." if len(missing) > 8 else ""))
        raise SystemExit(2)


if __name__ == "__main__":
    main()

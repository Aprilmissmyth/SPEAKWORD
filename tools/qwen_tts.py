"""Minimal client for Alibaba Cloud Bailian Qwen-Audio-TTS over WebSocket.

The API key is read from the environment variable DASHSCOPE_API_KEY, or from the
file ~/.config/lingo/qwen.env (a line "DASHSCOPE_API_KEY=..."). It is never printed.
Optional: DASHSCOPE_WORKSPACE (workspace id) selects the workspace endpoint;
without it the legacy Beijing endpoint is used.

Usage as a script (for a quick test):
  python tools/qwen_tts.py "selamat pagi" out.mp3
"""
import json
import os
import sys
import uuid
from pathlib import Path

MODEL = "qwen-audio-3.1-tts-flash"
VOICE = "qwen-audio-3.1-tts-flash-bayu_ms"   # the only Malay system voice (male)
LANGUAGE = "ms"
SAMPLE_RATE = 24000


def _setting(name):
    if os.environ.get(name):
        return os.environ[name]
    env_file = Path.home() / ".config" / "lingo" / "qwen.env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name and value.strip():
                return value.strip()
    return None


def endpoint():
    workspace = _setting("DASHSCOPE_WORKSPACE")
    if workspace:
        return f"wss://{workspace}.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference"
    return "wss://dashscope.aliyuncs.com/api-ws/v1/inference"


class QwenTTSError(RuntimeError):
    pass


def synthesize(text, model=MODEL, voice=VOICE, language=LANGUAGE, fmt="mp3", sample_rate=SAMPLE_RATE,
               rate=1.0, aigc_tag=False, timeout=60):
    """Return the audio bytes for `text` (one request per call)."""
    import websocket  # pip install websocket-client

    key = _setting("DASHSCOPE_API_KEY")
    if not key:
        raise QwenTTSError("no API key: set DASHSCOPE_API_KEY or create ~/.config/lingo/qwen.env")
    headers = [f"Authorization: bearer {key}", "X-DashScope-DataInspection: enable"]
    workspace = _setting("DASHSCOPE_WORKSPACE")
    if workspace:
        headers.append(f"X-DashScope-WorkSpace: {workspace}")
    task_id = uuid.uuid4().hex
    head = lambda action: {"action": action, "task_id": task_id, "streaming": "duplex"}
    params = {"text_type": "PlainText", "voice": voice, "format": fmt, "sample_rate": sample_rate,
              "rate": rate, "seed": 0}
    if language:
        params["language_hints"] = [language]
    if aigc_tag:
        # Embed Alibaba Cloud's implicit "AI-generated" marker in the audio (AIGC labelling).
        params["enable_aigc_tag"] = True

    ws = websocket.create_connection(endpoint(), header=headers, timeout=timeout)
    try:
        ws.send(json.dumps({"header": head("run-task"), "payload": {
            "input": {}, "task_group": "audio", "task": "tts", "function": "SpeechSynthesizer",
            "model": model, "parameters": params}}))
        audio = bytearray()
        sent = False
        while True:
            opcode, data = ws.recv_data()
            if opcode == websocket.ABNF.OPCODE_BINARY:
                audio += data
                continue
            if opcode != websocket.ABNF.OPCODE_TEXT:
                continue
            event = json.loads(data)
            header = event.get("header", {})
            kind = header.get("event")
            if kind == "task-started" and not sent:
                ws.send(json.dumps({"header": head("continue-task"), "payload": {"input": {"text": text}}}))
                ws.send(json.dumps({"header": head("finish-task"), "payload": {"input": {}}}))
                sent = True
            elif kind == "task-finished":
                usage = event.get("payload", {}).get("usage", {})
                return bytes(audio), usage
            elif kind == "task-failed":
                raise QwenTTSError(f'{header.get("error_code")}: {header.get("error_message")}')
    finally:
        ws.close()


if __name__ == "__main__":
    text, out = sys.argv[1], sys.argv[2]
    data, usage = synthesize(text)
    Path(out).write_bytes(data)
    print(f"{out}: {len(data)} bytes, usage {usage}")

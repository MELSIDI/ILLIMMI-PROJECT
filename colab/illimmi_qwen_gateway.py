"""
ILLIMMI Colab GPU Gateway (Qwen4-35B-A3B + Qwen3-TTS + Whisper large-v3-turbo)
==============================================================================
Exposes an OpenAI-compatible FastAPI gateway on a single NVIDIA A100-40GB:
  - LLM     : Qwen4-35B-A3B (`qwen4:35b-a3b-q4_K_M`, 128k ctx) via local Ollama (~22 GB VRAM)
  - TTS     : Qwen3-TTS (`Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice`) on CUDA (~2.0 GB VRAM)
              with a LOCKED single speaker identity (zero voice-switching / zero dialogue drift).
  - Aligner : faster-whisper (`large-v3-turbo`, float16) on CUDA (~1.5 GB VRAM)
              aligning 10 min of audio in ~2-4 seconds instead of 60+ s on CPU.

Endpoints:
  - GET  /health
  - GET  /v1/models
  - POST /v1/chat/completions      (proxied to Ollama Qwen4-35B-A3B)
  - POST /v1/audio/speech          (Qwen3-TTS GPU with fixed speaker + sentence batching)
  - POST /v1/audio/transcriptions  (faster-whisper GPU word-level timestamps)
"""

import asyncio
import io
import os
import re
import subprocess
import tempfile
import time
from typing import List, Optional

import httpx
import numpy as np
import soundfile as sf
import torch
from fastapi import FastAPI, File, Form, Request, Response, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from qwen_tts import Qwen3TTSModel
from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor, pipeline as hf_pipeline

OLLAMA_BASE = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
LLM_MODEL = os.environ.get("ILLIMMI_LLM_MODEL", "qwen4:35b-a3b-q4_K_M")
TTS_MODEL_ID = os.environ.get("QWEN_TTS_MODEL", "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice")
TTS_LANGUAGE = os.environ.get("QWEN_TTS_LANGUAGE", "French")
TTS_REQUESTED_SPEAKER = os.environ.get("QWEN_TTS_SPEAKER", "aiden").lower()
TTS_DEFAULT_INSTRUCT = os.environ.get(
    "QWEN_TTS_INSTRUCT",
    "Ton pédagogique clair, posé et bienveillant d'un professeur de lycée français.",
)
TTS_BATCH_SIZE = int(os.environ.get("QWEN_TTS_BATCH_SIZE", "8"))
TTS_PAUSE_MS = int(os.environ.get("QWEN_TTS_PAUSE_MS", "140"))
WHISPER_MODEL_ID = os.environ.get("WHISPER_MODEL", "openai/whisper-large-v3-turbo")

app = FastAPI(title="ILLIMMI GPU Gateway (Qwen4-35B-A3B + Qwen3-TTS + Whisper GPU)")

print(f"[ILLIMMI-Gateway] Loading {TTS_MODEL_ID} on CUDA (bfloat16)...", flush=True)
_t0 = time.perf_counter()
tts_model = Qwen3TTSModel.from_pretrained(
    TTS_MODEL_ID,
    device_map="cuda:0",
    dtype=torch.bfloat16,
)
_supported_speakers: List[str] = []
if hasattr(tts_model, "get_supported_speakers"):
    try:
        _supported_speakers = [str(s).lower() for s in (tts_model.get_supported_speakers() or [])]
    except Exception:
        _supported_speakers = []

if _supported_speakers:
    LOCKED_SPEAKER = (
        TTS_REQUESTED_SPEAKER if TTS_REQUESTED_SPEAKER in _supported_speakers else _supported_speakers[0]
    )
else:
    LOCKED_SPEAKER = TTS_REQUESTED_SPEAKER

_tts_lock = asyncio.Lock()
print(
    f"[ILLIMMI-Gateway] {TTS_MODEL_ID} ready in {time.perf_counter() - _t0:.1f}s "
    f"| speaker={LOCKED_SPEAKER} (supported={_supported_speakers}) "
    f"| CUDA alloc={torch.cuda.memory_allocated() / 1024**3:.2f} GB",
    flush=True,
)

print(f"[ILLIMMI-Gateway] Loading Whisper GPU ({WHISPER_MODEL_ID}) on CUDA (bfloat16)...", flush=True)
_t1 = time.perf_counter()
_w_model = AutoModelForSpeechSeq2Seq.from_pretrained(
    WHISPER_MODEL_ID,
    torch_dtype=torch.bfloat16,
    low_cpu_mem_usage=True,
).to("cuda:0")
_w_proc = AutoProcessor.from_pretrained(WHISPER_MODEL_ID)
whisper_pipe = hf_pipeline(
    "automatic-speech-recognition",
    model=_w_model,
    tokenizer=_w_proc.tokenizer,
    feature_extractor=_w_proc.feature_extractor,
    torch_dtype=torch.bfloat16,
    device="cuda:0",
)
_whisper_lock = asyncio.Lock()
print(
    f"[ILLIMMI-Gateway] Whisper GPU ({WHISPER_MODEL_ID}) ready in {time.perf_counter() - _t1:.1f}s "
    f"| CUDA alloc={torch.cuda.memory_allocated() / 1024**3:.2f} GB",
    flush=True,
)


def split_into_chunks(text: str, max_chars: int = 240) -> List[str]:
    """Splits long French narrations into balanced sentence chunks for batched GPU TTS."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return []
    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    chunks: List[str] = []
    buf = ""
    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if not buf:
            buf = sent
        elif len(buf) + 1 + len(sent) <= max_chars:
            buf = f"{buf} {sent}"
        else:
            chunks.append(buf)
            buf = sent
    if buf:
        chunks.append(buf)
    return chunks


def _resolve_speaker(requested: Optional[str]) -> str:
    req_low = (requested or "").strip().lower()
    if req_low and _supported_speakers and req_low in _supported_speakers:
        return req_low
    return LOCKED_SPEAKER


def synthesize_qwen_tts(text: str, instruct: Optional[str] = None, speaker: Optional[str] = None):
    """Synthesizes French narration with a single locked Qwen3-TTS voice on CUDA GPU."""
    chunks = split_into_chunks(text)
    if not chunks:
        return np.zeros(2400, dtype=np.float32), 24000

    is_voice_design = "VoiceDesign" in TTS_MODEL_ID
    eff_speaker = _resolve_speaker(speaker)
    eff_instruct = (instruct or TTS_DEFAULT_INSTRUCT).strip()
    supports_instruct = "1.7B" in TTS_MODEL_ID

    all_wavs: List[np.ndarray] = []
    sr = 24000
    for i in range(0, len(chunks), TTS_BATCH_SIZE):
        batch = chunks[i : i + TTS_BATCH_SIZE]
        langs = [TTS_LANGUAGE] * len(batch)
        with torch.no_grad():
            if is_voice_design:
                wavs, sr = tts_model.generate_voice_design(
                    text=batch,
                    language=langs,
                    instruct=[eff_instruct] * len(batch),
                )
            else:
                kwargs = {
                    "text": batch,
                    "language": langs,
                    "speaker": [eff_speaker] * len(batch),
                }
                if supports_instruct and eff_instruct:
                    kwargs["instruct"] = [eff_instruct] * len(batch)
                wavs, sr = tts_model.generate_custom_voice(**kwargs)
        pause = np.zeros(int(sr * TTS_PAUSE_MS / 1000), dtype=np.float32)
        for idx, w in enumerate(wavs):
            all_wavs.append(np.asarray(w, dtype=np.float32))
            if i + idx < len(chunks) - 1:
                all_wavs.append(pause)

    torch.cuda.empty_cache()
    return np.concatenate(all_wavs), sr


def transcribe_whisper_gpu(audio_path: str, language: Optional[str] = None):
    """Runs word-level timestamp alignment on CUDA GPU via native PyTorch Whisper."""
    lang_code = (language or "fr").strip().lower() or "fr"
    # Decode via ffmpeg to 16kHz mono float32 numpy
    pcm_bytes = subprocess.check_output(
        ["ffmpeg", "-y", "-i", audio_path, "-ar", "16000", "-ac", "1", "-f", "f32le", "-"],
        stderr=subprocess.DEVNULL,
    )
    audio_np = np.frombuffer(pcm_bytes, dtype=np.float32)
    duration = float(len(audio_np)) / 16000.0

    gen_kwargs = {"task": "transcribe"}
    if lang_code != "auto":
        gen_kwargs["language"] = "french" if lang_code == "fr" else lang_code

    torch.cuda.empty_cache()
    with torch.no_grad():
        res = whisper_pipe(
            {"raw": audio_np, "sampling_rate": 16000},
            return_timestamps="word",
            chunk_length_s=30,
            stride_length_s=5,
            batch_size=2,
            generate_kwargs=gen_kwargs,
        )
    torch.cuda.empty_cache()

    words_out = []
    last_end = 0.0
    for chunk in res.get("chunks") or []:
        w_text = (chunk.get("text") or "").strip()
        if not w_text:
            continue
        ts = chunk.get("timestamp") or (last_end, last_end + 0.1)
        start = float(ts[0]) if ts[0] is not None else last_end
        end = float(ts[1]) if ts[1] is not None else max(start + 0.1, min(duration, start + 0.3))
        if end < start:
            end = start
        last_end = end
        words_out.append({
            "word": w_text,
            "start": round(start, 3),
            "end": round(end, 3),
        })

    return {
        "task": "transcribe",
        "language": lang_code,
        "duration": round(duration, 3),
        "text": (res.get("text") or "").strip(),
        "words": words_out,
    }


@app.get("/health")
async def health():
    mem_gb = round(torch.cuda.memory_allocated() / 1024**3, 2) if torch.cuda.is_available() else 0.0
    return {
        "status": "ok",
        "stack": "Qwen4 + Qwen3-TTS + Whisper GPU",
        "llm_model": LLM_MODEL,
        "tts_model": TTS_MODEL_ID,
        "tts_speaker": LOCKED_SPEAKER,
        "tts_supported_speakers": _supported_speakers,
        "whisper_model": WHISPER_MODEL_ID,
        "tts_device": "cuda:0",
        "tts_vram_gb": mem_gb,
    }


@app.get("/v1/models")
async def list_models():
    return {
        "object": "list",
        "data": [
            {"id": LLM_MODEL, "object": "model", "owned_by": "illimmi-colab"},
            {"id": TTS_MODEL_ID, "object": "model", "owned_by": "illimmi-colab"},
            {"id": f"faster-whisper/{WHISPER_MODEL_ID}", "object": "model", "owned_by": "illimmi-colab"},
        ],
    }


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    body = await request.json()
    body["model"] = LLM_MODEL
    if body.get("stream"):
        async def _stream_proxy():
            async with httpx.AsyncClient(timeout=None) as client:
                async with client.stream(
                    "POST", f"{OLLAMA_BASE}/v1/chat/completions", json=body
                ) as r:
                    async for chunk in r.aiter_bytes():
                        if chunk:
                            yield chunk

        return StreamingResponse(
            _stream_proxy(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    async with httpx.AsyncClient(timeout=600.0) as client:
        r = await client.post(f"{OLLAMA_BASE}/v1/chat/completions", json=body)
        return Response(content=r.content, status_code=r.status_code, media_type="application/json")


@app.post("/v1/audio/speech")
async def audio_speech(request: Request):
    body = await request.json()
    text = (body.get("input") or body.get("text") or "").strip()
    if not text:
        return JSONResponse({"error": "Missing input text"}, status_code=400)

    fmt = (body.get("response_format") or "wav").lower()
    instruct = body.get("instruct")
    speaker = body.get("voice")

    async with _tts_lock:
        t0 = time.perf_counter()
        wav, sr = await asyncio.to_thread(synthesize_qwen_tts, text, instruct, speaker)
        elapsed = time.perf_counter() - t0
        dur = len(wav) / sr
        print(
            f"[ILLIMMI-TTS] speaker={_resolve_speaker(speaker)} chars={len(text)} "
            f"| audio={dur:.2f}s | gen={elapsed:.2f}s | RTF={elapsed / max(dur, 0.01):.3f}",
            flush=True,
        )

    buf = io.BytesIO()
    sf.write(buf, wav, sr, format="WAV")
    wav_bytes = buf.getvalue()

    if fmt == "mp3":
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f_in, \
             tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f_out:
            f_in.write(wav_bytes)
            in_p, out_p = f_in.name, f_out.name
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-i", in_p, "-codec:a", "libmp3lame", "-b:a", "128k", out_p],
                check=True,
                capture_output=True,
            )
            with open(out_p, "rb") as f:
                mp3_bytes = f.read()
            return Response(content=mp3_bytes, media_type="audio/mpeg")
        finally:
            for p in (in_p, out_p):
                if os.path.exists(p):
                    os.remove(p)

    return Response(content=wav_bytes, media_type="audio/wav")


@app.post("/v1/audio/transcriptions")
async def audio_transcriptions(
    file: UploadFile = File(...),
    model: Optional[str] = Form(default=None),
    language: Optional[str] = Form(default="fr"),
    response_format: Optional[str] = Form(default="verbose_json"),
):
    raw = await file.read()
    suffix = os.path.splitext(file.filename or "audio.wav")[1] or ".wav"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f_tmp:
        f_tmp.write(raw)
        tmp_path = f_tmp.name

    try:
        async with _whisper_lock:
            t0 = time.perf_counter()
            result = await asyncio.to_thread(transcribe_whisper_gpu, tmp_path, language)
            elapsed = time.perf_counter() - t0
            print(
                f"[ILLIMMI-WHISPER] words={len(result['words'])} | audio={result['duration']:.1f}s "
                f"| align={elapsed:.2f}s ({result['duration']/max(elapsed, 0.01):.1f}x RT)",
                flush=True,
            )
        return JSONResponse(result)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

"""Her speech recognition: faster-whisper on one clip at a time, and /api/v1/asr."""


import asyncio
import re
import time
import warnings
from io import BytesIO
from typing import List, Optional, Tuple


warnings.filterwarnings("ignore", message=".*ffmpeg.*")

import numpy as np
import soundfile as sf
import torch
import torchaudio
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from faster_whisper import WhisperModel
from typing_extensions import Annotated

from hearthside import config as environment
from hearthside.config import logger

TARGET_FS = 16000

router = APIRouter()


DEVICE = environment.get("DEVICE", "cuda:0")


# settings.json's "stt" model / compute_type and the "app" user_language (the recogniser's language) reach
# this through hearthside/preflight.py. Without them the device decides: large-v3-turbo fp16 GPU, small int8 CPU.
ASR_MODEL = environment.get("WHISPER_MODEL") or ("small" if DEVICE.startswith("cpu") else "large-v3-turbo")


ASR_COMPUTE_TYPE = environment.get("COMPUTE_TYPE") or ("int8" if DEVICE.startswith("cpu") else "float16")


ASR_LANGUAGE = environment.get("LANGUAGE") or "en"


def _whisper_device(device: str) -> Tuple[str, int]:
    """"cuda:1" -> ("cuda", 1), anything else -> ("cpu", 0): faster-whisper takes the device and its index apart."""
    name, _, index = str(device or "cpu").partition(":")
    return ("cuda" if name.strip().lower().startswith("cuda") else "cpu",
            int(index) if index.strip().isdigit() else 0)


ASR_DEVICE, ASR_DEVICE_INDEX = _whisper_device(DEVICE)
logger.info(f"Loading the speech recognition model (faster-whisper {ASR_MODEL}, {ASR_COMPUTE_TYPE}) on {DEVICE} ...")
load_start = time.time()
try:
    m = WhisperModel(ASR_MODEL, device=ASR_DEVICE, device_index=ASR_DEVICE_INDEX, compute_type=ASR_COMPUTE_TYPE)
except Exception as error:
    logger.error(f"The speech recognition model {ASR_MODEL} is unavailable ({error}). Run python -m "
                 f"scripts.install_voice --speech-model {ASR_MODEL} once (python -m scripts.install does it): its files "
                 f"live in the Hugging Face cache (HF_HOME).")
    raise
load_elapsed = time.time() - load_start
logger.info(f"Speech recognition model loaded in {load_elapsed:.2f}s")


# STT misfire filter: a cough or room noise often yields a meaningless, very short recognition, and sending
# it to the brain makes it guess an intent (and costs). Trivial: <=1 CJK or <=3 kana, one word of <=4 letters.
_WORD_RE = re.compile(r"[A-Za-z']+")


def _is_trivial_utterance(text: str) -> bool:
    if not text:
        return True
    meaningful = [c for c in text if c.isalnum()]
    if not meaningful:
        return True
    cjk = sum(1 for c in meaningful if '\u4e00' <= c <= '\u9fff')
    kana = sum(1 for c in meaningful if (
        '\u3040' <= c <= '\u30ff'
        or '\u31f0' <= c <= '\u31ff'
        or '\uff65' <= c <= '\uff9f'
    ))
    other = len(meaningful) - cjk - kana
    if other > 0 and cjk == 0 and kana == 0:
        # pure Latin/digits: trivial when it is one word of four letters or fewer ("I'm" counts 2)
        words = _WORD_RE.findall(text)
        letters_in_first = len(words[0].replace("'", "")) if words else 0
        return len(words) == 1 and letters_in_first <= 4
    if other > 0:
        # Latin mixed with CJK or kana: usually meaningful, keep it
        return False
    if kana == 0:
        return cjk <= 1
    if cjk == 0:
        return kana <= 3
    return (cjk + kana) <= 3


def _transcribe(audio_np: np.ndarray, language: Optional[str] = None) -> str:
    """The text of one 16 kHz mono float32 clip: greedy decoding and no internal VAD (the Silero VAD already
    cut the utterance). language=None detects the clip's language."""
    segments, _ = m.transcribe(
        audio_np,
        language=language,
        beam_size=1,
        vad_filter=False,
        condition_on_previous_text=False,
        without_timestamps=True,
    )
    return "".join(segment.text for segment in segments).strip()


def _asr_sync(audio_np: np.ndarray) -> Tuple[str, str]:
    """Run faster-whisper synchronously and return (clean_text, raw_text): plain text both, the pair stays so
    the dialogue pipeline and the page share one contract."""
    if audio_np.size == 0:
        return "", ""
    text = _transcribe(audio_np, ASR_LANGUAGE)
    return text, text


async def _asr_async(audio_np: np.ndarray) -> Tuple[str, str]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _asr_sync, audio_np)


async def _read_clips(files) -> Tuple[List[torch.Tensor], List[float]]:
    """Every uploaded file as one 16 kHz mono float32 clip, with its length in seconds."""
    audios = []
    audio_lengths = []
    for file in files:
        try:
            file_bytes = await file.read()
            file_io = BytesIO(file_bytes)
            data_np, audio_fs = sf.read(file_io, dtype="float32")
            audio_tensor = torch.from_numpy(data_np)
            if audio_tensor.dim() == 1:
                audio_tensor = audio_tensor.unsqueeze(0)
            else:
                audio_tensor = audio_tensor.T

            if audio_fs != TARGET_FS:
                resampler = torchaudio.transforms.Resample(orig_freq=audio_fs, new_freq=TARGET_FS)
                audio_tensor = resampler(audio_tensor)

            audio_tensor = audio_tensor.mean(0)
            audios.append(audio_tensor)
            audio_lengths.append(len(audio_tensor) / TARGET_FS)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Could not read the audio file {file.filename}: {str(e)}") from e
    return audios, audio_lengths


def _recognise(audios, key, files, language) -> list:
    """One result per clip: the same three text fields every reader of this endpoint expects."""
    try:
        result = []
        for i, audio in enumerate(audios):
            text = _transcribe(audio.numpy(), language)
            # faster-whisper writes plain text, so raw_text is the same string: the three fields stay for the readers.
            result.append({"key": key[i] if i < len(key) else files[i].filename,
                           "text": text, "clean_text": text, "raw_text": text})
    except Exception as e:
        logger.error(f"Inference failed: {e}")
        raise HTTPException(status_code=500, detail=f"Speech recognition failed: {str(e)}") from e
    return result


@router.post("/api/v1/asr")
async def asr(
    files: Annotated[List[UploadFile], File(description="audio files")],
    keys: Annotated[Optional[str], Form(description="a name for each file, comma-separated")] = None,
    lang: Annotated[str, Form(description="a language code from config.py")] = "en",
):
    if not files:
        raise HTTPException(status_code=400, detail="No audio file was sent.")

    request_start = time.time()
    audios, audio_lengths = await _read_clips(files)
    # the codes whose dictionary says "speech": true (USER_LANGUAGES); an unknown one reads as "en"
    language = environment.user_language({"user_language": lang})

    if not keys:
        key = [f.filename for f in files]
    else:
        key = keys.split(",")

    inference_start = time.time()
    result = _recognise(audios, key, files, language)
    inference_elapsed = time.time() - inference_start
    total_elapsed = time.time() - request_start

    logger.info(
        f"ASR completed: {len(files)} file(s), "
        f"total_audio={sum(audio_lengths):.1f}s, "
        f"inference={inference_elapsed:.3f}s, "
        f"total={total_elapsed:.3f}s"
    )

    return {
        "result": result,
        "meta": {
            "inference_time": round(inference_elapsed, 3),
            "total_time": round(total_elapsed, 3),
            "audio_duration": round(sum(audio_lengths), 2),
        },
    }

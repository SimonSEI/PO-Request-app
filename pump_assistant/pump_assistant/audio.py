"""PCM16 mono resample.

The browser mic is often 48 kHz. Meta glasses audio arrives over Bluetooth
around 8–16 kHz mono. xAI accepts both, so the glasses rate is forwarded
without a second resample when the session input rate matches.
"""

from __future__ import annotations

import array
import math

# Rates the realtime API documents for audio/pcm.
XAI_PCM_RATES = (8000, 16000, 22050, 24000, 44100, 48000)
GLASSES_RATE = 16000


def pcm16_samples(pcm: bytes) -> array.array:
    if len(pcm) % 2:
        raise ValueError("PCM16 byte length must be even")
    samples = array.array("h")
    samples.frombytes(pcm)
    if samples.itemsize != 2:
        # array 'h' is 2 bytes on every platform we ship.
        raise ValueError("unexpected int16 width")
    return samples


def resample_pcm16(pcm: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Linear resample of mono little-endian PCM16. Returns mono PCM16."""
    if src_rate <= 0 or dst_rate <= 0:
        raise ValueError("sample rate must be positive")
    if src_rate == dst_rate:
        if len(pcm) % 2:
            raise ValueError("PCM16 byte length must be even")
        return pcm
    src = pcm16_samples(pcm)
    if not src:
        return b""
    out_len = max(1, int(round(len(src) * dst_rate / src_rate)))
    step = src_rate / dst_rate
    out = array.array("h")
    last = len(src) - 1
    for i in range(out_len):
        pos = i * step
        j = int(math.floor(pos))
        if j >= last:
            sample = src[last]
        else:
            frac = pos - j
            sample = src[j] * (1.0 - frac) + src[j + 1] * frac
        sample = max(-32768, min(32767, int(round(sample))))
        out.append(sample)
    return out.tobytes()


def choose_input_rate(declared: int, mic_profile: str) -> int:
    """Session input rate. The glasses profile is 16 kHz mono (8 kHz if lower)."""
    declared = int(declared or 24000)
    if mic_profile == "glasses":
        return 8000 if declared <= 8000 else GLASSES_RATE
    if declared in XAI_PCM_RATES:
        return declared
    if declared < 12000:
        return 8000
    if declared < 20000:
        return 16000
    return 24000


def prepare_input_audio(pcm: bytes, declared_rate: int, session_rate: int) -> bytes:
    if declared_rate == session_rate:
        if len(pcm) % 2:
            raise ValueError("PCM16 byte length must be even")
        return pcm
    return resample_pcm16(pcm, declared_rate, session_rate)

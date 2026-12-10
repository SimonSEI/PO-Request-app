import math

import pytest

from pump_assistant.audio import prepare_input_audio, resample_pcm16
from tests.conftest import sine


def rms(pcm: bytes) -> float:
    if not pcm:
        return 0.0
    count = len(pcm) // 2
    total = 0.0
    for i in range(count):
        sample = int.from_bytes(pcm[i * 2:i * 2 + 2], "little", signed=True)
        total += sample * sample
    return math.sqrt(total / count)


def test_identity_and_odd_length():
    pcm = sine(16000, 440, 0.05)
    assert resample_pcm16(pcm, 16000, 16000) == pcm
    with pytest.raises(ValueError):
        resample_pcm16(pcm + b"\x00", 16000, 8000)


@pytest.mark.parametrize("src,dst", [(48000, 16000), (16000, 8000), (48000, 8000)])
def test_glasses_mic_downsample_8k_and_16k(src, dst):
    pcm = sine(src, 440, 0.1)
    out = resample_pcm16(pcm, src, dst)
    assert abs(len(out) // 2 - int(0.1 * dst)) <= 1
    assert 0.7 < rms(out) / rms(pcm) < 1.3
    # Mono: one channel, two bytes per sample, no interleaved second channel.
    assert len(out) % 2 == 0


def test_prepare_input_downsamples_to_the_session_rate():
    pcm = sine(48000, 1000, 0.05)
    out = prepare_input_audio(pcm, 48000, 16000)
    assert abs(len(out) // 2 - int(0.05 * 16000)) <= 1

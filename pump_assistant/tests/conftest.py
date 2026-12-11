import base64
import io
import struct

import pytest

from pump_assistant.config import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(
        data_dir=tmp_path,
        xai_api_key="xai-test-key",
        xai_voice_enabled=True,
        pumps_api_key="pump-secret-key",
        pumps_base_url="https://pumps.test",
        pump_library_dir="",
        vision_model="grok-4.7",
        vision_reasoning_effort="low",
    )


def jpeg(color):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buf, format="JPEG")
    return buf.getvalue()


def jpeg_b64(color="white"):
    return base64.b64encode(jpeg(color)).decode("ascii")


def sine(rate, freq, seconds):
    count = int(rate * seconds)
    out = bytearray()
    for i in range(count):
        sample = int(32767 * __import__("math").sin(2 * __import__("math").pi * freq * i / rate))
        out += struct.pack("<h", sample)
    return bytes(out)

"""The preview can trim long RIFF files without a full decode or a temporary recording."""
from pathlib import Path
import io
import struct
import tempfile
import unittest
import wave

from motionforge.studio import audio_window
from motionforge.studio.media_cache import file_stamp, media_token


class AudioWindowTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.src = "声音.wav"
        self.path = self.root / self.src

    def write(self, width, rate, n, codec):
        stride = width * 2
        payload = (bytes(range(256)) * (stride * n // 256 + 1))[:stride * n]
        fmt = struct.pack("<HHIIHH", codec, 2, rate, rate * stride, stride, width * 8)
        if codec == 0xfffe:
            fmt += struct.pack("<HHI", 22, width * 8, 3) + bytes.fromhex("0100000000001000800000aa00389b71")
        wave_bytes = (b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt +
                      b"JUNK\x03\0\0\0abc\0data" + struct.pack("<I",len(payload)) + payload)
        self.path.write_bytes(b"RIFF" + struct.pack("<I", len(wave_bytes)) + wave_bytes)
        return media_token(self.src, file_stamp(self.path)), payload

    def test_all_joined_samples_equal_the_original_including_partial_last_window(self):
        for width, rate, codec in ((2,44100,1), (3,48000,0xfffe), (4,96000,1)):
            frames = 16 * rate + 241
            token, samples = self.write(width, rate, frames, codec)
            details = audio_window.describe(self.root, self.src, token)
            self.assertEqual(details, dict(guard=.02, seconds=8, duration=frames/rate))
            result = bytearray()
            for block in (0,1,2):
                segment = audio_window.read(self.root, self.src, token, block)
                with wave.open(io.BytesIO(segment)) as w:
                    self.assertEqual((w.getframerate(), w.getsampwidth(), w.getnchannels()), (rate, width, 2))
                    if block:
                        w.setpos(rate//50)
                    result.extend(w.readframes(241 if block == 2 else rate * 8))
            self.assertEqual(result, samples)
            for block in (-1, 3):
                with self.assertRaises(ValueError):
                    audio_window.read(self.root, self.src, token, block)

    def test_changed_and_unsupported_files_do_not_return_stale_samples(self):
        original, _ = self.write(3, 44100, 900000, 1)
        self.assertIsNotNone(audio_window.describe(self.root, self.src, original))
        for rate, size, codec in ((48000, 8000, 1), (48000, 600000, 3), (1, 10000, 1)):
            token, _ = self.write(2, rate, size, codec)
            self.assertIsNone(audio_window.describe(self.root, self.src, token))
        with self.assertRaises(ValueError):
            audio_window.read(self.root, self.src, original, 0)
        self.path.write_bytes(b"RIFF\xff\xff\xff\xffWAVE")
        self.assertIsNone(audio_window.describe(self.root, self.src, media_token(self.src, file_stamp(self.path))))

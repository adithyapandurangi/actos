"""Version 3.9: ActOS knows Sam's voice, so a TV, a radio or other people don't count as requests.

Sam reads four sentences once ("learn my voice"); ActOS keeps a voiceprint (a speaker embedding from the
CAM++ model, run on the processor with sherpa-onnx, about 40 ms per check). Every later recording is compared
with it. All on this laptop: the voiceprint is a list of numbers in ~/.actos/voiceprint.json, never sent anywhere.

Tested 2 Dec 2026 on six synthetic voices: a full sentence in the same voice scored 0.66 or more, other voices
0.54 or less. One word ("yes") is too short to tell voices apart, so short answers are only trusted right after
Sam spoke to ActOS (confirmations and follow-ups), never on their own.
"""
import json
import os
import time

import numpy as np

from .config import DATA, MODELS
from .ui import log

MODEL = MODELS / "speaker" / "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
PRINT = DATA / "voiceprint.json"
SAMPLE_RATE = 16000
MIN_SECONDS = 1.2            # shorter speech can't be checked reliably
THRESHOLD = float(os.environ.get("ACT_VOICE_MATCH", "0.6"))

ENROLL_SENTENCES = [
    "Okay Nova, what is on my calendar today?",
    "Please open the music player and play something calm.",
    "Remind me to call the landlord on Friday afternoon.",
    "Read my new emails and tell me which ones need an answer.",
]


class VoiceID:
    def __init__(self, model=MODEL, path=PRINT):
        self.model_path, self.path = model, path
        self._extractor = None
        self.available = None        # None: not tried yet
        self.print = None
        self.threshold = THRESHOLD
        self._load_print()

    # ---------------------------------------------------------------- model and voiceprint
    def _extract(self):
        if self.available is None:
            try:
                import sherpa_onnx
                if not os.path.exists(self.model_path):
                    raise FileNotFoundError(str(self.model_path))
                cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(self.model_path), num_threads=2)
                self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
                self.available = True
            except Exception as e:
                log("SYSTEM", f"Voice recognition not available ({str(e)[:80]}); every voice counts as before")
                self.available = False
        return self._extractor

    def _load_print(self):
        try:
            d = json.loads(self.path.read_text())
            v = np.asarray(d["embedding"], dtype=np.float32)
            self.print = v / np.linalg.norm(v)
            self.threshold = float(d.get("threshold", THRESHOLD))
        except (OSError, ValueError, KeyError):
            self.print = None

    @property
    def enrolled(self):
        return self.print is not None and self._extract() is not None

    def embed(self, audio):
        ex = self._extract()
        if ex is None:
            return None
        x = np.asarray(audio)
        x = x.astype(np.float32) / 32768.0 if x.dtype == np.int16 else x.astype(np.float32)
        st = ex.create_stream()
        st.accept_waveform(SAMPLE_RATE, x)
        st.input_finished()
        e = np.asarray(ex.compute(st), dtype=np.float32)
        n = float(np.linalg.norm(e))
        return e / n if n > 0 else None

    # ---------------------------------------------------------------- learning the voice
    def enroll(self, clips):
        """clips: recordings of Sam reading the sentences. Saves the voiceprint. Returns (ok, message)."""
        embs = [e for e in (self.embed(c) for c in clips if c is not None and len(c) >= SAMPLE_RATE) if e is not None]
        if len(embs) < 3:
            return False, "I didn't get enough clear speech. Please try again in a quiet moment."
        v = np.mean(embs, axis=0)
        v /= np.linalg.norm(v)
        own = [float(v @ e) for e in embs]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"embedding": v.tolist(), "samples": len(embs), "created": time.time(),
                                   "threshold": self.threshold, "own_scores": own}))
        tmp.chmod(0o600)
        tmp.replace(self.path)
        self.print = v
        log("SYSTEM", f"Voiceprint saved from {len(embs)} sentences (their match: {min(own):.2f} to {max(own):.2f})")
        if min(own) < self.threshold + 0.05:
            return True, ("I learned your voice, but the recordings differed quite a bit. If I ignore you sometimes, "
                          "say “learn my voice” again in a quiet moment.")
        return True, "I learned your voice. From now on I only take requests from you, not from the TV or other people."

    def forget(self):
        self.print = None
        try:
            self.path.unlink()
        except OSError:
            pass

    # ---------------------------------------------------------------- checking
    def check(self, audio, short_ok=False):
        """Is this Sam speaking? Returns (verdict, score): True, False, or None when it can't tell
        (no voiceprint, no model, or too short). short_ok: a short answer counts as Sam (right after he spoke)."""
        if self.print is None or self._extract() is None or audio is None:
            return None, None
        if len(audio) < MIN_SECONDS * SAMPLE_RATE:
            return (True if short_ok else None), None
        e = self.embed(audio)
        if e is None:
            return None, None
        score = float(self.print @ e)
        return score >= self.threshold, score

    def adapt(self, audio, score):
        """A clearly matching recording nudges the voiceprint a little, so it keeps up with the microphone and room."""
        if self.print is None or score is None or score < self.threshold + 0.15:
            return
        e = self.embed(audio)
        if e is None:
            return
        v = 0.95 * self.print + 0.05 * e
        self.print = v / np.linalg.norm(v)
        try:
            d = json.loads(self.path.read_text())
            d["embedding"] = self.print.tolist()
            self.path.write_text(json.dumps(d))
        except (OSError, ValueError):
            pass

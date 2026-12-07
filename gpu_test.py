import os
import time

# Point Windows at the CUDA DLLs we installed on drive B
for sub in (r"nvidia\cublas\bin", r"nvidia\cudnn\bin"):
    p = os.path.join(r"B:\cuda_libs", sub)
    if os.path.isdir(p):
        os.add_dll_directory(p)
        os.environ["PATH"] = p + os.pathsep + os.environ.get("PATH", "")
    else:
        print(f"[Missing folder: {p}]")

import numpy as np
from faster_whisper import WhisperModel

MODEL = r"B:\whisper_models\medium.en"

t = time.time()
model = WhisperModel(MODEL, device="cuda", compute_type="int8")
print(f"[Model loaded on GPU in {time.time() - t:.1f}s]")

audio = np.zeros(16000 * 3, dtype=np.float32)  # 3 seconds of silence
t = time.time()
segments, _ = model.transcribe(audio, language="en")
list(segments)
print(f"[Transcribe took {time.time() - t:.2f}s -> GPU OK]")
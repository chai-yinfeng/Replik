"""用 ByteDance piano_transcription_inference 转录 data/audio/<K>.wav -> data/amt/bytedance/<K>.mid。

在 data/envs/piano_transcription_inference 的 venv 里运行(见 README)。
权重需预先下载到 data/envs/piano_transcription_inference/weights/。
"""
import sys
import time
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[3]
CKPT = ROOT / "data/envs/piano_transcription_inference/weights/note_F1=0.9677_pedal_F1=0.9186.pth"

# torch>=2.6 默认 weights_only=True,该 checkpoint 是旧格式,需关闭(来源为官方 Zenodo 权重)
_orig_load = torch.load
torch.load = lambda *a, **k: _orig_load(*a, **{**k, "weights_only": False})

import librosa  # noqa: E402
from piano_transcription_inference import PianoTranscription, sample_rate  # noqa: E402


def main(keys):
    out_dir = ROOT / "data/amt/bytedance"
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    tr = PianoTranscription(device=torch.device("cpu"), checkpoint_path=str(CKPT))
    print(f"model load {time.time() - t0:.1f}s")
    for k in keys:
        # 包自带的 load_audio 依赖 librosa<1.0 的内部 API,这里改用 librosa.load(soundfile 读取 + 重采样到 16 kHz 单声道)
        audio, _ = librosa.load(str(ROOT / f"data/audio/{k}.wav"), sr=sample_rate, mono=True)
        t0 = time.time()
        tr.transcribe(audio, str(out_dir / f"{k}.mid"))
        print(f"TIME bytedance {k} {time.time() - t0:.1f}s audio={len(audio) / sample_rate:.1f}s")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("用法:run_bytedance.py <sample>...")
    main(sys.argv[1:])

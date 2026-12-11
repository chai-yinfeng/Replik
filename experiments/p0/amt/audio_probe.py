# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy", "soundfile", "scipy"]
# ///
"""粗略探查音轨性质:静音、电平、噪声底、立体声相关、首尾包络。

uv run --script experiments/p0/amt/audio_probe.py <sample>...
"""
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[3]


def db(x):
    return 20 * np.log10(np.maximum(x, 1e-10))


def probe(k):
    x, sr = sf.read(ROOT / f"data/audio/{k}.wav")
    mono = x.mean(1)
    hop = int(sr * 0.05)
    n = len(mono) // hop
    fr = mono[: n * hop].reshape(n, hop)
    rms = db(np.sqrt((fr**2).mean(1)))
    peak = db(np.abs(x).max())
    on = np.where(rms > -50)[0]
    lead, trail = on[0] * 0.05, (n - 1 - on[-1]) * 0.05
    # 立体声
    L, R = x[:, 0], x[:, 1]
    corr = np.corrcoef(L, R)[0, 1]
    side = db(np.sqrt(((L - R) ** 2).mean()) / 2) - db(np.sqrt(((L + R) ** 2).mean()) / 2)
    # 底噪:最安静 5% 帧(只看有声区间内)
    act = rms[on[0]: on[-1] + 1]
    floor = np.percentile(act, 2)
    print(f"{k}: dur={len(mono)/sr:.1f}s peak={peak:.1f}dBFS median_rms={np.median(act):.1f}dB "
          f"p2_rms={floor:.1f}dB lead_silence={lead:.2f}s trail_silence={trail:.2f}s "
          f"LR_corr={corr:.3f} side/mid={side:.1f}dB")
    # 开头 3 秒和结尾 10 秒的包络,用于看尾部衰减(混响)
    print("   head rms(0.5s):", " ".join(f"{v:.0f}" for v in rms[:60:10]))
    print("   tail rms(0.5s):", " ".join(f"{v:.0f}" for v in rms[-200::10]))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("用法:audio_probe.py <sample>...")
    for k in sys.argv[1:]:
        probe(k)

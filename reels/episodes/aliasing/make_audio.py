#!/usr/bin/env python3
"""이 에피소드의 데모 소리를 만든다: python3 reels/episodes/aliasing/make_audio.py

audio/sweep_raw.wav       1,000→7,000 Hz로 올라가는 음을 거르지 않고 1초에 8,000번 잰 뒤 다시 소리로 바꾼 것.
                          4,000 Hz(8,000의 절반)를 넘으면 8,000 − f 로 접혀서 들려, 올라가다 내려온다.
audio/sweep_filtered.wav  같은 음을 재기 전에 3,400 Hz 위를 막는 필터(8차 버터워스 크기 특성)에 통과시킨 것.
                          올라가다가 4,000 근처에서 사라진다.

재는 것(8,000번/초)과 되살리는 것(48 kHz로 올리기)은 진짜로 한다. 음 높이 수식(F0, F1, DUR, FS)과
필터 수식(CUT, ORDER)은 stage.html이 화면에 그리는 것과 같다. 한쪽을 바꾸면 다른 쪽도 바꾼다.
"""
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

HERE = Path(__file__).resolve().parent
OUT_SR = 48000
FS = 8000                  # 1초에 재는 횟수
F0, F1, DUR = 1000.0, 7000.0, 2.4
CUT, ORDER = 3400.0, 8
GAIN = 0.35


def freq(t):
    return F0 + (F1 - F0) * t / DUR


def phase(t):
    return 2 * np.pi * (F0 * t + (F1 - F0) * t * t / (2 * DUR))


def lowpass_gain(f):
    return 1 / np.sqrt(1 + (f / CUT) ** (2 * ORDER))


def fade(x, sr, d=0.03):
    n = int(d * sr)
    w = np.ones(len(x))
    w[:n] = np.linspace(0, 1, n)
    w[-n:] = np.linspace(1, 0, n)
    return x * w


def sampled(filtered: bool) -> np.ndarray:
    t = np.arange(int(DUR * FS)) / FS                      # 1초에 8,000번 잰 시각
    x = np.sin(phase(t))                                   # 그 순간 음의 값 (거르지 않으면 그대로)
    if filtered:
        x = x * lowpass_gain(freq(t))                      # 재기 전에 거른 음: 높이에 따라 크기가 줄어든 순음
    y = resample_poly(x, OUT_SR // FS, 1)                  # 점 사이를 이어 다시 소리로 (DAC)
    return fade(y, OUT_SR) * GAIN


def main():
    (HERE / "audio").mkdir(exist_ok=True)
    for name, flt in (("sweep_raw", False), ("sweep_filtered", True)):
        y = sampled(flt)
        sf.write(HERE / "audio" / f"{name}.wav", y.astype(np.float32), OUT_SR)
        # 들리는 높이 확인: 0.25초 창마다 가장 센 주파수
        win = int(0.25 * OUT_SR)
        peaks = []
        for i in range(0, len(y) - win, win):
            s = np.abs(np.fft.rfft(y[i:i + win] * np.hanning(win)))
            peaks.append(f"{np.argmax(s) * OUT_SR / win:.0f}({20*np.log10(s.max()+1e-9):.0f}dB)")
        print(name, " ".join(peaks))


if __name__ == "__main__":
    main()

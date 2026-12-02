"""Проверка пайплайна без GUI: python selftest.py"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import core

ff = core.ffmpeg_exe()


def sh(*a):
    subprocess.run([ff, "-y", "-loglevel", "error", *a], check=True)


def activity(video, t0, t1, w, h, x, y):
    """Средняя разница между соседними кадрами в области (0 = стоп-кадр)."""
    r = subprocess.run([ff, "-loglevel", "error", "-ss", str(t0), "-t", str(t1 - t0), "-i", str(video),
                        "-an", "-vf", f"crop={w}:{h}:{x}:{y},format=gray", "-f", "rawvideo", "-"],
                       capture_output=True)
    n, raw = w * h, r.stdout
    frames = [raw[i:i + n] for i in range(0, len(raw) - n + 1, n)]
    if len(frames) < 2:
        return 0.0
    diffs = [sum(abs(p - q) for p, q in zip(a, b)) / n for a, b in zip(frames, frames[1:])]
    return sum(diffs) / len(diffs)


def mean_volume(video, t0, t1):
    """Средняя громкость звука в dB на отрезке (-91 = тишина)."""
    r = subprocess.run([ff, "-hide_banner", "-ss", str(t0), "-t", str(t1 - t0), "-i", str(video),
                        "-vn", "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True)
    m = re.search(r"mean_volume:\s*(\S+) dB", r.stderr)
    return float(m.group(1)) if m else -91.0


def main():
    tmp = Path(tempfile.mkdtemp(prefix="adpause_test_"))
    m, a, h, out = tmp / "main.mp4", tmp / "ad.mp4", tmp / "hold.mp4", tmp / "out.mp4"
    enc = ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    sh("-f", "lavfi", "-i", "mandelbrot=size=360x640:rate=30",
       "-f", "lavfi", "-i", "sine=frequency=440", "-t", "12", *enc, "-c:a", "aac", str(m))
    sh("-f", "lavfi", "-i", "smptebars=size=1280x720:rate=30:duration=4",
       "-f", "lavfi", "-i", "sine=frequency=880", "-t", "4", *enc, "-c:a", "aac", str(a))
    sh("-f", "lavfi", "-i", "mandelbrot=size=360x640:rate=30", "-t", "20", *enc, str(h))

    prm = core.Params(pause_min=5, pause_max=5)
    T = core.process(m, a, h, out, prm, tmp / "w", core.Ctl(),
                     progress=lambda p: None, on_plan=lambda T, D: print(f"план: пауза {T:.2f} с, вставка {D:.2f} с"))
    dur = core.probe(out).duration
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(("OK  " if cond else "FAIL"), name)

    check(f"длительность {dur:.2f} ≈ 16", abs(dur - 16) < 0.3)
    mainbox = (60, 900, 0, 100)      # узкая полоса слева: вне вставки и вне hold
    holdbox = (1080, 300, 0, 1620)
    ref_m = activity(out, 1, 4, *mainbox)
    ref_h = activity(out, 1, 4, *holdbox)
    in_m = activity(out, T + 0.3, T + 3.6, *mainbox)
    in_h = activity(out, T + 0.3, T + 3.6, *holdbox)
    after_m = activity(out, T + 4.4, T + 7, *mainbox)
    print(f"активность: main до/пауза/после = {ref_m:.2f}/{in_m:.2f}/{after_m:.2f}, hold до/пауза = {ref_h:.2f}/{in_h:.2f}")
    check("тест-видео вообще движется", ref_m > 0.3 and ref_h > 0.3)
    check("основное видео заморожено во время паузы", in_m < 0.25 * ref_m)
    check("основное видео идёт после паузы", after_m > 0.5 * ref_m)
    check("hold идёт во время паузы", in_h > 0.2 * ref_h)

    check("звук рекламной вставки слышен во время паузы", mean_volume(out, T + 0.3, T + 3.7) > -50)
    check("звук основного видео после паузы есть", mean_volume(out, T + 4.5, T + 7) > -50)

    out2 = tmp / "out2.mp4"
    core.process(m, a, h, out2, core.Params(5, 5, hold_runs_in_pause=False), tmp / "w2", core.Ctl())
    check("hold заморожен при выключенной опции", activity(out2, T + 0.3, T + 3.6, *holdbox) < 0.25 * ref_h)
    print("Файлы:", tmp)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

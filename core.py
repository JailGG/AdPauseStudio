"""AdPause Studio: ядро (ffmpeg-пайплайн и загрузка по ссылке), без GUI."""
from __future__ import annotations

import os
import random
import re
import shutil
import subprocess
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, NamedTuple, Optional

W, H, FPS = 1080, 1920, 30
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
_POPEN_KW = {"creationflags": 0x08000000} if os.name == "nt" else {}  # без чёрного окна на Windows
_KV = re.compile(r"^\w+=\S*$")


class Cancelled(Exception):
    pass


class Ctl:
    """Управление задачей: отмена + доступ к запущенному ffmpeg."""

    def __init__(self):
        self.cancelled = False
        self.proc: Optional[subprocess.Popen] = None

    def cancel(self):
        self.cancelled = True
        p = self.proc
        if p and p.poll() is None:
            try:
                p.kill()
            except Exception:
                pass


@dataclass
class Params:
    pause_min: float = 3.0        # пауза начинается в случайный момент [min, max] сек
    pause_max: float = 7.0
    hold_ratio: float = 0.38      # какую часть кадра снизу занимает hold
    blend: int = 200              # высота плавного перехода, px
    hold_runs_in_pause: bool = True  # hold продолжает идти пока основное видео заморожено
    ad_audio: bool = True         # звук рекламной вставки во время паузы
    black_base: bool = True       # чёрная подложка под hold (hold не смешивается с основным)


class Layout(NamedTuple):
    seam: int   # линия стыка основного и hold
    half: int   # половина зоны перехода
    hy: int     # y, где начинается hold
    hm: int     # высота основного видео (заходит под hold на всю зону перехода)
    hh: int     # высота hold


class Info(NamedTuple):
    duration: float
    has_audio: bool


# ---------------------------------------------------------------- утилиты
def ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    p = shutil.which("ffmpeg")
    if p:
        return p
    raise RuntimeError("ffmpeg не найден: установи его или выполни pip install imageio-ffmpeg")


def unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    i = 2
    while True:
        q = p.with_name(f"{p.stem}_{i}{p.suffix}")
        if not q.exists():
            return q
        i += 1


def _even(n: float) -> int:
    n = int(round(n))
    return n - n % 2


def make_layout(hold_ratio: float, blend: int) -> Layout:
    seam = _even(H * (1 - hold_ratio))
    half = _even(blend / 2)
    hy = seam - half
    return Layout(seam, half, hy, hy + 2 * half, H - hy)


def probe(path) -> Info:
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)],
                       capture_output=True, text=True, errors="replace", **_POPEN_KW)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr)
    if not m:
        raise RuntimeError(f"Не удалось прочитать видео: {Path(path).name}")
    h, mi, s = m.groups()
    return Info(int(h) * 3600 + int(mi) * 60 + float(s),
                bool(re.search(r"Stream #.*Audio:", r.stderr)))


# ---------------------------------------------------------------- скачивание
def download(url: str, dest: Path, ctl: Ctl, progress: Callable[[float], None]) -> Path:
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError("Для ссылок нужен yt-dlp: pip install yt-dlp")

    def hook(d):
        if ctl.cancelled:
            raise Cancelled()
        if d.get("status") == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate")
            if tot:
                progress(min(1.0, d.get("downloaded_bytes", 0) / tot))

    opts = {
        "outtmpl": str(dest / "%(id)s.%(ext)s"),
        "format": "bv*+ba/b",
        "merge_output_format": "mp4",
        "quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
        "progress_hooks": [hook],
        "ffmpeg_location": ffmpeg_exe(),
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except Cancelled:
        raise
    except Exception as e:
        if ctl.cancelled:
            raise Cancelled()
        raise RuntimeError(f"Не скачалось: {str(e)[:200]}")
    dl = info.get("requested_downloads") or []
    if dl and dl[0].get("filepath") and Path(dl[0]["filepath"]).exists():
        return Path(dl[0]["filepath"])
    files = sorted(dest.glob(f"{info.get('id', '*')}.*"))
    if not files:
        raise RuntimeError("Скачанный файл не найден")
    return files[0]


# ---------------------------------------------------------------- сборка
def _make_mask(path: Path, hh: int, start: float, length: float):
    """Один кадр с градиентом 0 -> 255 по высоте: от строки start на длине length (плавный край слоя)."""
    expr = f"st(0,clip((Y-{start:.1f})/{length:.1f},0,1));255*ld(0)*ld(0)*(3-2*ld(0))"
    r = subprocess.run(
        [ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", f"color=c=black:s={W}x{hh},format=gray,geq=lum='{expr}'",
         "-frames:v", "1", str(path)],
        capture_output=True, text=True, errors="replace", **_POPEN_KW)
    if r.returncode != 0:
        raise RuntimeError("Не удалось создать маску: " + r.stderr.strip()[-200:])


def _filter_graph(lay: Layout, T: float, D: float, main_dur: float, main_audio: bool,
                  ad_audio: bool, hold_runs: bool, black: bool) -> str:
    kf, nf = round(T * FPS), max(1, round(D * FPS))
    freeze = f"loop=loop={nf}:size=1:start={kf},setpts=N/({FPS}*TB)"
    bw, bh = _even(W * 0.86), _even(lay.seam * 0.60)

    main = (f"[0:v]setpts=PTS-STARTPTS,fps={FPS},"
            f"scale={W}:{lay.hm}:force_original_aspect_ratio=increase,"
            f"crop={W}:{lay.hm}:(iw-ow)/2:(ih-oh)*0.4,setsar=1,format=yuv420p,{freeze}[m]")
    hold = (f"[1:v]setpts=PTS-STARTPTS,fps={FPS},"
            f"scale={W}:{lay.hh}:force_original_aspect_ratio=increase,"
            f"crop={W}:{lay.hh},setsar=1,format=yuv420p")
    if not hold_runs:
        hold += "," + freeze
    hold += "[h0]"
    ad = (f"[2:v]setpts=PTS-STARTPTS,fps={FPS},"
          f"scale={bw}:{bh}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
          f"setsar=1,setpts=PTS+{T:.3f}/TB[ad]")

    parts = [
        main, hold, ad,
        "[3:v]format=gray[mk]",
        "[h0][mk]alphamerge[h]",
        f"[m][ad]overlay=x=(W-w)/2:y=({lay.seam}-h)/2:eof_action=pass:"
        f"enable='between(t,{T:.3f},{T + D:.3f})'[mp]",
        f"[mp]pad={W}:{H}:0:0:color=black[bg0]",
    ]
    if black:   # чёрная подложка под hold: основное видео гаснет в чёрный, hold проявляется из него
        parts += [
            f"color=c=black:s={W}x{lay.hh}:r={FPS},format=yuv420p[blk0]",
            "[4:v]format=gray[mkb]",
            "[blk0][mkb]alphamerge[blk]",
            f"[bg0][blk]overlay=x=0:y={lay.hy}:shortest=1[bg]",
        ]
    else:
        parts.append("[bg0]null[bg]")
    parts.append(f"[bg][h]overlay=x=0:y={lay.hy}:shortest=1,format=yuv420p[v]")

    # звук: до паузы -> звук вставки (или тишина) -> остаток основного
    fmt = "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS"
    if main_audio:
        parts += [f"[0:a]{fmt},asplit=2[ax][ay]",
                  f"[ax]atrim=0:{T:.3f},asetpts=PTS-STARTPTS[a1]",
                  f"[ay]atrim=start={T:.3f},asetpts=PTS-STARTPTS[a3]"]
    else:
        parts += [f"anullsrc=r=44100:cl=stereo:d={T:.3f}[a1]",
                  f"anullsrc=r=44100:cl=stereo:d={max(0.1, main_dur - T):.3f}[a3]"]
    if ad_audio:
        parts.append(f"[2:a]{fmt},apad=whole_dur={D:.3f},atrim=0:{D:.3f},asetpts=PTS-STARTPTS[a2]")
    else:
        parts.append(f"anullsrc=r=44100:cl=stereo:d={D:.3f}[a2]")
    parts.append("[a1][a2][a3]concat=n=3:v=0:a=1[a]")
    return ";".join(parts)


def _run_ffmpeg(cmd, total: float, ctl: Ctl, progress: Callable[[float], None]):
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, text=True, errors="replace", **_POPEN_KW)
    ctl.proc = p
    if ctl.cancelled:          # отмена пришла, пока готовились: гасим сразу
        p.kill()
    tail = deque(maxlen=20)
    try:
        for line in p.stdout:
            line = line.strip()
            if line.startswith("out_time_us="):
                try:
                    progress(min(1.0, int(line[12:]) / 1e6 / total))
                except ValueError:
                    pass
            elif line and not _KV.match(line):
                tail.append(line)
    finally:
        rc = p.wait()
        ctl.proc = None
    if ctl.cancelled:
        raise Cancelled()
    if rc != 0:
        raise RuntimeError("ffmpeg: " + " | ".join(list(tail)[-6:]))


def process(main: Path, ad: Path, hold: Path, out: Path, prm: Params, workdir: Path,
            ctl: Ctl, progress: Callable[[float], None] = lambda p: None,
            on_plan: Callable[[float, float], None] = lambda T, D: None) -> float:
    """Собирает итоговое видео 1080x1920. Возвращает секунду, на которой встала пауза."""
    if ctl.cancelled:
        raise Cancelled()
    mi, ai, hi = probe(main), probe(ad), probe(hold)
    D = ai.duration                                   # длина паузы = длина вставки
    lo, hi_t = sorted((prm.pause_min, prm.pause_max))
    T = min(random.uniform(lo, hi_t), max(0.5, mi.duration - 0.5))
    T = round(T * FPS) / FPS
    total = mi.duration + D
    on_plan(T, D)

    lay = make_layout(prm.hold_ratio, prm.blend)
    workdir.mkdir(parents=True, exist_ok=True)
    B = lay.half * 2
    black = prm.black_base
    mask = workdir / "mask.png"
    if black:   # подложка гаснет раньше, hold проявляется из чёрного
        _make_mask(mask, lay.hh, B * 0.20, B * 0.80)
        mask_black = workdir / "mask_black.png"
        _make_mask(mask_black, lay.hh, 0, B * 0.55)
    else:
        _make_mask(mask, lay.hh, 0, B)

    hold_start = 0.0
    if hi.duration > total + 1:                       # у длинного hold — случайный старт
        hold_start = random.uniform(0, hi.duration - total - 0.5)

    cmd = [ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "warning", "-nostats",
           "-progress", "pipe:1",
           "-i", str(main),
           "-ss", f"{hold_start:.2f}", "-stream_loop", "-1", "-i", str(hold),
           "-i", str(ad),
           "-loop", "1", "-framerate", str(FPS), "-i", str(mask)]
    if black:
        cmd += ["-loop", "1", "-framerate", str(FPS), "-i", str(mask_black)]
    cmd += ["-filter_complex",
            _filter_graph(lay, T, D, mi.duration, mi.has_audio,
                          prm.ad_audio and ai.has_audio, prm.hold_runs_in_pause, black),
            "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-r", str(FPS), "-c:a", "aac", "-b:a", "160k", "-ar", "44100",
            "-movflags", "+faststart", str(out)]
    _run_ffmpeg(cmd, total, ctl, progress)
    return T

"""Сборка приложения под текущую ОС: python build.py
Windows -> dist/AdPauseStudio-windows.exe
macOS   -> dist/AdPauseStudio-macos-<arch>.zip (внутри AdPauseStudio.app)
Linux   -> dist/AdPauseStudio-linux.tar.gz (внутри один исполняемый файл)
PyInstaller не умеет собирать под чужую ОС, поэтому на Windows и macOS сборку запускает GitHub Actions (см. README).
"""
import platform
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "AdPauseStudio"
DIST = ROOT / "dist"


def run(*cmd):
    print(">", " ".join(map(str, cmd)))
    subprocess.check_call(list(map(str, cmd)), cwd=ROOT)


def main():
    system = platform.system()
    run(sys.executable, "make_icon.py")
    for d in ("build", "dist"):
        shutil.rmtree(ROOT / d, ignore_errors=True)

    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
            "--name", NAME, "--icon", "icon.png",
            "--collect-all", "imageio_ffmpeg", "--collect-submodules", "yt_dlp",
            "--exclude-module", "tkinter"]
    if system != "Darwin":
        args.append("--onefile")      # один файл; на macOS собирается .app
    run(*args, "app.py")

    if system == "Windows":
        shutil.move(DIST / f"{NAME}.exe", DIST / f"{NAME}-windows.exe")
    elif system == "Darwin":
        arch = platform.machine().replace("x86_64", "intel").replace("arm64", "apple-silicon")
        out = DIST / f"{NAME}-macos-{arch}.zip"
        run("ditto", "-c", "-k", "--keepParent", DIST / f"{NAME}.app", out)   # сохраняет права и симлинки
    else:
        out = DIST / f"{NAME}-linux.tar.gz"
        with tarfile.open(out, "w:gz") as t:
            t.add(DIST / NAME, arcname=NAME)
    print("\nГотово:", *sorted(p.name for p in DIST.iterdir()), sep="\n  ")


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""打包脚本：生成图标 → PyInstaller onefile → dist/学习通和英华刷课工具.exe

用法：
  .venv\\Scripts\\python.exe tools/build.py
  .venv\\Scripts\\python.exe tools/build.py --onedir     # 调试用，启动快
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BUILD = os.path.join(ROOT, "build")
ICON = os.path.join(BUILD, "icon.ico")


def make_icon() -> str:
    from app.main import write_ico  # 复用运行时画图标的逻辑

    os.makedirs(BUILD, exist_ok=True)
    write_ico(ICON)
    print("icon ->", ICON)
    return ICON


def build(onedir: bool = False, clean: bool = True, name: str = '学习通和英华刷课工具') -> None:
    icon = make_icon()
    args = [
        os.path.join(ROOT, "run.py"),
        "--name", name,
        "--noconfirm",
        "--windowed",
        "--icon", icon,
        "--add-data", f"{os.path.join(ROOT, 'ui')}{os.pathsep}ui",
        "--distpath", os.path.join(ROOT, "dist"),
        "--workpath", os.path.join(BUILD, "tmp"),
        "--specpath", BUILD,
        # pywebview 在 Windows 上走 WinForms + WebView2，PyInstaller 静态分析看不到
        "--hidden-import", "webview.platforms.winforms",
        "--hidden-import", "webview.platforms.edgechromium",
        "--hidden-import", "clr_loader",
        "--hidden-import", "pythonnet",
        "--collect-submodules", "webview",
        "--collect-submodules", "pystray",
        "--collect-submodules", "playwright",
        "--collect-submodules", "onnxruntime",
        "--add-data", f"{os.path.join(ROOT, 'app', 'core', 'captcha_assets')}{os.pathsep}captcha_assets",
        # 这些是没被用到的重依赖，剔掉能省十几兆
        "--exclude-module", "tkinter",
        "--exclude-module", "matplotlib",
        "--exclude-module", "scipy",
        "--exclude-module", "pandas",
        "--exclude-module", "PIL.ImageQt",
    ]
    if clean:
        args.append("--clean")
    args.append("--onedir" if onedir else "--onefile")

    import PyInstaller.__main__

    print("pyinstaller", " ".join(args))
    PyInstaller.__main__.run(args)
    target = f"dist/{name}" if onedir else f"dist/{name}.exe"
    path = os.path.join(ROOT, target)
    if os.path.exists(path):
        size = os.path.getsize(path) / 1024 / 1024 if os.path.isfile(path) else 0
        print(f"\nOK -> {path}" + (f"  ({size:.1f} MB)" if size else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--onedir", action="store_true")
    ap.add_argument("--no-clean", action="store_true")
    ap.add_argument("--name", default="学习通和英华刷课工具", help="输出 exe 名称（默认 学习通和英华刷课工具）")
    a = ap.parse_args()
    build(onedir=a.onedir, clean=not a.no_clean, name=a.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())

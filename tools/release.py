"""打一个可以发给别人的发布包。

只做一件事：把 dist/学习通和英华刷课工具.exe 复制到 release/学习通和英华刷课工具.exe。
release/ 里永远只有 exe 一个文件，不含 config.json、日志、WebView 缓存。

dist/ 是自己日常跑的目录（带 config.json、logs、.profile），本脚本只读不写，
不会碰里面的任何账号数据。

用法：
    python tools/build.py        # 先打包
    python tools/release.py      # 再从 dist 拷一份到 release
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "dist" / "学习通和英华刷课工具.exe"
OUT_DIR = ROOT / "release"
OUT = OUT_DIR / "学习通和英华刷课工具.exe"


def main() -> int:
    if not SRC.exists():
        print(f"找不到 {SRC}，先跑 python tools/build.py")
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # release 目录里只允许存在 exe
    for p in OUT_DIR.iterdir():
        if p.name != "学习通和英华刷课工具.exe":
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink(missing_ok=True)

    shutil.copy2(SRC, OUT)
    size = OUT.stat().st_size / 1024 / 1024
    print(f"OK -> {OUT}  ({size:.1f} MB)")
    print("这个目录可以整个压包发出去；里面没有账号、没有日志。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
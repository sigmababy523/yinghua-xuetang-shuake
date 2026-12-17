# -*- coding: utf-8 -*-
"""唯一入口：源码运行与 PyInstaller 打包都指向这个文件。

PyInstaller 会把入口脚本当成 __main__ 执行，包内模块必须靠绝对导入定位，
所以入口放在包外面，再由它把 app 包拉起来。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.main import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
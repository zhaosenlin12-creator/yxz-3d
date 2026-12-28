#!/usr/bin/env python
"""打包可选语音包（P3-C）：把 whisper 模型打成 Yixiaozhi-VoicePack-1.0.0.zip。

用法：python desktop/build-voice-pack.py
输出：desktop/release/Yixiaozhi-VoicePack-1.0.0.zip（根目录为 faster-whisper-base/）
主安装包已不再包含该模型；用户在应用菜单「应用 → 安装语音包…」里导入这个 zip。
"""
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
SRC = os.path.join(PROJECT, "cartoon-print-studio", "models", "asr", "faster-whisper-base")
OUT_DIR = os.path.join(HERE, "release")
OUT = os.path.join(OUT_DIR, "Yixiaozhi-VoicePack-1.0.0.zip")


def main() -> int:
    if not os.path.isfile(os.path.join(SRC, "model.bin")):
        print(f"找不到模型文件：{SRC}\\model.bin", file=sys.stderr)
        return 1
    os.makedirs(OUT_DIR, exist_ok=True)
    count = 0
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for dirpath, _dirs, filenames in os.walk(SRC):
            for name in sorted(filenames):
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, SRC).replace(os.sep, "/")
                zf.write(full, arcname=f"faster-whisper-base/{rel}")
                count += 1
    size_mb = os.path.getsize(OUT) / 1024 / 1024
    print(f"voice pack: {OUT} ({size_mb:.1f} MB, {count} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

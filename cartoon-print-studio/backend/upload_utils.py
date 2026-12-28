"""上传落盘工具（P2 从 server.py 抽出）：带硬性大小上限的流式保存。"""
import os

from fastapi import HTTPException, UploadFile


async def save_uploaded_file(upload: UploadFile, target: str, max_bytes: int) -> int:
    """Stream an upload to disk with a hard size limit."""
    written = 0
    os.makedirs(os.path.dirname(target), exist_ok=True)
    try:
        with open(target, "wb") as handle:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise HTTPException(413, f"文件超过 {max_bytes // (1024 * 1024)}MB 限制")
                handle.write(chunk)
    except Exception:
        if os.path.isfile(target):
            os.remove(target)
        raise
    finally:
        await upload.close()
    return written

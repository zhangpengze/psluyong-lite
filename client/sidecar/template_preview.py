"""只读取 PSD 图像资源中的 JPEG 缩略图，不解码图层或整幅画布。"""

from pathlib import Path


def embedded_preview(path: Path) -> bytes | None:
    with path.open("rb") as f:
        if f.read(6) != b"8BPS\x00\x01":
            return None
        f.seek(26)
        color_size = int.from_bytes(f.read(4), "big")
        f.seek(color_size, 1)
        resource_size = int.from_bytes(f.read(4), "big")
        end = f.tell() + resource_size
        if end > path.stat().st_size:
            return None
        for _ in range(4096):
            if f.tell() + 12 > end or f.read(4) != b"8BIM":
                break
            key = int.from_bytes(f.read(2), "big")
            # Pascal 名称和资源内容均补齐到偶数字节。
            name_len = int.from_bytes(f.read(1), "big")
            f.seek(name_len + (1 - name_len % 2), 1)
            length = int.from_bytes(f.read(4), "big")
            if f.tell() + length > end:
                break
            if key == 1036 and 28 < length <= 1024 * 1024:
                header = f.read(28)
                size = int.from_bytes(header[20:24], "big")
                if header[:4] != b"\0\0\0\1" or not 0 < size <= length - 28:
                    break
                jpeg = f.read(size)
                return jpeg if jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9") else None
            f.seek(length + length % 2, 1)
    return None

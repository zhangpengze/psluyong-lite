from io import BytesIO
from struct import pack

from PIL import Image

from client.sidecar.template_preview import embedded_preview


def test_embedded_preview(tmp_path):
    out = BytesIO()
    Image.new("RGB", (4, 4), "white").save(out, format="JPEG")
    jpeg = out.getvalue()
    data = pack(">6I2H", 1, 4, 4, 12, 48, len(jpeg), 24, 1) + jpeg
    resources = b"8BIM" + pack(">H", 1000) + b"\x02ab\0" + pack(">I", 1) + b"x\0"
    resources += b"8BIM" + pack(">H2xI", 1036, len(data)) + data
    path = tmp_path / "test.psd"
    psd = b"8BPS\0\1" + bytes(20) + pack(">II", 0, len(resources)) + resources
    path.write_bytes(psd)
    assert embedded_preview(path) == jpeg
    path.write_bytes(psd[:-1])
    assert embedded_preview(path) is None


def test_missing_thumbnail(tmp_path):
    path = tmp_path / "no-preview.psd"
    path.write_bytes(b"8BPS\0\1" + bytes(28))
    assert embedded_preview(path) is None

"""工作室图片从插件交回身体时的验证。"""

import base64
import hashlib
from types import SimpleNamespace

from dfy.tools import Result
from dfy.tools.external import Outside

PNG = b"\x89PNG\r\n\x1a\n" + b"studio"


def test_studio_image_is_checked_and_saved(tmp_path):
    filename = hashlib.sha256(PNG).hexdigest() + ".png"
    result = {"is_error": False, "text": "作品图片", "structured": {"frames": [{"file": filename, "type": "image/png"}]},
              "images": [{"data": base64.b64encode(PNG).decode(), "mime": "image/png"}]}
    plugin = SimpleNamespace(call=lambda *_: result)
    senses = SimpleNamespace(hidden=lambda _source, _title, text: (False, True))
    outside = Outside(lambda *_: None, plugin, senses, tmp_path)
    received = outside.call("studio", "view", {"path": "画.png"})
    assert isinstance(received, Result)
    assert received.images == ({"file": filename, "type": "image/png", "dir": "seen"},)
    assert (tmp_path / "seen" / filename).read_bytes() == PNG

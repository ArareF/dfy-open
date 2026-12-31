"""作品：图压成 WebP，声音压成 Opus，一直留着。"""
import asyncio
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from PIL import Image

from .. import config
from ..face.sound import music

SOUNDS = (".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus")
IMAGES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


async def keep(files, name, data):
    """存下来，交回在 files 里的哪儿。"""
    suffix = Path(name).suffix.lower()
    if suffix in SOUNDS:
        data, suffix = await music(data), ".opus"
    elif suffix in IMAGES:
        out = BytesIO()
        Image.open(BytesIO(data)).save(out, "WEBP", quality=config.WORK_QUALITY)
        data, suffix = out.getvalue(), ".webp"
    file = Path("作品") / (uuid4().hex + suffix)
    (files / file.parent).mkdir(exist_ok=True)
    await asyncio.to_thread((files / file).write_bytes, data)
    return file.as_posix()

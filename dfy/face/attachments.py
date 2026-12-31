"""手机主动选的附件。与实时相机分开，一条连接同时只接一个文件。"""
import asyncio
import codecs
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO

from PIL import Image

from .. import config
from ..things import Refused


@dataclass
class Upload:
    id: str
    kind: str
    name: str
    size: int
    caption: str
    file: BinaryIO = field(default_factory=lambda: NamedTemporaryFile(delete=False))
    expiry: asyncio.TimerHandle | None = None
    processing: asyncio.Task | None = None

    @classmethod
    def begin(cls, message):
        name = Path(message["name"].replace("\\", "/")).name
        if not name or len(name.encode()) > 255 or any(ord(c) < 32 for c in name):
            raise Refused("文件名无效")
        if message["kind"] not in ("image", "video", "file"):
            raise Refused("附件类型无效")
        if not isinstance(message["size"], int) or not 0 < message["size"] <= config.CHAT_FILE_BYTES:
            raise Refused("附件大小超出限制")
        if not isinstance(message["text"], str):
            raise Refused("配文格式无效")
        return cls(message["id"], message["kind"], name, message["size"], message["text"])

    async def finish(self, media):
        preview = None
        self.file.seek(0)
        data = self.file.read()
        if self.kind == "image":
            with Image.open(self.file, formats=("JPEG", "PNG", "WEBP", "GIF")) as image:
                if image.width * image.height > config.FACE_PHOTO_PIXELS:
                    raise Refused("图片分辨率太高")
        if self.kind == "video":
            if not (data[4:8] == b"ftyp" or data.startswith(b"\x1aE\xdf\xa3")):
                raise Refused("请选 MP4、MOV 或 WebM 视频")
            preview = await media.video(self.file.name)
        _, images, _ = await media.receive(self.id, self.kind, data, self.name, video_preview=preview)
        label = {"image": "图片", "video": "视频", "file": "文件"}[self.kind]
        lines = [self.caption, f"（{label}：{self.name}）"]
        if self.kind == "file" and Path(self.name).suffix.lower() in config.FACE_TEXT_SUFFIXES:
            try:
                limit = 4 * (config.FACE_TEXT_CHARS + 1)
                body = codecs.getincrementaldecoder("utf-8-sig")().decode(data[:limit], final=len(data) <= limit)
            except UnicodeDecodeError:
                lines.append("（无法按 UTF-8 读取正文）")
            else:
                lines.append(body[:config.FACE_TEXT_CHARS])
                if len(body) > config.FACE_TEXT_CHARS:
                    lines.append("（只显示了开头）")
        return "\n".join(filter(None, lines)), images


def discard(device):
    upload = device.upload
    if upload is not None:
        if upload.expiry:
            upload.expiry.cancel()
        if upload.processing and upload.processing is not asyncio.current_task():
            upload.processing.cancel()
        upload.file.close()
        Path(upload.file.name).unlink(missing_ok=True)
        device.upload = None


async def receive(face, device, message, chunk):
    id = message["id"]
    reply = {"type": "attachment_status", "id": id}
    try:
        if (not face.media or device.kind != "phone" or not device.present
                or device.switches["private"] or face.devices.get(device.id) is not device):
            raise Refused("请在聊天页关闭隐私模式后发送")
        if face.store.items((id,)):
            await face.send(device.id, reply | {"done": True})
            return
        offset = message["offset"]
        if offset == 0:
            discard(device)
            device.upload = Upload.begin(message)
        upload = device.upload
        if upload is None or upload.processing or upload.id != id or offset != upload.file.tell():
            raise Refused("传送中断，请重发")
        if not isinstance(chunk, bytes) or not 0 < len(chunk) <= config.FACE_CHUNK or offset + len(chunk) > upload.size:
            raise Refused("附件分块无效")
        upload.file.write(chunk)
        if upload.expiry:
            upload.expiry.cancel()
        if upload.file.tell() < upload.size:
            upload.expiry = asyncio.get_running_loop().call_later(config.FACE_UPLOAD_TIMEOUT, discard, device)
            await face.send(device.id, reply | {"offset": upload.file.tell()})
            return
        # 视频抽帧期间继续处理离开、取消和隐私消息。
        upload.processing = asyncio.create_task(finish(face, device, upload, reply))
        return
    except Refused as error:
        reply["error"] = str(error)
    except OSError:
        reply["error"] = "附件暂时存不下"
    discard(device)
    if face.devices.get(device.id) is device:
        await face.send(device.id, reply)


async def finish(face, device, upload, reply):
    try:
        async with asyncio.timeout(config.FACE_UPLOAD_TIMEOUT):
            text, images = await upload.finish(face.media)
        await face.interrupt(device)
        face.wrote = device.id
        at = face.clock.now()
        face._came(upload.id, text, at, at, who=face.him, images=images, speech=upload.caption, device=device.id)
        reply["done"] = True
    except Refused as error:
        reply["error"] = str(error)
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError):
        reply["error"] = "附件无法读取，请检查文件"
    finally:
        if device.upload is upload:
            discard(device)
    await face.send(device.id, reply)

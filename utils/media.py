"""富媒体上传与发送：图片/视频/语音/文件，支持 URL 直传、multipart 直传、分片上传。

协议参考 docs/参考_富媒体.md：
- 单聊与群聊上传接口相互独立，上传的文件不能跨场景使用；
- file_type：1=图片 2=视频 3=语音 4=文件，超过软限制降级为文件类型，超过硬限制（200MB）报错；
- file_info 有有效期（ttl），过期后需重新上传。

上传核心 upload() 返回 file_info，供 msg_type=7 的 media.file_info 使用；
send_media_by_* 为「上传 + 回复」的便捷封装（复用 utils.reply.reply_media）。
"""

import asyncio
import hashlib
import logging
from pathlib import Path
from typing import Optional

import aiohttp

from botpy.message import C2CMessage, GroupMessage

from utils.reply import reply_media

log = logging.getLogger(__name__)

IMAGE, VIDEO, VOICE, FILE = 1, 2, 3, 4

# 软限制（字节）：超过后降级为文件类型上传（由本库显式降级，避免平台二次处理）
_SOFT_LIMITS = {
    IMAGE: 20 * 1024 * 1024,
    VIDEO: 30 * 1024 * 1024,
    VOICE: 20 * 1024 * 1024,
    FILE: 200 * 1024 * 1024,
}
HARD_LIMIT = 200 * 1024 * 1024  # 硬限制：超过直接报错

_MD5_10M_LEN = 10002432  # 秒传校验：文件前约 10MB 的 MD5

_PUT_TIMEOUT = 300  # 分片 PUT 超时（秒），文档建议 ≥5s，这里取预上传下发重试超时同量级

_IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp", "bmp"}
_VIDEO_EXTS = {"mp4"}
_VOICE_EXTS = {"silk", "mp3", "wav", "ogg"}


class MediaUploadError(Exception):
    """媒体上传失败（参数/上游错误统一包装）。"""


def guess_file_type(filename: str = "", data: bytes = b"", default: int = FILE) -> int:
    """按扩展名优先、文件头兜底推断媒体类型；无法识别时返回 default。"""
    ext = Path(filename or "").suffix.lower().lstrip(".")
    if ext in _IMAGE_EXTS:
        return IMAGE
    if ext in _VIDEO_EXTS:
        return VIDEO
    if ext in _VOICE_EXTS:
        return VOICE
    if ext:
        return FILE
    if data:
        if data[:4] == b"RIFF":  # webp / wav 共用 RIFF 头
            if data[8:12] == b"WEBP":
                return IMAGE
            if data[8:12] == b"WAVE":
                return VOICE
        if data.startswith((b"\xff\xd8", b"\x89PNG", b"GIF8", b"BM")):
            return IMAGE
        if data[4:8] == b"ftyp":  # mp4（ISO BMFF）
            return VIDEO
        if data[:4] == b"OggS":
            return VOICE
    return default


def _resolve_file_type(filename: str, data: bytes, requested: int, size: int) -> int:
    """确定实际上传类型：显式类型优先，未知类型按数据推断；超过软限制降级为文件。"""
    ft = requested or guess_file_type(filename, data)
    if ft not in _SOFT_LIMITS:
        ft = FILE
    if ft != FILE and size > _SOFT_LIMITS[ft]:
        log.info("文件 %s 大小 %s 超过类型软限制，降级为文件上传", filename or "?", size)
        ft = FILE
    return ft


def _extract_file_info(media) -> str:
    if isinstance(media, dict):
        return media.get("file_info") or media.get("file_uuid") or ""
    return getattr(media, "file_info", "") or ""


def _scene(api, chat_type: str, openid: str):
    """返回 (file, prepare, part_finish) 三个针对该场景的 API 调用函数。"""
    if chat_type == "group":
        return (
            lambda **kw: api.post_group_file(group_openid=openid, **kw),
            lambda **kw: api.post_group_upload_prepare(group_openid=openid, **kw),
            lambda **kw: api.post_group_upload_part_finish(group_openid=openid, **kw),
        )
    if chat_type == "c2c":
        return (
            lambda **kw: api.post_c2c_file(openid=openid, **kw),
            lambda **kw: api.post_c2c_upload_prepare(openid=openid, **kw),
            lambda **kw: api.post_c2c_upload_part_finish(openid=openid, **kw),
        )
    raise MediaUploadError(f"未知 chat_type: {chat_type}")


async def upload(
    api,
    chat_type: str,
    openid: str,
    *,
    url: str = "",
    data: bytes = None,
    file_name: str = "",
    file_type: int = 0,
) -> str:
    """上传媒体并返回 file_info（透传给 msg_type=7 的 media.file_info）。

    url 与 data 二选一：url 走平台下载转存；data 按类型与大小选择
    multipart 直传（≤软限制的图片）或分片上传（其余/大文件）。
    file_type 缺省按 file_name/文件头推断（URL 推断失败按图片，data 按文件）。
    """
    if bool(url) == bool(data):
        raise MediaUploadError("url 与 data 必须二选一")
    if url:
        if not file_name:
            file_name = url.split("?", 1)[0].rsplit("/", 1)[-1]
        ft = file_type or guess_file_type(file_name, None, default=IMAGE)
        if ft not in _SOFT_LIMITS:
            ft = FILE
        return await _upload_by_url(api, chat_type, openid, url, ft, file_name)
    if len(data) > HARD_LIMIT:
        raise MediaUploadError(f"文件大小 {len(data)} 超过硬限制 {HARD_LIMIT} 字节")
    ft = _resolve_file_type(file_name, data, file_type, len(data))
    if ft == IMAGE and len(data) <= _SOFT_LIMITS[IMAGE]:
        return await _upload_multipart(api, chat_type, openid, data, file_name)
    return await _upload_chunked(api, chat_type, openid, data, ft, file_name)


async def _upload_by_url(api, chat_type, openid, url, file_type, file_name) -> str:
    file, _, _ = _scene(api, chat_type, openid)
    media = await file(file_type=file_type, url=url, file_name=file_name or None)
    info = _extract_file_info(media)
    if not info:
        raise MediaUploadError(f"上传媒体未返回 file_info: {media}")
    return info


async def _upload_multipart(api, chat_type, openid, data, file_name) -> str:
    """小文件（≤20MB 图片）走 multipart 直传，与现有 nwpu 图片发送路径一致。"""
    file, _, _ = _scene(api, chat_type, openid)
    media = await file(file_type=IMAGE, url="", file_image=data, file_name=file_name or None)
    info = _extract_file_info(media)
    if not info:
        raise MediaUploadError(f"上传媒体未返回 file_info: {media}")
    return info


async def _upload_chunked(api, chat_type, openid, data, file_type, file_name) -> str:
    """分片上传：upload_prepare → 并发 PUT 各片 → part_finish → 合并，返回 file_info。"""
    _, prepare, part_finish = _scene(api, chat_type, openid)
    name = file_name or "file.bin"
    size = len(data)
    prep = await prepare(
        file_type=file_type,
        file_size=str(size),
        file_name=name,
        md5=hashlib.md5(data).hexdigest(),
        sha1=hashlib.sha1(data).hexdigest(),
        md5_10m=hashlib.md5(data[:_MD5_10M_LEN]).hexdigest(),
    )
    upload_id = prep.get("upload_id")
    parts = prep.get("parts") or []
    if not upload_id or not parts:
        raise MediaUploadError(f"预上传未返回 upload_id/parts: {prep}")
    block_size = int(prep.get("block_size") or 5 * 1024 * 1024)
    concurrency = max(1, int((prep.get("upload_config") or {}).get("concurrency") or 1))
    log.info("分片上传 %s：%s 字节 %s 片，并发 %s", name, size, len(parts), concurrency)

    sem = asyncio.Semaphore(concurrency)

    async def put_part(part: dict) -> None:
        chunk = data[part["index"] * block_size : (part["index"] + 1) * block_size]
        chunk_md5 = hashlib.md5(chunk).hexdigest()
        async with sem:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=_PUT_TIMEOUT)) as session:
                async with session.put(part["presigned_url"], data=chunk) as resp:
                    resp.raise_for_status()
        await part_finish(upload_id=upload_id, part_index=part["index"], block_size=len(chunk), md5=chunk_md5)

    results = await asyncio.gather(*(put_part(p) for p in parts), return_exceptions=True)
    errors = [r for r in results if isinstance(r, Exception)]
    if errors:
        log.error("分片上传失败 %s/%s 片: %s", len(errors), len(parts), errors[0])
        raise MediaUploadError(f"分片上传失败: {errors[0]}")

    file, _, _ = _scene(api, chat_type, openid)
    media = await file(file_type=file_type, url="", file_name=name, upload_id=upload_id)
    info = _extract_file_info(media)
    if not info:
        raise MediaUploadError(f"上传媒体未返回 file_info: {media}")
    return info


def _scene_of_message(message) -> tuple:
    """消息对象 → (chat_type, openid)。"""
    if isinstance(message, GroupMessage):
        return "group", message.group_openid
    if isinstance(message, C2CMessage):
        return "c2c", message.author.user_openid
    raise TypeError(f"不支持对 {type(message).__name__} 发送富媒体消息")


async def send_media_by_url(message, url: str, file_type: int = 0, file_name: str = "") -> Optional[dict]:
    """上传远程资源（平台下载转存）并发送富媒体消息（msg_type=7）。

    file_type 缺省按 URL 后缀推断，推断失败按图片上传。
    """
    chat_type, openid = _scene_of_message(message)
    ft = file_type or guess_file_type(file_name or url, default=IMAGE)
    info = await upload(message._api, chat_type, openid, url=url, file_name=file_name, file_type=ft)
    return await reply_media(message, info)


async def send_media_by_data(message, data: bytes, file_type: int = 0, file_name: str = "media.bin") -> Optional[dict]:
    """上传本地二进制并发送富媒体消息。小图片走 multipart，其余走分片上传。"""
    chat_type, openid = _scene_of_message(message)
    info = await upload(message._api, chat_type, openid, data=data, file_name=file_name, file_type=file_type)
    return await reply_media(message, info)


async def send_media_file(message, path: str, file_type: int = 0) -> Optional[dict]:
    """读取本地文件并发送富媒体消息（大文件自动走分片上传）。"""
    path = Path(path)
    data = path.read_bytes()
    return await send_media_by_data(message, data, file_type=file_type, file_name=path.name)

package moe.dfy.phone

import android.app.Application
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.provider.OpenableColumns
import android.text.format.Formatter
import androidx.compose.runtime.*
import kotlinx.coroutines.*
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.UUID

enum class AttachmentKind(val label: String, val wire: String, val glyph: Glyph) {
    Photo("图片", "image", Glyph.Photo), Video("视频", "video", Glyph.Movie), File("文件", "file", Glyph.Works)
}

data class AttachmentInfo(val kind: AttachmentKind, val name: String, val detail: String, val thumb: Bitmap? = null)
data class AttachmentDraft(val info: AttachmentInfo? = null, val loading: Boolean = false, val progress: Int? = null) {
    val busy get() = loading || progress != null
}

private class AttachmentError(val reason: String) : IOException(reason)

private suspend fun readAttachment(app: Application, uri: Uri, kind: AttachmentKind, file: File, limit: Long): AttachmentInfo {
    val resolver = app.contentResolver
    val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
        if (it.moveToFirst()) it.getString(0) else null
    } ?: kind.label
    val max = Formatter.formatFileSize(app, limit)
    resolver.openInputStream(uri)?.use { input ->
        file.outputStream().buffered().use { out ->
            val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
            var size = 0L
            while (true) {
                currentCoroutineContext().ensureActive()
                val count = input.read(buffer)
                if (count < 0) break
                size += count
                if (size > limit) throw AttachmentError("附件不能超过 $max")
                out.write(buffer, 0, count)
            }
            if (size == 0L) throw AttachmentError("文件是空的")
        }
    } ?: throw AttachmentError("文件打不开")
    val side = PhoneConfig.THUMB_PIXELS
    var title = name
    var label = kind.label
    val thumb = when (kind) {
        AttachmentKind.File -> null
        AttachmentKind.Photo -> {
            var convert = false
            val data = file.inputStream().use { it.channel.map(java.nio.channels.FileChannel.MapMode.READ_ONLY, 0, file.length()) }
            val image = ImageDecoder.decodeBitmap(ImageDecoder.createSource(data)) { decoder, info, _ ->
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                convert = info.mimeType !in setOf("image/jpeg", "image/png", "image/webp", "image/gif") ||
                    info.size.width.toLong() * info.size.height > PhoneConfig.PHOTO_PIXELS
                val longest = maxOf(info.size.width, info.size.height)
                val edge = if (convert) PhoneConfig.PHOTO_EDGE else side
                decoder.setTargetSampleSize((longest + edge - 1) / edge)
            }
            if (convert) {
                title = name.substringBeforeLast('.') + ".jpg"
                file.outputStream().use {
                    if (!image.compress(Bitmap.CompressFormat.JPEG, PhoneConfig.IMAGE_QUALITY, it)) throw AttachmentError("图片转换失败")
                }
                val scale = minOf(1f, side.toFloat() / maxOf(image.width, image.height))
                Bitmap.createScaledBitmap(image, maxOf(1, (image.width * scale).toInt()), maxOf(1, (image.height * scale).toInt()), true)
            } else image
        }
        AttachmentKind.Video -> MediaMetadataRetriever().use { video ->
            video.setDataSource(file.absolutePath)
            val seconds = video.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull()?.div(1000)
            if (seconds != null) label = "%02d:%02d".format(seconds / 60, seconds % 60)
            video.getScaledFrameAtTime(0, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, side, side)
        }
    }
    if (file.length() > limit) throw AttachmentError("附件不能超过 $max")
    return AttachmentInfo(kind, title, "$label · " + Formatter.formatFileSize(app, file.length()), thumb)
}

// 原文件只进入本机临时目录。一次只传一块，等到服务器确认后才读下一块。
class Attachments(private val model: PhoneModel) {
    var draft by mutableStateOf(AttachmentDraft())
        private set
    private var source: File? = null
    private var id = ""
    private var job: Job? = null
    private var reply: CompletableDeferred<JSONObject>? = null

    fun pick(uri: Uri, kind: AttachmentKind, limit: Long = model.ui.value.her.attachmentLimit) {
        if (model.settings.value.switches.private) return
        clear()
        draft = AttachmentDraft(loading = true)
        job = model.scope.launch {
            try {
                val file = File.createTempFile("attachment-", ".tmp", model.app.cacheDir)
                source = file
                val info = withContext(Dispatchers.IO) { readAttachment(model.app, uri, kind, file, limit) }
                id = UUID.randomUUID().toString()
                draft = AttachmentDraft(info)
            } catch (failure: CancellationException) {
                throw failure
            } catch (failure: IOException) {
                android.util.Log.w("附件", "读取失败", failure)
                failed((failure as? AttachmentError)?.reason ?: "文件读取失败")
            } catch (failure: RuntimeException) {
                // Android 的媒体解码器和外部文档提供方都可能抛出运行时异常。
                android.util.Log.w("附件", "无法读取所选文件", failure)
                failed("文件打不开，请重新选择")
            }
        }
    }

    private fun failed(reason: String) {
        clear()
        model.notice(reason)
    }

    fun answer(message: JSONObject) {
        if (message.getString("id") == id) reply?.complete(message)
    }

    fun interrupt() {
        if (draft.progress == null) return
        job?.cancel()
        reply = null
        draft = draft.copy(progress = null)
    }

    fun clear() {
        if (draft.progress != null) model.wire.send(JSONObject().put("type", "attachment_cancel").put("id", id))
        job?.cancel()
        reply = null
        source?.delete()
        source = null
        draft = AttachmentDraft()
    }

    fun send(caption: String, sent: () -> Unit) {
        val info = draft.info ?: return
        if (draft.busy || !model.ui.value.canUpload) return
        val file = checkNotNull(source)
        val chunk = model.ui.value.her.attachmentChunk
        val size = file.length()
        draft = draft.copy(progress = 0)
        job = model.scope.launch {
            try {
                if (size == 0L) throw AttachmentError("缓存已清理，请重新选择")
                java.io.DataInputStream(file.inputStream()).use { input ->
                    var offset = 0L
                    while (offset < size) {
                        val bytes = withContext(Dispatchers.IO) {
                            ByteArray(minOf(chunk.toLong(), size - offset).toInt()).also { input.readFully(it) }
                        }
                        val header = JSONObject().put("type", "attachment").put("id", id).put("offset", offset)
                        if (offset == 0L) header.put("name", info.name).put("kind", info.kind.wire)
                            .put("size", size).put("text", caption)
                        val wait = CompletableDeferred<JSONObject>()
                        reply = wait
                        if (!model.wire.sendAttachment(header, bytes)) throw AttachmentError("传送中断，请重发")
                        val result = withTimeoutOrNull(PhoneConfig.ATTACHMENT_TIMEOUT) { wait.await() }
                            ?: throw AttachmentError("等待超时，请重发")
                        if (result.has("error")) throw AttachmentError(result.getString("error"))
                        if (result.optBoolean("done")) {
                            model.attachmentSent(id, caption, info)
                            source = null
                            file.delete()
                            draft = AttachmentDraft()
                            sent()
                            return@launch
                        }
                        offset += bytes.size
                        if (result.optLong("offset") != offset || offset >= size) throw AttachmentError("附件没有传完，请重发")
                        draft = draft.copy(progress = (100 * offset / size).toInt())
                    }
                }
            } catch (failure: IOException) {
                model.wire.send(JSONObject().put("type", "attachment_cancel").put("id", id))
                draft = draft.copy(progress = null)
                android.util.Log.w("附件", "发送失败", failure)
                model.notice((failure as? AttachmentError)?.reason ?: "附件发送失败")
            } finally {
                if (isActive) reply = null
            }
        }
    }
}

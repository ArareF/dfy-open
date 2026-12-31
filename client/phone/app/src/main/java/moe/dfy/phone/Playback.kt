package moe.dfy.phone

import android.content.Context
import android.media.AudioAttributes
import android.media.MediaPlayer
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.yield
import kotlinx.coroutines.launch
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.suspendCancellableCoroutine
import org.json.JSONObject
import java.io.File
import java.io.IOException
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

class Playback(
    private val context: Context, private val scope: CoroutineScope,
    private val switches: () -> Switches,
    private val show: (JSONObject) -> Unit,
    private val finishedLine: (Boolean) -> Unit,
    private val speaking: (Boolean) -> Unit,
    private val send: (JSONObject) -> Unit,
    private val error: (String) -> Unit,
    private val route: (Boolean) -> Unit = {},
) {
    private data class Line(val header: JSONObject, val audio: ByteArray)
    private val queue = Channel<Line>(Channel.UNLIMITED)
    private val waiting = linkedSetOf<String>()
    private val finished = linkedMapOf<String, JSONObject>()
    private var player: MediaPlayer? = null
    private var current: Job? = null
    private var replay: Job? = null
    private val cached = linkedMapOf<String, ByteArray>()
    private val paused = MutableStateFlow(false)
    private var prepared = false
    private var finishAudio: (() -> Unit)? = null
    private var started = ""
    private var hasMore = false
    val have: List<String> get() = waiting.toList()

    init {
        scope.launch {
            for (line in queue) {
                val id = line.header.getString("id")
                if (id !in waiting) continue
                current = launch {
                    replay?.join()
                    paused.first { !it }
                    val start = System.currentTimeMillis() / 1000.0
                    val text = line.header.getString("text")
                    started = id
                    hasMore = line.header.getBoolean("more")
                    send(JSONObject().put("type", "started").put("say", id))
                    show(line.header)
                    if (text.isEmpty()) Unit  // 只有动作的，手机上没有样子可做
                    else if (line.audio.isNotEmpty() && switches().voice && !switches().private) {
                        try { play(line.audio) }
                        catch (failure: IOException) { error("这句声音没能播放。") }
                    } else { pop(); yield() }
                    val played = JSONObject().put("type", "played").put("id", "played:$id").put("say", id).put("start", start)
                        .put("end", System.currentTimeMillis() / 1000.0)
                    waiting.remove(id)
                    started = ""
                    finished[id] = played
                    while (finished.size > PhoneConfig.PLAYED_KEEP) finished.remove(finished.keys.first())
                    send(played)
                    finishedLine(hasMore)
                }
                current!!.join()
            }
        }
    }

    fun accept(header: JSONObject, audio: ByteArray) {
        val id = header.getString("id")
        if (id in finished) { send(finished.getValue(id)); return }
        replay?.cancel()
        if (audio.isNotEmpty()) cached[id] = audio
        while (cached.size > PhoneConfig.CHAT_KEEP) cached.remove(cached.keys.first())
        if (waiting.add(id)) queue.trySend(Line(header, audio))
    }

    fun hush(keep: String) {
        if (keep.isEmpty() || keep != started) { clear(); return }
        hasMore = false
        waiting.retainAll(setOf(keep))
        while (queue.tryReceive().isSuccess) Unit
        finishedLine(false)
    }

    fun clear() {
        started = ""
        waiting.clear()
        while (queue.tryReceive().isSuccess) Unit
        player?.setVolume(0f, 0f)
        current?.cancel(); replay?.cancel()
        paused.value = false
        finishedLine(false)
    }

    fun pause(on: Boolean) {
        if (paused.value == on) return
        paused.value = on
        if (prepared) {
            if (on) { player?.pause(); speaking(false) }
            else { speaking(true); player?.start() }
        }
    }

    fun replay(id: String): Boolean {
        val bytes = cached[id] ?: return false
        if (waiting.isNotEmpty() || current?.isActive == true || replay?.isActive == true || paused.value) return false
        replay = scope.launch {
            try { play(bytes) }
            catch (failure: IOException) { error("这句声音没能播放。") }
        }
        return true
    }

    // 只出字的时候响一声
    private fun pop() {
        val sound = MediaPlayer.create(context, R.raw.pop) ?: return
        sound.setOnCompletionListener { it.release() }
        sound.start()
    }

    fun mute() {
        player?.setVolume(0f, 0f)
        replay?.cancel()
        finishAudio?.invoke()
    }

    private suspend fun play(bytes: ByteArray) {
        val file = File.createTempFile("say-", ".ogg", context.cacheDir)
        val media = MediaPlayer()
        fun routed() {
            val kind = media.routedDevice?.type
            route(kind in setOf(android.media.AudioDeviceInfo.TYPE_WIRED_HEADPHONES,
                android.media.AudioDeviceInfo.TYPE_WIRED_HEADSET, android.media.AudioDeviceInfo.TYPE_USB_HEADSET,
                android.media.AudioDeviceInfo.TYPE_BLE_HEADSET, android.media.AudioDeviceInfo.TYPE_BLUETOOTH_SCO))
        }
        val listener = android.media.AudioRouting.OnRoutingChangedListener { routed() }
        media.addOnRoutingChangedListener(listener, android.os.Handler(android.os.Looper.getMainLooper()))
        player = media
        try {
            file.writeBytes(bytes)
            media.setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                .setAllowedCapturePolicy(AudioAttributes.ALLOW_CAPTURE_BY_NONE).build())
            media.setDataSource(file.path)
            suspendCancellableCoroutine { continuation ->
                media.setOnPreparedListener {
                    prepared = true
                    if (!paused.value) { speaking(true); it.start(); routed() }
                }
                finishAudio = { if (continuation.isActive) continuation.resume(Unit) }
                media.setOnCompletionListener { finishAudio?.invoke() }
                media.setOnErrorListener { _, _, _ ->
                    if (continuation.isActive) continuation.resumeWithException(IOException("播放失败"))
                    true
                }
                media.prepareAsync()
            }
        } finally {
            finishAudio = null
            prepared = false
            speaking(false)
            player = null
            media.removeOnRoutingChangedListener(listener)
            route(false)
            media.release()
            file.delete()
        }
    }
}

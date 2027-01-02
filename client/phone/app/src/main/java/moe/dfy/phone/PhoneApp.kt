package moe.dfy.phone

import android.app.Application
import android.graphics.Bitmap
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.async
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

data class Cadence(val look: Double = 5.0, val every: Double = 30.0, val listen: Double = 5.0,
    val minGap: Double = 45.0, val maxGap: Double = 300.0, val waitSeconds: Double = 90.0)
data class Levels(val stamina: Int = 0, val energy: Int = 0, val clutter: Int = 0)
data class LinkItem(val title: String, val detail: String, val url: String)
data class HerState(
    val here: Boolean = false, val watching: Boolean = false, val listening: Boolean = false,
    val cadence: Cadence = Cadence(), val where: String = "", val asleep: Boolean = false,
    val doing: String = "", val feeling: String = "", val spent: Double = 0.0,
    val asks: List<String> = emptyList(), val online: Boolean = false,
    val funItems: List<LinkItem> = emptyList(), val works: List<LinkItem> = emptyList(),
    val scene: String = "idle", val levels: Levels = Levels(),
    val attachmentChunk: Int = 0, val attachmentLimit: Long = 0,
    val errorAt: Long = 0, val errorDetail: String = "", val since: Long = 0,
    val wantsView: Boolean = false, val wantsSound: Boolean = false,
)
data class ChatLine(val who: String, val text: String, val at: Double, val source: String = "")
enum class Delivery { Sent, Pending, Failed }
data class ChatMessage(
    val id: String, val who: String, val text: String, val at: Double,
    val audio: Boolean = false, val delivery: Delivery = Delivery.Sent,
    val hearing: Boolean = false, val attachment: AttachmentInfo? = null, val manual: Boolean = false,
    val utterance: String = "", val joined: Set<String> = emptySet(),
)
data class Point(val x: Float, val y: Float, val w: Float, val h: Float)
data class FrameStatus(
    val sampled: Long = 0, val sent: Long = 0, val seen: Long = 0, val failed: Boolean = false,
)
data class MicStatus(
    val levels: List<Float> = emptyList(), val started: Long = 0, val elapsed: Int = 0,
    val recorded: Long = 0, val sent: Long = 0, val heard: Long = 0,
) {
    fun sample(level: Float, collecting: Boolean, at: Long): MicStatus {
        val start = if (!collecting) 0L else if (started > 0) started else at
        return copy(levels = levels.takeLast(PhoneConfig.LEVEL_BARS - 1) + level, started = start,
            elapsed = if (collecting) ((at - start) / 1000).toInt() else 0)
    }
}

data class PhoneUi(
    val her: HerState = HerState(), val connected: Boolean = false, val face: Boolean = false,
    val running: Boolean = false, val recording: Boolean = false, val soundGranted: Boolean = false,
    val present: Boolean = false, val more: Boolean = false,
    val notice: String = "", val history: List<ChatLine> = emptyList(), val historyEnd: Boolean = false,
    val historyLoading: Boolean = false, val picture: Bitmap? = null, val point: Point? = null,
    val messages: List<ChatMessage> = emptyList(), val playing: String = "", val activeSay: String = "",
    val recordingCancelled: Boolean = false,
    val feed: CameraFeed? = null, val cameraState: CameraState = CameraState.Off, val cameraError: String = "",
    val soundRecording: Boolean = false, val soundSent: Long = 0,
    val frames: FrameStatus = FrameStatus(), val mic: MicStatus = MicStatus(), val micAlive: Boolean = false,
    val micError: String = "", val soundError: String = "", val updateAvailable: Boolean = false,
    val lastState: Long = 0, val typing: Boolean = false, val transcript: String = "", val knocking: Boolean = false,
    val updateText: String = "",
) {
    val together get() = connected && face && present && her.here && her.online && !her.asleep
    val canUpload get() = connected && face && present && her.attachmentChunk > 0
    val watching get() = together && her.watching
    val listening get() = together && her.listening
}

// 开着、但眼下用不了的。
fun troubles(switches: Switches, ui: PhoneUi): Set<String> = if (switches.private) emptySet() else buildSet {
    if (switches.mic && !ui.micAlive && ui.micError.isNotEmpty()) add("mic")
    if (switches.sound && ui.soundGranted && ui.soundError.isNotEmpty()) add("sound")
    if (switches.picture && ui.cameraError.isNotEmpty()) add("picture")
}

class PhoneApp : Application() {
    lateinit var model: PhoneModel
    override fun onCreate() { super.onCreate(); model = PhoneModel(this) }
}

class PhoneModel(val app: Application) {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val preferences = Preferences(app)
    private val pending = PendingStore(app)
    private val _settings = MutableStateFlow(preferences.read())
    val settings = _settings.asStateFlow()
    private val _ui = MutableStateFlow(PhoneUi())
    val ui = _ui.asStateFlow()
    val attachments = Attachments(this)
    val micGuard = MicGuard()
    var seenPicture: () -> Unit = {}
    var pickPicture: (JSONObject) -> Unit = {}
    var capturePicture: suspend (Boolean) -> ByteArray? = { null }
    var coordinateTalk: (Boolean) -> Unit = {}
    var selecting = false
    private var deliveryEpoch = 0
    private var sensedAt = Double.NEGATIVE_INFINITY
    private var historyBefore = now()
    private var broken = emptySet<String>()
    val wire: Connection = Connection(scope, { settings.value }, ::hello, pending, { ui.value }, ::receive, ::delivery) { connected, notice ->
        if (!connected) attachments.interrupt()
        _ui.update { it.copy(connected = connected, typing = connected && it.typing, knocking = connected && it.knocking, notice = if (connected != it.connected) notice else it.notice,
            her = if (connected) it.her else it.her.copy(here = false, watching = false, listening = false), historyLoading = false,
            messages = if (connected) it.messages else it.messages.map { line ->
                if (line.delivery == Delivery.Pending) line.copy(delivery = Delivery.Failed) else line
            }) }
    }
    private val playback: Playback = Playback(app, scope, { settings.value.switches }, { header ->
        val id = header.getString("id")
        val text = header.getString("text")
        val muted = header.optBoolean("muted") || header.getBoolean("audio") && !settings.value.switches.voice
        val line = ChatMessage(id, "她", if (muted) "🔇 $text" else text, now(), header.getBoolean("audio"))
        _ui.update { it.copy(more = it.more || header.getBoolean("more"), activeSay = id,
            messages = if (text.isEmpty() || it.messages.any { row -> row.id == id }) it.messages else (it.messages + line).recent()) }
    }, { more -> _ui.update { it.copy(more = more) } }, { speaking ->
        micGuard.playback(speaking, now())
        _ui.update { it.copy(playing = if (speaking && settings.value.switches.voice) it.activeSay else "") }
    }, { wire.send(it) }, ::notice, { micGuard.isolated = it })

    init {
        // 上次异常退出留下的临时媒体没有再保留的价值。
        app.cacheDir.listFiles()!!.filter { it.name.startsWith("voice-") || it.name.startsWith("say-") || it.name.startsWith("attachment-") }.forEach { it.delete() }
        expire()
        pending.read().forEach {
            val clean = it.withoutPicture()
            if (clean !== it) pending.save(clean)
            delivery(clean, false)
        }
        dropMic()
        scope.launch {
            combine(settings, ui) { settings, ui -> troubles(settings.switches, ui) }.distinctUntilChanged().collectLatest { now ->
                if (!broken.containsAll(now)) delay(PhoneConfig.BROKEN_SECONDS * 1000)
                if (now != broken) { broken = now; sendSwitches() }
            }
        }
        if (settings.value.server.isNotBlank()) wire.start()
        scope.launch {
            while (true) {
                delay(1000)
                presence()
            }
        }
        scope.launch { while (true) { delay((PhoneConfig.CLEAN_SECONDS * 1000).toLong()); expire() } }
    }

    private fun expire() {
        val before = now() - PhoneConfig.PENDING_SECONDS
        if (pending.expire(before) > 0) {
            _ui.update { it.copy(messages = it.messages.filter { line -> line.delivery == Delivery.Sent || line.at >= before }) }
            notice("有未送达的内容已过期，请重新发送。")
        }
    }
    private fun dropMic() {
        val ids = pending.read().filter { JSONObject(it.text).optString("from") == "mic" }.map { it.id }.toSet()
        ids.forEach(pending::remove)
        _ui.update { state -> state.copy(messages = state.messages.filterNot { it.id in ids }) }
    }

    private fun hello() = JSONObject().put("type", "hello").put("hush", true).put("token", settings.value.token)
        .put("device", preferences.device).put("name", settings.value.name).put("kind", "phone").put("now", now())
        .put("present", ui.value.present).put("face", ui.value.face).put("switches", wireSwitches()).put("broken", JSONArray(broken)).put("have", JSONArray(playback.have + pending.read().filter { it.id.startsWith("played:") }.map { it.id.removePrefix("played:") }))

    private fun wireSwitches() = settings.value.switches.let { it.copy(sound = it.sound && ui.value.soundGranted).json() }

    private fun sendSwitches() = wire.send(JSONObject().put("type", "switches").put("switches", wireSwitches()).put("broken", JSONArray(broken)))

    fun save(value: Settings) {
        val previous = settings.value
        val address = android.net.Uri.parse(value.server)
        require(address.scheme in listOf("ws", "wss") && !address.host.isNullOrBlank()) { "服务器地址要以 ws:// 或 wss:// 开头。" }
        require(value.token.isNotBlank() && value.name.isNotBlank()) { "请填写令牌和这台的名字。" }
        okhttp3.Request.Builder().url(value.server).build()
        val reconnect = value.server != previous.server || value.token != previous.token || value.name != previous.name
        if (value.server != previous.server || value.token != previous.token) {
            attachments.clear()
            deliveryEpoch++
            wire.stop()
            pending.clear()
            playback.clear()
            _ui.value = PhoneUi()
        }
        if (!reconnect) switch(value.switches)
        preferences.save(value)
        _settings.value = value
        if (reconnect) wire.start()
    }

    fun switch(value: Switches) {
        val previous = settings.value.switches
        val wasPrivate = previous.private
        if (value.private || !value.mic && settings.value.switches.mic) dropMic()
        _settings.update { it.copy(switches = value) }
        preferences.save(settings.value)
        if (value.private) {
            attachments.clear()
            deliveryEpoch++
            coordinateTalk(false)
            playback.clear()
            _ui.update { it.copy(picture = null, frames = FrameStatus(), mic = MicStatus(), soundRecording = false,
                soundSent = 0, more = false, playing = "", recording = false,
                recordingCancelled = true, typing = false, knocking = false, transcript = "") }
        }
        _ui.update { it.copy(playing = if (value.voice && micGuard.speaking) it.activeSay else "") }
        if (previous.voice && !value.voice) playback.mute()
        sendSwitches()
        presence()
        if (wasPrivate && !value.private) wire.resumePending()
    }

    fun enter() { _ui.update { it.copy(face = true) }; presence() }
    private var knockNumber = 0
    fun knock() {
        if (ui.value.knocking || !ui.value.connected || settings.value.switches.private) return
        val number = ++knockNumber
        wire.send(JSONObject().put("type", "knock").put("at", now()))
        _ui.update { it.copy(knocking = true) }
        scope.launch {
            delay(PhoneConfig.KNOCK_SECONDS * 1000)
            if (ui.value.knocking && number == knockNumber) {
                _ui.update { it.copy(knocking = false) }
                notice("还没收到回应")
            }
        }
    }

    fun exit(reset: Boolean = false) {
        if (reset && ui.value.face && !settings.value.home) switch(settings.value.switches.copy(mic = false, picture = false, voice = false, sound = false))
        if (ui.value.face) dropMic()
        attachments.interrupt()
        playback.clear()
        _ui.update { it.copy(face = false, knocking = false, typing = false, transcript = "", frames = FrameStatus(), mic = MicStatus(), recording = false, recordingCancelled = true, playing = "", more = false) }
        sensedAt = Double.NEGATIVE_INFINITY
        presence()
    }
    fun sensed() { sensedAt = now(); presence() }
    fun running(on: Boolean) { _ui.update { it.copy(running = on) }; if (!on) sensedAt = Double.NEGATIVE_INFINITY; presence() }
    fun soundRecording(on: Boolean) { _ui.update { it.copy(soundRecording = on) } }
    fun soundGranted(on: Boolean) {
        _ui.update { it.copy(soundGranted = on, soundRecording = false, soundSent = 0, soundError = "") }
        sendSwitches()
    }
    fun soundState(error: String) { if (ui.value.soundError != error) _ui.update { it.copy(soundError = error) } }
    private var talkCaption = ""
    private var captionSent: (() -> Unit)? = null
    fun withDraft(text: String, sent: () -> Unit) {
        talkCaption = text.trim()
        captionSent = sent
    }

    fun recording(on: Boolean, cancelled: Boolean = false) {
        if (on && (!ui.value.face || settings.value.switches.private)) return
        coordinateTalk(on)
        _ui.update { it.copy(recording = on, recordingCancelled = cancelled,
            mic = it.mic.copy(started = 0, elapsed = 0, levels = emptyList())) }
    }
    fun cancelRecording() = recording(false, cancelled = true)
    fun pauseVoice(on: Boolean) { playback.pause(on) }
    fun replay(id: String) {
        if (!ui.value.face || settings.value.switches.private || !settings.value.switches.voice) return
        if (playback.replay(id)) _ui.update { it.copy(activeSay = id) }
    }
    fun flipCamera() {
        _settings.update { it.copy(frontCamera = !it.frontCamera) }
        preferences.save(settings.value)
    }
    var retryCamera: () -> Unit = {}
    fun cameraState(state: CameraState, error: String, feed: CameraFeed?) {
        _ui.update { it.copy(cameraState = state, cameraError = error, feed = feed, frames = FrameStatus(), picture = null, point = null) }
    }
    fun frameSampled() {
        _ui.update { it.copy(frames = it.frames.copy(sampled = System.currentTimeMillis())) }
    }
    fun micState(alive: Boolean, error: String = "") {
        _ui.update { it.copy(micAlive = alive, micError = error,
            mic = if (alive) it.mic else it.mic.copy(levels = emptyList(), started = 0, elapsed = 0)) }
    }
    fun transcript(words: String) { _ui.update { it.copy(transcript = words) } }
    fun micLevel(level: Float, collecting: Boolean) {
        _ui.update { it.copy(mic = it.mic.sample(level, collecting, System.currentTimeMillis())) }
    }
    fun recorded(slice: AudioSlice) {
        _ui.update { it.copy(mic = it.mic.copy(recorded = (slice.end * 1000).toLong())) }
    }
    fun updateAvailable(on: Boolean) { _ui.update { it.copy(updateAvailable = on) } }
    fun preview(bitmap: Bitmap?) { _ui.update { it.copy(picture = bitmap) } }
    fun notice(text: String) {
        scope.launch {
            _ui.update { it.copy(notice = text) }
            delay((PhoneConfig.NOTICE_SECONDS * 1000).toLong())
            _ui.update { if (it.notice == text) it.copy(notice = "") else it }
        }
    }

    private var sentFace = false
    private fun presence() {
        val present = !settings.value.switches.private && (ui.value.face || settings.value.home &&
            ui.value.running && now() - sensedAt < PhoneConfig.PRESENCE_HOLD)
        if (present != ui.value.present || sentFace != ui.value.face) {
            sentFace = ui.value.face
            if (!present) playback.clear()
            _ui.update { it.copy(present = present) }
            wire.send(JSONObject().put("type", "here").put("present", present).put("face", sentFace))
        }
    }

    fun attachmentSent(id: String, caption: String, info: AttachmentInfo) {
        val message = ChatMessage(id, "他", caption, now(), attachment = info)
        _ui.update { it.copy(messages = (it.messages + message).recent()) }
    }

    // 松手后录音归主动消息所有。服务退出、她离开或临时开隐私都不能让它消失。
    fun talk(slice: AudioSlice) {
        recorded(slice)
        val caption = talkCaption
        val sent = captionSent
        captionSent = null
        talkCaption = ""
        val epoch = deliveryEpoch
        val target = settings.value
        val lens = ui.value.feed
        val id = UUID.randomUUID().toString()
        val header = JSONObject().put("type", "audio").put("from", "talk").put("id", id).put("caption", caption)
            .put("start", slice.start).put("end", slice.end).put("picture", false)
        val draft = Packet(id, now(), header.toString())
        _ui.update { it.copy(messages = it.messages + ChatMessage(id, "他", caption.ifBlank { "语音消息" }, draft.at,
            audio = true, manual = true, hearing = true, delivery = Delivery.Pending)) }
        scope.launch {
            val photo = async { if (ui.value.watching) capturePicture(true) else null }
            val bytes = try { opus(app, slice.pcm) }
            catch (failure: java.io.IOException) { null }
            catch (failure: android.media.MediaCodec.CodecException) { null }
            if (target.server != settings.value.server || target.token != settings.value.token) return@launch
            if (bytes == null) {
                photo.cancel()
                _ui.update { it.copy(messages = it.messages.filterNot { row -> row.id == id }) }
                notice("录音编码失败，请再说一次")
                return@launch
            }
            pending.save(draft.copy(media = listOf(bytes)))
            sent?.invoke()
            val picture = photo.await().takeIf { lens === ui.value.feed && epoch == deliveryEpoch }
            if (!pending.contains(id) || settings.value.switches.private) return@launch
            wire.send(header.put("picture", picture != null), listOfNotNull(bytes, picture))
        }
    }

    fun text(words: String) {
        if (words.isBlank() || settings.value.switches.private) return
        val epoch = deliveryEpoch
        val message = JSONObject().put("type", "text").put("id", UUID.randomUUID().toString()).put("at", now()).put("text", words.trim())
        val queued = Packet(message.getString("id"), now(), message.toString())
        pending.save(queued)
        delivery(queued, ui.value.connected)
        scope.launch {
            val picture = if (ui.value.watching) capturePicture(true) else null
            if (epoch != deliveryEpoch || !pending.contains(queued.id)) return@launch
            message.put("picture", picture != null)
            wire.send(message, listOfNotNull(picture))
        }
    }

    private fun delivery(packet: Packet, sent: Boolean) {
        val header = JSONObject(packet.text)
        val type = header.getString("type")
        val voice = type == "audio" && header.getString("from") in listOf("talk", "mic")
        if (type == "audio" && !voice && sent) _ui.update { it.copy(soundSent = System.currentTimeMillis()) }
        val picture = type == "picture" && header.optString("stage") in listOf("", "main", "full") || header.optBoolean("picture")
        if (picture || voice) {
            val at = System.currentTimeMillis()
            _ui.update { state -> state.copy(
                frames = if (picture && state.feed != null) state.frames.copy(
                    sent = if (sent) at else state.frames.sent, failed = !sent) else state.frames,
                mic = if (voice && sent) state.mic.copy(sent = at) else state.mic)
            }
        }
        if (type != "text" && !voice) return
        if (header.optString("from") == "mic" && header.getDouble("end") - header.getDouble("start") < PhoneConfig.AUDIO_PAD) return  // 收尾的静音不占气泡
        if (ui.value.messages.any { packet.id in it.joined }) return
        val line = ChatMessage(packet.id, "他", if (type == "text") header.getString("text") else "语音消息",
            packet.at, audio = type == "audio", delivery = if (sent) Delivery.Pending else Delivery.Failed, hearing = type == "audio",
            manual = header.optString("from") == "talk", utterance = header.optString("utterance"))
        _ui.update { state -> state.copy(messages = if (state.messages.any { it.id == packet.id })
            state.messages.map { if (it.id == packet.id) it.copy(delivery = line.delivery) else it } else state.messages + line) }
    }

    fun retry(id: String) {
        if (settings.value.switches.private) return
        pending.read().firstOrNull { it.id == id }?.withoutPicture()?.let { wire.send(JSONObject(it.text), it.media) }
    }

    fun history(reset: Boolean = false) {
        if (!ui.value.connected || ui.value.historyLoading) return
        if (reset) { historyBefore = now(); _ui.update { it.copy(history = emptyList(), historyEnd = false) } }
        if (!ui.value.historyEnd) {
            _ui.update { it.copy(historyLoading = true) }
            wire.send(JSONObject().put("type", "history").put("before", historyBefore))
        }
    }

    private fun receive(message: JSONObject, audio: ByteArray) {
        when (message.getString("type")) {
            "state" -> {
                val cadence = message.getJSONObject("cadence")
                val asks = message.getJSONArray("asks")
                fun links(name: String): List<LinkItem> = message.getJSONArray(name).let { rows ->
                    List(rows.length()) { rows.getJSONObject(it).let { row ->
                        LinkItem(row.getString("title"), row.getString("detail"), row.getString("url"))
                    } }
                }
                val state = HerState(message.getBoolean("here"), message.getBoolean("watching"), message.getBoolean("listening"),
                    Cadence(cadence.getDouble("look"), cadence.getDouble("every"), cadence.getDouble("listen"),
                        cadence.getDouble("min_gap"), cadence.getDouble("max_gap"), cadence.getDouble("wait")),
                    message.getString("where"), message.getBoolean("asleep"), message.getString("doing"),
                    message.getString("feeling"), message.getDouble("spent"), List(asks.length()) { asks.getString(it) },
                    message.getBoolean("online"), links("fun"), links("works"),
                    message.getString("scene"), message.getJSONObject("levels").let {
                        Levels(it.getInt("stamina"), it.getInt("energy"), it.getInt("clutter"))
                    }, attachmentChunk = message.optInt("attachment_chunk").coerceIn(0, PhoneConfig.MEDIA_BYTES),
                    attachmentLimit = message.optLong("attachment_limit"),
                    errorAt = (message.optDouble("error_at", 0.0) * 1000).toLong(), errorDetail = message.optString("error_detail"),
                    since = message.optLong("since"), wantsView = message.optBoolean("see"), wantsSound = message.optBoolean("hear"))
                if (ui.value.her.listening && (!state.here || !state.listening)) dropMic()
                _ui.update { it.copy(her = state, typing = it.typing && state.online && !state.asleep, point = it.point.takeIf { state.watching }, lastState = if (state.online) System.currentTimeMillis() else it.lastState, knocking = it.knocking && (!state.here || state.asleep)) }
            }
            "attachment_status" -> attachments.answer(message)
            "typing" -> if (ui.value.face && !settings.value.switches.private) _ui.update { it.copy(typing = true) }
            "hush" -> { playback.hush(message.getString("keep")); _ui.update { it.copy(typing = false, more = false) } }
            "typing_stop" -> _ui.update { it.copy(typing = false) }
            "knocked" -> {
                _ui.update { it.copy(knocking = false) }
                when (message.optString("result")) {
                    "stayed" -> notice("她还在忙")
                    "rejected" -> notice("没敲成")
                    "asleep" -> notice("没醒")
                    "said" -> if (!ui.value.her.here) notice("她回话了")
                }
            }
            "say" -> if (ui.value.present && !settings.value.switches.private) {
                _ui.update { it.copy(typing = false, knocking = false) }
                playback.accept(message, audio)
            }
            "ack" -> _ui.update { state -> state.copy(messages = state.messages.map {
                if (it.id == message.getString("id")) it.copy(delivery = Delivery.Sent) else it
            }.recent()) }
            "pick" -> if (ui.value.watching && ui.value.feed?.turn == message.getInt("view")) pickPicture(message)
            "look" -> if (ui.value.watching) scope.launch {
                val feed = ui.value.feed
                val picture = capturePicture(true)
                if (ui.value.watching && feed === ui.value.feed) {
                    if (picture != null) wire.send(JSONObject().put("type", "picture").put("at", now())
                        .put("request", message.getString("request")), listOf(picture))
                    else wire.send(JSONObject().put("type", "missed").put("request", message.getString("request")))
                }
            }
            "frame_seen" -> if (ui.value.feed?.turn == message.getInt("view") && ui.value.watching) {
                seenPicture()
                _ui.update { state -> state.copy(frames = state.frames.copy(seen = System.currentTimeMillis())) }
            }
            "heard" -> _ui.update { state ->
                val id = message.getString("id")
                val text = message.getString("text")
                val current = state.messages.firstOrNull { it.id == id }
                val previous = if (message.optBoolean("join") && current != null && current.utterance.isNotEmpty())
                    state.messages.takeWhile { it.id != id }.lastOrNull { it.utterance == current.utterance && !it.hearing }
                else null
                state.copy(mic = state.mic.copy(heard = System.currentTimeMillis()), messages = state.messages.mapNotNull { line ->
                    if (line === previous) line.copy(text = line.text + text, joined = line.joined + id)
                    else if (line.id != id) line
                    else if (previous != null) null
                    else if (text.isEmpty() && line.manual) line.copy(text = "没听清，请再说一次", hearing = false, audio = false, delivery = Delivery.Sent)
                    else if (text.isEmpty()) null
                    else line.copy(text = text, hearing = false, delivery = Delivery.Sent)
                }.recent())
            }
            "note" -> notice(message.getString("text"))
            "history" -> {
                val items = message.getJSONArray("items")
                val page = List(items.length()) { items.getJSONObject(it).let { row -> ChatLine(row.getString("who"), row.getString("text"), row.getDouble("at"), row.optString("from")) } }
                if (page.isNotEmpty()) historyBefore = page.first().at
                _ui.update { it.copy(history = page + it.history, historyEnd = page.isEmpty(), historyLoading = false) }
            }
            "point" -> if (ui.value.watching && ui.value.feed?.turn == message.optInt("view", -1)) {
                val point = Point(message.getDouble("x").toFloat(), message.getDouble("y").toFloat(),
                    message.getDouble("w").toFloat(), message.getDouble("h").toFloat())
                _ui.update { it.copy(point = point) }
                scope.launch { delay((PhoneConfig.POINT_SECONDS * 1000).toLong()); _ui.update { if (it.point === point) it.copy(point = null) else it } }
            }
        }
    }

    fun now() = System.currentTimeMillis() / 1000.0
}

fun List<ChatMessage>.recent(): List<ChatMessage> {
    val keep = filter { it.delivery == Delivery.Sent }.takeLast(PhoneConfig.CHAT_KEEP).map { it.id }.toSet()
    return filter { it.delivery != Delivery.Sent || it.id in keep }
}

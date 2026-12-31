package moe.dfy.phone

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONException
import org.json.JSONObject
import java.util.concurrent.TimeUnit

class Connection(
    private val scope: CoroutineScope,
    private val settings: () -> Settings,
    private val hello: () -> JSONObject,
    private val store: PendingStore,
    private val ui: () -> PhoneUi,
    private val receive: (JSONObject, ByteArray) -> Unit,
    private val delivery: (Packet, Boolean) -> Unit,
    private val status: (Boolean, String) -> Unit,
) {
    val http = OkHttpClient.Builder().pingInterval(20, TimeUnit.SECONDS).build()
    private var socket: WebSocket? = null
    private var reconnect: Job? = null
    private var active = false
    private val retry = RetryDelay()
    private val outbox = Outbox(store::read, store::save, store::remove, ::sendPacket)

    @Synchronized fun start() {
        stop()
        active = true
        retry.reset()
        connect()
    }

    @Synchronized fun stop() {
        active = false
        reconnect?.cancel()
        socket?.cancel()
        socket = null
        outbox.disconnected()
    }

    private fun connect() {
        val request = Request.Builder().url(settings().server).build()
        socket = http.newWebSocket(request, object : WebSocketListener() {
            private var ready = false
            private var audioHeader: JSONObject? = null

            override fun onOpen(webSocket: WebSocket, response: Response) {
                scope.launch {
                    if (webSocket !== socket) return@launch
                    webSocket.send(hello().toString())
                }
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                scope.launch {
                    if (webSocket !== socket) return@launch
                    try {
                        if (audioHeader != null) throw JSONException("缺少声音帧")
                        val message = JSONObject(text)
                        when (message.getString("type")) {
                            "state" -> {
                                receive(message, byteArrayOf())
                                status(true, "")
                                if (!ready) { ready = true; retry.reset(); resend(webSocket) }
                            }
                            "ack" -> { outbox.ack(message.getString("id")); receive(message, byteArrayOf()) }
                            "say" -> if (message.getBoolean("audio")) audioHeader = message else receive(message, byteArrayOf())
                            else -> receive(message, byteArrayOf())
                        }
                    } catch (error: JSONException) {
                        status(false, "服务器发来的内容不完整。")
                        webSocket.close(1002, "invalid message")
                    }
                }
            }

            override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                scope.launch {
                    if (webSocket !== socket) return@launch
                    val header = audioHeader
                    if (header == null || bytes.size > PhoneConfig.MEDIA_BYTES) {
                        status(false, "服务器发来的声音不完整。")
                        webSocket.close(1002, "invalid audio")
                    } else {
                        audioHeader = null
                        receive(header, bytes.toByteArray())
                    }
                }
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) = lost(webSocket, code)
            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(code, reason)
                lost(webSocket, code)
            }
            override fun onFailure(webSocket: WebSocket, error: Throwable, response: Response?) = lost(webSocket, 0)
        })
    }

    private fun lost(webSocket: WebSocket, code: Int) {
        scope.launch {
            if (webSocket !== socket) return@launch
            socket = null
            outbox.disconnected()
            status(false, if (code == 1008) "连接被拒绝，请检查令牌。" else "连接断了，正在重新连接。")
            if (active && code != 1008) reconnect = scope.launch {
                delay(retry.next() * 1000)
                connect()
            }
        }
    }

    // 发出去一些再接着发，一口气全塞进去会撑断连接。
    fun resumePending() {
        val activeSocket = socket ?: return
        if (ui().connected) scope.launch { resend(activeSocket) }
    }

    private suspend fun resend(ws: WebSocket) {
        for (packet in outbox.connected()) {
            while (ws === socket && ws.queueSize() > PhoneConfig.MEDIA_BYTES / 2) delay(100)
            if (ws !== socket) return
            if (!store.contains(packet.id)) continue
            val allowed = packet.withoutPicture().allowed(settings().switches, ui()) ?: continue
            if (!sendPacket(allowed)) { delivery(allowed, false); return }
        }
    }

    // 锁住整组帧，图和声音不能插进另一条消息中间。
    fun sendAttachment(header: JSONObject, bytes: ByteArray): Boolean {
        if (!ui().canUpload || settings().switches.private) return false
        return sendPacket(Packet("", 0.0, header.toString(), listOf(bytes)))
    }

    @Synchronized private fun sendPacket(allowed: Packet): Boolean {
        val turn = ui().feed?.turn
        val ws = socket ?: return false
        val header = JSONObject(allowed.text)
        val text = if (header.getString("type") == "picture" || header.optBoolean("picture"))
            header.put("view", turn).toString() else allowed.text
        if (!ws.send(text)) { ws.cancel(); return false }
        for (bytes in allowed.media) if (!ws.send(bytes.toByteString())) { ws.cancel(); return false }
        delivery(allowed, true)
        return true
    }

    fun send(message: JSONObject, media: List<ByteArray> = emptyList()): Boolean {
        val packet = Packet(message.optString("id"), System.currentTimeMillis() / 1000.0, message.toString(), media)
            .allowed(settings().switches, ui()) ?: return false
        val sent = outbox.offer(packet)
        if (!sent) delivery(packet, false)
        return sent
    }
}

// 按住说话和打字一样是主动消息，附带的相机画面仍按实时观看状态过滤。
fun Packet.allowed(switches: Switches, ui: PhoneUi): Packet? {
    val header = JSONObject(text)
    val type = header.getString("type")
    if (switches.private && type in listOf("text", "audio", "picture", "played")) return null
    if (type == "audio") {
        when (header.getString("from")) {
            "talk" -> Unit
            "mic" -> if (!ui.listening || !switches.mic) return null
            "sound" -> if (!ui.listening || !switches.sound || !ui.soundGranted) return null
            else -> return null
        }
    }
    val picture = switches.picture && ui.watching && ui.feed != null
    if (type == "picture" && !picture) return null
    if (header.optBoolean("picture") && !picture) {
        header.put("picture", false)
        return copy(text = header.toString(), media = if (type == "audio") media.take(1) else emptyList())
    }
    return this
}

// 相机图只属于首发，此后哪怕镜头仍开着也不能重新附上。
fun Packet.withoutPicture(): Packet {
    val header = JSONObject(text)
    if (!header.optBoolean("picture")) return this
    header.remove("view")
    header.put("picture", false)
    return copy(text = header.toString(), media = if (header.getString("type") == "audio") media.take(1) else emptyList())
}

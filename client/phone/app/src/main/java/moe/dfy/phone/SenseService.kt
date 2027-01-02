package moe.dfy.phone

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChangedBy
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import android.graphics.Bitmap
import java.io.IOException
import java.util.UUID

// 「手机端」「他在不在」「眼睛和耳朵」：服务持有采集器，熄屏不依赖 Activity。
class SenseService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private lateinit var model: PhoneModel
    private lateinit var camera: Camera
    private lateinit var mic: AudioInput
    private lateinit var sound: AudioInput
    private lateinit var wake: PowerManager.WakeLock
    private var projection: MediaProjection? = null
    private val diff = FrameChange()
    private val micSegments = Segmenter(resumed = { utterance, at ->
        model.wire.send(JSONObject().put("type", "speaking").put("utterance", utterance).put("at", at))
    }) { deliver("mic", it) }
    private val heldTalk = mutableListOf<AudioSlice>()
    private val talkSegments = Segmenter { heldTalk.add(it) }
    private val soundSegments = Segmenter { deliver("sound", it) }
    private lateinit var dictation: Dictation
    private var wasTalking = false
    private var wasWatching = false
    private var lens = -1
    private var soundWindow = false
    private var excluded = emptySet<String>()
    private var epoch = 0
    private var wasListening = false
    private var activeMic = false
    private var lastLevel = Double.NEGATIVE_INFINITY
    private var address = ""
    private data class AudioWork(val from: String, val slice: AudioSlice, val image: kotlinx.coroutines.Deferred<ByteArray?>, val epoch: Int, val lens: CameraFeed?)
    private val audio = Channel<AudioWork>(Channel.UNLIMITED)

    override fun onCreate() {
        super.onCreate()
        model = (application as PhoneApp).model
        fun current(feed: CameraFeed, atEpoch: Int): Boolean {
            val switches = model.settings.value.switches
            val ui = model.ui.value
            return atEpoch == epoch && camera.current(feed) && ui.feed === feed && ui.running && switches.picture && !switches.private
        }
        var pending: Bitmap? = null
        val cells = ArrayDeque<Pair<Double, ByteArray>>()
        var viewEpoch = 0
        fun flush(at: Double) {
            while (cells.isNotEmpty() && cells.first().first < at) {
                val (whenTaken, bytes) = cells.removeFirst()
                model.wire.send(JSONObject().put("type", "picture").put("at", whenTaken).put("stage", "cell"), listOf(bytes))
            }
        }
        suspend fun sendFrame(feed: CameraFeed, bitmap: Bitmap, stage: String, at: Double) {
            val generation = viewEpoch
            val bytes = withContext(Dispatchers.Default) { webp(bitmap, stage) }
            if (generation != viewEpoch || !current(feed, epoch) || !model.ui.value.watching) return
            if (stage == "cell") {
                cells.addLast(at to bytes)
                if (cells.size > PhoneConfig.CELL_COUNT) cells.removeFirst()
                return
            }
            if (stage == "main" || stage == "full") flush(at)
            if (!model.wire.send(JSONObject().put("type", "picture").put("stage", stage).put("at", at), listOf(bytes))) {
                diff.reset()
                pending = null
            }
        }
        model.seenPicture = { diff.waiting = false }
        model.pickPicture = pick@{ message ->
            val feed = model.ui.value.feed ?: return@pick
            val action = message.getString("action")
            val at = message.getDouble("at")
            if (action == "defer") {
                diff.defer(at, message.getDouble("previous"))
                return@pick
            }
            if (!diff.picked(action, at)) return@pick
            val bitmap = pending ?: return@pick
            pending = null
            if (action == "full" || action == "write") scope.launch { sendFrame(feed, bitmap, action, at) }
        }
        camera = Camera(this, { feed, bitmap, use ->
            scope.launch {
                val atEpoch = epoch
                if (!current(feed, atEpoch)) return@launch
                val now = model.now()
                if (use.preview && model.settings.value.powerSaving && model.ui.value.face) model.preview(bitmap)
                if (use.probe && withContext(Dispatchers.Default) { hasFace(bitmap) } &&
                    current(feed, atEpoch) && model.settings.value.home) model.sensed()
                fun watching() = current(feed, atEpoch) && model.ui.value.watching
                if (!use.look || !watching()) return@launch
                model.frameSampled()
                val generation = viewEpoch
                val gray = withContext(Dispatchers.Default) { gray(bitmap) }
                if (!watching() || generation != viewEpoch) return@launch
                val stage = diff.choose(gray, now, model.ui.value.her.cadence)
                if (stage == "probe") pending = bitmap
                if (stage == "main") pending = null
                if (stage.isNotEmpty()) sendFrame(feed, bitmap, stage, now)
            }
        }, { state, error, feed ->
            scope.launch { if (feed == null || camera.current(feed)) model.cameraState(state, error, feed) }
        })
        model.capturePicture = capture@{ directed ->
            val feed = model.ui.value.feed ?: return@capture null
            val atEpoch = epoch
            if (!current(feed, atEpoch) || !model.ui.value.watching) return@capture null
            val generation = viewEpoch
            val bitmap = camera.snapshot() ?: return@capture null
            if (!current(feed, atEpoch) || !model.ui.value.watching) return@capture null
            model.frameSampled()
            val (thumbnail, bytes) = withContext(Dispatchers.Default) { (if (directed) gray(bitmap) else null) to webp(bitmap) }
            if (generation != viewEpoch || !current(feed, atEpoch) || !model.ui.value.watching) return@capture null
            val now = model.now()
            if (thumbnail != null) {
                diff.main(thumbnail, now)
                pending = null
            }
            flush(now)
            bytes
        }
        model.retryCamera = {
            camera.stop()
            camera.start(model.settings.value.frontCamera)
        }
        dictation = Dictation(this, scope, model::transcript)
        model.coordinateTalk = { on ->
            if (on) dictation.start() else dictation.stop()
            micSegments.discard()
            model.pauseVoice(on)
        }
        mic = AudioInput(scope, { text -> scope.launch { model.micState(false, text) } }, { alive ->
            scope.launch {
                if (!alive) micSegments.discard()
                if (alive != model.ui.value.micAlive) model.micState(alive, if (alive) "" else model.ui.value.micError)
            }
        }) { frame, at ->
            withContext(Dispatchers.Main) {
                val ui = model.ui.value
                val settings = model.settings.value
                if (settings.switches.private) return@withContext
                if (!ui.recording && model.micGuard.blocked(at)) {
                    // 只用静音推进已有语句，不能把回声留在预录、长按或在场探测里。
                    if (settings.switches.mic && ui.listening) {
                        frame.fill(0)
                        micSegments.feed(frame, at, false)
                    }
                    model.micLevel(0f, false)
                    return@withContext
                }
                if (settings.home && Segmenter.voiceLike(frame)) model.sensed()
                if (ui.recording) { talkSegments.feed(frame, at, true); dictation.write(frame) }  // 按着就不断句
                else if (settings.switches.mic && ui.listening) micSegments.feed(frame, at)
                else micSegments.discard()
                if (at - lastLevel >= PhoneConfig.LEVEL_SECONDS) {
                    lastLevel = at
                    model.micLevel((Segmenter.level(frame) / PhoneConfig.AUDIO_LEVEL_FULL).toFloat().coerceIn(0f, 1f),
                        ui.recording || micSegments.collecting)
                }
            }
        }
        sound = AudioInput(scope, { text -> model.notice(text); model.soundState(text) }, { alive -> if (alive) model.soundState("") }) { frame, at ->
            withContext(Dispatchers.Main) {
                val ui = model.ui.value
                val cadence = ui.her.cadence
                val listen = ui.listening && model.settings.value.switches.sound &&
                    !model.settings.value.switches.private && (cadence.every == 0.0 || at % cadence.every < cadence.listen)
                if (listen) soundSegments.feed(frame, at)
                else if (soundWindow) {
                    if (ui.listening && model.settings.value.switches.sound) soundSegments.flush()
                    else soundSegments.discard()
                }
                soundWindow = listen
                if (soundSegments.collecting != ui.soundRecording) model.soundRecording(soundSegments.collecting)
            }
        }
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel("presence", "在这里", NotificationManager.IMPORTANCE_LOW))
        wake = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "dfy:presence")
        scope.launch {
            // 波形和回执只刷新显示，不能每跳一下就重新查权限和内录应用名单。
            combine(model.settings, model.ui) { settings, ui -> settings to ui }
                .distinctUntilChangedBy { (settings, ui) ->
                    listOf(settings, ui.running, ui.face, ui.present, ui.recording, ui.recordingCancelled,
                        ui.watching, ui.feed?.turn, ui.listening, ui.her.cadence.look, ui.soundGranted)
                }.collect { (settings, ui) ->
                if (ui.running && !settings.home && !ui.face) { stopSelf(); return@collect }  // 退出面对面就全放掉
                val target = settings.server + "\n" + settings.token
                if (target != address) { address = target; epoch++; micSegments.discard(); talkSegments.discard(); heldTalk.clear() }
                if (wasListening && !ui.listening || activeMic && (!settings.switches.mic || settings.switches.private)) epoch++
                activeMic = settings.switches.mic && !settings.switches.private
                wasListening = ui.listening
                if (!ui.listening || !settings.switches.mic || settings.switches.private) micSegments.discard()
                if (wasTalking && !ui.recording) {
                    if (settings.switches.private || ui.recordingCancelled) talkSegments.discard()
                    else {
                        talkSegments.flush(manual = true)
                        if (heldTalk.isEmpty()) model.notice("没录到声音，请再按一次")
                        else {
                            // 按一次就是一条，整段只编码、听写和确认一次。
                            val pcm = ShortArray(heldTalk.sumOf { it.pcm.size })
                            var offset = 0
                            heldTalk.forEach { it.pcm.copyInto(pcm, offset); offset += it.pcm.size }
                            model.talk(AudioSlice(pcm, heldTalk.first().start, heldTalk.last().end))
                        }
                    }
                    dictation.stop()
                    heldTalk.clear()
                }
                wasTalking = ui.recording
                if (ui.watching != wasWatching || lens != (ui.feed?.turn ?: -1)) {
                    viewEpoch++
                    diff.reset()
                    pending = null
                    cells.clear()
                }
                lens = ui.feed?.turn ?: -1
                wasWatching = ui.watching
                val enabled = ui.running && !settings.switches.private
                val probe = enabled && settings.home
                val slow = settings.powerSaving && ui.face
                camera.plan = CameraPlan(ui.her.cadence.look.takeIf { ui.watching }, probe, slow)
                if (enabled && settings.switches.picture && (probe || ui.face) && granted(Manifest.permission.CAMERA))
                    camera.start(settings.frontCamera)
                else camera.stop()
                if (!slow && ui.picture != null) model.preview(null)
                if (enabled && granted(Manifest.permission.RECORD_AUDIO) &&
                    (wasTalking || settings.switches.mic && (probe || ui.listening))) mic.start()
                else { micSegments.discard(); mic.stop() }
                val capture = projection
                if (enabled && settings.switches.sound && ui.listening && capture != null) {
                    val uids = settings.excluded.mapNotNull { name ->
                        try { packageManager.getApplicationInfo(name, 0).uid }
                        catch (failure: PackageManager.NameNotFoundException) { null }
                    }
                    if (settings.excluded != excluded) { excluded = settings.excluded; sound.stop() }
                    sound.start(capture, uids)
                } else {
                    soundSegments.discard(); sound.stop(); soundWindow = false
                    if (ui.soundRecording) model.soundRecording(false)
                    if (capture != null && (!settings.switches.sound || settings.switches.private)) {
                        projection = null; capture.stop(); model.soundGranted(false)
                    }
                }
            }
        }
        scope.launch {
            for (work in audio) {
                try {
                    if (!canDeliver(work)) continue
                    val bytes = opus(this@SenseService, work.slice.pcm)
                    val image = work.image.await().takeIf { model.settings.value.switches.picture && model.ui.value.watching && model.ui.value.feed === work.lens }
                    if (!canDeliver(work)) continue
                    val message = JSONObject().put("type", "audio").put("from", work.from)
                        .put("start", work.slice.start).put("end", work.slice.end).put("picture", image != null)
                    if (work.from == "mic") {
                        message.put("utterance", work.slice.utterance)
                        if (work.slice.more) message.put("more", true)
                        if (work.slice.paused) message.put("paused", true)
                    }
                    if (work.from != "sound") message.put("id", UUID.randomUUID().toString())
                    val media = buildList { add(bytes); image?.let { add(it) } }
                    model.wire.send(message, media)
                } catch (failure: IOException) { model.notice("这段录音没能保存或编码，请再说一次。") }
                catch (failure: android.media.MediaCodec.CodecException) { model.notice("这台手机没能把声音编码成 Opus。") }
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == "stop") { model.exit(reset = true); stopSelf(); return START_NOT_STICKY }
        val grant = intent?.getParcelableExtra<Intent>("projection")
        var types = if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE else 0
        if (granted(Manifest.permission.CAMERA)) types = types or ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA
        if (granted(Manifest.permission.RECORD_AUDIO)) types = types or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
        if (grant != null || projection != null) types = types or ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        val stop = PendingIntent.getService(this, 1, Intent(this, SenseService::class.java).setAction("stop"), PendingIntent.FLAG_IMMUTABLE)
        startForeground(1, Notification.Builder(this, "presence").setSmallIcon(R.drawable.paw)
            .setContentTitle("dfy").setContentText("和她面对面")
            .setContentIntent(open).setOngoing(true).addAction(Notification.Action.Builder(null, "结束", stop).build()).build(), types)
        if (!wake.isHeld) wake.acquire()
        if (grant != null) {
            projection?.stop()
            val captured = getSystemService(MediaProjectionManager::class.java).getMediaProjection(android.app.Activity.RESULT_OK, grant)
            if (captured == null) {
                model.notice("录屏授权已失效，请重新开启。")
                stopSelf()
                return START_NOT_STICKY
            }
            projection = captured
            captured.registerCallback(object : MediaProjection.Callback() {
                override fun onStop() {
                    if (projection === captured) { projection = null; model.soundGranted(false) }
                }
            }, Handler(Looper.getMainLooper()))
            model.soundGranted(true)
        }
        model.running(true)
        return START_NOT_STICKY
    }

    private fun canDeliver(work: AudioWork) = work.epoch == epoch && model.ui.value.listening &&
        with(model.settings.value.switches) { !private && if (work.from == "mic") mic else sound }

    private fun deliver(from: String, slice: AudioSlice) {
        if (from != "sound") model.recorded(slice)
        val picture = kotlinx.coroutines.CompletableDeferred<ByteArray?>()
        scope.launch {
            picture.complete(if (from != "sound" && !slice.closing) model.capturePicture(false) else null)
        }
        audio.trySend(AudioWork(from, slice, picture, epoch, model.ui.value.feed))
    }
    private fun granted(permission: String) = checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED
    override fun onBind(intent: Intent): IBinder? = null
    override fun onDestroy() {
        model.exit()
        model.running(false)
        model.soundGranted(false)
        model.seenPicture = {}
        model.pickPicture = {}
        model.capturePicture = { null }
        model.coordinateTalk = {}
        model.micState(false)
        projection?.stop()
        dictation.stop()
        model.retryCamera = {}
        camera.close()
        scope.cancel()
        if (wake.isHeld) wake.release()
        super.onDestroy()
    }
}

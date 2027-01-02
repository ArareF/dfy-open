package moe.dfy.phone

import kotlin.math.abs
import kotlin.math.sqrt
import java.util.UUID

// 「变化大不大」「有没有声音」：只算本机信号，不判断内容重不重要。
class FrameChange {
    private var base = IntArray(0)
    private var shown: Double? = null
    private var pending: Pair<Double, IntArray>? = null
    var waiting = false
    private var owed = false

    fun main(gray: IntArray, at: Double) {
        base = gray
        shown = at
        pending = null
        owed = false
    }

    // 只比较 64×36 灰度均差，重要性由她上次看到的图和新图一起判。
    fun choose(gray: IntArray, now: Double, cadence: Cadence): String {
        val last = shown
        if (last == null || ((!waiting || now - last >= cadence.waitSeconds) &&
                now - last >= (if (owed) cadence.minGap else cadence.maxGap))) {
            main(gray, now)
            waiting = true
            return "main"
        }
        if (pending?.let { now - it.first >= cadence.waitSeconds } == true) {
            pending = null
            base = IntArray(0)
        }
        if (base.isNotEmpty() && gray.indices.sumOf { abs(gray[it] - base[it]) } <
            PhoneConfig.DIFF_FRACTION * 255 * gray.size) return ""
        if (owed) base = gray
        if (owed || pending != null) return "cell"
        pending = now to gray
        return "probe"
    }

    fun defer(at: Double, previous: Double) {
        if (shown?.let { abs(it - at) < 0.00001 } == true) {
            shown = previous
            waiting = false
            owed = true
        }
    }

    fun picked(action: String, at: Double): Boolean {
        val (time, gray) = pending ?: return false
        if (abs(time - at) >= 0.00001) return false
        if (action != "retry") base = gray
        pending = null
        when (action) {
            "full" -> { shown = at; owed = false; waiting = true }
            "owed" -> owed = true
        }
        return true
    }

    fun reset() { base = IntArray(0); shown = null; pending = null; owed = false; waiting = false }
}


data class AudioSlice(
    val pcm: ShortArray, val start: Double, val end: Double, val more: Boolean = false,
    val paused: Boolean = false, val closing: Boolean = false, val utterance: String = "",
)

// 系统消回声开启不代表声音已消干净。按录音帧的开始时间挡住外放、重播和尾音。
class MicGuard {
    var isolated = false
    var speaking = false
        private set
    private var until = 0.0

    fun playback(on: Boolean, now: Double) {
        if (speaking && !on && !isolated) until = now + PhoneConfig.AUDIO_TAIL
        speaking = on
    }

    fun blocked(at: Double) = (speaking && !isolated) || at < until
}

class Segmenter(
    private val resumed: ((String, Double) -> Unit)? = null,
    private val emit: (AudioSlice) -> Unit,
) {
    private val samples = ShortArray((PhoneConfig.SAMPLE_RATE * PhoneConfig.AUDIO_MAX).toInt())
    private var count = 0
    private var quiet = 0
    private var start = 0.0
    private var voiced = 0
    private var continued = false
    private var paused = false
    private var end = 0.0
    private var utterance = ""
    private val before = ArrayDeque<Short>()
    val collecting get() = count > 0

    fun feed(frame: ShortArray, at: Double, active: Boolean = audible(frame)) {
        end = at + frame.size.toDouble() / PhoneConfig.SAMPLE_RATE
        if (paused && active) {
            paused = false
            resumed?.invoke(utterance, at)
        }
        if (count == 0 && !active && (!continued || paused)) {
            frame.forEach { before.addLast(it) }
            while (before.size > PhoneConfig.AUDIO_PAD * PhoneConfig.SAMPLE_RATE) before.removeFirst()
            if (paused) {
                quiet += frame.size
                if (quiet >= PhoneConfig.AUDIO_SILENCE * PhoneConfig.SAMPLE_RATE) flush()
            }
            return
        }
        if (count == 0) {
            start = at - before.size.toDouble() / PhoneConfig.SAMPLE_RATE
            before.forEach { samples[count++] = it }
            before.clear()
        }
        var offset = 0
        while (offset < frame.size) {
            val size = minOf(frame.size - offset, samples.size - count)
            frame.copyInto(samples, count, offset, offset + size)
            count += size
            offset += size
            if (active) voiced += size
            quiet = if (active) 0 else quiet + size
            if (quiet >= PhoneConfig.AUDIO_SILENCE * PhoneConfig.SAMPLE_RATE) flush()
            else if (resumed != null && quiet >= PhoneConfig.AUDIO_PAUSE * PhoneConfig.SAMPLE_RATE &&
                voiced >= PhoneConfig.AUDIO_MIN * PhoneConfig.SAMPLE_RATE) flush(more = true, paused = true)
            else if (count == samples.size) {
                flush(true)
                start = at + offset.toDouble() / PhoneConfig.SAMPLE_RATE
            }
        }
    }

    fun flush(more: Boolean = false, manual: Boolean = false, paused: Boolean = false) {
        if (this.paused) {
            val pcm = ShortArray((PhoneConfig.AUDIO_CLOSE * PhoneConfig.SAMPLE_RATE).toInt())
            emit(AudioSlice(pcm, end - pcm.size.toDouble() / PhoneConfig.SAMPLE_RATE, end,
                closing = true, utterance = utterance))
            discard()
            return
        }
        val send = count > 0 && (manual || continued || voiced >= PhoneConfig.AUDIO_MIN * PhoneConfig.SAMPLE_RATE)
        if (send) {
            if (resumed != null && utterance.isEmpty()) utterance = UUID.randomUUID().toString()
            val length = if (more && !paused || manual) count else count - (minOf(quiet, count) - (PhoneConfig.AUDIO_PAD * PhoneConfig.SAMPLE_RATE).toInt()).coerceAtLeast(0)
            emit(AudioSlice(samples.copyOf(length), start, start + length.toDouble() / PhoneConfig.SAMPLE_RATE,
                more, paused, utterance = utterance))
        }
        if (paused) {
            for (i in count - (PhoneConfig.AUDIO_PAD * PhoneConfig.SAMPLE_RATE).toInt() until count) before.addLast(samples[i])
        }
        count = 0; voiced = 0
        // 提前切段不能重新开始算三秒静音。
        if (!more || resumed == null) quiet = 0
        if (!more) utterance = ""
        continued = send && more
        this.paused = send && paused
    }

    fun discard() { count = 0; quiet = 0; voiced = 0; continued = false; paused = false; utterance = ""; before.clear() }

    companion object {
        fun level(frame: ShortArray) = sqrt(frame.sumOf { it.toDouble() * it } / frame.size)
        fun audible(frame: ShortArray): Boolean = level(frame) >= PhoneConfig.AUDIO_THRESHOLD

        // 常驻探测只用粗略的人声特征，不做身份识别；人脸探测是另一条独立路径。
        fun voiceLike(frame: ShortArray): Boolean {
            val crossings = (1 until frame.size).count { (frame[it] >= 0) != (frame[it - 1] >= 0) }
            return audible(frame) && crossings in PhoneConfig.VOICE_CROSS_MIN..PhoneConfig.VOICE_CROSS_MAX
        }
    }
}

data class Packet(val id: String, val at: Double, val text: String, val media: List<ByteArray> = emptyList())

class Outbox(
    private val read: () -> List<Packet>,
    private val save: (Packet) -> Unit,
    private val remove: (String) -> Unit,
    private val send: (Packet) -> Boolean,
) {
    private var ready = false
    @Synchronized fun offer(packet: Packet): Boolean {
        if (packet.id.isNotEmpty()) save(packet)
        return ready && send(packet)
    }
    /** 连上了。没确认过的都交回去，由外面一条条补发。 */
    @Synchronized fun connected(): List<Packet> { ready = true; return read() }
    @Synchronized fun disconnected() { ready = false }
    @Synchronized fun ack(id: String) { remove(id) }
}

class RetryDelay {
    private var seconds = 1
    fun next(): Long = seconds.toLong().also { seconds = (seconds * 2).coerceAtMost(PhoneConfig.RETRY_MAX) }
    fun reset() { seconds = 1 }
}
data class CameraPlan(val look: Double? = null, val probe: Boolean = false, val slowPreview: Boolean = false)
data class FrameUse(val look: Boolean, val probe: Boolean, val preview: Boolean)

// 普通预览直达屏幕。只有以下用途到点，才把同一帧转成一张位图。
class FrameSampler {
    private var lastLook = Double.NEGATIVE_INFINITY
    private var lastProbe = Double.NEGATIVE_INFINITY
    private var lastPreview = Double.NEGATIVE_INFINITY

    fun due(now: Double, plan: CameraPlan): FrameUse? {
        if (plan.look == null) lastLook = Double.NEGATIVE_INFINITY
        val look = plan.look != null && now - lastLook >= plan.look
        val probe = plan.probe && now - lastProbe >= PhoneConfig.PROBE_SECONDS
        val preview = plan.slowPreview && now - lastPreview >= PhoneConfig.REST_PREVIEW_SECONDS
        if (!look && !probe && !preview) return null
        if (look) lastLook = now
        if (probe) lastProbe = now
        if (preview) lastPreview = now
        return FrameUse(look, probe, preview)
    }
}

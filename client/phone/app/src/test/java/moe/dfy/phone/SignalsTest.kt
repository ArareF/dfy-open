package moe.dfy.phone

import org.junit.Assert.*
import org.junit.Test

class SignalsTest {
    @Test fun `开着又用不了的才算坏`() {
        val on = Switches(mic = true, sound = true, picture = true)
        val ui = PhoneUi(soundGranted = true, micError = "录音中断", soundError = "录音中断", cameraError = "镜头中断")
        assertEquals(setOf("mic", "sound", "picture"), troubles(on, ui))
        assertEquals(setOf("sound", "picture"), troubles(on, ui.copy(micAlive = true)))
        assertEquals(setOf("mic"), troubles(on.copy(picture = false), ui.copy(soundGranted = false)))
        assertEquals(emptySet<String>(), troubles(on.copy(private = true), ui))
        assertEquals(emptySet<String>(), troubles(on, PhoneUi(soundGranted = true)))
    }

    @Test fun `播放重播和尾音不进麦克风停播后恢复`() {
        val guard = MicGuard()
        assertFalse(guard.blocked(1.0))
        guard.playback(true, 2.0)
        assertTrue(guard.blocked(8.0))
        guard.playback(false, 9.0)
        assertTrue(guard.blocked(8.99))
        assertTrue(guard.blocked(9.2))
        guard.playback(true, 9.3)
        assertTrue(guard.blocked(9.6))
        guard.playback(false, 10.0)
        assertFalse(guard.blocked(10.0 + PhoneConfig.AUDIO_TAIL))
        guard.isolated = true
        guard.playback(true, 11.0)
        assertFalse(guard.blocked(11.1))
        guard.isolated = false
        assertTrue(guard.blocked(11.2))
    }

    @Test fun `麦克风按采样更新时间松开停止计时不伪造发送`() {
        var meter = MicStatus()
        repeat(31) { meter = meter.sample(it / 30f, true, 1000L + it * 100) }
        assertEquals(3, meter.elapsed)
        assertEquals(PhoneConfig.LEVEL_BARS, meter.levels.size)
        assertEquals(1f, meter.levels.last())
        val idle = meter.sample(0f, false, 4100)
        assertEquals(0L, idle.started)
        assertEquals(0L, idle.sent)
        assertEquals(0, idle.sample(.3f, true, 5000).elapsed)
    }

    @Test fun `直出预览不取位图且观察和探测各走自己的时钟`() {
        val sampler = FrameSampler()
        val idle = CameraPlan()
        repeat(300) { assertNull(sampler.due(it / 30.0, idle)) }
        val watching = CameraPlan(look = 5.0, probe = true)
        val samples = (300 until 600).mapNotNull { sampler.due(it / 30.0, watching) }
        assertEquals(2, samples.count { it.look })
        assertEquals(5, samples.count { it.probe })
        assertEquals(6, samples.size)
        assertNull(sampler.due(20.0, idle))
        assertTrue(sampler.due(20.1, watching.copy(look = 20.0))!!.look)
        assertEquals(10, (630 until 930).count { sampler.due(it / 30.0, idle.copy(slowPreview = true)) != null })
    }

    @Test fun 前后画面和欠下的主图各自计时() {
        val changes = FrameChange()
        val pace = Cadence()
        val original = IntArray(100)
        val changed = IntArray(100) { 21 }
        assertEquals("main", changes.choose(original, 100.0, pace))
        assertEquals("", changes.choose(IntArray(100) { 20 }, 160.0, pace))
        assertEquals("main", changes.choose(original, 400.0, pace))
        assertEquals("probe", changes.choose(changed, 402.0, pace))
        assertTrue(changes.picked("write", 402.0))
        assertEquals("", changes.choose(changed, 404.0, pace))
        assertEquals("probe", changes.choose(original, 406.0, pace))
        assertTrue(changes.picked("owed", 406.0))
        assertEquals("cell", changes.choose(changed, 408.0, pace))
        assertEquals("", changes.choose(changed, 445.0, pace))
        changes.waiting = false
        assertEquals("main", changes.choose(changed, 447.0, pace))
        changes.reset()
        assertFalse(changes.picked("full", 406.0))
        assertEquals("main", changes.choose(changed, 447.0, pace))
    }

    @Test fun `保留轻声句首停三秒才切段`() {
        val slices = mutableListOf<AudioSlice>()
        val segmenter = Segmenter(emit = slices::add)
        repeat(100) { segmenter.feed(ShortArray(320), it * .02) }
        assertTrue(slices.isEmpty())
        repeat(20) { segmenter.feed(ShortArray(320) { 2000 }, 2.0 + it * .02) }
        repeat(149) { segmenter.feed(ShortArray(320), 2.4 + it * .02) }
        assertTrue(slices.isEmpty())
        segmenter.feed(ShortArray(320), 5.38)
        assertEquals(1, slices.size)
        assertEquals(1.7, slices.single().start, .0001)
        assertEquals(2.7, slices.single().end, .0001)
        assertFalse(slices.single().more)
    }

    @Test fun `自动收音停顿先发恢复立即通知三秒收尾而内放和按住不提前切`() {
        val slices = mutableListOf<AudioSlice>()
        val resumes = mutableListOf<Pair<String, Double>>()
        val mic = Segmenter(resumed = { utterance, at -> resumes.add(utterance to at) }, emit = slices::add)
        val sounds = mutableListOf<AudioSlice>()
        val sound = Segmenter(emit = sounds::add)
        val talks = mutableListOf<AudioSlice>()
        val talk = Segmenter(emit = talks::add)
        var tick = 0
        fun feed(frames: Int, active: Boolean) = repeat(frames) {
            val pcm = ShortArray(PhoneConfig.AUDIO_FRAME) { if (active) 2000 else 0 }
            val at = tick++ * .02
            mic.feed(pcm, at)
            sound.feed(pcm, at)
            talk.feed(pcm, at, true)
        }
        feed(50, false)
        feed(30, true)
        feed(39, false)
        assertTrue(slices.isEmpty())
        feed(1, false)
        assertEquals(1, slices.size)
        assertEquals(.7, slices[0].start, .0001)
        assertEquals(1.9, slices[0].end, .0001)
        assertTrue(slices[0].more && slices[0].paused)
        val utterance = slices[0].utterance
        assertTrue(utterance.isNotEmpty())
        assertTrue(sounds.isEmpty() && talks.isEmpty())
        feed(40, false)
        feed(1, true)
        assertEquals(listOf(utterance to 3.2), resumes)
        assertEquals(1, slices.size)
        feed(24, true)
        feed(40, false)
        assertEquals(1, resumes.size)
        assertEquals(2, slices.size)
        assertEquals(2.9, slices[1].start, .0001)
        assertEquals(4.0, slices[1].end, .0001)
        assertTrue(slices[1].more && slices[1].paused)
        feed(109, false)
        assertEquals(2, slices.size)
        feed(1, false)
        assertEquals(3, slices.size)
        val close = slices.last()
        assertEquals(6.64, close.start, .0001)
        assertEquals(6.7, close.end, .0001)
        assertTrue(close.closing && close.pcm.all { it == 0.toShort() })
        assertTrue(close.pcm.size >= PhoneConfig.AUDIO_FRAME && close.end - close.start < .1)
        assertFalse(close.more || close.paused)
        assertTrue(slices.all { it.utterance == utterance })
        assertEquals(.7, sounds.single().start, .0001)
        assertEquals(4.0, sounds.single().end, .0001)
        assertFalse(sounds.single().more || sounds.single().paused)
        assertTrue(talks.isEmpty())
        talk.flush(manual = true)
        assertEquals(0.0, talks.single().start, .0001)
        assertEquals(6.7, talks.single().end, .0001)
        assertFalse(talks.single().more || talks.single().paused)
    }

    @Test fun `短音攒够才提前切丢弃停顿和续说都清掉旧话语`() {
        val slices = mutableListOf<AudioSlice>()
        val resumes = mutableListOf<Pair<String, Double>>()
        val mic = Segmenter(resumed = { utterance, at -> resumes.add(utterance to at) }, emit = slices::add)
        var tick = 0
        fun feed(frames: Int, active: Boolean) = repeat(frames) {
            mic.feed(ShortArray(PhoneConfig.AUDIO_FRAME) { if (active) 2000 else 0 }, tick++ * .02)
        }
        feed(10, true)
        feed(40, false)
        assertTrue(slices.isEmpty())
        feed(10, true)
        feed(40, false)
        assertEquals(1, slices.size)
        val first = slices.single().utterance
        feed(10, true)
        feed(40, false)
        assertEquals(1, slices.size)
        feed(110, false)
        assertEquals(2, slices.size)
        assertEquals(first, slices.last().utterance)
        assertEquals(1.7, slices.last().start, .0001)
        assertEquals(2.5, slices.last().end, .0001)
        assertFalse(slices.last().more || slices.last().paused || slices.last().closing)
        feed(20, true)
        feed(40, false)
        assertNotEquals(first, slices.last().utterance)
        val discarded = slices.last().utterance
        mic.discard()
        feed(150, false)
        assertEquals(3, slices.size)
        feed(20, true)
        feed(40, false)
        assertEquals(1, resumes.size)
        assertNotEquals(discarded, slices.last().utterance)
        feed(1, true)
        assertEquals(2, resumes.size)
        mic.discard()
        val nextStart = tick * .02
        feed(20, true)
        feed(150, false)
        assertEquals(6, slices.size)
        assertNotEquals(slices[3].utterance, slices[4].utterance)
        assertEquals(nextStart, slices[4].start, .0001)
        assertEquals(slices[4].utterance, slices[5].utterance)
        assertTrue(slices.last().closing)
        assertEquals(2, resumes.size)
    }

    @Test fun `长声音二十秒切开松手发剩下的`() {
        val slices = mutableListOf<AudioSlice>()
        val segmenter = Segmenter(emit = slices::add)
        repeat(1005) { segmenter.feed(ShortArray(320) { 2000 }, it * .02) }
        assertEquals(1, slices.size)
        assertEquals(320000, slices.single().pcm.size)
        assertTrue(slices.single().more)
        segmenter.flush()
        assertEquals(2, slices.size)
        assertEquals(20.0, slices.last().start, .0001)
        assertEquals(1600, slices.last().pcm.size)
        assertFalse(slices.last().more)
    }

    @Test fun `自动收音最长切段不标停顿跨上限仍从最后发声算三秒`() {
        val slices = mutableListOf<AudioSlice>()
        val mic = Segmenter(resumed = { _, _ -> fail("最长切段不通知续说") }, emit = slices::add)
        repeat(980) { mic.feed(ShortArray(320) { 2000 }, it * .02) }
        repeat(20) { mic.feed(ShortArray(320), 19.6 + it * .02) }
        assertEquals(1, slices.size)
        assertTrue(slices.single().more)
        assertFalse(slices.single().paused)
        assertEquals(20.0, slices.single().end, .0001)
        repeat(129) { mic.feed(ShortArray(320), 20.0 + it * .02) }
        assertEquals(1, slices.size)
        mic.feed(ShortArray(320), 22.58)
        assertEquals(2, slices.size)
        assertEquals(20.0, slices.last().start, .0001)
        assertEquals(20.3, slices.last().end, .0001)
        assertEquals(slices.first().utterance, slices.last().utterance)
        assertFalse(slices.last().more || slices.last().paused)
    }

    @Test fun `隐私丢掉未完成片段不会在下次混入`() {
        val slices = mutableListOf<AudioSlice>()
        val segmenter = Segmenter(emit = slices::add)
        segmenter.feed(ShortArray(320) { 2000 }, 0.0)
        segmenter.discard()
        repeat(20) { segmenter.feed(ShortArray(320) { 3000 }, 1.0 + it * .02) }
        segmenter.flush()
        assertEquals(6400, slices.single().pcm.size)
        assertEquals(1.0, slices.single().start, .0001)
    }

    @Test fun `短促响动不发上限后静音仍送结束段`() {
        val slices = mutableListOf<AudioSlice>()
        val segmenter = Segmenter(emit = slices::add)
        segmenter.feed(ShortArray(320) { 2000 }, 0.0)
        repeat(150) { segmenter.feed(ShortArray(320), .02 + it * .02) }
        assertTrue(slices.isEmpty())
        segmenter.discard()
        repeat(1000) { segmenter.feed(ShortArray(320) { 2000 }, 10.0 + it * .02) }
        repeat(150) { segmenter.feed(ShortArray(320), 30.0 + it * .02) }
        assertEquals(listOf(true, false), slices.map { it.more })
        assertEquals(30.0, slices.last().start, .0001)
    }

    @Test fun `常驻只留最近四十条送达消息待发的还在`() {
        val pending = ChatMessage("pending", "他", "没送到", 0.0, delivery = Delivery.Failed)
        val lines = (listOf(pending) + List(100) { ChatMessage("$it", "她", "字", it.toDouble()) }).recent()
        assertEquals(41, lines.size)
        assertEquals(pending, lines.first())
        assertEquals("60", lines[1].id)
    }

    @Test fun `重连用原编号和原媒体补发确认后重启不再补`() {
        val disk = linkedMapOf<String, Packet>()
        val sent = mutableListOf<Packet>()
        fun box() = Outbox({ disk.values.toList() }, { disk[it.id] = it }, { disk.remove(it) }, { sent.add(it); true })
        val first = box()
        val text = Packet("a", 1.0, "text")
        val audio = Packet("b", 2.0, "audio", listOf(byteArrayOf(1, 2), byteArrayOf(3, 4)))
        first.offer(text)
        first.offer(audio)
        first.offer(Packet("", 3.0, "picture", listOf(byteArrayOf(5))))
        assertTrue(sent.isEmpty())
        assertEquals(listOf(text, audio), first.connected())
        first.ack("a")
        first.disconnected()
        sent.clear()
        val restarted = box()
        assertEquals(listOf(audio), restarted.connected())
        restarted.ack("b")
        assertTrue(box().connected().isEmpty())
    }

    @Test fun `写入失败也保留直到收到确认`() {
        val disk = linkedMapOf<String, Packet>()
        var online = false
        val sent = mutableListOf<Packet>()
        val box = Outbox({ disk.values.toList() }, { disk[it.id] = it }, { disk.remove(it) },
            { if (online) sent.add(it); online })
        box.connected()
        val packet = Packet("same", 1.0, "audio", listOf(byteArrayOf(7)))
        assertFalse(box.offer(packet))
        box.disconnected()
        online = true
        assertEquals(packet, box.connected().single())
        assertEquals(packet, disk.getValue("same"))
        box.ack("same")
        assertTrue(disk.isEmpty())
    }

    @Test fun `重连退避封顶连接成功后重置`() {
        val retry = RetryDelay()
        assertEquals(listOf(1L, 2L, 4L, 8L, 16L, 30L, 30L), List(7) { retry.next() })
        retry.reset()
        assertEquals(1L, retry.next())
    }
}

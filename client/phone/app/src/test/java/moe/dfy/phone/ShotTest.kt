package moe.dfy.phone

import android.graphics.*
import android.util.Size
import androidx.compose.runtime.*
import androidx.compose.ui.platform.ViewRootForTest
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.*
import androidx.compose.ui.text.TextLayoutResult
import androidx.core.view.descendants
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], qualifiers = "w390dp-h844dp-xhdpi")
class ShotTest {
    @get:Rule val rule = createComposeRule()

    @Test fun `摄像头优先整幅四比三并保留竖屏分辨率`() {
        val wide = Size(1280, 720)
        val full = Size(1440, 1080)
        val smaller = Size(1280, 960)
        val camera = arrayOf(wide, smaller, full, Size(4000, 3000))
        assertEquals(full, cameraSize(camera, camera))
        assertEquals(smaller, cameraSize(camera, arrayOf(wide, smaller)))
        assertEquals(wide, cameraSize(camera, arrayOf(wide)))
        val photo = Bitmap.createBitmap(1080, 1440, Bitmap.Config.ARGB_8888)
        photo.eraseColor(Color.WHITE)
        assertTrue(gray(photo).all { it == 255 })
        for ((stage, limit) in listOf("probe" to 640 * 360, "write" to 1280 * 720)) {
            val part = webp(photo, stage)
            val small = BitmapFactory.decodeByteArray(part, 0, part.size)
            assertTrue(small.width * small.height in (limit * 99 / 100)..limit)
            assertEquals(0.75, small.width.toDouble() / small.height, 0.002)
        }
        val bytes = webp(photo)
        val decoded = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
        assertEquals(Size(1080, 1440), Size(decoded.width, decoded.height))
    }

    @Test fun `重发按当前开关去图隐私不发文字也能带图`() {
        val feed = CameraFeed(1, PhoneConfig.CAMERA_WIDTH, PhoneConfig.CAMERA_HEIGHT, 90, true) { _, _ -> }
        val here = PhoneUi(connected = true, face = true, present = true, feed = feed, soundGranted = true,
            her = HerState(here = true, watching = true, listening = true, online = true))
        fun voice(from: String) = Packet("a", 1.0, """{"type":"audio","from":"$from","picture":true,"more":true}""",
            listOf(byteArrayOf(1), byteArrayOf(2)))
        val audio = voice("mic")
        val stripped = audio.allowed(Switches(picture = false), here)!!
        assertEquals(1, stripped.media.size)
        assertFalse(JSONObject(stripped.text).getBoolean("picture"))
        assertTrue(JSONObject(stripped.text).getBoolean("more"))
        assertNull(audio.allowed(Switches(private = true), here))
        assertEquals(1, audio.allowed(Switches(), here.copy(her = here.her.copy(watching = false)))!!.media.size)
        val text = Packet("t", 2.0, """{"type":"text","picture":true,"text":"桌上"}""", listOf(byteArrayOf(3)))
        assertEquals(1, text.allowed(Switches(), here)!!.media.size)
        assertTrue(text.allowed(Switches(picture = false), here)!!.media.isEmpty())
        val picture = Packet("", 1.0, """{"type":"picture"}""", listOf(byteArrayOf(2)))
        val switches = Switches(sound = true)
        assertNull(audio.allowed(switches.copy(mic = false), here))
        val talk = voice("talk")
        assertNull(talk.allowed(switches.copy(private = true), here))
        assertSame(talk, talk.allowed(switches.copy(mic = false), here.copy(her = here.her.copy(listening = false))))
        val media = listOf(picture, audio, voice("sound"))
        for (packet in media) assertSame(packet, packet.allowed(switches, here))
        for (away in listOf(here.copy(her = here.her.copy(here = false)), here.copy(face = false),
            here.copy(present = false), here.copy(connected = false))) {
            for (packet in media) assertNull(packet.allowed(switches, away))
            val manual = talk.allowed(switches.copy(mic = false), away)!!
            assertFalse(JSONObject(manual.text).getBoolean("picture"))
            assertArrayEquals(byteArrayOf(1), manual.media.single())
            assertTrue(text.allowed(switches, away)!!.media.isEmpty())
        }
    }

    @Test fun manualTalk() {
        val model = (org.robolectric.RuntimeEnvironment.getApplication() as PhoneApp).model
        var her by mutableStateOf(HerState())
        val actions = FaceActions(talk = { model.recording(it) }, cancelTalk = model::cancelRecording)
        rule.runOnUiThread { model.enter() }
        rule.setContent {
            val ui by model.ui.collectAsState()
            PhoneTheme { FacePage(ui.copy(connected = true, her = her), Switches(mic = false, picture = false), "", {}, actions) }
        }
        val button = rule.onNodeWithContentDescription("按住说话，上滑取消")
        button.performTouchInput { down(center) }
        rule.runOnIdle {
            assertTrue(model.ui.value.recording)
            her = HerState(here = true, listening = true)
        }
        rule.runOnIdle { her = HerState() }
        rule.runOnIdle { assertTrue(model.ui.value.recording) }
        button.performTouchInput { up() }
        rule.runOnIdle {
            assertFalse(model.ui.value.recording)
            assertFalse(model.ui.value.recordingCancelled)
        }
        button.performTouchInput { down(center); moveTo(topLeft - center - center); moveTo(center); up() }
        rule.runOnIdle { assertFalse(model.ui.value.recordingCancelled) }
        button.performTouchInput { down(center); moveTo(topLeft - center - center); up() }
        rule.runOnIdle { assertTrue(model.ui.value.recordingCancelled) }
    }

    @Test fun `按住时等着离开后不再播也不报放完`() {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
        val shown = mutableListOf<String>()
        val sent = mutableListOf<JSONObject>()
        lateinit var playback: Playback
        rule.runOnUiThread {
            playback = Playback(org.robolectric.RuntimeEnvironment.getApplication(), scope, { Switches() },
                { shown.add(it.getString("id")) }, {}, {}, { sent.add(it) }, { fail(it) })
            playback.pause(true)
            playback.accept(JSONObject("""{"id":"one","text":"一段话","audio":false,"more":false}"""), byteArrayOf())
            assertTrue(shown.isEmpty())
            playback.pause(false)
        }
        rule.waitUntil { shown.size == 1 }
        rule.runOnUiThread {
            playback.clear()
            playback.pause(true)
            playback.accept(JSONObject("""{"id":"two","text":"另一段","audio":false,"more":false}"""), byteArrayOf())
            playback.clear()
        }
        org.robolectric.Shadows.shadowOf(android.os.Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(10))
        assertEquals(listOf("started"), sent.map { it.getString("type") })
        assertEquals("one", sent.single().getString("say"))
        assertTrue(playback.have.isEmpty())
        scope.cancel()
    }

    @Test fun `翻旧消息时新消息不抢位置语音能点击重听`() {
        var ui by mutableStateOf(PhoneUi(face = true, messages = List(30) {
            ChatMessage("$it", "她", "第 $it 句", it.toDouble(), audio = true)
        }))
        var replay = ""
        rule.mainClock.autoAdvance = false
        rule.setContent { PhoneTheme { FacePage(ui, Switches(picture = false), "", {}, FaceActions(replay = { replay = it })) } }
        rule.mainClock.advanceTimeBy(100)
        rule.onNodeWithText("第 29 句").performClick()
        assertEquals("29", replay)
        rule.mainClock.advanceTimeBy(1000)
        rule.onNode(hasScrollToIndexAction()).performScrollToIndex(15)
        rule.mainClock.advanceTimeBy(100)
        println("更新前 " + rule.onAllNodes(hasText("第", substring = true)).fetchSemanticsNodes().map { it.config[androidx.compose.ui.semantics.SemanticsProperties.Text] to it.boundsInRoot })
        rule.onNodeWithText("第 14 句").assertIsDisplayed()
        rule.runOnUiThread { ui = ui.copy(messages = ui.messages + ChatMessage("new", "她", "新的一句", 31.0), more = true) }
        rule.mainClock.advanceTimeBy(100)
        rule.waitForIdle()
        println("更新后 " + rule.onAllNodes(hasText("第", substring = true)).fetchSemanticsNodes().map { it.config[androidx.compose.ui.semantics.SemanticsProperties.Text] to it.boundsInRoot })
        rule.onNodeWithText("第 14 句").assertIsDisplayed()
        rule.onNodeWithText("新的一句").assertDoesNotExist()
    }

    @Test fun `取景框收起展开保留同一个预览并能切换镜头`() {
        val feed = CameraFeed(1, PhoneConfig.CAMERA_WIDTH, PhoneConfig.CAMERA_HEIGHT, 90, true) { _, _ -> }
        var ui by mutableStateOf(PhoneUi(face = true, connected = true, present = true, cameraState = CameraState.Ready, feed = feed))
        var flipped = false
        rule.setContent {
            PhoneTheme { FacePage(ui, Switches(picture = true), "", {}, FaceActions(flipCamera = { flipped = true })) }
        }
        fun texture(): android.view.TextureView {
            val root = (rule.onRoot().fetchSemanticsNode().root as ViewRootForTest).view
            return (root as android.view.ViewGroup).descendants.filterIsInstance<android.view.TextureView>().single()
        }
        rule.onNodeWithText("她还没来").assertIsDisplayed()
        val talk = rule.onNodeWithContentDescription("按住说话，上滑取消")
        talk.assertIsEnabled()
        rule.runOnUiThread { ui = ui.copy(her = HerState(here = true, watching = true, listening = true, online = true)) }
        rule.onNodeWithText("她还没来").assertDoesNotExist()
        talk.assertIsEnabled()
        val original = texture()
        assertTrue(original.height > original.width)
        val height = original.height
        rule.onNodeWithContentDescription("收起摄像头预览").performClick()
        rule.onNodeWithContentDescription("展开摄像头预览").assertIsDisplayed()
        assertSame(original, texture())
        assertTrue(original.height < height)
        rule.onNodeWithContentDescription("展开摄像头预览").performClick()
        rule.onNodeWithContentDescription("切换镜头").performClick()
        assertTrue(flipped)
        assertSame(original, texture())
        assertEquals(height, original.height)
    }

    @Test @Config(qualifiers = "w800dp-h360dp-land-xhdpi") fun landscape() = shots("横屏", setOf(5, 6, 15))
    @Test @Config(qualifiers = "w360dp-h800dp-xhdpi") fun narrowCamera() = shots("小屏", setOf(5, 6, 15, 16, 17))

    @Test @Config(qualifiers = "w360dp-h340dp-xhdpi") fun typing() {
        var draft by mutableStateOf("")
        val ui = PhoneUi(face = true, her = HerState(here = true))
        rule.mainClock.autoAdvance = false
        rule.setContent { PhoneTheme {
            PhoneScreen(ui, Settings(switches = Switches(picture = false, mic = false)), PhonePage.Face,
                false, draft, { draft = it }, PhoneActions())
        } }
        val field = rule.onNodeWithContentDescription("消息输入框")
        rule.mainClock.advanceTimeBy(100)
        field.performClick()
        val paint = Paint().apply {
            typeface = org.robolectric.RuntimeEnvironment.getApplication().resources.getFont(R.font.tangyuan)
            textSize = with(rule.density) { Paper.ComposerText.fontSize.toPx() }
        }
        val bounds = Rect()
        paint.getTextBounds("gypqj", 0, 5, bounds)
        listOf("文字最底下，gypqj。", "\n第二行：文字最底下，gypqj。", "\n第三行：文字最底下，gypqj。").forEachIndexed { i, text ->
            field.performTextInput(text)
            rule.mainClock.advanceTimeBy(250)
            rule.waitForIdle()
            saveShot("typing$i")
            val results = mutableListOf<TextLayoutResult>()
            field.performSemanticsAction(SemanticsActions.GetTextLayoutResult) { it(results) }
            val layout = results.single()
            assertEquals(draft, layout.layoutInput.text.text)
            assertEquals(i, draft.count { it == '\n' })
            val last = layout.lineCount - 1
            val bottom = layout.getLineBottom(last) - layout.getLineBaseline(last)
            // 末行必须容得下实际字形伸到基线下的部分。
            assertTrue("末行基线下只有 ${bottom}px，字形需要 ${bounds.bottom}px", bottom >= bounds.bottom)
        }
    }

    @Test @Config(qualifiers = "w360dp-h620dp-xhdpi") fun attachments() {
        val sample = phoneFixtures()[4]
        var ui by mutableStateOf(sample.ui.copy(her = HerState(attachmentChunk = 1024)))
        var draft by mutableStateOf("")
        var file by mutableStateOf(AttachmentDraft())
        var sent = ""
        val thumb = BitmapFactory.decodeResource(org.robolectric.RuntimeEnvironment.getApplication().resources, R.drawable.home_desk)
        rule.setContent { PhoneTheme {
            val actions = FaceActions(attachment = file, pick = { kind ->
                file = AttachmentDraft(when (kind) {
                    AttachmentKind.Photo -> AttachmentInfo(kind, "午后.webp", "图片 · 386 KB", thumb)
                    AttachmentKind.Video -> AttachmentInfo(kind, "午后.mp4", "00:06 · 2.1 MB", thumb)
                    AttachmentKind.File -> AttachmentInfo(kind, "散步路线.txt", "文件 · 12 KB")
                })
            }, remove = { file = AttachmentDraft() }, upload = { caption, done ->
                sent = caption
                ui = ui.copy(messages = ui.messages + ChatMessage("file", "他", caption, 1.0, attachment = file.info))
                file = AttachmentDraft()
                done()
            })
            PhoneScreen(ui, sample.settings, PhonePage.Face, false, draft, { draft = it }, PhoneActions(face = actions))
        } }
        fun tap(label: String) { rule.onNodeWithContentDescription(label).performClick(); rule.waitForIdle() }
        tap("添加附件")
        saveShot("展开")
        for (kind in AttachmentKind.entries) {
            rule.onNodeWithText(kind.label).performClick()
            rule.waitForIdle()
            saveShot(kind.label)
            if (kind != AttachmentKind.File) { tap("移除附件"); tap("添加附件") }
        }
        rule.onNodeWithContentDescription("消息输入框").performTextInput("明天走这里吧")
        rule.onNodeWithText("她还没来").assertIsDisplayed()
        rule.onNodeWithContentDescription("发送").assertIsEnabled()
        tap("发送")
        assertEquals("明天走这里吧", sent)
        assertTrue(draft.isEmpty())
        rule.onNodeWithText("散步路线.txt").assertIsDisplayed()
        saveShot("已送达")
    }

    @Test fun shot() = shots("", null)

    private fun shots(prefix: String, include: Set<Int>?) {
        val room = BitmapFactory.decodeResource(org.robolectric.RuntimeEnvironment.getApplication().resources,
            R.drawable.home_desk, BitmapFactory.Options().apply { inScaled = false })
        val width = room.height * PhoneConfig.CAMERA_HEIGHT / PhoneConfig.CAMERA_WIDTH
        val photo = Bitmap.createBitmap(room, (room.width - width) / 2, 0, width, room.height)
        val all = phoneFixtures(photo)
        var now by mutableStateOf(all[0])
        rule.mainClock.autoAdvance = false
        rule.setContent { PhoneTheme { key(now.name) {
            PhoneScreen(now.ui, now.settings, now.page, now.night, now.draft, {}, PhoneActions(), now.settingsUi, now.previewCollapsed)
        } } }
        all.forEachIndexed { n, one ->
            if (include != null && n !in include) return@forEachIndexed
            rule.runOnUiThread { now = one }
            repeat(3) { rule.mainClock.advanceTimeBy(500); rule.waitForIdle() }
            saveShot("$prefix%02d".format(n))
            if (one.name == "小预览" && include != null) {
                val sent = System.currentTimeMillis()
                rule.runOnUiThread { now = one.copy(ui = one.ui.copy(frames = FrameStatus(sent, sent, sent))) }
                repeat(3) { rule.mainClock.advanceTimeBy(50); rule.waitForIdle() }
                saveShot("小窗已看")
            }
        }
    }

    private fun saveShot(name: String) {
        val view = (rule.onRoot().fetchSemanticsNode().root as ViewRootForTest).view
        val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        rule.runOnUiThread { view.draw(Canvas(bitmap)) }
        val dir = File("build/shots").apply { mkdirs() }
        File(dir, "$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }
}

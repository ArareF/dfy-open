package moe.dfy.phone

import android.graphics.Matrix
import android.graphics.SurfaceTexture
import android.view.Surface
import android.view.TextureView
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.focus.onFocusChanged
import androidx.activity.compose.BackHandler
import androidx.compose.ui.semantics.*
import androidx.compose.ui.unit.dp

data class FaceActions(
    val back: () -> Unit = {}, val camera: () -> Unit = {}, val mic: () -> Unit = {},
    val voice: () -> Unit = {}, val sound: () -> Unit = {}, val privacy: () -> Unit = {},
    val send: (String) -> Unit = {}, val talk: (Boolean) -> Unit = {}, val cancelTalk: () -> Unit = {},
    val rest: () -> Unit = {}, val knock: () -> Unit = {}, val retryCamera: () -> Unit = {},
    val retry: (String) -> Unit = {},
    val flipCamera: () -> Unit = {}, val replay: (String) -> Unit = {},
    val attachment: AttachmentDraft = AttachmentDraft(), val pick: (AttachmentKind) -> Unit = {},
    val remove: () -> Unit = {}, val upload: (String, () -> Unit) -> Unit = { _, _ -> },
)

@Composable fun FacePage(ui: PhoneUi, switches: Switches, draft: String, onDraft: (String) -> Unit,
    actions: FaceActions, previewCollapsed: Boolean = false, powerSaving: Boolean = false) {
    val list = rememberLazyListState()
    val keyboard = WindowInsets.ime.getBottom(LocalDensity.current)
    // 在新内容参与布局之前记住旧位置，只有原来就在底下才跟随。
    val following = remember(ui.messages.lastOrNull()?.id, ui.more || ui.typing, keyboard) {
        list.firstVisibleItemIndex == 0 && list.firstVisibleItemScrollOffset == 0
    }
    LaunchedEffect(ui.messages.lastOrNull()?.id, ui.more || ui.typing, keyboard) { if (following) list.scrollToItem(0) }
    val cancelTalk by rememberUpdatedState(actions.cancelTalk)
    DisposableEffect(Unit) { onDispose { cancelTalk() } }
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val compact = maxHeight < Paper.CompactHeight || keyboard > 0
        val wide = maxWidth >= Paper.Landscape && maxWidth > maxHeight && maxHeight >= Paper.SmallPanel
        val conversation: @Composable ColumnScope.() -> Unit = {
            if (switches.private) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    Text("隐私模式", color = Paper.Ink)
                }
            } else {
                val alert = when {
                    switches.picture && ui.cameraError.isNotEmpty() -> ui.cameraError
                    (switches.mic || ui.recording) && ui.micError.isNotEmpty() -> ui.micError
                    else -> ui.notice
                }
                if (alert.isNotBlank()) {
                    if (switches.picture && ui.cameraError.isNotBlank())
                        Box(Modifier.clickable(role = Role.Button, onClickLabel = "重试摄像头", onClick = actions.retryCamera)) {
                            NoticeStrip(alert)
                        }
                    else NoticeStrip(alert)
                }
                if (ui.connected && (!ui.her.here || ui.her.asleep)) {
                    Row(Modifier.align(Alignment.CenterHorizontally).clip(Paper.Shape)
                        .clickable(enabled = !ui.knocking, role = Role.Button, onClickLabel = "敲门", onClick = actions.knock)
                        .padding(horizontal = Paper.Inset, vertical = Paper.TinyGap),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
                        IconArt(Glyph.Paw, Modifier.size(Paper.ControlIcon), Paper.Line)
                        if (!ui.her.here) Text("她还没来", style = MaterialTheme.typography.bodySmall, color = Paper.Ink)
                        Text(if (ui.knocking) "敲过了" else "敲门", Modifier.clip(Paper.Shape).background(Paper.Gold)
                            .padding(horizontal = Paper.SmallGap, vertical = Paper.TinyGap),
                            style = MaterialTheme.typography.labelMedium, color = Paper.Ink)
                    }
                }
                LazyColumn(Modifier.weight(1f).fillMaxWidth().graphicsLayer {
                    alpha = if (ui.connected && !ui.her.here) 0.7f else 1f
                }, state = list, reverseLayout = true,
                    verticalArrangement = Arrangement.spacedBy(Paper.SmallGap, Alignment.Bottom), contentPadding = PaddingValues(vertical = Paper.SmallGap)) {
                    if (ui.more || ui.typing) item("more") { MoreBubble() }
                    items(ui.messages.asReversed(), key = { it.id }) { row -> ChatBubble(row, ui.playing == row.id, actions.retry, actions.replay) }
                }
                if (ui.recording && ui.transcript.isNotBlank()) Text(ui.transcript, Modifier.padding(horizontal = Paper.Inset),
                    maxLines = 1, style = MaterialTheme.typography.bodyMedium, color = Paper.Ink)
                Composer(draft, onDraft, ui.recording, ui.mic, compact, actions, ui.canUpload)
            }
        }
        val spacing = Arrangement.spacedBy(Paper.SmallGap)
        if (wide) Row(Modifier.fillMaxSize(), horizontalArrangement = spacing) {
            Column(Modifier.weight(1f).fillMaxHeight(), verticalArrangement = Arrangement.Center) {
                var folded by rememberSaveable { mutableStateOf(false) }
                val separate = switches.picture && !switches.private && !previewCollapsed && !folded
                if (separate) {
                    Box(Modifier.weight(1f).fillMaxWidth().padding(bottom = Paper.SmallGap), contentAlignment = Alignment.Center) {
                        CameraPreview(ui, Modifier.fillMaxSize(), false, powerSaving) { folded = true }
                        Box(Modifier.align(Alignment.TopEnd)) {
                            IconButton(Glyph.Flip, "切换镜头", onClick = actions.flipCamera)
                        }
                    }
                }
                FaceToolbar(ui, switches, actions, true, powerSaving, separate) { folded = false }
            }
            Column(Modifier.weight(1f).fillMaxHeight(), verticalArrangement = spacing, content = conversation)
        } else Column(Modifier.fillMaxSize(), verticalArrangement = spacing) {
            FaceToolbar(ui, switches, actions, previewCollapsed || compact, powerSaving)
            conversation()
        }
    }
}

@Composable private fun FaceToolbar(ui: PhoneUi, switches: Switches, actions: FaceActions, compact: Boolean, powerSaving: Boolean,
    separate: Boolean = false, expand: () -> Unit = {}) {
    var collapsed by rememberSaveable { mutableStateOf(false) }
    val preview = switches.picture && !switches.private
    val small = compact || collapsed
    val focus = LocalFocusManager.current
    PaperSheet(Modifier.fillMaxWidth()) {
        val expanded = preview && !small
        val padding = if (expanded) Paper.SmallGap else Paper.TinyGap
        BoxWithConstraints(Modifier.fillMaxWidth().padding(padding)) {
            val width = maxWidth - Paper.Tap * 3 - Paper.TileGap * 2 - Paper.SmallGap
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(padding)) {
                if (preview && !separate) {
                    val bounds = if (small) Modifier.size(Paper.Avatar, Paper.Tap)
                        else Modifier.widthIn(max = width.coerceIn(Paper.Tap, Paper.PreviewWidth)).heightIn(max = Paper.PreviewHeight)
                    CameraPreview(ui, bounds, small, powerSaving) {
                        if (compact) { focus.clearFocus(); expand() }
                        collapsed = !small
                    }
                }
                if (expanded) {
                    val height = (width * PhoneConfig.CAMERA_WIDTH / PhoneConfig.CAMERA_HEIGHT)
                        .coerceIn(Paper.SmallPanel, Paper.PreviewHeight)
                    CameraControls(ui, switches, actions, Modifier.weight(1f).height(height))
                }
                else Row(Modifier.weight(1f).height(Paper.Tap + Paper.Lip),
                    horizontalArrangement = Arrangement.spacedBy(Paper.TinyGap)) {
                    val button = Modifier.weight(1f).fillMaxHeight()
                    IconButton(Glyph.Back, "返回摘要", button, onClick = actions.back)
                    if (!switches.private) {
                        CameraButton(ui, preview, button, actions)
                        MicButton(ui, switches.mic, button, actions.mic)
                        IconButton(Glyph.Voice, "她的声音", button, active = switches.voice, onClick = actions.voice)
                        var menu by remember { mutableStateOf(false) }
                        Box(button) {
                            IconButton(Glyph.More, "更多通话选项", Modifier.fillMaxSize(),
                                live = switches.sound && ui.soundGranted, onClick = { menu = true })
                            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, containerColor = Paper.White) {
                                val sharing = switches.sound && ui.soundGranted
                                DropdownMenuItem(text = { Text(if (sharing) "停止共享设备声音" else "共享设备声音") },
                                    leadingIcon = { IconArt(Glyph.Sound, Modifier.size(Paper.Icon)) },
                                    onClick = { menu = false; actions.sound() })
                                DropdownMenuItem(text = { Text("暗屏陪伴") },
                                    leadingIcon = { IconArt(Glyph.Moon, Modifier.size(Paper.Icon)) },
                                    onClick = { menu = false; actions.rest() })
                            }
                        }
                    }
                    IconButton(Glyph.Lock, "隐私模式", button, active = true.takeIf { switches.private }, onClick = actions.privacy)
                }
            }
        }
    }
}

@Composable fun CameraPreview(ui: PhoneUi, modifier: Modifier, small: Boolean, powerSaving: Boolean, toggle: () -> Unit) {
    val feed = ui.feed
    val bitmap = ui.picture
    val rotation = (LocalView.current.display?.rotation ?: Surface.ROTATION_0) * 90
    val ratio = when {
        feed != null -> if ((feed.sensor + rotation) % 180 == 0) feed.width.toFloat() / feed.height
            else feed.height.toFloat() / feed.width
        bitmap != null -> bitmap.width.toFloat() / bitmap.height
        else -> PhoneConfig.CAMERA_HEIGHT.toFloat() / PhoneConfig.CAMERA_WIDTH
    }
    val shape = RoundedCornerShape(if (small) Paper.SmallGap else Paper.Gap)
    Box(modifier.clickable(role = Role.Button, onClick = toggle)
        .semantics { contentDescription = if (small) "展开摄像头预览" else "收起摄像头预览" },
        contentAlignment = Alignment.Center) {
        Box(Modifier.aspectRatio(ratio).clip(shape).background(Paper.Sand),
            contentAlignment = Alignment.Center) {
            when {
                feed != null && !powerSaving -> key(feed, rotation) { LivePreview(feed, rotation) }
                bitmap != null -> Image(bitmap.asImageBitmap(), null,
                    Modifier.fillMaxSize().then(if (feed?.front == true) Modifier.graphicsLayer { scaleX = -1f } else Modifier))
                else -> IconArt(Glyph.Camera, Modifier.size(Paper.Icon), Paper.Muted)
            }
            ui.point?.let { point -> CameraMark(point, feed?.front == true) }
            ViewfinderStatus(ui, small, shape)
        }
    }
}

@Composable private fun LivePreview(feed: CameraFeed, displayDegrees: Int) {
    AndroidView(modifier = Modifier.fillMaxSize(), factory = { context ->
        object : TextureView(context), TextureView.SurfaceTextureListener {
            private lateinit var target: Surface
            init { surfaceTextureListener = this }
            override fun onSurfaceTextureAvailable(texture: SurfaceTexture, w: Int, h: Int) {
                texture.setDefaultBufferSize(feed.width, feed.height)
                target = Surface(texture)
                feed.surfaceChanged(target, true)
            }
            override fun onSurfaceTextureDestroyed(texture: SurfaceTexture): Boolean {
                feed.surfaceChanged(target, false)
                target.release()
                return true
            }
            override fun onSurfaceTextureSizeChanged(texture: SurfaceTexture, w: Int, h: Int) = Unit
            override fun onSurfaceTextureUpdated(texture: SurfaceTexture) = Unit
            override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
                super.onSizeChanged(w, h, oldw, oldh)
                adjust()
            }
            fun adjust() {
                if (width == 0 || height == 0) return
                val x = width / 2f
                val y = height / 2f
                setTransform(Matrix().apply {
                    postRotate(-displayDegrees.toFloat(), x, y)
                    if (displayDegrees % 180 != 0) postScale(x / y, y / x, x, y)
                })
            }
        }
    })
}

@Composable private fun CameraMark(point: Point, mirror: Boolean) {
    Canvas(Modifier.fillMaxSize().semantics { contentDescription = "她框出的地方" }) {
        val x = (if (mirror) 1f - point.x - point.w else point.x) * size.width
        val y = point.y * size.height
        val w = point.w * size.width
        val h = point.h * size.height
        val arm = minOf(Paper.SmallGap.toPx(), w / 3, h / 3)
        for (color in listOf(Paper.Ink, Paper.White)) {
            val stroke = if (color == Paper.Ink) Paper.Lip.toPx() else Paper.Border.toPx()
            fun corner(origin: Offset, dx: Float, dy: Float) {
                drawLine(color, origin, origin + Offset(dx, 0f), stroke, StrokeCap.Round)
                drawLine(color, origin, origin + Offset(0f, dy), stroke, StrokeCap.Round)
            }
            corner(Offset(x, y), arm, arm)
            corner(Offset(x + w, y), -arm, arm)
            corner(Offset(x, y + h), arm, -arm)
            corner(Offset(x + w, y + h), -arm, -arm)
        }
    }
}

@Composable private fun Composer(draft: String, onDraft: (String) -> Unit, recording: Boolean, mic: MicStatus, compact: Boolean, actions: FaceActions,
    canAttach: Boolean) {
    val attachment = actions.attachment
    val focus = LocalFocusManager.current
    var expanded by remember(canAttach) { mutableStateOf(false) }
    BackHandler(expanded) { expanded = false }
    var held by remember { mutableStateOf(false) }
    var cancelled by remember { mutableStateOf(false) }
    val current by rememberUpdatedState(actions)
    val active = held || recording
    PaperSheet(Modifier.fillMaxWidth(), if (cancelled) Paper.Alert else if (active) Paper.UserBubble else Paper.White,
        line = if (cancelled) Paper.Hot else Paper.Line, shade = if (active) Paper.GoldEdge else Paper.Shade) {
        Column {
            if (attachment.loading) LinearProgressIndicator(Modifier.fillMaxWidth().padding(horizontal = Paper.Gap))
            attachment.info?.let { AttachmentRow(it, attachment.progress, actions.remove) }
            Row(Modifier.padding(Paper.TinyGap), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(Paper.TinyGap)) {
                if (!active) AddButton(expanded, canAttach && !attachment.busy) {
                    focus.clearFocus()
                    expanded = !expanded
                }
                Box(Modifier.weight(1f).heightIn(min = Paper.MainButton).padding(Paper.SmallGap), contentAlignment = Alignment.CenterStart) {
                    if (active) RecordingBar(mic, cancelled)
                    else BasicTextField(draft, onDraft, Modifier.fillMaxWidth().heightIn(min = Paper.Tap)
                        .onFocusChanged { if (it.isFocused) expanded = false }.semantics { contentDescription = "消息输入框" },
                        enabled = !attachment.busy, maxLines = if (compact) 2 else 4, textStyle = Paper.ComposerText,
                        cursorBrush = SolidColor(Paper.Ink), decorationBox = { inner ->
                            Box(contentAlignment = Alignment.CenterStart) {
                                if (draft.isEmpty()) Text("说点什么…", style = Paper.ComposerText, color = Paper.Muted)
                                inner()
                            }
                        })
                }
                if (draft.isNotBlank() || attachment.info != null || attachment.loading) {
                    val ready = !attachment.busy && (attachment.info == null || canAttach)
                    IconButton(Glyph.Send, "发送", active = ready, enabled = ready) {
                        expanded = false
                        if (attachment.info != null) actions.upload(draft) { onDraft("") }
                        else { actions.send(draft); onDraft("") }
                    }
                }
                if (attachment.info == null && !attachment.loading) Box(Modifier.size(Paper.Tap).clip(Paper.Shape).background(Paper.Gold).semantics {
                    contentDescription = "按住说话，上滑取消"
                    role = Role.Button
                    onClick(if (recording) "发送语音" else "开始说话") { current.talk(!recording); true }
                    customActions = listOf(CustomAccessibilityAction("取消语音") { current.cancelTalk(); true })
                }.pointerInput(Unit) {
                    awaitEachGesture {
                        val down = awaitFirstDown(requireUnconsumed = false)
                        down.consume()
                        held = true; cancelled = false
                        expanded = false
                        current.talk(true)
                        try {
                            do {
                                val event = awaitPointerEvent()
                                val finger = event.changes.first { it.id == down.id }
                                cancelled = down.position.y - finger.position.y >= Paper.CancelSlide.toPx()
                                finger.consume()
                            } while (event.changes.any { it.id == down.id && it.pressed })
                            if (cancelled) current.cancelTalk() else current.talk(false)
                            held = false
                        } finally {
                            if (held) current.cancelTalk()
                            held = false; cancelled = false
                        }
                    }
                }, contentAlignment = Alignment.Center) {
                    IconArt(Glyph.Mic, Modifier.size(Paper.Icon), Paper.Ink)
                }
            }
            if (expanded) AttachmentTray { expanded = false; actions.pick(it) }
        }
    }
}

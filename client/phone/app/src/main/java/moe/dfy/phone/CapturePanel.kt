package moe.dfy.phone

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.font.FontFamily
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlin.math.sqrt

private val clockFormat = DateTimeFormatter.ofPattern("HH:mm:ss")
private fun time(at: Long) = clockFormat.format(Instant.ofEpochMilli(at).atZone(ZoneId.systemDefault()))

// 只在事件发生时亮一下。重建取景窗时不重播过期的提示。
@Composable private fun pulse(at: Long): Float {
    val flash = remember { Animatable(0f) }
    LaunchedEffect(at) {
        val left = Paper.CapturePulse - (System.currentTimeMillis() - at)
        if (left in 1..Paper.CapturePulse.toLong()) {
            flash.snapTo(1f)
            flash.animateTo(0f, tween(left.toInt()))
        } else flash.snapTo(0f)
    }
    return flash.value
}

@Composable private fun Dot(color: Color) {
    Spacer(Modifier.size(Paper.Dot).background(color, CircleShape).border(Paper.Hairline, Paper.Ink, CircleShape))
}

@Composable private fun Star(modifier: Modifier) {
    Canvas(modifier) {
        drawPath(Path().apply {
            moveTo(center.x, 0f)
            quadraticTo(center.x, center.y, size.width, center.y)
            quadraticTo(center.x, center.y, center.x, size.height)
            quadraticTo(center.x, center.y, 0f, center.y)
            quadraticTo(center.x, center.y, center.x, 0f)
            close()
        }, Paper.Gold)
    }
}

@Composable private fun PulseDot(glow: Float, modifier: Modifier, color: Color = Paper.Gold) {
    if (glow > 0f) Box(modifier.graphicsLayer { alpha = glow }) { Dot(color) }
}

@Composable fun ViewfinderStatus(ui: PhoneUi, small: Boolean, shape: RoundedCornerShape) {
    val watching = ui.cameraState == CameraState.Ready && ui.watching
    val frames = if (watching) ui.frames else FrameStatus()
    val rim = if (watching) Paper.GoldEdge else Paper.Ink
    Box(Modifier.fillMaxSize().border(Paper.Border, rim, shape).semantics {
        stateDescription = buildList {
            add(if (watching) "她在看" else "仅预览")
            if (frames.sampled > 0) add("取帧 " + time(frames.sampled))
            if (frames.sent > 0) add("发出 " + time(frames.sent))
            if (frames.seen > 0) add("已看 " + time(frames.seen))
        }.joinToString("，")
    }) {
        if (!watching) return@Box
        val seen = pulse(frames.seen)
        val corner = Modifier.align(Alignment.TopEnd).padding(if (small) Paper.TinyGap else Paper.SmallGap)
        if (frames.failed) IconArt(Glyph.Warning, corner.size(if (small) Paper.Inset else Paper.Icon), Paper.Hot)
        else if (seen > 0f) Star(corner.size(if (small) Paper.Dot else Paper.Gap).graphicsLayer { alpha = seen })
        else if (!small) {
            val sampled = pulse(frames.sampled)
            val sent = pulse(frames.sent)
            if (sent > 0f) PulseDot(sent, corner)
            else PulseDot(sampled, corner, Paper.White)
        }
    }
}

@Composable private fun Waveform(mic: MicStatus, modifier: Modifier, color: Color, bars: Int = PhoneConfig.LEVEL_BARS) {
    Canvas(modifier.semantics { contentDescription = "麦克风音量" }) {
        val pitch = size.width / bars
        val width = minOf(pitch * .56f, Paper.Lip.toPx())
        repeat(bars) { i ->
            val index = mic.levels.size - bars + i
            val level = if (index < 0) 0f else mic.levels[index]
            val half = (size.height - width) * sqrt(level) / 2
            val x = pitch * (i + .5f)
            drawLine(color, Offset(x, center.y - half), Offset(x, center.y + half), width, StrokeCap.Round)
        }
    }
}

@Composable fun MicButton(ui: PhoneUi, on: Boolean, modifier: Modifier, toggle: () -> Unit) {
    if (on && ui.micError.isNotBlank()) {
        IconButton(Glyph.Warning, "关闭故障麦克风", modifier, onClick = toggle)
        return
    }
    val mic = if (ui.listening && on && !ui.recording) ui.mic else MicStatus()
    val recording = mic.started > 0
    val pending = ui.messages.count { it.who == "他" && it.audio && !it.manual && it.delivery != Delivery.Failed && (it.hearing || it.delivery == Delivery.Pending) }
    val failed = ui.messages.any { it.who == "他" && it.audio && !it.manual && it.delivery == Delivery.Failed }
    val loud = (on || recording) && mic.levels.takeLast(Paper.MiniBars).any { it >= PhoneConfig.LEVEL_SHOW }
    val shape = Paper.Shape
    val sent = pulse(mic.sent)
    val heard = pulse(mic.heard)
    Box(modifier.semantics {
        contentDescription = "麦克风"
        stateDescription = buildList {
            add(if (recording) "录音中" else if (on) "开着" else "关着")
            if (mic.recorded > 0) add("录完 " + time(mic.recorded))
            if (mic.sent > 0) add("发出 " + time(mic.sent))
            if (pending > 0) add("${pending}段待处理")
            if (failed) add("录音未送达")
        }.joinToString("，")
    }) {
        PaperSheet(Modifier.fillMaxSize().clip(shape).clickable(role = Role.Button, onClick = toggle),
            color = if (on) Paper.Gold else Paper.White, shade = if (on) Paper.GoldEdge else Paper.Shade, shape = shape) {
            val ink = if (on || recording) Paper.Ink else Paper.Disabled
            Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center) {
                IconArt(Glyph.Mic, Modifier.size(Paper.Icon), ink, !on && !recording)
                if (loud) Waveform(mic, Modifier.size(Paper.Icon, Paper.SmallGap), Paper.Recording, Paper.MiniBars)
            }
        }
        Row(Modifier.align(Alignment.TopEnd).padding(Paper.TinyGap), horizontalArrangement = Arrangement.spacedBy(Paper.Hairline)) {
            repeat(minOf(pending, Paper.PendingDots)) { Dot(Paper.White) }
            if (recording) Dot(Paper.Recording) else if (ui.together && ui.her.wantsSound) Dot(Paper.Playing)
            if (failed) IconArt(Glyph.Warning, Modifier.size(Paper.Gap), Paper.Hot)
        }
        val corner = Modifier.align(Alignment.BottomEnd).padding(Paper.SmallGap)
        if (heard > 0f) Star(corner.size(Paper.Inset).graphicsLayer { alpha = heard })
        else PulseDot(sent, corner)
    }
}

@Composable fun SoundButton(ui: PhoneUi, on: Boolean, modifier: Modifier, toggle: () -> Unit) {
    Box(modifier) {
        IconButton(Glyph.Sound, "设备音", Modifier.fillMaxSize(), active = on, live = on && ui.soundRecording, onClick = toggle)
        if (on && ui.listening) PulseDot(pulse(ui.soundSent), Modifier.align(Alignment.TopEnd).padding(Paper.SmallGap))
    }
}

@Composable fun CameraButton(ui: PhoneUi, on: Boolean, modifier: Modifier, actions: FaceActions) {
    if (on && ui.cameraError.isNotBlank()) IconButton(Glyph.Warning, "关闭故障摄像头", modifier, onClick = actions.camera)
    else IconButton(Glyph.Camera, "摄像头", modifier, active = on, live = ui.together && ui.her.wantsView, onClick = actions.camera)
}

@Composable fun CameraControls(ui: PhoneUi, switches: Switches, actions: FaceActions, modifier: Modifier) {
    val spacing = Arrangement.spacedBy(Paper.TileGap)
    Column(modifier, verticalArrangement = spacing) {
        Row(Modifier.weight(1f), horizontalArrangement = spacing) {
            val tile = Modifier.weight(1f).fillMaxHeight()
            CameraButton(ui, true, Modifier.weight(2f).fillMaxHeight(), actions)
            IconButton(Glyph.Flip, "切换镜头", tile, onClick = actions.flipCamera)
        }
        Row(Modifier.weight(1f), horizontalArrangement = spacing) {
            val tile = Modifier.weight(1f).fillMaxHeight()
            MicButton(ui, switches.mic, tile, actions.mic)
            IconButton(Glyph.Voice, "她的声音", tile, active = switches.voice, onClick = actions.voice)
            SoundButton(ui, switches.sound && ui.soundGranted, tile, actions.sound)
        }
        Row(Modifier.weight(1f), horizontalArrangement = spacing) {
            val tile = Modifier.weight(1f).fillMaxHeight()
            IconButton(Glyph.Back, "返回摘要", tile, onClick = actions.back)
            IconButton(Glyph.Moon, "暗屏陪伴", tile, onClick = actions.rest)
            IconButton(Glyph.Lock, "隐私模式", tile, onClick = actions.privacy)
        }
    }
}

@Composable fun RecordingBar(mic: MicStatus, cancelled: Boolean) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
        Dot(Paper.Recording)
        Text("%02d:%02d".format(mic.elapsed / 60, mic.elapsed % 60), color = Paper.Recording, fontFamily = FontFamily.Monospace)
        Waveform(mic, Modifier.weight(1f).height(Paper.MeterHeight), if (cancelled) Paper.Muted else Paper.Recording)
        if (cancelled) Text("松开取消", color = Paper.Recording)
        else IconArt(Glyph.Send, Modifier.size(Paper.ControlIcon), Paper.Ink)
    }
}

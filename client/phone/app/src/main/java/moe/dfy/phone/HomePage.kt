package moe.dfy.phone

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.ColorFilter
import androidx.compose.ui.graphics.ColorMatrix
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.*
import java.util.Locale

@Composable fun HomePage(
    ui: PhoneUi, settings: Settings, enter: () -> Unit,
    configure: () -> Unit, history: () -> Unit, entertainment: () -> Unit, works: () -> Unit,
    update: () -> Unit = {}, night: Boolean = false,
) {
    val offline = !ui.connected || !ui.her.online
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val wide = maxWidth >= Paper.Landscape
        val sceneHeight = (maxHeight * .4f).coerceIn(Paper.SceneMin, Paper.SceneMax)
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
                if (offline && ui.lastState > 0) Text("最后在线 " + clock(ui.lastState), color = Paper.White,
                    style = MaterialTheme.typography.labelLarge)
                Spacer(Modifier.weight(1f))
                if (ui.updateAvailable) PaperSheet(Modifier.clip(Paper.Shape).clickable(onClick = update),
                    Paper.Gold, shade = Paper.GoldEdge) {
                    Text(ui.updateText.ifEmpty { "下载新版" }, Modifier.padding(Paper.Inset), style = MaterialTheme.typography.labelLarge)
                }
                IconButton(Glyph.Settings, if (ui.updateAvailable) "设置，有新版" else "设置", live = ui.updateAvailable, onClick = configure)
            }
            if (wide) Row(horizontalArrangement = Arrangement.spacedBy(Paper.Gap), verticalAlignment = Alignment.CenterVertically) {
                HomeScene(ui, offline, night, Modifier.weight(1f), Paper.SceneHeight)
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
                    Meters(ui.her, offline)
                    HomeAlerts(ui)
                    HomeEntry(settings, ui, enter, configure, history, entertainment, works)
                }
            } else {
                HomeScene(ui, offline, night, Modifier.fillMaxWidth(), sceneHeight)
                Meters(ui.her, offline)
                HomeAlerts(ui)
                HomeEntry(settings, ui, enter, configure, history, entertainment, works)
            }
            Spacer(Modifier.height(Paper.SmallGap))
        }
    }
}

private fun sceneArt(scene: String, night: Boolean): Int = when (scene) {
    "asleep" -> if (night) R.drawable.home_asleep else R.drawable.home_asleep_day
    "rest" -> if (night) R.drawable.home_rest_night else R.drawable.home_rest
    "phone" -> if (night) R.drawable.home_phone_night else R.drawable.home_phone
    "desk" -> if (night) R.drawable.home_desk_night else R.drawable.home_desk
    "studio" -> if (night) R.drawable.home_studio_night else R.drawable.home_studio
    "draw" -> if (night) R.drawable.home_draw_night else R.drawable.home_draw
    "chess" -> if (night) R.drawable.home_chess_night else R.drawable.home_chess
    else -> if (night) R.drawable.home_idle_night else R.drawable.home_idle
}

@Composable private fun HomeScene(ui: PhoneUi, offline: Boolean, night: Boolean, modifier: Modifier, height: androidx.compose.ui.unit.Dp) {
    Column(modifier) {
        Image(painterResource(sceneArt(ui.her.scene, night)), if (offline) "她的房间" else ui.her.doing,
            Modifier.fillMaxWidth().height(height), contentScale = ContentScale.Fit,
            colorFilter = if (offline) ColorFilter.colorMatrix(ColorMatrix().apply { setToSaturation(0f) }) else null)
        Box(Modifier.fillMaxWidth().padding(horizontal = Paper.Gap)) {
            PaperSheet(Modifier.fillMaxWidth(), Paper.Wood, shade = Paper.WoodShade) {
                Row(Modifier.padding(Paper.Inset), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
                    IconArt(Glyph.Paw, Modifier.size(Paper.Icon), Paper.GoldEdge)
                    Column(Modifier.weight(1f)) {
                        Text(if (offline) "连不上她" else ui.her.doing, style = MaterialTheme.typography.headlineMedium,
                            color = if (offline) Paper.Hot else Paper.Ink)
                        if (ui.her.feeling.isNotBlank()) Text(ui.her.feeling, style = MaterialTheme.typography.bodySmall)
                    }
                    if (!offline && ui.her.since > 0) {
                        val started = java.time.Instant.ofEpochSecond(ui.her.since).atZone(java.time.ZoneId.systemDefault())
                        Text(started.format(java.time.format.DateTimeFormatter.ofPattern("HH:mm 起")),
                            style = MaterialTheme.typography.labelMedium, color = Paper.Ink)
                    }
                }
            }
        }
        Canvas(Modifier.fillMaxWidth().height(Paper.Gap)) {
            val w = Paper.Gap.toPx()
            listOf(.18f, .82f).forEach { x ->
                drawRect(Paper.Wood, Offset(size.width * x, 0f), Size(w, size.height))
                drawLine(Paper.Line, Offset(size.width * x, 0f), Offset(size.width * x, size.height), Paper.Border.toPx())
            }
        }
    }
}

@Composable private fun Meters(her: HerState, offline: Boolean) {
    PaperSheet(Modifier.fillMaxWidth(), shade = Paper.WoodShade) {
        Column(Modifier.padding(Paper.Gap), verticalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
            val levels = her.levels
            Meter("体力", levels.stamina, when { levels.stamina < 30 -> "累了"; levels.stamina < 60 -> "有点累"; else -> "舒服" }, offline)
            Meter("精力", levels.energy, when { levels.energy < 30 -> "困了"; levels.energy < 60 -> "有点困"; else -> "有精神" }, offline)
            Meter("脑子", 100 - levels.clutter, when { levels.clutter > 70 -> "乱了"; levels.clutter > 40 -> "有点乱"; else -> "清醒" }, offline)
            HorizontalDivider(color = Paper.Wood)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                Text("$ ${String.format(Locale.ROOT, "%.2f", her.spent)}", style = MaterialTheme.typography.titleLarge,
                    color = if (offline) Paper.Disabled else Paper.Ink)
                Text("今天花了", color = Paper.Muted, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

@Composable private fun Meter(label: String, value: Int, word: String, offline: Boolean) {
    val largeText = LocalDensity.current.fontScale > 1.3f
    val color = if (offline) Paper.Disabled else Paper.Ink
    val track: @Composable (Modifier) -> Unit = { modifier ->
        Canvas(modifier.height(Paper.MeterHeight).semantics {
            contentDescription = "$label，$value，$word"
            progressBarRangeInfo = ProgressBarRangeInfo(value.toFloat(), 0f..100f)
        }) {
            val r = size.height * .43f
            val width = size.width - 2 * r
            val top = size.height * .3f
            val h = size.height * .4f
            drawRoundRect(Paper.Field, Offset(r, top), Size(width, h), CornerRadius(h / 2))
            repeat(5) { n ->
                drawRect(if (offline) Paper.DeadSand else if (n == 2) Paper.Sky else if (n % 2 == 0) Paper.Sand else Paper.White,
                    Offset(r + width * n / 5, top), Size(width / 5, h))
            }
            drawRoundRect(Paper.WoodShade, Offset(r, top), Size(width, h), CornerRadius(h / 2), style = Stroke(Paper.Border.toPx() / 2))
            val center = Offset(r + width * value / 100, size.height / 2)
            drawCircle(if (offline) Paper.DeadSand else Paper.Gold, r, center)
            drawCircle(if (offline) Paper.Disabled else Paper.GoldEdge, r, center, style = Stroke(Paper.Border.toPx()))
            paw(center, r * .63f, color)
        }
    }
    if (largeText) Column {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) { Text(label, color = color); Text(word, color = color) }
        track(Modifier.fillMaxWidth())
    } else Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
        Text(label, style = MaterialTheme.typography.titleMedium, color = color)
        track(Modifier.weight(1f))
        Text(word, style = MaterialTheme.typography.bodySmall, color = color)
    }
}

private fun clock(at: Long) = java.time.Instant.ofEpochMilli(at).atZone(java.time.ZoneId.systemDefault())
    .format(java.time.format.DateTimeFormatter.ofPattern("HH:mm"))

@Composable private fun HomeAlerts(ui: PhoneUi) {
    val alerts = ui.her.asks + listOfNotNull(
        if (ui.her.errorDetail.isNotBlank() && android.text.format.DateUtils.isToday(ui.her.errorAt))
            clock(ui.her.errorAt) + " · " + ui.her.errorDetail else null,
        if (ui.messages.any { it.delivery != Delivery.Sent }) "有消息没发出去" else null,
        ui.notice.takeIf { it.isNotBlank() },
    )
    if (alerts.isNotEmpty()) NoticeStrip(alerts.joinToString(" · "))
}

@Composable fun NoticeStrip(text: String) {
    PaperSheet(Modifier.fillMaxWidth(), Paper.Alert, line = Paper.Hot, shade = Paper.WoodShade) {
        Row(Modifier.padding(Paper.Inset), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
            IconArt(Glyph.Warning, Modifier.size(Paper.Icon), Paper.Hot)
            Text(text, Modifier.weight(1f), color = Paper.Hot, style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable private fun HomeEntry(settings: Settings, ui: PhoneUi, enter: () -> Unit, configure: () -> Unit,
    history: () -> Unit, entertainment: () -> Unit, works: () -> Unit) {
    if (settings.home) Text(if (ui.running) "放在家里 · ${if (ui.present) "看到你在" else "没看到你"}" else "放在家里 · 已暂停",
        Modifier.fillMaxWidth(), color = Paper.Ink, style = MaterialTheme.typography.bodySmall)
    PaperSheet(Modifier.fillMaxWidth().clip(Paper.Shape).clickable(role = Role.Button,
        onClick = if (settings.server.isBlank()) configure else enter), Paper.Gold, shade = Paper.GoldEdge) {
        Row(Modifier.heightIn(min = Paper.MainButton).padding(Paper.Inset), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(Paper.Gap)) {
            Avatar(Modifier.size(Paper.BigAvatar))
            Text("面对面", Modifier.weight(1f), style = MaterialTheme.typography.titleLarge)
            IconArt(Glyph.Next, Modifier.size(Paper.Icon))
        }
    }
    Row(Modifier.height(IntrinsicSize.Max), horizontalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
        HomeTile("聊过的", Glyph.History, ui.connected, Modifier.weight(1f).fillMaxHeight(), history)
        HomeTile("娱乐", Glyph.Fun, ui.her.funItems.isNotEmpty(), Modifier.weight(1f).fillMaxHeight(), entertainment)
        HomeTile("作品集", Glyph.Works, ui.her.works.isNotEmpty(), Modifier.weight(1f).fillMaxHeight(), works)
    }
}

@Composable private fun HomeTile(text: String, glyph: Glyph, enabled: Boolean, modifier: Modifier, action: () -> Unit) {
    PaperSheet(modifier.clip(Paper.Shape).clickable(enabled = enabled, role = Role.Button, onClick = action),
        line = if (enabled) Paper.Line else Paper.Disabled) {
        Column(Modifier.heightIn(min = Paper.MainButton).padding(Paper.SmallGap), horizontalAlignment = Alignment.CenterHorizontally) {
            IconArt(glyph, Modifier.size(Paper.Icon), if (enabled) Paper.Ink else Paper.Disabled)
            Text(text, style = MaterialTheme.typography.bodySmall, color = if (enabled) Paper.Ink else Paper.Disabled)
        }
    }
}

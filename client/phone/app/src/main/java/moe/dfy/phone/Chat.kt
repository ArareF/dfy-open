package moe.dfy.phone

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.semantics.*
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

@Composable fun ChatBubble(message: ChatMessage, playing: Boolean = false, retry: (String) -> Unit = {}, replay: (String) -> Unit = {}) {
    val hers = message.who == "她"
    Row(Modifier.fillMaxWidth(), horizontalArrangement = if (hers) Arrangement.Start else Arrangement.End,
        verticalAlignment = Alignment.Bottom) {
        if (hers) { Avatar(); Spacer(Modifier.width(Paper.SmallGap)) }
        if (!hers && message.delivery == Delivery.Failed) {
            IconButton(Glyph.Warning, "消息没发出去，点了重发", enabled = true, onClick = { retry(message.id) })
            Spacer(Modifier.width(Paper.SmallGap))
        }
        Column(Modifier.widthIn(max = Paper.PageWidth * Paper.TextWidthFraction).weight(1f, fill = false),
            horizontalAlignment = if (hers) Alignment.Start else Alignment.End) {
            PaperSheet(Modifier.clickable(enabled = hers && message.audio, role = Role.Button, onClickLabel = "重听") { replay(message.id) },
                color = if (hers) Paper.White else Paper.UserBubble,
                line = if (playing) Paper.Playing else if (hers) Paper.Ink else Paper.UserEdge,
                shade = if (hers) Paper.Shade else Paper.UserEdge,
                shape = RoundedCornerShape(Paper.BubbleRadius, Paper.BubbleRadius,
                    if (hers) Paper.BubbleRadius else Paper.TinyGap, if (hers) Paper.TinyGap else Paper.BubbleRadius)) {
                Column(Modifier.padding(Paper.Inset), verticalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
                    if (message.audio && hers) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
                            IconArt(if (playing) Glyph.Voice else Glyph.Play, Modifier.size(Paper.ControlIcon),
                                if (playing) Paper.Playing else Paper.Line)
                            Waveform(playing)
                        }
                        if (message.text.isNotBlank()) HorizontalDivider(Modifier.width(Paper.WaveWidth), color = Paper.Sand)
                    } else if (message.audio) IconArt(Glyph.Mic, Modifier.size(Paper.ControlIcon), Paper.Line)
                    message.attachment?.let { AttachmentRow(it) }
                    if (message.attachment == null || message.text.isNotBlank()) Text(if (message.hearing && message.delivery == Delivery.Sent) "正在听写" else message.text,
                        style = MaterialTheme.typography.bodyLarge)
                }
            }
            if (message.delivery == Delivery.Pending) Text("•••", Modifier.semantics { contentDescription = "还没送到" },
                color = Paper.Muted, style = MaterialTheme.typography.bodySmall)
        }
        if (hers) Spacer(Modifier.width(Paper.Gap))
    }
}

@Composable private fun Waveform(playing: Boolean) {
    var phase by remember { mutableIntStateOf(0) }
    LaunchedEffect(playing) { while (playing) { delay(Paper.MotionMillis.toLong()); phase = (phase + 1) % 7 } }
    Canvas(Modifier.widthIn(max = Paper.WaveWidth).fillMaxWidth().height(Paper.WaveHeight)
        .semantics { contentDescription = if (playing) "正在说话" else "语音" }) {
        val color = if (playing) Paper.Playing else Paper.Muted
        repeat(20) { n ->
            val h = size.height * (.25f + ((n * 7 + phase * 3) % 11) / 15f)
            val x = size.width * (n + .5f) / 20
            drawLine(color, Offset(x, (size.height - h) / 2), Offset(x, (size.height + h) / 2),
                Paper.Border.toPx(), StrokeCap.Round)
        }
    }
}

@Composable fun MoreBubble() {
    var count by remember { mutableIntStateOf(1) }
    LaunchedEffect(Unit) { while (true) { delay(Paper.DotsMillis); count = count % 3 + 1 } }
    Row(verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
        Avatar()
        PaperSheet { Text("·".repeat(count), Modifier.padding(Paper.Inset).width(Paper.Tap)
            .semantics { contentDescription = "她还有话要说" }, style = MaterialTheme.typography.titleLarge) }
    }
}

@Composable fun HistoryPage(ui: PhoneUi, load: () -> Unit) {
    val list = rememberLazyListState()
    var positioned by rememberSaveable { mutableStateOf(false) }
    val date = remember { DateTimeFormatter.ofPattern("M 月 d 日").withZone(ZoneId.systemDefault()) }
    val lines = ui.history.asReversed()
    // 从最新处进入，旧页接在远端，已看着的气泡不会跳走。
    val atOldest by remember { derivedStateOf {
        list.layoutInfo.visibleItemsInfo.lastOrNull()?.index == list.layoutInfo.totalItemsCount - 1
    } }
    LaunchedEffect(atOldest, ui.history.size, ui.historyLoading, ui.connected) {
        if (!positioned && ui.history.isNotEmpty()) {
            list.scrollToItem(0)
            positioned = true
        } else if (atOldest && ui.connected && !ui.historyLoading && !ui.historyEnd) load()
    }
    LazyColumn(Modifier.fillMaxSize(), state = list, reverseLayout = true,
        verticalArrangement = Arrangement.spacedBy(Paper.SmallGap), contentPadding = PaddingValues(vertical = Paper.SmallGap)) {
        items(lines.size, key = { index -> "history:$index" }) { index ->
            val row = lines[index]
            val day = date.format(Instant.ofEpochMilli((row.at * 1000).toLong()))
            val older = lines.getOrNull(index + 1)
            Column(verticalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
                if (older == null || date.format(Instant.ofEpochMilli((older.at * 1000).toLong())) != day) {
                    Text(day, Modifier.align(Alignment.CenterHorizontally).padding(Paper.SmallGap), color = Paper.Ink,
                        style = MaterialTheme.typography.labelMedium)
                }
                val source = when (row.source.lowercase()) { "qq" -> "QQ"; "discord" -> "Discord"; else -> "" }
                if (source.isNotEmpty()) Text(source, style = MaterialTheme.typography.labelSmall, color = Paper.Line,
                    modifier = Modifier.align(if (row.who == "她") Alignment.Start else Alignment.End))
                ChatBubble(ChatMessage("history:$index", row.who, row.text, row.at))
            }
        }
        item("oldest") {
            Text(when { ui.historyLoading -> "读取中"; !ui.connected -> "没连上"; ui.historyEnd -> "没有更早的了"; else -> "更早的" },
                Modifier.fillMaxWidth().padding(Paper.Inset), style = MaterialTheme.typography.bodySmall, color = Paper.Muted)
        }
    }
}

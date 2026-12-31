package moe.dfy.phone

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow

@Composable fun AddButton(expanded: Boolean, enabled: Boolean, click: () -> Unit) {
    val ink = if (enabled) Paper.Ink else Paper.Disabled
    Box(Modifier.size(Paper.Tap).clip(Paper.Shape).clickable(enabled = enabled, onClick = click)
        .semantics { contentDescription = if (expanded) "收起附件" else "添加附件" }, contentAlignment = Alignment.Center) {
        Box(Modifier.size(Paper.Avatar).background(if (expanded) Paper.Sand else Paper.Field, Paper.Shape)
            .border(Paper.Border, ink, Paper.Shape), contentAlignment = Alignment.Center) {
            IconArt(if (expanded) Glyph.Close else Glyph.Plus, Modifier.size(Paper.ControlIcon), ink)
        }
    }
}

@Composable fun AttachmentTray(pick: (AttachmentKind) -> Unit) {
    HorizontalDivider(Modifier.padding(horizontal = Paper.Gap), color = Paper.Sand)
    Row(Modifier.fillMaxWidth().padding(horizontal = Paper.Gap, vertical = Paper.SmallGap)) {
        for (kind in AttachmentKind.entries) {
            val fill = when (kind) {
                AttachmentKind.Photo -> Paper.Sand
                AttachmentKind.Video -> Paper.Alert
                AttachmentKind.File -> Paper.Sky
            }
            Column(Modifier.weight(1f).clip(Paper.TileShape).clickable { pick(kind) }.padding(vertical = Paper.TinyGap),
                horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(Paper.TinyGap)) {
                Box(Modifier.size(Paper.Tap).background(fill, Paper.TileShape), contentAlignment = Alignment.Center) {
                    IconArt(kind.glyph, Modifier.size(Paper.Icon))
                }
                Text(kind.label, style = MaterialTheme.typography.bodyMedium)
            }
        }
    }
}

@Composable fun AttachmentRow(info: AttachmentInfo, progress: Int? = null, remove: (() -> Unit)? = null) {
    Row(if (remove == null) Modifier.widthIn(max = Paper.SceneMax) else Modifier.fillMaxWidth()
        .padding(start = Paper.Inset, top = Paper.SmallGap, end = Paper.TinyGap),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
        Box(Modifier.size(Paper.Tap).clip(Paper.TileShape).background(Paper.Sky), contentAlignment = Alignment.Center) {
            if (info.thumb == null) IconArt(info.kind.glyph, Modifier.size(Paper.Icon))
            else {
                Image(info.thumb.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
                if (info.kind == AttachmentKind.Video) IconArt(Glyph.Movie, Modifier.size(Paper.Icon), Paper.White)
            }
        }
        Column(Modifier.weight(1f, fill = remove != null)) {
            Text(info.name, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
            Text(if (progress == null) info.detail else "发送中 $progress%", maxLines = 1,
                style = MaterialTheme.typography.bodySmall, color = Paper.Muted)
        }
        if (remove != null) Box(Modifier.size(Paper.Tap).clip(Paper.Shape).clickable(onClick = remove)
            .semantics { contentDescription = "移除附件" }, contentAlignment = Alignment.Center) {
            IconArt(Glyph.Close, Modifier.size(Paper.ControlIcon), Paper.Muted)
        }
    }
}

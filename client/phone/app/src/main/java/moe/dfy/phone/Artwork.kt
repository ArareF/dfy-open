package moe.dfy.phone

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.*
import kotlin.math.cos
import kotlin.math.sin

enum class Glyph { Plus, Close, Photo, Movie, Back, Camera, Flip, Mic, Voice, Sound, Lock, Play, More, Moon, Settings, Send, History, Fun, Works, Next, Warning, Paw }

@Composable fun Avatar(modifier: Modifier = Modifier) {
    Image(painterResource(R.drawable.home_avatar), "dfy", modifier.size(Paper.Avatar).clip(CircleShape))
}

@Composable fun IconButton(
    glyph: Glyph, label: String, modifier: Modifier = Modifier, active: Boolean? = null,
    enabled: Boolean = true, live: Boolean = false, onClick: () -> Unit,
) {
    PaperSheet(modifier.sizeIn(minWidth = Paper.Tap, minHeight = Paper.Tap)
        .semantics { contentDescription = label; if (active != null) stateDescription = if (active) "开着" else "关着" }
        .clip(Paper.Shape).clickable(enabled = enabled, role = Role.Button, onClick = onClick),
        color = if (active == true) Paper.Gold else Paper.White, line = if (enabled) Paper.Line else Paper.Disabled,
        shade = if (active == true) Paper.GoldEdge else Paper.Shade) {
        Box(Modifier.defaultMinSize(Paper.Tap, Paper.Tap), contentAlignment = Alignment.Center) {
            IconArt(glyph, Modifier.size(Paper.Icon), if (glyph == Glyph.Warning) Paper.Hot else if (enabled && active != false) Paper.Ink else Paper.Disabled, off = active == false)
            if (live) Canvas(Modifier.align(Alignment.TopEnd).padding(Paper.TinyGap).size(Paper.Dot)) { drawCircle(Paper.Playing) }
        }
    }
}

@Composable fun IconArt(glyph: Glyph, modifier: Modifier = Modifier, color: Color = Paper.Ink, off: Boolean = false) {
    Canvas(modifier) {
        scale(size.width / 32f, size.height / 32f, Offset.Zero) {
            val stroke = Stroke(2.5f, cap = StrokeCap.Round, join = StrokeJoin.Round)
            fun path(vararg xy: Float) {
                drawPath(Path().apply { moveTo(xy[0], xy[1]); for (i in 2 until xy.size step 2) lineTo(xy[i], xy[i + 1]) }, color, style = stroke)
            }
            when (glyph) {
                Glyph.Lock -> {
                    drawRoundRect(color, Offset(5f, 13f), Size(22f, 16f), CornerRadius(4f), style = stroke)
                    drawArc(color, 180f, 180f, false, Offset(10f, 3f), Size(12f, 20f), style = stroke)
                    path(16f, 20f, 16f, 23f)
                }
                Glyph.More -> for (i in 0..2) drawCircle(color, 2.4f, Offset(7f + i * 9f, 16f))
                Glyph.Play -> path(9f, 5f, 26f, 16f, 9f, 27f, 9f, 5f)
                Glyph.Plus -> { path(4f, 16f, 28f, 16f); path(16f, 4f, 16f, 28f) }
                Glyph.Close -> { path(7f, 7f, 25f, 25f); path(25f, 7f, 7f, 25f) }
                Glyph.Photo -> {
                    drawRoundRect(color, Offset(2f, 4f), Size(28f, 24f), CornerRadius(4f), style = stroke)
                    drawCircle(color, 3f, Offset(21f, 11f))
                    path(3f, 22f, 11f, 14f, 19f, 22f, 24f, 17f, 29f, 22f)
                }
                Glyph.Movie -> {
                    drawRoundRect(color, Offset(2f, 5f), Size(28f, 22f), CornerRadius(5f), style = stroke)
                    drawPath(Path().apply { moveTo(13f, 10f); lineTo(23f, 16f); lineTo(13f, 22f); close() }, color)
                }
                Glyph.Back -> path(21f, 4f, 9f, 16f, 21f, 28f)
                Glyph.Next -> path(11f, 4f, 23f, 16f, 11f, 28f)
                Glyph.Camera -> { drawRoundRect(color, Offset(3f, 7f), Size(18f, 18f), CornerRadius(2f), style = stroke); path(21f, 12f, 29f, 7f, 29f, 25f, 21f, 20f) }
                Glyph.Flip -> {
                    drawArc(color, 190f, 140f, false, Offset(4f, 4f), Size(24f, 24f), style = stroke)
                    drawArc(color, 10f, 140f, false, Offset(4f, 4f), Size(24f, 24f), style = stroke)
                    path(28f, 3f, 27f, 11f, 19f, 10f)
                    path(4f, 29f, 5f, 21f, 13f, 22f)
                }
                Glyph.Mic -> {
                    drawRoundRect(color, Offset(11f, 3f), Size(10f, 18f), CornerRadius(5f), style = stroke)
                    drawArc(color, 0f, 180f, false, Offset(6f, 9f), Size(20f, 18f), style = stroke)
                    path(16f, 27f, 16f, 31f); path(11f, 31f, 21f, 31f)
                }
                Glyph.Voice -> {
                    path(3f, 11f, 9f, 11f, 17f, 4f, 17f, 28f, 9f, 21f, 3f, 21f, 3f, 11f)
                    drawArc(color, -55f, 110f, false, Offset(13f, 7f), Size(14f, 18f), style = stroke)
                    drawArc(color, -55f, 110f, false, Offset(12f, 2f), Size(22f, 28f), style = stroke)
                }
                Glyph.Sound -> {
                    drawRoundRect(color, Offset(8f, 2f), Size(16f, 28f), CornerRadius(3f), style = stroke)
                    path(12f, 20f, 12f, 13f, 16f, 10f, 20f, 13f, 20f, 20f); path(13f, 26f, 19f, 26f)
                }
                Glyph.Moon -> drawPath(Path().apply {
                    moveTo(21f, 3f); cubicTo(2f, 1f, 0f, 28f, 19f, 29f)
                    cubicTo(25f, 29f, 29f, 25f, 30f, 20f); cubicTo(14f, 24f, 11f, 11f, 21f, 3f)
                }, color, style = stroke)
                Glyph.Settings -> {
                    drawCircle(color, 9f, Offset(16f, 16f), style = stroke)
                    drawCircle(color, 3.5f, Offset(16f, 16f), style = stroke)
                    repeat(8) { val a = it * Math.PI / 4; path(16f + cos(a).toFloat() * 11, 16f + sin(a).toFloat() * 11, 16f + cos(a).toFloat() * 15, 16f + sin(a).toFloat() * 15) }
                }
                Glyph.Send -> { path(2f, 12f, 29f, 3f, 20f, 30f, 14f, 19f, 2f, 12f); path(14f, 19f, 29f, 3f) }
                Glyph.History -> { drawRoundRect(color, Offset(3f, 4f), Size(26f, 21f), CornerRadius(6f), style = stroke); path(8f, 25f, 7f, 30f, 16f, 25f); path(9f, 11f, 23f, 11f); path(9f, 18f, 19f, 18f) }
                Glyph.Fun -> {
                    drawRoundRect(color, Offset(2f, 7f), Size(28f, 20f), CornerRadius(7f), style = stroke)
                    path(7f, 17f, 15f, 17f); path(11f, 13f, 11f, 21f)
                    drawCircle(color, 1.8f, Offset(22f, 14f)); drawCircle(color, 1.8f, Offset(25f, 20f))
                }
                Glyph.Works -> {
                    path(3f, 27f, 3f, 5f, 13f, 5f, 17f, 10f, 29f, 10f, 29f, 27f, 3f, 27f)
                    path(9f, 17f, 23f, 17f); path(9f, 22f, 19f, 22f)
                }
                Glyph.Warning -> { path(16f, 2f, 31f, 29f, 1f, 29f, 16f, 2f); path(16f, 11f, 16f, 19f); drawCircle(color, 1.5f, Offset(16f, 24f)) }
                Glyph.Paw -> paw(Offset(16f, 16f), 14f, color)
            }
            if (off) path(3f, 3f, 29f, 29f)
        }
    }
}

internal fun DrawScope.paw(center: Offset, radius: Float, color: Color) {
    drawOval(color, center + Offset(-radius * .45f, 0f), Size(radius * .9f, radius * .7f))
    listOf(Offset(-.65f, -.13f), Offset(-.25f, -.55f), Offset(.25f, -.55f), Offset(.65f, -.13f)).forEach {
        drawCircle(color, radius * .2f, center + it * radius)
    }
}

@Composable fun SkyBackdrop(night: Boolean, offline: Boolean, dunes: Boolean) {
    Canvas(Modifier.fillMaxSize()) {
        val sky = if (offline) Paper.DeadSky else if (night) Paper.Night else Paper.Sky
        val sand = if (offline) Paper.DeadSand else if (night) Paper.NightSand else Paper.Sand
        drawRect(Brush.verticalGradient(listOf(sky, if (offline) Paper.DeadLight else if (night) Paper.NightLight else Paper.SkyLight)))
        fun cloud(x: Float, y: Float, width: Float) {
            val c = Paper.White.copy(alpha = if (night || offline) .16f else .85f)
            drawOval(c, Offset(x, y), Size(width, width * .18f))
            drawCircle(c, width * .15f, Offset(x + width * .3f, y))
            drawCircle(c, width * .12f, Offset(x + width * .56f, y + width * .01f))
        }
        cloud(size.width * .04f, size.height * .08f, size.width * .31f)
        cloud(size.width * .6f, size.height * .16f, size.width * .3f)
        cloud(size.width * .76f, size.height * .4f, size.width * .3f)
        if (night && !offline) {
            val moon = Offset(size.width * .13f, size.height * .07f)
            drawCircle(Paper.Live, size.width * .045f, moon)
            drawCircle(sky, size.width * .04f, moon + Offset(size.width * .025f, -size.width * .015f))
        }
        listOf(.22f to .12f, .89f to .18f, .06f to .33f, .96f to .31f, .72f to .05f).forEach { (x, y) ->
            val c = Offset(size.width * x, size.height * y)
            drawLine(Paper.White, c - Offset(0f, 4f), c + Offset(0f, 4f), 2f)
            drawLine(Paper.White, c - Offset(4f, 0f), c + Offset(4f, 0f), 2f)
        }
        if (!dunes) return@Canvas
        drawOval(sand.copy(alpha = .7f), Offset(size.width * .15f, size.height * .49f), Size(size.width * 1.4f, size.height))
        drawOval(sand, Offset(-size.width * .55f, size.height * .52f), Size(size.width * 2f, size.height * 1.3f))
    }
}

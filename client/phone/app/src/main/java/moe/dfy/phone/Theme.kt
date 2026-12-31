package moe.dfy.phone

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawOutline
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.LineHeightStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

object Paper {
    val Sky = Color(0xFFCFE6FF)
    val SkyLight = Color(0xFFE6F2FF)
    val Night = Color(0xFF202A50)
    val NightLight = Color(0xFF4E5278)
    val NightSand = Color(0xFF576BA4)
    val DeadSky = Color(0xFFCCD0DA)
    val DeadLight = Color(0xFFE0E1E6)
    val DeadSand = Color(0xFFD4CABE)
    val Sand = Color(0xFFF8E4B4)
    val White = Color(0xFFFFFCF3)
    val Ink = Color(0xFF684329)
    val Muted = Color(0xFF997C5D)
    val Line = Color(0xFF8B592E)
    val Gold = Color(0xFFFFCB50)
    val GoldEdge = Color(0xFFD79827)
    val Field = Color(0xFFFAF6E9)
    val UserBubble = Color(0xFFFFF2CF)
    val UserEdge = Color(0xFFD9B464)
    val Shade = Color(0xFFB4CDDF)
    val Wood = Color(0xFFECB77B)
    val WoodShade = Color(0xFFC99057)
    val Hot = Color(0xFFC34A27)
    val Playing = Color(0xFFF4703E)
    val Alert = Color(0xFFFFE5D7)
    val Disabled = Color(0xFFB4A791)
    val Live = Color(0xFFFFE598)
    val Radius = 22.dp
    val BubbleRadius = 18.dp
    val Shape = RoundedCornerShape(Radius)
    val Gap = 16.dp
    val SmallGap = 8.dp
    val TinyGap = 4.dp
    val Inset = 12.dp
    val Border = 2.dp
    val Lip = 4.dp
    val Tap = 48.dp
    val CancelSlide = 56.dp
    val Icon = 25.dp
    val Avatar = 36.dp
    val BigAvatar = 46.dp
    val MainButton = 64.dp
    val SceneHeight = 240.dp
    val SceneMin = 160.dp
    val SceneMax = 300.dp
    val PreviewWidth = 204.dp
    val TileGap = 6.dp
    val PreviewHeight = 204.dp
    val SmallPanel = (Tap + TileGap) * 3
    val TileShape = RoundedCornerShape(Gap)
    val ControlIcon = 22.dp
    val Hairline = 1.dp
    val Recording = Color(0xFFBD402A)
    const val MiniBars = 4
    const val PendingDots = 3
    const val CapturePulse = 800
    val PageWidth = 660.dp
    val HomeWidth = 1000.dp
    val SettingControlMax = 200.dp
    val CompactHeight = 380.dp
    val Landscape = 600.dp
    val MeterHeight = 32.dp
    val WaveHeight = 24.dp
    val WaveWidth = 164.dp
    val Dot = 8.dp
    val TextWidthFraction = .86f
    val MotionMillis = 160
    const val DotsMillis = 420L
    val Font = FontFamily(Font(R.font.tangyuan))
    val Body = TextStyle(fontFamily = Font, fontSize = 18.sp, lineHeight = 27.sp)
    // 输入框会裁剪行框之外的笔画，保留首尾两行的留白。
    val ComposerText = Body.copy(color = Ink, lineHeightStyle = LineHeightStyle(
        alignment = LineHeightStyle.Alignment.Center, trim = LineHeightStyle.Trim.None))
}

@Composable fun PhoneTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = lightColorScheme(primary = Paper.Ink, onPrimary = Paper.White,
        primaryContainer = Paper.Gold, onPrimaryContainer = Paper.Ink, surface = Paper.White,
        onSurface = Paper.Ink, background = Paper.Sky, onBackground = Paper.Ink,
        secondaryContainer = Paper.Sand, surfaceContainerHighest = Paper.Field, outline = Paper.Line, error = Paper.Hot),
        typography = Typography(
            headlineLarge = TextStyle(fontFamily = Paper.Font, fontSize = 32.sp, lineHeight = 40.sp),
            headlineMedium = TextStyle(fontFamily = Paper.Font, fontSize = 26.sp, lineHeight = 34.sp),
            titleLarge = TextStyle(fontFamily = Paper.Font, fontSize = 22.sp, lineHeight = 30.sp),
            titleMedium = TextStyle(fontFamily = Paper.Font, fontSize = 18.sp, lineHeight = 26.sp),
            bodyLarge = Paper.Body,
            bodyMedium = TextStyle(fontFamily = Paper.Font, fontSize = 16.sp, lineHeight = 24.sp),
            bodySmall = TextStyle(fontFamily = Paper.Font, fontSize = 14.sp, lineHeight = 21.sp),
            labelLarge = TextStyle(fontFamily = Paper.Font, fontSize = 16.sp, lineHeight = 22.sp),
            labelMedium = TextStyle(fontFamily = Paper.Font, fontSize = 14.sp, lineHeight = 20.sp),
        )) { CompositionLocalProvider(LocalContentColor provides Paper.Ink, content = content) }
}

@Composable fun PaperSheet(
    modifier: Modifier = Modifier, color: Color = Paper.White, line: Color = Paper.Line,
    shade: Color = Paper.Shade, shape: RoundedCornerShape = Paper.Shape,
    content: @Composable () -> Unit,
) {
    Surface(modifier.padding(bottom = Paper.Lip).drawBehind {
        translate(top = Paper.Lip.toPx()) { drawOutline(shape.createOutline(size, layoutDirection, this), shade) }
    }, shape = shape, color = color, contentColor = Paper.Ink, border = BorderStroke(Paper.Border, line), content = content)
}

@Composable fun PaperCard(modifier: Modifier = Modifier, color: Color = Paper.White, content: @Composable ColumnScope.() -> Unit) {
    PaperSheet(modifier, color) {
        Column(Modifier.padding(Paper.Gap), verticalArrangement = Arrangement.spacedBy(Paper.SmallGap), content = content)
    }
}

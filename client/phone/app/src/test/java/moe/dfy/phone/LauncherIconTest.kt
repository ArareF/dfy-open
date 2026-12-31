package moe.dfy.phone

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.drawable.AdaptiveIconDrawable
import android.graphics.drawable.BitmapDrawable
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [36], qualifiers = "xxhdpi")
class LauncherIconTest {
    @Test fun launcherLoadsSharpLayers() {
        val app = RuntimeEnvironment.getApplication()
        val launch = checkNotNull(app.packageManager.getLaunchIntentForPackage(app.packageName))
        val icon = app.packageManager.getActivityIcon(launch) as AdaptiveIconDrawable
        for (layer in listOf(icon.background, icon.foreground)) check((layer as BitmapDrawable).bitmap.width == 324)
        val bitmap = Bitmap.createBitmap(228, 228, Bitmap.Config.ARGB_8888)
        icon.setBounds(0, 0, 228, 228)
        icon.draw(Canvas(bitmap))
        File("build/icon-qa").apply { mkdirs() }.resolve("launcher.png").outputStream().use {
            bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)
        }
    }
}

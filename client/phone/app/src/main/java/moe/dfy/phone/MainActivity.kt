package moe.dfy.phone

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue

class MainActivity : ComponentActivity() {
    private val model get() = (application as PhoneApp).model
    private var mini by androidx.compose.runtime.mutableStateOf(false)
    private var afterPermission: () -> Unit = {}
    private val permission = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { result ->
        val switches = model.settings.value.switches
        model.switch(switches.copy(mic = switches.mic && result[Manifest.permission.RECORD_AUDIO] != false,
            picture = switches.picture && result[Manifest.permission.CAMERA] != false))
        if (result[Manifest.permission.CAMERA] == false || result[Manifest.permission.RECORD_AUDIO] == false)
            model.notice("未授权的摄像头或麦克风会保持关闭，仍然可以打字。")
        afterPermission()
    }
    private val projection = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        model.selecting = false
        if (result.resultCode == RESULT_OK) {
            model.switch(model.settings.value.switches.copy(sound = true))
            model.enter()
            startForegroundService(Intent(this, SenseService::class.java).putExtra("projection", result.data!!))
        } else {
            if (!model.ui.value.face) enableSensors(enter = true)
            model.notice("没有开启设备里的声音。")
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            val ui by model.ui.collectAsState()
            val settings by model.settings.collectAsState()
            PhoneTheme {
                PhoneRoute(model, ui, settings, this, mini = mini, enter = {
                    enableSensors(enter = true)
                }, startHome = { enableSensors() }, stop = {
                    model.exit()
                    stopService(Intent(this, SenseService::class.java))
                }, sound = {
                    if (settings.switches.sound && ui.soundGranted) model.switch(settings.switches.copy(sound = false))
                    else requestPermissionsThen(listOf(Manifest.permission.RECORD_AUDIO)) {
                        if (allowed(Manifest.permission.RECORD_AUDIO)) {
                            model.selecting = true
                            projection.launch(getSystemService(MediaProjectionManager::class.java).createScreenCaptureIntent())
                        }
                    }
                }, microphone = {
                    if (settings.switches.mic) model.switch(settings.switches.copy(mic = false))
                    else requestPermissionsThen(listOf(Manifest.permission.RECORD_AUDIO)) {
                        model.switch(model.settings.value.switches.copy(mic = allowed(Manifest.permission.RECORD_AUDIO)))
                        if (allowed(Manifest.permission.RECORD_AUDIO)) startForegroundService(Intent(this, SenseService::class.java))
                    }
                }, picture = {
                    if (settings.switches.picture) model.switch(settings.switches.copy(picture = false))
                    else requestPermissionsThen(listOf(Manifest.permission.CAMERA)) {
                        model.switch(model.settings.value.switches.copy(picture = allowed(Manifest.permission.CAMERA)))
                        if (allowed(Manifest.permission.CAMERA)) startForegroundService(Intent(this, SenseService::class.java))
                    }
                }, talk = { held ->
                    if (allowed(Manifest.permission.RECORD_AUDIO) && ui.running) model.recording(held)
                    else if (held) requestPermissionsThen(listOf(Manifest.permission.RECORD_AUDIO)) {
                        startForegroundService(Intent(this, SenseService::class.java))
                        model.notice("授权后，再按住说话。")
                    }
                })
            }
        }
    }

    private fun allowed(name: String) = checkSelfPermission(name) == PackageManager.PERMISSION_GRANTED
    private fun requestPermissionsThen(wanted: List<String>, action: () -> Unit) {
        val permissions = buildList {
            addAll(wanted)
            if (wanted.isNotEmpty() && Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)
        }.filterNot(::allowed)
        afterPermission = action
        if (permissions.isEmpty()) action() else permission.launch(permissions.toTypedArray())
    }
    private fun enableSensors(enter: Boolean = false) {
        val switches = model.settings.value.switches
        requestPermissionsThen(buildList {
            if (!switches.private && switches.mic) add(Manifest.permission.RECORD_AUDIO)
            if (!switches.private && switches.picture) add(Manifest.permission.CAMERA)
        }) {
            if (enter) model.enter()
            startForegroundService(Intent(this, SenseService::class.java))
        }
    }

    override fun onPause() {
        super.onPause()
        if (model.ui.value.recording) model.cancelRecording()
    }

    override fun onUserLeaveHint() {
        super.onUserLeaveHint()
        val ui = model.ui.value
        if (!getSystemService(PowerManager::class.java).isInteractive || !ui.face || ui.feed == null || model.settings.value.switches.private ||
            ui.recording || model.selecting || !packageManager.hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)) return
        val feed = ui.feed
        val portrait = (feed.sensor + window.decorView.display.rotation * 90) % 180 != 0
        val ratio = if (portrait) android.util.Rational(feed.height, feed.width) else android.util.Rational(feed.width, feed.height)
        if (ratio.toFloat() in 0.42f..2.39f) {
            enterPictureInPictureMode(android.app.PictureInPictureParams.Builder().setAspectRatio(ratio).build())
        }
    }

    override fun onPictureInPictureModeChanged(on: Boolean, configuration: android.content.res.Configuration) {
        super.onPictureInPictureModeChanged(on, configuration)
        mini = on
    }

    override fun onStop() {
        super.onStop()
        // 熄屏保留面对面；切到别的应用、离开页面则不算在前面。
        if (!isChangingConfigurations && getSystemService(PowerManager::class.java).isInteractive)
            model.exit(reset = !model.selecting)
    }
}

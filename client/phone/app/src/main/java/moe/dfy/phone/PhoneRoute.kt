package moe.dfy.phone

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.view.WindowManager
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONException
import java.io.IOException
import java.time.LocalTime

@Composable fun PhoneRoute(
    model: PhoneModel, ui: PhoneUi, settings: Settings, activity: Activity,
    enter: () -> Unit, startHome: () -> Unit, stop: () -> Unit, sound: () -> Unit, talk: (Boolean) -> Unit,
    microphone: () -> Unit, picture: () -> Unit, mini: Boolean = false,
) {
    var page by rememberSaveable { mutableStateOf(PhonePage.Home) }
    var draft by rememberSaveable { mutableStateOf("") }
    var choosing by rememberSaveable { mutableStateOf<AttachmentKind?>(null) }
    var selectionLimit by rememberSaveable { mutableLongStateOf(0L) }
    fun selected(uri: Uri?) {
        model.selecting = false
        val kind = choosing ?: return
        choosing = null
        if (!model.ui.value.face) enter()
        if (uri != null) model.attachments.pick(uri, kind, selectionLimit)
    }
    val mediaPicker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia(), ::selected)
    val filePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument(), ::selected)
    fun pick(kind: AttachmentKind) {
        model.selecting = true
        choosing = kind
        selectionLimit = ui.her.attachmentLimit
        when (kind) {
            AttachmentKind.Photo -> mediaPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
            AttachmentKind.Video -> mediaPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.VideoOnly))
            AttachmentKind.File -> filePicker.launch(arrayOf("*/*"))
        }
    }
    var hour by remember { mutableIntStateOf(LocalTime.now().hour) }
    LaunchedEffect(Unit) { while (true) { hour = LocalTime.now().hour; delay(60_000) } }
    val back = { model.exit(reset = true); page = PhonePage.Home }
    BackHandler(page != PhonePage.Home || ui.face, back)
    val shownPage = if (ui.face) PhonePage.Face else page
    var settingsUi by remember { mutableStateOf(SettingsUi()) }
    val scope = rememberCoroutineScope()
    val updates = remember { Updates(activity.applicationContext, model.wire.http) { model.settings.value } }
    var release by remember { mutableStateOf<Release?>(null) }
    var downloaded by remember { mutableStateOf(false) }
    var resting by remember(ui.face, mini, settings.switches.private) { mutableStateOf(false) }
    DisposableEffect(ui.face, settings.powerSaving, resting) {
        val previous = activity.window.attributes.screenBrightness
        if (ui.face && (settings.powerSaving || resting)) activity.window.attributes = activity.window.attributes.apply {
            screenBrightness = PhoneConfig.REST_BRIGHTNESS
        }
        onDispose { activity.window.attributes = activity.window.attributes.apply { screenBrightness = previous } }
    }
    DisposableEffect(ui.face) {
        if (ui.face) activity.window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        onDispose { activity.window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) }
    }
    LaunchedEffect(settings.server) {
        release = null; downloaded = false
        model.updateAvailable(false)
        if (settings.server.isNotBlank()) {
            try {
                release = updates.latest()
                model.updateAvailable(release != null)
                settingsUi = settingsUi.copy(updateLabel = if (release == null) "检查更新" else "下载新版")
            } catch (failure: IOException) { settingsUi = settingsUi.copy(message = "没连上，请再试一次。") }
            catch (failure: JSONException) { settingsUi = settingsUi.copy(message = "暂时取不到新版。") }
            catch (failure: IllegalArgumentException) { settingsUi = settingsUi.copy(message = failure.message!!) }
        }
    }
    val save: (Settings, Boolean) -> Unit = { value, done ->
        try {
            model.save(value)
            if (!value.home && settings.home) stop()
            if (value.home && !ui.running) startHome()
            settingsUi = settingsUi.copy(message = "已保存")
            if (done) page = PhonePage.Home
        } catch (failure: IllegalArgumentException) { settingsUi = settingsUi.copy(message = failure.message!!) }
    }
    fun open(url: String) {
        val uri = Uri.parse(url)
        if (uri.scheme !in listOf("http", "https") || uri.host.isNullOrBlank()) model.notice("这个地址打不开。")
        else activity.startActivity(Intent(Intent.ACTION_VIEW, uri))
    }
    if (mini && ui.face) {
        Box(Modifier.fillMaxSize().background(Color.Black), contentAlignment = Alignment.Center) {
            if (!settings.switches.private && settings.switches.picture)
                CameraPreview(ui, Modifier.fillMaxSize(), true, settings.powerSaving) {}
        }
        return
    }
    val updateText = if (settingsUi.busy) settingsUi.message else settingsUi.updateLabel
    Box(Modifier.fillMaxSize()) {
        PhoneScreen(ui.copy(updateText = updateText), settings, shownPage, hour < 6 || hour >= 18, draft, { draft = it },
            PhoneActions(enter = enter, configure = { model.exit(); page = PhonePage.Settings },
                history = { model.exit(); model.history(true); page = PhonePage.History }, loadHistory = { model.history() },
                entertainment = { model.exit(); page = PhonePage.Fun }, works = { model.exit(); page = PhonePage.Works },
                open = ::open, back = back,
                save = { save(it, true) }, toggleHome = { value -> if (ui.running) stop() else save(value, false) },
                packages = {
                    val show = !settingsUi.showPackages
                    val packages = if (show) activity.packageManager.queryIntentActivities(
                        Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER), 0)
                        .distinctBy { it.activityInfo.packageName }.filter { it.activityInfo.packageName != activity.packageName }
                        .map { it.activityInfo.packageName to it.loadLabel(activity.packageManager).toString() }.sortedBy { it.second }
                    else settingsUi.packages
                    settingsUi = settingsUi.copy(showPackages = show, packages = packages)
                }, update = {
                    if (!settingsUi.busy) scope.launch {
                        settingsUi = settingsUi.copy(busy = true, message = "检查中…")
                        try {
                            if (downloaded) {
                                if (!updates.install(activity)) settingsUi = settingsUi.copy(message = "请允许安装，再点一次。", updateLabel = "允许安装")
                            } else if (release != null) {
                                updates.download(release!!) { progress -> settingsUi = settingsUi.copy(message = "下载中 $progress%") }
                                downloaded = true
                                settingsUi = settingsUi.copy(message = "下载好了。", updateLabel = "安装新版")
                            } else {
                                release = updates.latest()
                                model.updateAvailable(release != null)
                                settingsUi = settingsUi.copy(message = if (release == null) "已经是最新版。" else "有新版 ${release!!.version}",
                                    updateLabel = if (release == null) "检查更新" else "下载新版")
                            }
                        } catch (failure: IOException) {
                            settingsUi = settingsUi.copy(message = "没连上，请再试一次。",
                                updateLabel = if (release != null && !downloaded) "重试下载" else settingsUi.updateLabel)
                        }
                        catch (failure: JSONException) { settingsUi = settingsUi.copy(message = "暂时取不到新版。") }
                        catch (failure: IllegalArgumentException) { settingsUi = settingsUi.copy(message = failure.message!!) }
                        finally { settingsUi = settingsUi.copy(busy = false) }
                    }
                }, face = FaceActions(back, picture, microphone,
                    voice = { model.switch(settings.switches.copy(voice = !settings.switches.voice)) }, sound = sound,
                    rest = { resting = true }, knock = model::knock, retryCamera = { model.retryCamera() },
                    privacy = { model.switch(settings.switches.copy(private = !settings.switches.private)) },
                    send = model::text, talk = { held ->
                        if (held) {
                            val before = draft
                            model.withDraft(before) { if (draft == before) draft = "" }
                        }
                        talk(held)
                    }, cancelTalk = model::cancelRecording, retry = model::retry,
                    flipCamera = model::flipCamera, replay = model::replay, pick = ::pick,
                    attachment = model.attachments.draft, remove = model.attachments::clear, upload = model.attachments::send)), settingsUi)
        if (resting) {
            BackHandler { resting = false }
            Box(Modifier.fillMaxSize().background(Color.Black).clickable(onClickLabel = "恢复亮屏") { resting = false })
        }
    }
}

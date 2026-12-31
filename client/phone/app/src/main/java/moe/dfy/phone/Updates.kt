package moe.dfy.phone

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.io.IOException

data class Release(val version: String, val file: String)

class Updates(private val context: Context, private val http: OkHttpClient, private val settings: () -> moe.dfy.phone.Settings) {
    private val folder get() = File(context.cacheDir, "updates").apply { mkdirs() }
    private val apk get() = File(folder, "phone.apk")
    private fun origin(): String {
        val uri = Uri.parse(settings().server)
        return "${if (uri.scheme == "wss") "https" else "http"}://${uri.encodedAuthority}"
    }
    private fun request(path: String) = Request.Builder().url(origin() + path).build()

    suspend fun latest(): Release? = withContext(Dispatchers.IO) {
        http.newCall(request("/client/latest.json?kind=phone")).execute().use { response ->
            if (!response.isSuccessful) throw IOException("没有取到更新信息。")
            val value = JSONObject(response.body!!.string())
            val release = Release(value.getString("version"), value.getString("file"))
            require(release.file.endsWith(".apk") && '/' !in release.file && '\\' !in release.file) { "安装包文件名不正确。" }
            if (release.version <= BuildConfig.VERSION_NAME) null else release
        }
    }

    suspend fun download(release: Release, progress: (Int) -> Unit) = withContext(Dispatchers.IO) {
        apk.delete()
        val partial = File(folder, "phone.part")
        try {
            http.newCall(request("/client/${Uri.encode(release.file)}")).execute().use { response ->
                if (!response.isSuccessful) throw IOException("安装包没能下载。")
                val body = response.body!!
                val length = body.contentLength()
                body.byteStream().use { input -> partial.outputStream().use { output ->
                    val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
                    var total = 0L
                    while (true) {
                        val size = input.read(buffer)
                        if (size < 0) break
                        output.write(buffer, 0, size)
                        total += size
                        if (length > 0) progress((total * 100 / length).toInt())
                    }
                    if (length >= 0 && total != length) throw IOException("安装包没有下载完整。")
                } }
            }
            val info = context.packageManager.getPackageArchiveInfo(partial.path, 0)
                ?: throw IOException("安装包无法识别。")
            require(info.packageName == context.packageName && info.longVersionCode > BuildConfig.VERSION_CODE) { "安装包不是较新的dfy。" }
            if (!partial.renameTo(apk)) throw IOException("安装包没能保存。")
        } finally { partial.delete() }
    }

    fun install(activity: Activity): Boolean {
        if (!activity.packageManager.canRequestPackageInstalls()) {
            activity.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${activity.packageName}")))
            return false
        }
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.updates", apk)
        activity.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
        return true
    }

    companion object {
        fun clean(context: Context) { File(context.cacheDir, "updates").listFiles()?.forEach { it.delete() } }
    }
}

class UpdatedReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) { Updates.clean(context) }
}

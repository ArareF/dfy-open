package moe.dfy.phone

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.graphics.ImageFormat
import android.graphics.Matrix
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CameraAccessException
import android.media.FaceDetector
import android.media.Image
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.util.Size
import android.view.Surface
import android.view.WindowManager
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeoutOrNull
import java.io.ByteArrayOutputStream
import java.util.concurrent.Executors
import kotlin.math.abs

enum class CameraState { Off, Opening, Ready, Failed }

// 两路用同一个原生输出尺寸。先保整幅视野，再挑接近目标的分辨率。
fun cameraSize(images: Array<Size>, previews: Array<Size>): Size? {
    val ratio = PhoneConfig.CAMERA_WIDTH.toDouble() / PhoneConfig.CAMERA_HEIGHT
    val pixels = PhoneConfig.CAMERA_WIDTH * PhoneConfig.CAMERA_HEIGHT
    return images.filter { it in previews && it.width <= PhoneConfig.IMAGE_WIDTH && it.height <= PhoneConfig.IMAGE_HEIGHT }
        .minWithOrNull(compareBy({ abs(it.width.toDouble() / it.height - ratio) }, { abs(it.width * it.height - pixels) }))
}

class CameraFeed(val turn: Int, val width: Int, val height: Int, val sensor: Int, val front: Boolean,
    val surfaceChanged: (Surface, Boolean) -> Unit)

class Camera(private val context: Context, private val receive: (CameraFeed, Bitmap, FrameUse) -> Unit,
    private val state: (CameraState, String, CameraFeed?) -> Unit) {
    private val thread = HandlerThread("phone-camera").apply { start() }
    private val handler = Handler(thread.looper)
    private val converter = Executors.newSingleThreadExecutor()
    @Volatile private var converting = false
    private var camera: CameraDevice? = null
    private var reader: ImageReader? = null
    @Volatile private var generation = 0
    @Volatile var active = false
        private set
    @Volatile var plan = CameraPlan()
    @Volatile private var frontCamera = true
    @Volatile private var failed = false
    fun current(feed: CameraFeed) = generation == feed.turn
    private var lastFrame = 0L
    private var restarts = 0
    private var streaming = false
    private val watchdog = object : Runnable {
        override fun run() = synchronized(this@Camera) {
            if (!active) return@synchronized
            val deadline = if (streaming) PhoneConfig.CAMERA_STALL else PhoneConfig.CAMERA_DEAD
            if (android.os.SystemClock.elapsedRealtime() - lastFrame < deadline * 1000) {
                handler.postDelayed(this, 1000)
                Unit
            } else if (restarts < PhoneConfig.CAMERA_RETRIES) {
                val attempts = restarts + 1
                stop()
                restarts = attempts
                start(frontCamera)
            } else error("镜头中断，点此重开")
        }
    }
    private var preview: Surface? = null
    private var sessionId = 0
    @Volatile private var snapshot: CompletableDeferred<Bitmap?>? = null

    // 开和关都排到摄像头自己的线程上，不跟它的回调抢
    @Synchronized fun start(front: Boolean) {
        if (frontCamera != front) { stop(); frontCamera = front }
        if (active || failed) return
        active = true
        val turn = ++generation
        state(CameraState.Opening, "", null)
        handler.post { if (turn == generation) open(turn) }
    }

    @SuppressLint("MissingPermission")
    private fun open(turn: Int) {
        streaming = false
        lastFrame = android.os.SystemClock.elapsedRealtime()
        handler.postDelayed(watchdog, 1000)
        val manager = context.getSystemService(CameraManager::class.java)
        try {
            val ids = manager.cameraIdList
            if (ids.isEmpty()) { active = false; error("这台手机没有可用的摄像头。"); return }
            val facing = if (frontCamera) CameraCharacteristics.LENS_FACING_FRONT else CameraCharacteristics.LENS_FACING_BACK
            val id = ids.firstOrNull { manager.getCameraCharacteristics(it).get(CameraCharacteristics.LENS_FACING) == facing }
                ?: ids.first()
            val characteristics = manager.getCameraCharacteristics(id)
            val formats = characteristics.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)!!
            val size = cameraSize(formats.getOutputSizes(ImageFormat.YUV_420_888), formats.getOutputSizes(SurfaceTexture::class.java))
                ?: return error("找不到可用的摄像头预览尺寸。")
            val sensor = characteristics.get(CameraCharacteristics.SENSOR_ORIENTATION)!!
            val front = characteristics.get(CameraCharacteristics.LENS_FACING) == CameraCharacteristics.LENS_FACING_FRONT
            val images = ImageReader.newInstance(size.width, size.height, ImageFormat.YUV_420_888, 2)
            reader = images
            val sampler = FrameSampler()
            var firstFrame = true
            val feed = CameraFeed(turn, size.width, size.height, sensor, front) { surface, attach ->
                handler.post {
                    if (turn != generation) return@post
                    if (attach && !surface.isValid || !attach && preview !== surface) return@post
                    preview = if (attach) surface else null
                    camera?.let { configure(it, images, turn) }
                }
            }
            images.setOnImageAvailableListener({ source ->
                if (turn != generation) return@setOnImageAvailableListener
                val image = source.acquireLatestImage() ?: return@setOnImageAvailableListener
                image.use {
                    val now = android.os.SystemClock.elapsedRealtime()
                    lastFrame = now
                    streaming = true
                    restarts = 0
                    if (firstFrame) { firstFrame = false; state(CameraState.Ready, "", feed) }
                    if (converting) return@use
                    val requested = snapshot?.takeUnless { it.isCompleted }
                    val use = sampler.due(now / 1000.0, plan)
                    if (requested == null && use == null) return@use
                    // 只复制到期帧的平面数据，尽快归还相机缓冲区。转色期间丢弃中间帧，不排队。
                    val frame = YuvFrame(it)
                    val display = context.getSystemService(WindowManager::class.java).defaultDisplay.rotation * 90
                    val rotation = (sensor + (if (front) display else -display) + 360) % 360
                    converting = true
                    converter.execute {
                        try {
                            val bitmap = frame.bitmap(rotation)
                            if (turn != generation) return@execute
                            requested?.complete(bitmap)
                            if (use != null) receive(feed, bitmap, use)
                        } finally { converting = false }
                    }
                }
            }, handler)
            manager.openCamera(id, object : CameraDevice.StateCallback() {
                override fun onOpened(device: CameraDevice) {
                    if (turn != generation) { device.close(); return }
                    camera = device
                    configure(device, images, turn)
                }
                override fun onDisconnected(device: CameraDevice) { if (turn == generation) error("摄像头暂时不可用。"); device.close() }
                override fun onError(device: CameraDevice, code: Int) { if (turn == generation) error("摄像头中断，请重新开启。"); device.close() }
            }, handler)
        } catch (failure: CameraAccessException) { error("摄像头暂时不可用。") }
        catch (failure: SecurityException) { error("摄像头授权已关闭。") }
    }

    // 取景窗随页面挂接和移除。旧会话的异步回调不能覆盖新镜头。
    private fun configure(device: CameraDevice, images: ImageReader, turn: Int) {
        val id = ++sessionId
        val window = preview
        val targets = listOfNotNull(images.surface, window)
        fun current() = turn == generation && id == sessionId && window?.isValid != false
        try {
            device.createCaptureSession(targets, object : CameraCaptureSession.StateCallback() {
                override fun onConfigured(session: CameraCaptureSession) {
                    if (!current()) { session.close(); return }
                    try {
                        val request = device.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW)
                        targets.forEach(request::addTarget)
                        session.setRepeatingRequest(request.build(), null, handler)
                    } catch (failure: CameraAccessException) { if (current()) error("摄像头中断，请重新开启。") }
                    catch (failure: IllegalArgumentException) { if (current()) error("摄像头预览已中断。") }
                }
                override fun onConfigureFailed(session: CameraCaptureSession) {
                    if (current()) error("摄像头没能打开。")
                }
            }, handler)
        } catch (failure: CameraAccessException) { if (current()) error("摄像头暂时不可用。") }
        catch (failure: IllegalArgumentException) { if (current()) error("摄像头不支持当前预览。") }
    }

    @Synchronized fun stop(failure: String = "") {
        if (!active && !failed && failure.isEmpty()) return
        active = false
        restarts = 0
        failed = failure.isNotEmpty()
        generation++
        handler.removeCallbacks(watchdog)
        snapshot?.complete(null); snapshot = null
        handler.post { camera?.close(); camera = null; reader?.close(); reader = null; preview = null }
        state(if (failed) CameraState.Failed else CameraState.Off, failure, null)
    }
    private fun error(text: String) = stop(text)
    fun close() {
        stop()
        handler.post { converter.shutdown() }
        thread.quitSafely()
    }

    suspend fun snapshot(): Bitmap? {
        val request = snapshot ?: CompletableDeferred<Bitmap?>()
        snapshot = request
        return try { withTimeoutOrNull((PhoneConfig.SNAPSHOT_SECONDS * 1000).toLong()) { request.await() } }
        finally { if (snapshot === request) snapshot = null }
    }
}

private class YuvFrame(image: Image) {
    private val width = image.width
    private val height = image.height
    private val rows = image.planes.map { it.rowStride }.toIntArray()
    private val steps = image.planes.map { it.pixelStride }.toIntArray()
    private val bytes = image.planes.map { plane ->
        val buffer = plane.buffer
        ByteArray(buffer.remaining()).also { buffer.get(it) }
    }

    fun bitmap(rotation: Int): Bitmap {
        val pixels = IntArray(width * height)
        val (ys, us, vs) = bytes
        for (y in 0 until height) for (x in 0 until width) {
            val luma = (ys[y * rows[0] + x * steps[0]].toInt() and 255) - 16
            val u = (us[y / 2 * rows[1] + x / 2 * steps[1]].toInt() and 255) - 128
            val v = (vs[y / 2 * rows[2] + x / 2 * steps[2]].toInt() and 255) - 128
            val r = ((298 * luma + 409 * v + 128) shr 8).coerceIn(0, 255)
            val g = ((298 * luma - 100 * u - 208 * v + 128) shr 8).coerceIn(0, 255)
            val b = ((298 * luma + 516 * u + 128) shr 8).coerceIn(0, 255)
            pixels[y * width + x] = (255 shl 24) or (r shl 16) or (g shl 8) or b
        }
        val raw = Bitmap.createBitmap(pixels, width, height, Bitmap.Config.ARGB_8888)
        if (rotation == 0) return raw
        val rotated = Bitmap.createBitmap(raw, 0, 0, width, height, Matrix().apply { postRotate(rotation.toFloat()) }, true)
        raw.recycle()
        return rotated
    }
}

fun gray(bitmap: Bitmap): IntArray {
    // 先逐级平均，避免直接从大图抽几个像素把镜头噪点当变化。
    var sample = bitmap
    while (sample.width > 2 * PhoneConfig.DIFF_WIDTH && sample.height > 2 * PhoneConfig.DIFF_HEIGHT) {
        val next = Bitmap.createScaledBitmap(sample, sample.width / 2, sample.height / 2, true)
        if (sample !== bitmap) sample.recycle()
        sample = next
    }
    val small = Bitmap.createScaledBitmap(sample, PhoneConfig.DIFF_WIDTH, PhoneConfig.DIFF_HEIGHT, true)
    if (sample !== bitmap && sample !== small) sample.recycle()
    val pixels = IntArray(small.width * small.height)
    small.getPixels(pixels, 0, small.width, 0, 0, small.width, small.height)
    if (small !== bitmap) small.recycle()
    return pixels.map { ((it shr 16 and 255) * 77 + (it shr 8 and 255) * 150 + (it and 255) * 29) shr 8 }.toIntArray()
}

fun webp(bitmap: Bitmap, stage: String = "main"): ByteArray {
    val limit = when (stage) {
        "probe" -> PhoneConfig.PROBE_PIXELS
        "write" -> PhoneConfig.WRITE_PIXELS
        else -> PhoneConfig.IMAGE_WIDTH * PhoneConfig.IMAGE_HEIGHT
    }
    val edge = if (stage == "cell") PhoneConfig.CELL_EDGE else PhoneConfig.IMAGE_WIDTH
    val scale = minOf(1.0, kotlin.math.sqrt(limit.toDouble() / (bitmap.width * bitmap.height)),
        edge.toDouble() / maxOf(bitmap.width, bitmap.height),
        PhoneConfig.IMAGE_HEIGHT.toDouble() / minOf(bitmap.width, bitmap.height))
    val reduced = Bitmap.createScaledBitmap(bitmap, (bitmap.width * scale).toInt(), (bitmap.height * scale).toInt(), true)
    return ByteArrayOutputStream().use {
        reduced.compress(Bitmap.CompressFormat.WEBP_LOSSY, PhoneConfig.IMAGE_QUALITY, it)
        if (reduced !== bitmap) reduced.recycle()
        it.toByteArray()
    }
}

fun hasFace(bitmap: Bitmap): Boolean {
    val small = Bitmap.createScaledBitmap(bitmap, PhoneConfig.FACE_WIDTH, (bitmap.height * PhoneConfig.FACE_WIDTH / bitmap.width), true)
    val rgb = small.copy(Bitmap.Config.RGB_565, false)
    val found = FaceDetector(rgb.width, rgb.height, 1).findFaces(rgb, arrayOfNulls<FaceDetector.Face>(1)) > 0
    rgb.recycle()
    if (small !== bitmap) small.recycle()
    return found
}

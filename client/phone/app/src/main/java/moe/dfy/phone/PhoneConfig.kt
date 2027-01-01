package moe.dfy.phone

// 手机端的参数都在这里。
object PhoneConfig {
    const val SAMPLE_RATE = 16000
    const val AUDIO_FRAME = 320
    const val DICTATION_BUFFER = 25
    const val AUDIO_THRESHOLD = 450
    // 两端按三秒停顿分段，编码只保留短尾音。
    const val AUDIO_SILENCE = 3.0
    const val AUDIO_PAD = 0.3
    const val AUDIO_MIN = 0.4
    const val AUDIO_TAIL = 0.4
    const val AUDIO_DEAD = 3.0
    const val AUDIO_RETRY = 30.0
    const val BROKEN_SECONDS = 40L  // 比自动重开一次长，重开就好的不报
    const val AUDIO_LEVEL_FULL = 3276.8
    const val AUDIO_MAX = 20.0
    const val OPUS_BITRATE = 24000
    const val IMAGE_WIDTH = 1920
    const val IMAGE_HEIGHT = 1080
    const val IMAGE_QUALITY = 80
    const val DIFF_WIDTH = 64
    const val DIFF_HEIGHT = 36
    const val DIFF_FRACTION = 0.08
    const val PROBE_PIXELS = 640 * 360
    const val WRITE_PIXELS = 1280 * 720
    const val CELL_EDGE = 480
    const val CELL_COUNT = 6
    const val PRESENCE_HOLD = 30.0
    const val PROBE_SECONDS = 2.0
    const val RETRY_MAX = 30
    const val PENDING_SECONDS = 86400.0
    const val TEXT_SECONDS = 0.15
    const val TEXT_MIN = 1.5
    const val POINT_SECONDS = 8.0
    const val VOICE_CROSS_MIN = 3
    const val VOICE_CROSS_MAX = 100
    const val CAMERA_WIDTH = 1440
    const val CAMERA_HEIGHT = 1080
    const val LEVEL_SECONDS = 0.1
    const val LEVEL_BARS = 24
    const val LEVEL_SHOW = .12f
    const val REST_PREVIEW_SECONDS = 1.0
    const val REST_BRIGHTNESS = 0.01f
    const val CAMERA_DEAD = 5.0
    const val CAMERA_STALL = 2.0
    const val CAMERA_RETRIES = 2
    const val KNOCK_SECONDS = 30L
    const val CHAT_KEEP = 40
    const val FACE_WIDTH = 320
    const val SNAPSHOT_SECONDS = 2.0
    const val CLEAN_SECONDS = 300.0
    const val MEDIA_BYTES = 8388608
    const val THUMB_PIXELS = 256
    const val PHOTO_EDGE = 2048
    const val PHOTO_PIXELS = 50_000_000
    const val ATTACHMENT_TIMEOUT = 60_000L
    const val PLAYED_KEEP = 100
    const val NOTICE_SECONDS = 8.0
}

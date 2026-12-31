package moe.dfy.phone

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioPlaybackCaptureConfiguration
import android.media.AudioRecord
import android.media.MediaCodec
import android.media.MediaFormat
import android.media.MediaMuxer
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.projection.MediaProjection
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.nio.ByteOrder

class AudioInput(
    private val scope: CoroutineScope,
    private val error: (String) -> Unit,
    private val alive: (Boolean) -> Unit = {},
    private val frame: suspend (ShortArray, Double) -> Unit,
) {
    private var job: Job? = null

    fun start(projection: MediaProjection? = null, excluded: List<Int> = emptyList()) {
        if (job?.isActive == true) return
        job = scope.launch(Dispatchers.IO) {
            while (isActive) {
                val format = AudioFormat.Builder().setSampleRate(PhoneConfig.SAMPLE_RATE)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT).setChannelMask(AudioFormat.CHANNEL_IN_MONO).build()
                val builder = AudioRecord.Builder().setAudioFormat(format).setBufferSizeInBytes(
                    maxOf(AudioRecord.getMinBufferSize(PhoneConfig.SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT), PhoneConfig.AUDIO_FRAME * 8))
                if (projection == null) builder.setAudioSource(MediaRecorder.AudioSource.VOICE_COMMUNICATION)
                else builder.setAudioPlaybackCaptureConfig(AudioPlaybackCaptureConfiguration.Builder(projection)
                    .addMatchingUsage(AudioAttributes.USAGE_MEDIA).addMatchingUsage(AudioAttributes.USAGE_GAME)
                    .apply { (excluded + android.os.Process.myUid()).distinct().forEach { excludeUid(it) } }.build())
                var record: AudioRecord? = null
                var echo: AcousticEchoCanceler? = null
                var stalled = false
                try {
                    record = builder.build()
                    if (record.state != AudioRecord.STATE_INITIALIZED) error("这台手机没能打开录音。")
                    else {
                        if (projection == null && AcousticEchoCanceler.isAvailable()) {
                            echo = AcousticEchoCanceler.create(record.audioSessionId)
                            echo?.enabled = true
                        }
                        record.startRecording()
                        var last = android.os.SystemClock.elapsedRealtime()
                        while (isActive) {
                            val pcm = ShortArray(PhoneConfig.AUDIO_FRAME)
                            var offset = 0
                            while (offset < pcm.size && isActive) {
                                val read = record.read(pcm, offset, pcm.size - offset, AudioRecord.READ_NON_BLOCKING)
                                if (read < 0) throw IllegalStateException("录音中断：$read")
                                if (read == 0) {
                                    if (android.os.SystemClock.elapsedRealtime() - last >= PhoneConfig.AUDIO_DEAD * 1000) {
                                        stalled = true
                                        error("录音没有数据，正在重开。")
                                        break
                                    }
                                    delay(PhoneConfig.AUDIO_FRAME * 1000L / PhoneConfig.SAMPLE_RATE)
                                } else last = android.os.SystemClock.elapsedRealtime()
                                offset += read
                            }
                            if (stalled) break
                            alive(true)
                            if (isActive) frame(pcm, System.currentTimeMillis() / 1000.0 - pcm.size.toDouble() / PhoneConfig.SAMPLE_RATE)
                        }
                    }
                } catch (failure: SecurityException) {
                    error("录音授权已关闭，请重新开启。")
                } catch (failure: IllegalStateException) {
                    error("录音中断，请重新开启。")
                } catch (failure: UnsupportedOperationException) {
                    error("这台手机不支持这路录音。")
                } finally {
                    alive(false)
                    echo?.release()
                    record?.release()
                }
                if (!stalled) break
                delay((PhoneConfig.AUDIO_RETRY * 1000).toLong())
            }
        }
    }

    suspend fun stop() { job?.cancelAndJoin(); job = null }
}

suspend fun opus(context: Context, samples: ShortArray): ByteArray = withContext(Dispatchers.IO) {
    val file = File.createTempFile("voice-", ".opus", context.cacheDir)
    val codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_AUDIO_OPUS)
    var muxer: MediaMuxer? = null
    try {
        codec.configure(MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_OPUS, PhoneConfig.SAMPLE_RATE, 1).apply {
            setInteger(MediaFormat.KEY_BIT_RATE, PhoneConfig.OPUS_BITRATE)
        }, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
        codec.start()
        val output = MediaMuxer(file.path, MediaMuxer.OutputFormat.MUXER_OUTPUT_OGG)
        muxer = output
        val info = MediaCodec.BufferInfo()
        var track = -1
        var offset = 0
        var eos = false
        var done = false
        while (!done) {
            if (!eos) {
                val index = codec.dequeueInputBuffer(10_000)
                if (index >= 0) {
                    val buffer = codec.getInputBuffer(index)!!
                    buffer.clear()
                    val count = minOf(samples.size - offset, buffer.capacity() / 2)
                    buffer.order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().put(samples, offset, count)
                    eos = offset + count == samples.size
                    codec.queueInputBuffer(index, 0, count * 2, offset.toLong() * 1_000_000 / PhoneConfig.SAMPLE_RATE,
                        if (eos) MediaCodec.BUFFER_FLAG_END_OF_STREAM else 0)
                    offset += count
                }
            }
            val index = codec.dequeueOutputBuffer(info, 10_000)
            if (index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                track = output.addTrack(codec.outputFormat)
                output.start()
            } else if (index >= 0) {
                if (info.size > 0 && info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG == 0)
                    output.writeSampleData(track, codec.getOutputBuffer(index)!!, info)
                done = info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0
                codec.releaseOutputBuffer(index, false)
            }
        }
        output.stop()
        file.readBytes()
    } finally {
        codec.release()
        muxer?.release()
        file.delete()
    }
}

package moe.dfy.phone

import android.content.Context
import android.content.Intent
import android.media.AudioFormat
import android.os.Build
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.launch
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder

// 只用系统离线听写预览。同一份 PCM 从管道输入，不能再占一个麦克风。
class Dictation(private val context: Context, private val scope: CoroutineScope, private val show: (String) -> Unit) {
    private var engine: SpeechRecognizer? = null
    private var input: ParcelFileDescriptor? = null
    private var stream: Channel<ByteArray>? = null

    fun start() {
        if (Build.VERSION.SDK_INT < 33 || !SpeechRecognizer.isOnDeviceRecognitionAvailable(context)) return
        stop()
        val session = SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
        val (read, write) = ParcelFileDescriptor.createPipe()
        val chunks = Channel<ByteArray>(PhoneConfig.DICTATION_BUFFER)
        input = read
        engine = session
        stream = chunks
        scope.launch(Dispatchers.IO) {
            try {
                ParcelFileDescriptor.AutoCloseOutputStream(write).use { out ->
                    for (chunk in chunks) out.write(chunk)
                }
            } catch (failure: IOException) {
                android.util.Log.d("Dictation", "系统已结束听写预览", failure)
            }
        }
        session.setRecognitionListener(object : RecognitionListener {
            override fun onPartialResults(result: Bundle) {
                if (engine === session) result.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.let(show)
            }
            override fun onResults(results: Bundle) = onPartialResults(results)
            override fun onError(error: Int) {
                if (engine === session) {
                    android.util.Log.i("Dictation", "本机听写不可用 $error")
                    stop()
                }
            }
            override fun onReadyForSpeech(params: Bundle?) = Unit
            override fun onBeginningOfSpeech() = Unit
            override fun onEndOfSpeech() = Unit
            override fun onBufferReceived(buffer: ByteArray?) = Unit
            override fun onRmsChanged(rmsdB: Float) = Unit
            override fun onEvent(eventType: Int, params: Bundle?) = Unit
        })
        session.startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, read)
            putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
            putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_CHANNEL_COUNT, 1)
            putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_SAMPLING_RATE, PhoneConfig.SAMPLE_RATE)
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
        })
    }

    fun write(frame: ShortArray) {
        val channel = stream ?: return
        val data = ByteBuffer.allocate(frame.size * 2).order(ByteOrder.LITTLE_ENDIAN)
        data.asShortBuffer().put(frame)
        if (channel.trySend(data.array()).isFailure) stop()
    }

    fun stop() {
        val previous = engine ?: return
        engine = null
        previous.cancel()
        previous.destroy()
        input?.close()
        input = null
        stream?.close()
        stream = null
        show("")
    }
}

package com.quantambrains.arogyavaani.audio

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.AudioEffect
import android.media.audiofx.AutomaticGainControl
import android.media.audiofx.NoiseSuppressor
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/**
 * Microphone capture + speaker playback tuned for noisy field conditions:
 *  - VOICE_COMMUNICATION source with hardware NoiseSuppressor, AcousticEchoCanceler and AGC
 *  - 100 ms frames, sent as 16 kHz PCM16 (HD) or 8 kHz mu-law (low-bandwidth, 64 kbps)
 *  - playback queue that is flushed instantly when the worker interrupts (barge-in)
 */
class AudioEngine(private val context: Context) {

    companion object {
        const val MIC_RATE = 16000
        private const val FRAME_MS = 100
    }

    private var record: AudioRecord? = null
    private var track: AudioTrack? = null
    private var trackRate = 0
    private val effects = mutableListOf<AudioEffect>()
    private var captureJob: Job? = null
    private var playJob: Job? = null
    private val playQueue = Channel<Pair<Int, ByteArray>>(Channel.UNLIMITED)
    @Volatile private var generation = 0
    @Volatile private var playMuLaw = false

    /** 0..1 microphone level for the UI ring. */
    @Volatile var level: Float = 0f
        private set

    var effectsSummary: String = ""
        private set

    @SuppressLint("MissingPermission")
    fun startCapture(scope: CoroutineScope, lowBandwidth: () -> Boolean, onChunk: (ByteArray) -> Unit) {
        if (record != null) return
        val am = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        am.mode = AudioManager.MODE_IN_COMMUNICATION
        @Suppress("DEPRECATION")
        am.isSpeakerphoneOn = true

        val minBuf = AudioRecord.getMinBufferSize(MIC_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val rec = AudioRecord(
            MediaRecorder.AudioSource.VOICE_COMMUNICATION,
            MIC_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
            max(minBuf, MIC_RATE * 2 * 4 / 10),
        )
        val sid = rec.audioSessionId
        val enabled = mutableListOf<String>()
        if (NoiseSuppressor.isAvailable()) NoiseSuppressor.create(sid)?.let { it.setEnabled(true); effects += it; enabled += "NS" }
        if (AcousticEchoCanceler.isAvailable()) AcousticEchoCanceler.create(sid)?.let { it.setEnabled(true); effects += it; enabled += "AEC" }
        if (AutomaticGainControl.isAvailable()) AutomaticGainControl.create(sid)?.let { it.setEnabled(true); effects += it; enabled += "AGC" }
        effectsSummary = if (enabled.isEmpty()) "no HW effects" else enabled.joinToString("+")

        rec.startRecording()
        record = rec
        captureJob = scope.launch(Dispatchers.IO) {
            val frame = ShortArray(MIC_RATE * FRAME_MS / 1000)
            while (isActive) {
                var read = 0
                while (read < frame.size && isActive) {
                    val n = rec.read(frame, read, frame.size - read)
                    if (n <= 0) break
                    read += n
                }
                if (read <= 0) continue
                level = rms(frame, read)
                onChunk(encode(frame, read, lowBandwidth()))
            }
        }
    }

    private fun rms(frame: ShortArray, n: Int): Float {
        var sum = 0.0
        for (i in 0 until n) sum += frame[i].toDouble() * frame[i]
        return min(1f, (sqrt(sum / n) / 6000.0).toFloat())
    }

    private fun encode(frame: ShortArray, n: Int, low: Boolean): ByteArray {
        if (!low) {
            val buf = ByteBuffer.allocate(n * 2).order(ByteOrder.LITTLE_ENDIAN)
            for (i in 0 until n) buf.putShort(frame[i])
            return buf.array()
        }
        // 16 kHz -> 8 kHz (average pairs as a simple low-pass) -> mu-law
        val out = ByteArray(n / 2)
        for (i in out.indices) {
            val s = (frame[2 * i].toInt() + frame[2 * i + 1].toInt()) / 2
            out[i] = MuLaw.encode(s.toShort())
        }
        return out
    }

    fun startPlayback(scope: CoroutineScope, sampleRate: Int, muLaw: Boolean) {
        playMuLaw = muLaw
        if (track != null && trackRate == sampleRate) return
        track?.run { stop(); release() }
        val minBuf = AudioTrack.getMinBufferSize(sampleRate, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT)
        track = AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build(),
            )
            .setAudioFormat(
                AudioFormat.Builder()
                    .setSampleRate(sampleRate)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build(),
            )
            .setTransferMode(AudioTrack.MODE_STREAM)
            .setBufferSizeInBytes(max(minBuf, sampleRate))
            .build()
            .also { it.play() }
        trackRate = sampleRate
        if (playJob == null) {
            playJob = scope.launch(Dispatchers.IO) {
                for ((gen, bytes) in playQueue) {
                    if (gen != generation) continue
                    val t = track ?: continue
                    val pcm = if (playMuLaw) MuLaw.decode(bytes) else toShorts(bytes)
                    t.write(pcm, 0, pcm.size, AudioTrack.WRITE_BLOCKING)
                }
            }
        }
    }

    private fun toShorts(bytes: ByteArray): ShortArray {
        val sb = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer()
        return ShortArray(sb.remaining()).also { sb.get(it) }
    }

    fun enqueuePlayback(bytes: ByteArray) {
        playQueue.trySend(generation to bytes)
    }

    /** Barge-in: drop everything queued and silence the speaker immediately. */
    fun flushPlayback() {
        generation++
        track?.run {
            pause()
            flush()
            play()
        }
    }

    fun stop() {
        captureJob?.cancel()
        captureJob = null
        record?.run {
            try { stop() } catch (_: IllegalStateException) {}
            release()
        }
        record = null
        effects.forEach { it.release() }
        effects.clear()
        flushPlayback()
        level = 0f
        val am = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        am.mode = AudioManager.MODE_NORMAL
    }

    fun release() {
        stop()
        playJob?.cancel()
        playJob = null
        track?.run { stop(); release() }
        track = null
        trackRate = 0
    }
}

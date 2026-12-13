package com.quantambrains.arogyavaani

import android.app.Application
import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.quantambrains.arogyavaani.audio.AudioEngine
import com.quantambrains.arogyavaani.net.LiveClient
import com.quantambrains.arogyavaani.net.NetworkAdvisor
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

enum class CodecMode(val label: String) { AUTO("Auto"), HD("HD 16 kHz"), LOW("Low-bandwidth 8 kHz") }
enum class ConnState { IDLE, CONNECTING, LIVE, RECONNECTING, ERROR }

data class Language(val code: String, val label: String)

val LANGUAGES = listOf(
    Language("hi-IN", "हिंदी"), Language("mr-IN", "मराठी"), Language("bn-IN", "বাংলা"),
    Language("ta-IN", "தமிழ்"), Language("te-IN", "తెలుగు"), Language("kn-IN", "ಕನ್ನಡ"),
    Language("gu-IN", "ગુજરાતી"), Language("ml-IN", "മലയാളം"), Language("pa-IN", "ਪੰਜਾਬੀ"),
    Language("or-IN", "ଓଡ଼ିଆ"), Language("en-IN", "English"),
)

data class DangerSign(val label: String, val source: String)

sealed interface UiItem {
    data class Transcript(val role: String, val text: String) : UiItem
    data class Risk(val level: String, val signs: List<DangerSign>, val nextSteps: List<String>) : UiItem
    data class Record(val resources: List<String>) : UiItem
    data class Action(val title: String, val detail: String) : UiItem
    data class Handoff(val status: String, val doctor: String?, val waitSeconds: Double?) : UiItem
    data class DoctorMessage(val doctor: String, val text: String) : UiItem
    data class System(val text: String) : UiItem
}

class LiveViewModel(app: Application) : AndroidViewModel(app), LiveClient.Listener {

    private val prefs = app.getSharedPreferences("arogyavaani", Context.MODE_PRIVATE)
    private val audio = AudioEngine(app)
    private val client = LiveClient(this)

    // ---- settings (persisted) ----
    var serverUrl by mutableStateOf(prefs.getString("server", BuildConfig.DEFAULT_SERVER_URL)!!)
        private set
    var workerId by mutableStateOf(prefs.getString("worker", "ASHA-PUNE-014")!!)
        private set
    var language by mutableStateOf(prefs.getString("lang", "hi-IN")!!)
        private set
    var codecMode by mutableStateOf(CodecMode.valueOf(prefs.getString("codec", CodecMode.AUTO.name)!!))
        private set
    var noisyMode by mutableStateOf(prefs.getBoolean("noisy", true))
        private set

    // ---- live state ----
    val items = mutableStateListOf<UiItem>()
    var state by mutableStateOf(ConnState.IDLE)
        private set
    var activeCodec by mutableStateOf("-")
        private set
    var upKbps by mutableFloatStateOf(0f)
        private set
    var downKbps by mutableFloatStateOf(0f)
        private set
    var latencyMs by mutableStateOf<Int?>(null)
        private set
    var micLevel by mutableFloatStateOf(0f)
        private set
    var riskLevel by mutableStateOf<String?>(null)
        private set
    var networkLabel by mutableStateOf("")
        private set
    var effects by mutableStateOf("")
        private set

    private var wantLive = false
    private var lowBandwidth = false
    private var resumeHandle: String? = null
    private var agentTurnOpen = false
    private var retry = 0
    private var levelJob: Job? = null

    val isLive: Boolean get() = wantLive

    fun updateSettings(url: String, worker: String, codec: CodecMode, noisy: Boolean) {
        val codecChanged = codec != codecMode
        serverUrl = url.trim(); workerId = worker.trim(); codecMode = codec; noisyMode = noisy
        prefs.edit().putString("server", serverUrl).putString("worker", workerId)
            .putString("codec", codec.name).putBoolean("noisy", noisy).apply()
        if (wantLive && codecChanged) reconnect("Switching codec…")
    }

    fun selectLanguage(code: String) {
        language = code
        prefs.edit().putString("lang", code).apply()
    }

    fun toggleCall() = if (wantLive) stopCall() else startCall()

    private fun startCall() {
        wantLive = true
        retry = 0
        resumeHandle = null
        items.clear()
        riskLevel = null
        latencyMs = null
        connect()
        audio.startCapture(viewModelScope, { lowBandwidth }) { chunk -> client.sendAudio(chunk) }
        effects = audio.effectsSummary
        levelJob = viewModelScope.launch {
            while (isActive) {
                micLevel = audio.level
                delay(80)
            }
        }
    }

    fun stopCall() {
        wantLive = false
        client.sendJson(JSONObject().put("type", "end"))
        client.close()
        audio.stop()
        levelJob?.cancel()
        micLevel = 0f
        state = ConnState.IDLE
    }

    private fun connect() {
        val ctx = getApplication<Application>()
        lowBandwidth = when (codecMode) {
            CodecMode.HD -> false
            CodecMode.LOW -> true
            CodecMode.AUTO -> NetworkAdvisor.shouldUseLowBandwidth(ctx)
        }
        networkLabel = NetworkAdvisor.describe(ctx)
        state = if (retry == 0) ConnState.CONNECTING else ConnState.RECONNECTING
        val start = JSONObject()
            .put("type", "start")
            .put("language", language)
            .put("worker_id", workerId)
            .put("codec", if (lowBandwidth) "mulaw8k" else "pcm16k")
            .put("noisy_mode", noisyMode)
        resumeHandle?.let { start.put("resume_handle", it) }
        client.connect(serverUrl, start)
    }

    private fun reconnect(reason: String) {
        items.add(UiItem.System(reason))
        client.close()
        retry++
        connect()
    }

    fun sendText(text: String) {
        if (text.isBlank() || !client.connected) return
        items.add(UiItem.Transcript("user", text))
        client.sendJson(JSONObject().put("type", "text").put("text", text))
    }

    // ---- LiveClient.Listener (called on OkHttp threads) ----
    override fun onAudio(bytes: ByteArray) = audio.enqueuePlayback(bytes)

    override fun onEvent(event: JSONObject) {
        viewModelScope.launch { handle(event) }
    }

    override fun onFailure(message: String) {
        viewModelScope.launch {
            if (!wantLive) return@launch
            if (retry >= 6) {
                state = ConnState.ERROR
                items.add(UiItem.System("Connection lost: $message"))
                return@launch
            }
            state = ConnState.RECONNECTING
            delay(minOf(8000L, 1000L shl retry))
            if (wantLive) reconnect("Weak network – reconnecting (conversation is kept)…")
        }
    }

    override fun onClosed() {
        viewModelScope.launch { if (wantLive) onFailure("closed by server") }
    }

    private fun appendTranscript(role: String, text: String) {
        val last = items.lastOrNull()
        val continueAgent = role == "agent" && agentTurnOpen
        if (last is UiItem.Transcript && last.role == role && (role == "user" || continueAgent)) {
            items[items.lastIndex] = last.copy(text = last.text + text)
        } else {
            items.add(UiItem.Transcript(role, text))
        }
        if (role == "agent") agentTurnOpen = true
    }

    private fun strings(arr: JSONArray?): List<String> =
        if (arr == null) emptyList() else List(arr.length()) { arr.optString(it) }

    private fun handle(e: JSONObject) {
        when (e.optString("type")) {
            "ready" -> {
                state = ConnState.LIVE
                retry = 0
                val codec = e.optString("codec")
                activeCodec = if (codec == "mulaw8k") "8 kHz µ-law · 64 kbps" else "16 kHz PCM · 256 kbps"
                audio.startPlayback(viewModelScope, e.optInt("out_rate", 16000), codec == "mulaw8k")
            }
            "transcript" -> appendTranscript(e.optString("role"), e.optString("text"))
            "turn_complete" -> agentTurnOpen = false
            "interrupted" -> {
                audio.flushPlayback()
                agentTurnOpen = false
            }
            "latency" -> latencyMs = e.optInt("ms")
            "bandwidth" -> {
                upKbps = e.optDouble("up_kbps", 0.0).toFloat()
                downKbps = e.optDouble("down_kbps", 0.0).toFloat()
            }
            "resume_handle" -> resumeHandle = e.optString("handle")
            "risk" -> {
                val arr = e.optJSONArray("danger_signs") ?: JSONArray()
                val signs = List(arr.length()) {
                    val o = arr.getJSONObject(it)
                    DangerSign(o.optString("label"), o.optString("source"))
                }
                riskLevel = e.optString("risk_level")
                agentTurnOpen = false
                items.add(UiItem.Risk(e.optString("risk_level"), signs, strings(e.optJSONArray("next_steps"))))
            }
            "fhir" -> {
                agentTurnOpen = false
                items.add(UiItem.Record(strings(e.optJSONArray("resources"))))
            }
            "action" -> actionCard(e.optString("name"), e.optJSONObject("result") ?: JSONObject())?.let {
                agentTurnOpen = false
                items.add(it)
            }
            "handoff" -> {
                val status = e.optString("status")
                if (status.isEmpty()) return
                agentTurnOpen = false
                val existing = items.indexOfLast { it is UiItem.Handoff }
                val wait = if (e.has("wait_seconds")) e.optDouble("wait_seconds") else null
                val doctor = e.optString("doctor").ifEmpty { null }
                val item = UiItem.Handoff(status, doctor, wait)
                if (existing >= 0 && (items[existing] as UiItem.Handoff).status == "waiting" && status != "waiting") {
                    items[existing] = item
                } else if (!(existing >= 0 && status == "waiting" && (items[existing] as UiItem.Handoff).status == "waiting")) {
                    items.add(item)
                }
            }
            "doctor_message" -> {
                agentTurnOpen = false
                items.add(UiItem.DoctorMessage(e.optString("doctor", "Doctor"), e.optString("text")))
            }
            "error" -> items.add(UiItem.System("Server: " + e.optString("message")))
            "go_away" -> items.add(UiItem.System("Session refreshing…"))
        }
    }

    private fun actionCard(name: String, r: JSONObject): UiItem? {
        if (r.has("error")) return UiItem.Action("Action failed: $name", r.optString("error"))
        return when (name) {
            "book_phc_slot" -> UiItem.Action("PHC slot booked", "${r.optString("facility")} · ${r.optString("time_local")}")
            "raise_referral" -> UiItem.Action("Referral raised", r.optString("facility"))
            "schedule_followup_call" -> UiItem.Action("Follow-up call scheduled", r.optString("when_local"))
            "lookup_protocol" -> {
                val first = r.optJSONArray("results")?.optJSONObject(0) ?: return null
                UiItem.Action("Protocol: " + first.optString("title"), first.optString("source"))
            }
            else -> null // assess / create_visit_record / hand-off have dedicated events
        }
    }

    override fun onCleared() {
        stopCall()
        audio.release()
        super.onCleared()
    }
}

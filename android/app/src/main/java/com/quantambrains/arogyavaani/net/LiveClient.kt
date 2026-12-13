package com.quantambrains.arogyavaani.net

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/** WebSocket link to the backend's /ws/live endpoint. Binary frames = audio, text frames = JSON events. */
class LiveClient(private val listener: Listener) {

    interface Listener {
        fun onEvent(event: JSONObject)
        fun onAudio(bytes: ByteArray)
        fun onFailure(message: String)
        fun onClosed()
    }

    private val http = OkHttpClient.Builder()
        .pingInterval(15, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .connectTimeout(10, TimeUnit.SECONDS)
        .build()

    @Volatile private var socket: WebSocket? = null
    @Volatile var connected = false
        private set

    fun connect(url: String, start: JSONObject) {
        close()
        val request = Request.Builder().url(url).build()
        socket = http.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                connected = true
                webSocket.send(start.toString())
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                runCatching { JSONObject(text) }.onSuccess(listener::onEvent)
            }

            override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                listener.onAudio(bytes.toByteArray())
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(1000, null)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                if (socket === webSocket) {
                    connected = false
                    listener.onClosed()
                }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                if (socket === webSocket) {
                    connected = false
                    listener.onFailure(t.message ?: t.javaClass.simpleName)
                }
            }
        })
    }

    fun sendAudio(bytes: ByteArray) {
        if (connected) socket?.send(bytes.toByteString())
    }

    fun sendJson(obj: JSONObject) {
        socket?.send(obj.toString())
    }

    fun close() {
        val s = socket
        socket = null
        connected = false
        s?.close(1000, "bye")
    }
}

object NetworkAdvisor {
    /**
     * Picks the low-bandwidth codec on weak links. Android's link estimates are coarse but good
     * enough to tell 2G/3G/poor 4G from Wi-Fi/good 4G/5G.
     */
    fun shouldUseLowBandwidth(context: Context): Boolean {
        val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val caps = cm.getNetworkCapabilities(cm.activeNetwork) ?: return true
        val down = caps.linkDownstreamBandwidthKbps
        val up = caps.linkUpstreamBandwidthKbps
        if (caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) && down >= 2000) return false
        return down < 3000 || up < 1000
    }

    fun describe(context: Context): String {
        val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val caps = cm.getNetworkCapabilities(cm.activeNetwork) ?: return "offline"
        val kind = when {
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "Wi-Fi"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "Mobile"
            else -> "Net"
        }
        return "$kind ~" + String.format(java.util.Locale.US, "%.1f", caps.linkDownstreamBandwidthKbps / 1000.0) + " Mbps"
    }
}

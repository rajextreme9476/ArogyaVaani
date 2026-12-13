package com.quantambrains.arogyavaani

import android.Manifest
import android.content.pm.PackageManager
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.CallEnd
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat

private val Blue = Color(0xFF0B57D0)
private val Navy = Color(0xFF002B64)
private val Red = Color(0xFFB3261E)
private val Amber = Color(0xFFB06000)
private val Green = Color(0xFF137333)

class MainActivity : ComponentActivity() {
    private val vm: LiveViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme(colorScheme = lightColorScheme(primary = Blue, secondary = Navy)) {
                AppScreen(vm)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AppScreen(vm: LiveViewModel) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    var showSettings by remember { mutableStateOf(false) }
    var text by remember { mutableStateOf("") }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) vm.toggleCall()
    }
    val listState = rememberLazyListState()
    LaunchedEffect(vm.items.size, vm.items.lastOrNull()) {
        if (vm.items.isNotEmpty()) listState.animateScrollToItem(vm.items.lastIndex)
    }
    val live = vm.state != ConnState.IDLE && vm.state != ConnState.ERROR

    Scaffold(
        topBar = {
            TopAppBar(
                colors = TopAppBarDefaults.topAppBarColors(containerColor = Navy, titleContentColor = Color.White),
                title = {
                    Column {
                        Text("ArogyaVaani", fontWeight = FontWeight.SemiBold)
                        Text(statusText(vm), fontSize = 12.sp, color = Color.White.copy(alpha = 0.8f))
                    }
                },
                actions = {
                    IconButton(onClick = { showSettings = true }) {
                        Icon(Icons.Default.Settings, contentDescription = "Settings", tint = Color.White)
                    }
                },
            )
        },
    ) { pad ->
        Column(
            Modifier
                .padding(pad)
                .fillMaxSize()
                .background(Color(0xFFF6F8FC))
                .imePadding(),
        ) {
            NetworkStrip(vm)
            LazyRow(contentPadding = PaddingValues(horizontal = 10.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                items(LANGUAGES) { lang ->
                    FilterChip(
                        selected = vm.language == lang.code,
                        onClick = { vm.selectLanguage(lang.code) },
                        enabled = !live,
                        label = { Text(lang.label) },
                    )
                }
            }
            vm.riskLevel?.let { RiskBanner(it) }
            LazyColumn(
                state = listState,
                modifier = Modifier.weight(1f).fillMaxWidth(),
                contentPadding = PaddingValues(12.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (vm.items.isEmpty()) {
                    item {
                        Text(
                            if (live) "Bol‑iye… describe the visit in your own language."
                            else "Tap the mic and describe the home visit.\nमाइक दबाइए और विज़िट के बारे में बताइए।",
                            color = Color.Gray, modifier = Modifier.padding(24.dp),
                        )
                    }
                }
                itemsIndexed(vm.items) { _, item -> ItemView(item) }
            }
            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 12.dp, vertical = 8.dp)
                    .navigationBarsPadding(),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                OutlinedTextField(
                    value = text,
                    onValueChange = { text = it },
                    modifier = Modifier.weight(1f),
                    placeholder = { Text("Type if it's too noisy…") },
                    singleLine = true,
                    enabled = vm.state == ConnState.LIVE,
                )
                IconButton(onClick = { vm.sendText(text); text = "" }, enabled = vm.state == ConnState.LIVE) {
                    Icon(Icons.AutoMirrored.Filled.Send, contentDescription = "Send")
                }
                Spacer(Modifier.width(6.dp))
                Box(contentAlignment = Alignment.Center) {
                    if (live) {
                        Box(
                            Modifier
                                .size(64.dp)
                                .scale(1f + vm.micLevel * 0.5f)
                                .clip(CircleShape)
                                .background(Blue.copy(alpha = 0.25f)),
                        )
                    }
                    FloatingActionButton(
                        onClick = {
                            val granted = ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) ==
                                PackageManager.PERMISSION_GRANTED
                            if (live || granted) vm.toggleCall() else permission.launch(Manifest.permission.RECORD_AUDIO)
                        },
                        containerColor = if (live) Red else Blue,
                        contentColor = Color.White,
                        shape = CircleShape,
                    ) {
                        Icon(if (live) Icons.Default.CallEnd else Icons.Default.Mic, contentDescription = "Call")
                    }
                }
            }
        }
    }
    if (showSettings) SettingsDialog(vm) { showSettings = false }
}

private fun statusText(vm: LiveViewModel): String = when (vm.state) {
    ConnState.IDLE -> "Voice co‑pilot for ASHA workers"
    ConnState.CONNECTING -> "Connecting…"
    ConnState.LIVE -> "Live · ${vm.workerId}"
    ConnState.RECONNECTING -> "Weak network – reconnecting…"
    ConnState.ERROR -> "Offline – tap mic to retry"
}

@Composable
private fun NetworkStrip(vm: LiveViewModel) {
    Row(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 10.dp, vertical = 6.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        AssistChip(onClick = {}, label = { Text(if (vm.state == ConnState.IDLE) vm.codecMode.label else vm.activeCodec, fontSize = 11.sp) })
        if (vm.state != ConnState.IDLE) {
            AssistChip(onClick = {}, label = { Text("↑${vm.upKbps.toInt()} ↓${vm.downKbps.toInt()} kbps", fontSize = 11.sp) })
            vm.latencyMs?.let { AssistChip(onClick = {}, label = { Text("${it} ms", fontSize = 11.sp) }) }
        }
        if (vm.noisyMode) AssistChip(onClick = {}, label = { Text("Noisy‑clinic ${vm.effects}".trim(), fontSize = 11.sp) })
    }
}

private fun riskColor(level: String): Color = when (level) {
    "emergency", "high" -> Red
    "moderate" -> Amber
    else -> Green
}

@Composable
private fun RiskBanner(level: String) {
    val label = when (level) {
        "emergency" -> "EMERGENCY – call 108, doctor connecting"
        "high" -> "HIGH RISK – doctor review needed today"
        "moderate" -> "MODERATE – ANM/MO review this week"
        else -> "No danger signs found"
    }
    Box(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 4.dp)
            .clip(RoundedCornerShape(10.dp))
            .background(riskColor(level))
            .padding(10.dp),
    ) { Text(label, color = Color.White, fontWeight = FontWeight.Bold) }
}

@Composable
private fun ItemView(item: UiItem) {
    when (item) {
        is UiItem.Transcript -> {
            val mine = item.role == "user"
            Row(Modifier.fillMaxWidth(), horizontalArrangement = if (mine) Arrangement.Start else Arrangement.End) {
                Text(
                    item.text,
                    modifier = Modifier
                        .fillMaxWidth(0.85f)
                        .clip(RoundedCornerShape(14.dp))
                        .background(if (mine) Color(0xFFE8F0FE) else Color.White)
                        .border(1.dp, Color(0xFFDDE3EE), RoundedCornerShape(14.dp))
                        .padding(10.dp),
                    fontSize = 15.sp,
                )
            }
        }
        is UiItem.Risk -> InfoCard(
            title = "Protocol screening: ${item.level.uppercase()}",
            color = riskColor(item.level),
        ) {
            if (item.signs.isEmpty()) Text("No danger signs in MoHFW/IMNCI checklist.", fontSize = 13.sp)
            item.signs.forEach {
                Text("⚠ ${it.label}", fontSize = 13.sp, fontWeight = FontWeight.Medium)
                Text(it.source, fontSize = 11.sp, color = Color.Gray)
            }
            if (item.nextSteps.isNotEmpty()) Text("Next: " + item.nextSteps.joinToString(" · "), fontSize = 12.sp)
            Text("Screening only – not a diagnosis.", fontSize = 11.sp, color = Color.Gray)
        }
        is UiItem.Record -> InfoCard(title = "✓ FHIR record created", color = Green) {
            val counts = item.resources.groupingBy { it.substringBefore('/') }.eachCount()
            Text(counts.entries.joinToString(" · ") { "${it.key}×${it.value}" }, fontSize = 12.sp)
            item.resources.firstOrNull { it.startsWith("Patient/") }?.let { Text(it, fontSize = 11.sp, color = Color.Gray) }
        }
        is UiItem.Action -> InfoCard(title = "✓ ${item.title}", color = Blue) { Text(item.detail, fontSize = 13.sp) }
        is UiItem.Handoff -> InfoCard(
            title = when (item.status) {
                "waiting" -> "Calling on‑duty doctor…"
                "accepted" -> "👩‍⚕️ ${item.doctor ?: "Doctor"} joined"
                else -> "Doctor hand‑off closed"
            },
            color = if (item.status == "waiting") Red else Blue,
        ) {
            when (item.status) {
                "waiting" -> Text("Stay on the line. The case summary has been sent.", fontSize = 13.sp)
                "accepted" -> Text("Doctor is reviewing" + (item.waitSeconds?.let { " · connected in ${it}s" } ?: ""), fontSize = 13.sp)
                else -> Text("Doctor's instructions are saved with the visit.", fontSize = 13.sp)
            }
        }
        is UiItem.DoctorMessage -> InfoCard(title = "👩‍⚕️ ${item.doctor}", color = Green) { Text(item.text, fontSize = 14.sp) }
        is UiItem.System -> Text(item.text, fontSize = 12.sp, color = Color.Gray, modifier = Modifier.padding(4.dp))
    }
}

@Composable
private fun InfoCard(title: String, color: Color, content: @Composable () -> Unit) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = Color.White),
        shape = RoundedCornerShape(12.dp),
    ) {
        Row {
            Box(Modifier.width(5.dp).height(80.dp).background(color))
            Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(title, fontWeight = FontWeight.SemiBold, color = color)
                content()
            }
        }
    }
}

@Composable
private fun SettingsDialog(vm: LiveViewModel, onDismiss: () -> Unit) {
    var url by remember { mutableStateOf(vm.serverUrl) }
    var worker by remember { mutableStateOf(vm.workerId) }
    var codec by remember { mutableStateOf(vm.codecMode) }
    var noisy by remember { mutableStateOf(vm.noisyMode) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Settings") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(url, { url = it }, label = { Text("Server URL (ws:// or wss://…/ws/live)") }, singleLine = true)
                OutlinedTextField(worker, { worker = it }, label = { Text("ASHA worker ID") }, singleLine = true)
                Text("Audio quality", fontWeight = FontWeight.Medium)
                CodecMode.entries.forEach { m ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        RadioButton(selected = codec == m, onClick = { codec = m })
                        Text(
                            when (m) {
                                CodecMode.AUTO -> "Auto (picks by network)"
                                CodecMode.HD -> "HD – 16 kHz (Wi‑Fi / good 4G)"
                                CodecMode.LOW -> "Low‑bandwidth – 8 kHz µ‑law, 64 kbps (2G/3G)"
                            },
                            fontSize = 13.sp,
                        )
                    }
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Switch(checked = noisy, onCheckedChange = { noisy = it })
                    Spacer(Modifier.width(8.dp))
                    Text("Noisy‑clinic mode (stricter voice detection)", fontSize = 13.sp)
                }
            }
        },
        confirmButton = {
            TextButton(onClick = { vm.updateSettings(url, worker, codec, noisy); onDismiss() }) { Text("Save") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } },
    )
}

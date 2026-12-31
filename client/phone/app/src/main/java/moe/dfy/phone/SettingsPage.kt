package moe.dfy.phone

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation

data class SettingsUi(
    val message: String = "", val busy: Boolean = false, val updateLabel: String = "检查更新",
    val packages: List<Pair<String, String>> = emptyList(), val showPackages: Boolean = false,
)

@Composable fun SettingsPage(
    settings: Settings, ui: SettingsUi, running: Boolean, save: (Settings) -> Unit,
    toggleHome: (Settings) -> Unit, showPackages: () -> Unit, update: () -> Unit,
) {
    var draft by remember(settings) { mutableStateOf(settings) }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(Paper.Gap)) {
        SettingsGroup("连接") {
            SettingField("地址", draft.server, { draft = draft.copy(server = it.trim()) }, KeyboardType.Uri)
            SettingField("令牌", draft.token, { draft = draft.copy(token = it) }, secret = true)
            SettingField("这台叫", draft.name, { draft = draft.copy(name = it) })
        }
        SettingsGroup("放在家里") {
            SettingRow("常驻") { Switch(draft.home, { draft = draft.copy(home = it) }) }
            if (draft.home) SettingRow(if (running) "开着" else "停着") {
                TextButton(onClick = { toggleHome(draft) }, modifier = Modifier.heightIn(min = Paper.Tap)) {
                    Text(if (running) "暂停" else "开始")
                }
            }
            SettingRow("省电") { Switch(draft.powerSaving, { draft = draft.copy(powerSaving = it) }) }
            SettingRow("直播模式") { Switch(draft.switches.live, { draft = draft.copy(switches = draft.switches.copy(live = it)) }) }
        }
        SettingsGroup("声音") {
            SettingRow("她的声音") { Switch(draft.switches.voice, { draft = draft.copy(switches = draft.switches.copy(voice = it)) }) }
            SettingRow("不听这些应用") {
                IconButton(if (ui.showPackages) Glyph.Back else Glyph.Next, if (ui.showPackages) "收起应用列表" else "选择应用", onClick = showPackages)
            }
            if (ui.showPackages) ui.packages.forEach { (name, label) ->
                SettingRow(label) { Checkbox(name in draft.excluded, { selected ->
                    draft = draft.copy(excluded = if (selected) draft.excluded + name else draft.excluded - name)
                }) }
            }
        }
        ActionButton("保存", { save(draft) }, gold = true)
        SettingsGroup("更新") {
            SettingRow("当前版本") { Text(BuildConfig.VERSION_NAME, style = MaterialTheme.typography.bodySmall) }
            ActionButton(if (ui.busy) "正在下载" else ui.updateLabel, update, enabled = !ui.busy && settings.server.isNotBlank())
        }
        if (ui.message.isNotEmpty()) NoticeStrip(ui.message)
        Spacer(Modifier.height(Paper.SmallGap))
    }
}

@Composable private fun SettingsGroup(title: String, content: @Composable ColumnScope.() -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
        Text(title, Modifier.padding(horizontal = Paper.SmallGap), style = MaterialTheme.typography.titleMedium)
        PaperCard(Modifier.fillMaxWidth(), content = content)
    }
}

@Composable private fun SettingRow(name: String, control: @Composable () -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = Paper.Tap).semantics(mergeDescendants = true) { contentDescription = name }, verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
        Text(name, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
        Box(Modifier.widthIn(max = Paper.SettingControlMax), contentAlignment = Alignment.CenterEnd) { control() }
    }
}

@Composable private fun SettingField(name: String, value: String, change: (String) -> Unit,
    keyboard: KeyboardType = KeyboardType.Text, secret: Boolean = false) {
    val input: @Composable (Modifier) -> Unit = { modifier ->
        OutlinedTextField(value, change, modifier.heightIn(min = Paper.Tap).semantics { contentDescription = name },
            singleLine = true, textStyle = MaterialTheme.typography.bodyMedium,
            shape = Paper.Shape, keyboardOptions = KeyboardOptions(keyboardType = keyboard),
            visualTransformation = if (secret) PasswordVisualTransformation() else VisualTransformation.None)
    }
    if (LocalDensity.current.fontScale > 1.3f) Column(verticalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
        Text(name, style = MaterialTheme.typography.bodyMedium)
        input(Modifier.fillMaxWidth())
    } else Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
        Text(name, Modifier.weight(.28f), style = MaterialTheme.typography.bodyMedium)
        input(Modifier.weight(.72f))
    }
}

@Composable fun ActionButton(text: String, action: () -> Unit, gold: Boolean = false, enabled: Boolean = true) {
    PaperSheet(Modifier.fillMaxWidth().clip(Paper.Shape).clickable(enabled = enabled, role = Role.Button, onClick = action),
        color = if (gold) Paper.Gold else Paper.White, shade = if (gold) Paper.GoldEdge else Paper.Shade) {
        Box(Modifier.heightIn(min = Paper.Tap).padding(Paper.Inset), contentAlignment = Alignment.Center) {
            Text(text, color = if (enabled) Paper.Ink else Paper.Disabled, style = MaterialTheme.typography.titleMedium)
        }
    }
}

package moe.dfy.phone

import androidx.compose.foundation.layout.*
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier

enum class PhonePage { Home, Face, History, Settings, Fun, Works }

data class PhoneActions(
    val enter: () -> Unit = {}, val configure: () -> Unit = {}, val history: () -> Unit = {},
    val loadHistory: () -> Unit = {}, val entertainment: () -> Unit = {}, val works: () -> Unit = {},
    val open: (String) -> Unit = {},
    val back: () -> Unit = {}, val save: (Settings) -> Unit = {}, val toggleHome: (Settings) -> Unit = {},
    val packages: () -> Unit = {}, val update: () -> Unit = {}, val face: FaceActions = FaceActions(),
)

@Composable fun PhoneScreen(
    ui: PhoneUi, settings: Settings, page: PhonePage, night: Boolean, draft: String,
    onDraft: (String) -> Unit, actions: PhoneActions, settingsUi: SettingsUi = SettingsUi(),
    previewCollapsed: Boolean = false,
) {
    Box(Modifier.fillMaxSize()) {
        SkyBackdrop(night && page == PhonePage.Home, page == PhonePage.Home && (!ui.connected || !ui.her.online), page == PhonePage.Home)
        Column(Modifier.fillMaxSize().safeDrawingPadding().imePadding().padding(horizontal = Paper.Inset, vertical = Paper.SmallGap),
            horizontalAlignment = Alignment.CenterHorizontally) {
            if (page != PhonePage.Home && page != PhonePage.Face) Row(
                Modifier.widthIn(max = Paper.PageWidth).fillMaxWidth().padding(bottom = Paper.SmallGap),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Paper.Gap)) {
                IconButton(Glyph.Back, "返回摘要", onClick = actions.back)
                Text(when (page) {
                    PhonePage.History -> "聊过的"
                    PhonePage.Fun -> "娱乐"
                    PhonePage.Works -> "作品集"
                    else -> "设置"
                }, style = MaterialTheme.typography.titleLarge)
            }
            Box(Modifier.weight(1f).widthIn(max = if (page == PhonePage.Home || page == PhonePage.Face) Paper.HomeWidth else Paper.PageWidth).fillMaxWidth()) {
                when (page) {
                    PhonePage.Home -> HomePage(ui, settings, actions.enter, actions.configure, actions.history, actions.entertainment, actions.works, actions.update, night)
                    PhonePage.Face -> FacePage(ui, settings.switches, draft, onDraft, actions.face, previewCollapsed, settings.powerSaving)
                    PhonePage.History -> HistoryPage(ui, actions.loadHistory)
                    PhonePage.Fun -> LinkPage(ui.her.funItems, actions.open)
                    PhonePage.Works -> LinkPage(ui.her.works, actions.open)
                    PhonePage.Settings -> SettingsPage(settings, settingsUi, ui.running, actions.save, actions.toggleHome, actions.packages, actions.update)
                }
            }
        }
    }
}

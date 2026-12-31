package moe.dfy.phone

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role

@Composable fun LinkPage(links: List<LinkItem>, open: (String) -> Unit) {
    val list = rememberLazyListState()
    LazyColumn(Modifier.fillMaxSize(), state = list,
        verticalArrangement = Arrangement.spacedBy(Paper.SmallGap)) {
        items(links) { link ->
            PaperSheet(Modifier.fillMaxWidth().clip(Paper.Shape).clickable(role = Role.Button, onClick = { open(link.url) })) {
                Row(Modifier.heightIn(min = Paper.Tap).padding(Paper.Inset), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(Paper.Gap)) {
                    Text(link.title, Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
                    Text(link.detail, color = Paper.Muted, style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }
}

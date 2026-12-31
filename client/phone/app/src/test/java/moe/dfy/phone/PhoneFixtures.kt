package moe.dfy.phone

import android.graphics.Bitmap

data class PhoneFixture(
    val name: String, val page: PhonePage, val ui: PhoneUi, val settings: Settings,
    val night: Boolean = false, val draft: String = "", val previewCollapsed: Boolean = false,
    val settingsUi: SettingsUi = SettingsUi(),
)

// 摄像头图由截图运行器传进来，造数据时不打开摄像头或连接。
fun phoneFixtures(preview: Bitmap? = null): List<PhoneFixture> {
    val at = 1_800_000_000.0
    val settings = Settings(server = "ws://127.0.0.1:8082", token = "截图用", name = "家里的手机",
        switches = Switches(mic = false, picture = false, voice = false))
    val her = HerState(here = true, online = true, doing = "在看书", scene = "desk", feeling = "今天很舒服。",
        levels = Levels(67, 73, 16), spent = .40,
        funItems = listOf(LinkItem("五子棋", "开一盘", "https://example.com/fun/new"),
            LinkItem("窗边的一盘", "五子棋，轮到你", "https://example.com/fun/window")),
        works = listOf(LinkItem("画", "24", "https://example.com/works/art"),
            LinkItem("声音", "8", "https://example.com/works/audio"),
            LinkItem("网页", "5", "https://example.com/works/web"),
            LinkItem("走过的街", "36", "https://example.com/works/streets")))
    val home = PhoneUi(her = her, connected = true)
    val messages = listOf(
        ChatMessage("her-1", "她", "窗外是不是下雪了？", at),
        ChatMessage("him-1", "他", "下了，刚开始积", at + 1),
        ChatMessage("her-2", "她", "等会儿一起去看", at + 2),
    )
    val face = home.copy(face = true, present = true, running = true, messages = messages, her = her.copy(listening = true))
    val stamp = (at * 1000).toLong()
    val mic = MicStatus(listOf(.04f,.12f,.08f,.4f,.6f,.15f,.03f,.1f,.4f,.78f,.96f,.47f,.26f,.14f,.18f,.62f,.33f,.08f,.29f,.59f,.33f,.12f,.02f,.01f),
        started = stamp, elapsed = 4, recorded = stamp - 5000, sent = stamp - 4000, heard = stamp - 3000)
    return listOf(
        PhoneFixture("白天", PhonePage.Home, home, settings),
        PhoneFixture("晚上", PhonePage.Home, home.copy(her = her.copy(scene = "asleep", asleep = true, doing = "睡着了")), settings, night = true),
        PhoneFixture("连不上", PhonePage.Home, home.copy(connected = false, notice = "连不上她，正在重连。"), settings),
        PhoneFixture("有提示", PhonePage.Home, home.copy(updateAvailable = true, her = her.copy(asks = listOf("QQ 掉线了，要扫码")),
            messages = listOf(ChatMessage("failed", "他", "你猜猜看", at, delivery = Delivery.Failed))), settings),
        PhoneFixture("面对面文字", PhonePage.Face, face, settings),
        PhoneFixture("摄像头开着", PhonePage.Face, face.copy(picture = preview, cameraState = CameraState.Ready,
            micAlive = true, mic = mic, frames = FrameStatus(stamp + 4000, stamp + 1000, stamp + 3000), point = Point(.55f, .2f, .3f, .4f),
            her = her.copy(watching = true, listening = true)), settings.copy(switches = Switches())),
        PhoneFixture("按住说话", PhonePage.Face, face.copy(recording = true, micAlive = true, mic = mic), settings),
        PhoneFixture("键盘字多", PhonePage.Face, face.copy(messages = messages + listOf(
            ChatMessage("pending", "他", "今天放了苹果", at + 3, delivery = Delivery.Pending),
            ChatMessage("failed", "他", "你猜猜看", at + 4, delivery = Delivery.Failed),
            ChatMessage("long", "她", "苹果？甜的吗？等你忙完了我们再慢慢聊，今天发生的事情我都想听。", at + 5))), settings,
            draft = "要甜一点。还有好多话想跟你说，今天回来的路上看到了很好看的晚霞。", previewCollapsed = true),
        PhoneFixture("她还没来", PhonePage.Face, face.copy(her = her.copy(here = false, doing = "在刷 B 站")), settings),
        PhoneFixture("聊过的", PhonePage.History, home.copy(history = listOf(
            ChatLine("她", "昨天的晚霞也很好看。", at - 86400), ChatLine("他", "下次一起看。", at - 86390),
            ChatLine("她", "回来啦。", at), ChatLine("他", "嗯，今天想吃咖喱。", at + 1))), settings),
        PhoneFixture("设置", PhonePage.Settings, home.copy(running = true), settings.copy(home = true)),
        PhoneFixture("她正在说话", PhonePage.Face, face.copy(messages = messages + ChatMessage("voice", "她", "きれいだね、行こう！", at + 3, audio = true),
            playing = "voice", more = true), settings.copy(switches = Switches(picture = false))),
        PhoneFixture("娱乐", PhonePage.Fun, home, settings),
        PhoneFixture("作品集", PhonePage.Works, home, settings),
        PhoneFixture("入口为空", PhonePage.Home, home.copy(her = her.copy(funItems = emptyList(), works = emptyList())), settings),
        PhoneFixture("采集失败", PhonePage.Face, face.copy(cameraState = CameraState.Failed,
            cameraError = "摄像头没有画面，请重新开启。", micError = "录音没有数据，正在重开。",
            messages = messages + ChatMessage("mic", "他", "语音消息", at + 3, audio = true, hearing = true, delivery = Delivery.Failed)),
            settings.copy(switches = Switches())),
        PhoneFixture("仅预览", PhonePage.Face, face.copy(picture = preview, cameraState = CameraState.Ready,
            her = her.copy(here = false)), settings.copy(switches = Switches(mic = false, voice = false))),
        PhoneFixture("小预览", PhonePage.Face, face.copy(picture = preview, cameraState = CameraState.Ready,
            micAlive = true, mic = mic, her = her.copy(watching = true, listening = true)),
            settings.copy(switches = Switches()), previewCollapsed = true),
    )
}

class_name DeskLayout
extends RefCounted
## 桌面布局用当前屏可用区域内的逻辑像素。只有设置窗口和鼠标穿透区时换成物理像素。


## 贴到最近的那条边：那张画面被边切掉的一侧正好对着屏幕边，顺着边不出屏。
## 离哪条边近，按"脚底中点挪到贴着那条边要走多远"比（已经贴着的那条是 0，所以贴好以后不会自己换边）
static func nearest_edge(avatar: Avatar, anchor: Vector2, area: Vector2) -> String:
	var best := ""
	var best_far := INF
	for edge: String in CharacterPack.EDGES:
		var r := avatar.edge_rect(edge)
		var far: float = {"left": anchor.x + r.position.x, "right": area.x - anchor.x - r.end.x,
			"top": anchor.y + r.position.y, "bottom": area.y - anchor.y - r.end.y}[edge]
		if absf(far) < best_far:
			best = edge
			best_far = absf(far)
	return best


## 贴着这条边时脚底中点该在哪：被边切掉的那一侧对着屏幕边，顺着边照 anchor 的位置、不出屏
static func along_edge(edge: String, rect: Rect2, anchor: Vector2, area: Vector2) -> Vector2:
	var low := -rect.position  # 脚底中点最小能到哪、最大能到哪，她有像素的地方才不出屏
	var high := area - rect.end
	match edge:
		"left":
			return Vector2(low.x, clampf(anchor.y, low.y, high.y))
		"right":
			return Vector2(high.x, clampf(anchor.y, low.y, high.y))
		"top":
			return Vector2(clampf(anchor.x, low.x, high.x), low.y)
		_:
			return Vector2(clampf(anchor.x, low.x, high.x), high.y)


## 输入条、气泡共用一列。返回预留区，历史气泡在区内增减时窗口不必跟着改大小。
static func place_chat(bar: ControlBar, bubbles: BubbleStack, x: float, top: float, foot_y: float,
		area: Vector2, hang_down: bool) -> Rect2:
	var col := bubbles.scale.x
	bubbles.set_flipped(hang_down)
	bar.size = Vector2(UiStyle.BUBBLE_WIDTH, bar.get_combined_minimum_size().y)
	var gap: float = UiStyle.BUBBLE_SPACING * col if bar.size.y > 0.0 else 0.0
	var bar_h := bar.size.y * col
	bar.position = Vector2(x, maxf(top, 0.0) if hang_down else foot_y - bar_h)
	var near_bar := bar.position.y + bar_h + gap if hang_down else bar.position.y - gap
	var space := area.y - near_bar if hang_down else near_bar
	bubbles.set_history_cap(maxf(0.0, space - UiStyle.SCREEN_MARGIN.y) / col)
	bubbles.size = Vector2(UiStyle.BUBBLE_WIDTH, bubbles.get_combined_minimum_size().y)
	bubbles.position = Vector2(x, near_bar if hang_down else near_bar - bubbles.size.y * col)
	var height := UiStyle.WINDOW_RESERVE_HEIGHT * col
	return Rect2(x, bar.position.y if hang_down else foot_y - height, UiStyle.BUBBLE_WIDTH * col, height)


## 窗口挪到这一列（加上给聊天列预留的 reserve）的外接框上，画面整体平移回去（各节点的坐标仍是屏上的），再圈出接收鼠标的多边形。
## 左上角对齐到物理像素；逻辑尺寸取 WINDOW_SIZE_STEP 的倍数：DPI 缩放都是 0.25 的倍数，
## 这样物理尺寸是整数、缩放系数不带误差，拖动时尺寸也不会跟着小数来回跳
static func fit_window(host: Control, rows: Array[Rect2], reserve: Rect2, area: Vector2,
		screen_origin: Vector2i, ui_scale: float) -> void:
	var polygon := column_polygon(rows)
	if polygon.is_empty():
		return
	var bounds := reserve
	for point in polygon:
		bounds = bounds.expand(point)
	# 窗口不出这块屏：她贴着边探头时，边后面那一截（躲下去的、绑定多画出去的）由窗口边切掉，不会露到旁边那块屏上
	bounds = bounds.intersection(Rect2(Vector2.ZERO, area))
	var origin := Vector2i((bounds.position * ui_scale).floor())  # 相对这块屏可用区域的左上角，物理像素
	# 左上角往回对齐时最多让出一个物理像素，留的余量盖得住；不按对齐后的零头算，尺寸才不随位置变
	var extent := bounds.size + Vector2.ONE * UiStyle.WINDOW_SIZE_SLACK
	var logical := Vector2i((extent / UiStyle.WINDOW_SIZE_STEP).ceil() * UiStyle.WINDOW_SIZE_STEP)
	var pixels := Vector2i(Vector2(logical) * ui_scale)
	var at := screen_origin + origin
	var win := host.get_window()
	win.content_scale_mode = Window.CONTENT_SCALE_MODE_CANVAS_ITEMS
	win.content_scale_aspect = Window.CONTENT_SCALE_ASPECT_EXPAND
	if win.position != at:
		win.position = at
	if win.size != pixels:  # 挪到 DPI 不同的屏时系统可能按新 DPI 改过尺寸，挪完再定
		win.size = pixels
	if win.content_scale_size != logical:
		win.content_scale_size = logical
	host.position = -Vector2(origin) / ui_scale
	for i in polygon.size():
		polygon[i] = polygon[i] * ui_scale - Vector2(origin)
	win.mouse_passthrough_polygon = polygon


## 一块界面在屏上实际占的地方：get_rect 不算 scale（房子、屋里、聊天列是整块缩放的）
static func shown(c: Control) -> Rect2:
	return Rect2(c.position, c.size * c.scale)


## 把一列矩形（气泡、状态牌、形象、道具、底栏，大致上下排、可以重叠）围成一个多边形：
## 按纵坐标切成横条，每条取盖住它的矩形的最左到最右；两块之间没盖到的空隙沿用上一条的宽度，保证连成一片
static func column_polygon(rects: Array[Rect2]) -> PackedVector2Array:
	var ys: Array[float] = []
	for r in rects:
		for y in [r.position.y, r.end.y]:
			if not ys.has(y):
				ys.append(y)
	ys.sort()
	var bands: Array[Rect2] = []  # 每条的 x 范围，相邻同宽的合并
	for i in ys.size() - 1:
		var y0 := ys[i]
		var y1 := ys[i + 1]
		var left := INF
		var right := -INF
		for r in rects:
			if r.position.y < y1 and r.end.y > y0:
				left = minf(left, r.position.x)
				right = maxf(right, r.end.x)
		if left == INF:  # 两块之间的空隙
			left = bands[-1].position.x
			right = bands[-1].end.x
		if not bands.is_empty() and is_equal_approx(bands[-1].position.x, left) and is_equal_approx(bands[-1].end.x, right):
			bands[-1].size.y = y1 - bands[-1].position.y
		else:
			bands.append(Rect2(left, y0, right - left, y1 - y0))
	var polygon := PackedVector2Array()
	for r in bands:  # 右边从上往下
		polygon.append(Vector2(r.end.x, r.position.y))
		polygon.append(Vector2(r.end.x, r.end.y))
	for i in range(bands.size() - 1, -1, -1):  # 左边从下往上
		polygon.append(Vector2(bands[i].position.x, bands[i].end.y))
		polygon.append(Vector2(bands[i].position.x, bands[i].position.y))
	return polygon

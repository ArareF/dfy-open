class_name ScenePack
## 一份（scene）里的图怎么做（交接文档 scene 一节）：主图等比缩到协议的像素上限以内、编成 JPEG；
## 之前变化大的几张按时间排成一张小图，每格左上角标时刻，宽高比垫到方形到 16:9 之间。
## 都是静态函数、不碰场景树，工作线程里调（编一张 1920×1080 的 JPEG 要几十毫秒）。

## 等比缩到主图的像素上限以内（已经在以内就原样，不动原图）
static func fit_main(img: Image) -> Image:
	var out := img.duplicate() as Image
	out.convert(Image.FORMAT_RGB8)
	var size := scaled_size(out.get_size(), Protocol.MAIN_MAX_PIXELS)
	if size != out.get_size():
		out.resize(size.x, size.y, Image.INTERPOLATE_BILINEAR)
	return out


## 一张图编成协议里的样子：{format: jpeg, image: base64}。超了字节上限就一级级降质量
static func part(img: Image) -> Dictionary:
	var bytes := PackedByteArray()
	for quality in UiStyle.PICK_JPEG_QUALITIES:
		bytes = img.save_jpg_to_buffer(quality)
		if bytes.size() <= Protocol.SCREEN_MAX_BYTES:
			break
	return {"format": "jpeg", "image": Marshalls.raw_to_base64(bytes)}


## 缩到 pixels 像素以内再编成协议里的样子（问判断、写字用的小图，不动原图）
static func small(img: Image, pixels: int) -> Dictionary:
	var out := img.duplicate() as Image
	var size := scaled_size(out.get_size(), pixels)
	if size != out.get_size():
		out.resize(size.x, size.y, Image.INTERPOLATE_BILINEAR)
	return part(out)


## 等比缩到 max_pixels 像素以内（已经在以内就原样）；往下取整，缩完不会超
static func scaled_size(size: Vector2i, max_pixels: int) -> Vector2i:
	var pixels := float(size.x) * size.y
	if pixels <= max_pixels:
		return size
	var k := sqrt(max_pixels / pixels)
	return Vector2i(maxi(1, floori(size.x * k)), maxi(1, floori(size.y * k)))


## 拼小图用的一格：等比缩进 PICK_CELL_BOX 见方以内
static func cell(img: Image) -> Image:
	var out := img.duplicate() as Image
	out.convert(Image.FORMAT_RGB8)
	var box := UiStyle.PICK_CELL_BOX
	var k := minf(float(box) / out.get_width(), float(box) / out.get_height())
	if k < 1.0:
		out.resize(maxi(1, int(out.get_width() * k)), maxi(1, int(out.get_height() * k)), Image.INTERPOLATE_BILINEAR)
	return out


## 之前变化大的几张拼成一张：cells 是 [{img: Image（cell 缩好的）, label: "HH:MM:SS"}]，按时间排、先的在前。
## 排成几列几行（列数取平方根往上），每格一样大，左上角标时刻；整张的宽高比垫到协议的方形到 16:9 之间，
## 超了像素上限再等比缩。没有格子返回 null
static func board(cells: Array) -> Image:
	if cells.is_empty():
		return null
	var w := 0
	var h := 0
	for c in cells:
		w = maxi(w, (c["img"] as Image).get_width())
		h = maxi(h, (c["img"] as Image).get_height())
	var cols := ceili(sqrt(cells.size()))
	var rows := ceili(float(cells.size()) / cols)
	var gap := UiStyle.PICK_BOARD_GAP
	var size := Vector2i(cols * w + (cols + 1) * gap, rows * h + (rows + 1) * gap)
	# 宽高比垫进协议的范围：太宽了上下垫，太高了左右垫
	var ratio := float(size.x) / size.y
	var pad := Vector2i.ZERO
	if ratio > Protocol.BOARD_ASPECT_MAX:
		pad.y = ceili(size.x / Protocol.BOARD_ASPECT_MAX) - size.y
	elif ratio < Protocol.BOARD_ASPECT_MIN:
		pad.x = ceili(size.y * Protocol.BOARD_ASPECT_MIN) - size.x
	var out := Image.create(size.x + pad.x, size.y + pad.y, false, Image.FORMAT_RGB8)
	out.fill(UiStyle.PICK_BOARD_BACK)
	for i in cells.size():
		var img: Image = cells[i]["img"]
		var at := Vector2i(pad.x / 2 + gap + (i % cols) * (w + gap), pad.y / 2 + gap + (i / cols) * (h + gap))
		at += Vector2i((w - img.get_width()) / 2, (h - img.get_height()) / 2)
		out.blit_rect(img, Rect2i(Vector2i.ZERO, img.get_size()), at)
		stamp(out, str(cells[i]["label"]), at + Vector2i(4, 4))
	var fit := scaled_size(out.get_size(), Protocol.BOARD_MAX_PIXELS)
	if fit != out.get_size():
		out.resize(fit.x, fit.y, Image.INTERPOLATE_BILINEAR)
	return out


## 在图上写一串时刻（只认数字和冒号）：深色底、白字，3×5 的点阵放大 PICK_STAMP_SCALE 倍
static func stamp(img: Image, text: String, at: Vector2i) -> void:
	var s := UiStyle.PICK_STAMP_SCALE
	var width := text.length() * 4 * s + s
	img.fill_rect(Rect2i(at, Vector2i(width, 7 * s)).intersection(Rect2i(Vector2i.ZERO, img.get_size())), Color(0, 0, 0, 1))
	var x := at.x + s
	for ch in text:
		var rows: Array = _GLYPHS.get(ch, [])
		for row in rows.size():
			for col in 3:
				if (rows[row] >> (2 - col)) & 1:
					img.fill_rect(Rect2i(x + col * s, at.y + s + row * s, s, s).intersection(Rect2i(Vector2i.ZERO, img.get_size())),
						Color(1, 1, 1, 1))
		x += 4 * s


## 3×5 点阵：每行三位，高位在左
const _GLYPHS := {
	"0": [7, 5, 5, 5, 7], "1": [2, 6, 2, 2, 7], "2": [7, 1, 7, 4, 7], "3": [7, 1, 7, 1, 7], "4": [5, 5, 7, 1, 1],
	"5": [7, 4, 7, 1, 7], "6": [7, 4, 7, 5, 7], "7": [7, 1, 1, 1, 1], "8": [7, 5, 7, 5, 7], "9": [7, 5, 7, 1, 7],
	":": [0, 2, 0, 2, 0],
}


## 比画面用的缩略图（灰度、PEEK_THUMB_SIZE）：先平均再缩，噪点不算变化。不动原图
static func thumbnail(img: Image) -> Image:
	var t := img.duplicate() as Image
	t.resize(UiStyle.PEEK_THUMB_SIZE.x, UiStyle.PEEK_THUMB_SIZE.y, Image.INTERPOLATE_TRILINEAR)
	t.convert(Image.FORMAT_L8)
	return t


## 两张缩略图差多少（0～1：每个像素灰度差的平均）
static func change(a: Image, b: Image) -> float:
	if a == null or b == null:
		return 1.0
	var da := a.get_data()
	var db := b.get_data()
	if da.size() != db.size() or da.is_empty():
		return 1.0
	var total := 0
	for i in da.size():
		total += absi(da[i] - db[i])
	return total / (255.0 * da.size())

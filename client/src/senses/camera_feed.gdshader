shader_type canvas_item;
// 相机的画面转成 RGB（CameraSense 的 SubViewport 里用）。mode 是 CameraFeed 的数据类型：
// 3 是亮度和色度分两张给（安卓），别的当成一张 RGB。

uniform sampler2D y_tex : filter_linear;
uniform sampler2D cbcr_tex : filter_linear;
uniform int mode = 1;

void fragment() {
	if (mode == 3) {
		float y = texture(y_tex, UV).r;
		vec2 c = texture(cbcr_tex, UV).rg - vec2(0.5);
		COLOR = vec4(y + 1.402 * c.g, y - 0.344 * c.r - 0.714 * c.g, y + 1.772 * c.r, 1.0);
	} else {
		COLOR = vec4(texture(y_tex, UV).rgb, 1.0);
	}
}

shader_type canvas_item;
// 小房子的图（src/ui/away_house.gd）：断开时整张去色。gray 是去掉几成。

uniform float gray : hint_range(0.0, 1.0) = 0.0;

void fragment() {
	float light = dot(COLOR.rgb, vec3(0.299, 0.587, 0.114));
	COLOR.rgb = mix(COLOR.rgb, vec3(light), gray);
}

class_name Daylight
## 这会儿是白天还是夜里：照这台设备自己的钟（UiStyle.DAY_FROM_HOUR 到 DAY_UNTIL_HOUR 是白天），和她睡没睡无关——
## 她白天也会睡，夜里也会醒着。小房子、屋里、手机摘要页的天都照它换。


static func night() -> bool:
	var hour: int = Time.get_time_dict_from_system()["hour"]
	return hour < UiStyle.DAY_FROM_HOUR or hour >= UiStyle.DAY_UNTIL_HOUR

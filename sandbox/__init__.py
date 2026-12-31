"""她的沙盒。单独一个服务，不认识 dfy，也没有账号和密钥。"""
import mimetypes

mimetypes.add_type("audio/opus", ".opus")  # 有的系统不认这两种
mimetypes.add_type("image/webp", ".webp")

LIMITS = {
    "seconds": 300,  # 工具做一次最多多久
    "smoke_seconds": 60,  # 换上之前试一遍最多多久
    "log_bytes": 65536,  # 输出只留最后这么多
    "raw_seconds": 7 * 86400,  # 临时的留多久
    "sweep_seconds": 3600,  # 多久清一次
    "body_bytes": 64 * 1024 * 1024,
    "site_head_bytes": 64 * 1024,
    "disk_reserve": 128 * 1024 * 1024,  # 开工前至少要剩这么多
}

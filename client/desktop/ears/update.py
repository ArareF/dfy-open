"""新版自己下好，他点了安装再换上。"""
from pathlib import Path
import shutil
import subprocess
import zipfile

import httpx

# 等客户端退干净，还从这个目录开着的都关掉，不然它们占着的文件换不了。照清单换文件，旧版多出来的删掉。
# 带版本号的那份最后换：中途没换成的，下次还查得到新版。他的设置不在程序目录里，不受影响。
INSTALL = r"""param([int]$App, [int]$Helper, [string]$New, [string]$Target)
$ErrorActionPreference = 'Stop'
Wait-Process -Id $App, $Helper -Timeout 15 -ErrorAction SilentlyContinue
for ($n = 0; $n -lt 30; $n++) {
    $left = Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith("$Target\", 'OrdinalIgnoreCase') }
    if (-not $left) { break }
    $left | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 300
}
try {
    $before = Get-Content -LiteralPath "$Target\files.json" -Raw -Encoding UTF8 | ConvertFrom-Json
    $now = Get-Content -LiteralPath "$New\files.json" -Raw -Encoding UTF8 | ConvertFrom-Json
    Move-Item -LiteralPath "$New\ears\config.json" -Destination "$New.config" -Force
    Copy-Item -Path "$New\*" -Destination $Target -Recurse -Force
    Move-Item -LiteralPath "$New.config" -Destination "$Target\ears\config.json" -Force
    foreach ($file in $before) { if ($file -notin $now) { Remove-Item -LiteralPath (Join-Path $Target $file) -Force -ErrorAction SilentlyContinue } }
    Remove-Item -LiteralPath $New -Recurse -Force
} finally { Start-Process -FilePath "$Target\winter.exe" }
"""


async def download(base, current, directory):
    async with httpx.AsyncClient(timeout=60, base_url=httpx.URL(base).join("/")) as http:
        response = await http.get("/client/latest.json", params={"kind": "desktop"})
        response.raise_for_status()
        latest = response.json()
        if not isinstance(latest, dict) or any(not isinstance(latest.get(key), str) or not latest[key] for key in ("version", "file")):
            raise ValueError("更新清单缺少版本或文件名")
        if latest["version"] == current:
            return {}
        package, new = directory / "update.zip", directory / "update"
        async with http.stream("GET", f"/client/{latest['file']}") as response:
            response.raise_for_status()
            with package.open("wb") as out:
                async for chunk in response.aiter_bytes():
                    out.write(chunk)
    shutil.rmtree(new, ignore_errors=True)
    with zipfile.ZipFile(package) as archive:
        archive.extractall(new)
    package.unlink()
    return {"version": latest["version"], "new": str(new)}


def install(update, target, app, helper):
    script = Path(update["new"]).with_name("install.ps1")
    script.write_text(INSTALL, encoding="utf-8-sig")
    subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), str(app), str(helper),
                      update["new"], str(Path(target))], creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)

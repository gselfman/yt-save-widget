$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Root = Split-Path -Parent $PSScriptRoot
$HostName = "com.ytsave.widget"
$ExtId = (Get-Content -Raw (Join-Path $Root "native-host\extension_id.txt")).Trim()
$InstallDir = Join-Path $env:LOCALAPPDATA "YTSaveWidget"
$ManifestPath = Join-Path $InstallDir "com.ytsave.widget.json"
$HostBat = Join-Path $InstallDir "host.bat"
$HostExe = Join-Path $InstallDir "host.exe"
$HostSource = Join-Path $InstallDir "host.py"

function Refresh-Path {
    $machine = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [System.Environment]::GetEnvironmentVariable("Path", "User")
    $wingetLinks = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links"
    $env:Path = "$machine;$user;$wingetLinks"
}

function Find-OnPathOrDisk($CommandName, $ExtraPaths) {
    $cmd = Get-Command $CommandName -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($path in $ExtraPaths) {
        if ($path -and (Test-Path $path)) { return $path }
    }
    return $null
}

function Find-Python {
    $candidates = @()
    foreach ($name in @("py", "python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { $candidates += $cmd.Source }
    }
    $pythonRoot = Join-Path $env:LOCALAPPDATA "Programs\Python"
    if (Test-Path $pythonRoot) {
        $candidates += Get-ChildItem -Path $pythonRoot -Filter python.exe -Recurse -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName }
    }
    foreach ($candidate in $candidates) {
        try {
            if ($candidate -like "*\py.exe") {
                & $candidate -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
                if ($LASTEXITCODE -eq 0) { return @{ Exe = $candidate; Args = @("-3") } }
            } else {
                & $candidate -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
                if ($LASTEXITCODE -eq 0) { return @{ Exe = $candidate; Args = @() } }
            }
        } catch {}
    }
    return $null
}

function Ensure-Tool($CommandName, $WingetId, $Label, $ExtraPaths) {
    if (Find-OnPathOrDisk $CommandName $ExtraPaths) { return }
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        throw "$Label не найден. Установите его и запустите установщик снова."
    }
    Write-Host "Устанавливаю $Label через winget..."
    & winget install --id $WingetId -e --accept-package-agreements --accept-source-agreements
    Refresh-Path
    if (-not (Find-OnPathOrDisk $CommandName $ExtraPaths)) {
        throw "$Label установлен, но ещё не виден. Закройте окно, откройте новое и снова запустите install-windows.bat."
    }
}

function Compile-HostLauncher($PythonExe, $ScriptPath, $OutputExe) {
    $source = @"
using System.Diagnostics;
public static class YtSaveHost {
  public static int Main() {
    var start = new ProcessStartInfo();
    start.FileName = @"$PythonExe";
    start.Arguments = "\`"$ScriptPath\`"";
    start.UseShellExecute = false;
    start.CreateNoWindow = true;
    using (var process = Process.Start(start)) {
      process.WaitForExit();
      return process.ExitCode;
    }
  }
}
"@
    $compiler = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
    if (-not (Test-Path $compiler)) {
        $compiler = Join-Path $env:WINDIR "Microsoft.NET\Framework\v4.0.30319\csc.exe"
    }
    if (Test-Path $compiler) {
        $csPath = Join-Path $InstallDir "host-launcher.cs"
        [System.IO.File]::WriteAllText($csPath, $source)
        & $compiler /nologo /target:winexe /out:$OutputExe $csPath
        if (($LASTEXITCODE -eq 0) -and (Test-Path $OutputExe)) { return $true }
    }
    try {
        Add-Type -TypeDefinition $source -Language CSharp -OutputAssembly $OutputExe -OutputType WindowsApplication
        return (Test-Path $OutputExe)
    } catch {
        return $false
    }
}

Refresh-Path

Write-Host "ID расширения: $ExtId"
Write-Host "Каталог помощника: $InstallDir"

$python = Find-Python
if (-not $python) {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) { throw "Нужен Python 3.10 или новее. Установите его с python.org и повторите." }
    Write-Host "Устанавливаю Python через winget..."
    & winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements
    Refresh-Path
    $python = Find-Python
    if (-not $python) { throw "Python установлен, но ещё не виден. Закройте окно и снова запустите install-windows.bat." }
}

$ffmpegExtras = @(
    (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links\ffmpeg.exe"),
    (Join-Path ${env:ProgramFiles} "ffmpeg\bin\ffmpeg.exe")
)
$ffprobeExtras = @(
    (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links\ffprobe.exe"),
    (Join-Path ${env:ProgramFiles} "ffmpeg\bin\ffprobe.exe")
)
$nodeExtras = @(
    (Join-Path ${env:ProgramFiles} "nodejs\node.exe")
)

Ensure-Tool "ffmpeg" "Gyan.FFmpeg" "FFmpeg" $ffmpegExtras
Ensure-Tool "ffprobe" "Gyan.FFmpeg" "FFprobe" $ffprobeExtras
if (-not (Find-OnPathOrDisk "node" $nodeExtras) -and -not (Find-OnPathOrDisk "deno" @())) {
    Ensure-Tool "node" "OpenJS.NodeJS.LTS" "Node.js" $nodeExtras
}

New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
Copy-Item (Join-Path $Root "native-host\host.py") $HostSource -Force

$venvPython = Join-Path $InstallDir ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "Создаю виртуальное окружение Python..."
    & $python.Exe @($python.Args + @("-m", "venv", (Join-Path $InstallDir ".venv")))
}
& $venvPython -m pip install -U "yt-dlp[default]" | Out-Null

@"
@echo off
setlocal
"%~dp0.venv\Scripts\python.exe" -u "%~dp0host.py"
"@ | Set-Content -Encoding ASCII -Path $HostBat

$compiled = Compile-HostLauncher $venvPython $HostSource $HostExe
$HostPath = if ($compiled) { $HostExe } else { $HostBat }
if (-not $compiled) {
    Write-Host "Не удалось собрать host.exe, использую host.bat."
}

$escapedHost = $HostPath.Replace('\', '\\')
$manifest = @"
{
  "name": "$HostName",
  "description": "YT Save Widget native host",
  "path": "$escapedHost",
  "type": "stdio",
  "allowed_origins": [
    "chrome-extension://$ExtId/"
  ]
}
"@
[System.IO.File]::WriteAllText($ManifestPath, $manifest, [System.Text.UTF8Encoding]::new($false))

$registryRoots = @(
    "HKCU:\Software\Google\Chrome\NativeMessagingHosts\$HostName",
    "HKCU:\Software\Chromium\NativeMessagingHosts\$HostName",
    "HKCU:\Software\Yandex\YandexBrowser\NativeMessagingHosts\$HostName",
    "HKCU:\Software\Comet\NativeMessagingHosts\$HostName",
    "HKCU:\Software\Microsoft\Edge\NativeMessagingHosts\$HostName"
)
foreach ($key in $registryRoots) {
    New-Item -Path $key -Force | Out-Null
    Set-ItemProperty -Path $key -Name "(default)" -Value $ManifestPath
    Write-Host "Зарегистрирован помощник: $key"
}

Write-Host "Проверяю помощник..."
$ping = & $venvPython -c @"
import json, struct, subprocess, sys
proc = subprocess.Popen([r'$HostPath'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
msg = json.dumps({'type': 'ping'}).encode()
proc.stdin.write(struct.pack('<I', len(msg)) + msg)
proc.stdin.flush()
raw = proc.stdout.read(4)
if len(raw) < 4:
    raise SystemExit('host did not answer')
length = struct.unpack('<I', raw)[0]
payload = json.loads(proc.stdout.read(length).decode())
proc.kill()
print(json.dumps(payload, ensure_ascii=False))
sys.exit(0 if payload.get('ready') else 1)
"@
Write-Host $ping

Write-Host ""
Write-Host "Готово. Загрузите расширение вручную:"
Write-Host "1. Chrome и Comet: chrome://extensions"
Write-Host "2. Яндекс Браузер: browser://extensions"
Write-Host "3. Включите режим разработчика и нажмите «Загрузить распакованное»."
Write-Host "4. Выберите папку:"
Write-Host "   $(Join-Path $Root 'extension')"
Write-Host "5. ID расширения должен быть $ExtId"
Write-Host "После обновления снова запустите scripts\install-windows.bat и перезапустите браузер."

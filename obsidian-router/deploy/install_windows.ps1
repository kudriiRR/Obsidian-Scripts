param(
    [string]$ConfigPath = ""
)

$ErrorActionPreference = "Stop"

$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
    $ConfigPath = Join-Path $ProjectDir "config.yaml"
}

if (-not (Test-Path $ConfigPath)) {
    Write-Host "[ERROR] Файл конфигурации не найден: $ConfigPath" -ForegroundColor Red
    Write-Host "Использование: .\install_windows.ps1 -ConfigPath C:\path\to\config.yaml"
    exit 1
}

$ConfigPath = (Resolve-Path $ConfigPath).Path
$VenvDir = Join-Path $ProjectDir ".venv"
$PythonExe = Join-Path $VenvDir "Scripts\python.exe"
$PythonwExe = Join-Path $VenvDir "Scripts\pythonw.exe"
$MainScript = Join-Path $ProjectDir "app\main.py"
$TaskName = "ObsidianRouter"

Write-Host "[1/4] Создание виртуального окружения Python..." -ForegroundColor Cyan
python -m venv $VenvDir
& $PythonExe -m pip install --upgrade pip -q
& $PythonExe -m pip install -r (Join-Path $ProjectDir "requirements.txt") -q

Write-Host "[2/4] Создание фонового лаунчера (без окна консоли)..." -ForegroundColor Cyan
$RunScript = Join-Path $ProjectDir "deploy\run_windows.ps1"
$RunnerContent = @"
`$env:CONFIG_FILE = "$ConfigPath"
`$env:PYTHONUNBUFFERED = "1"
Set-Location "$ProjectDir"
Start-Process -FilePath "$PythonwExe" -ArgumentList "`"$MainScript`"" -WindowStyle Hidden
"@
Set-Content -Path $RunScript -Value $RunnerContent -Encoding UTF8

Write-Host "[3/4] Регистрация задачи в Планировщике Windows (автозапуск при входе)..." -ForegroundColor Cyan
$Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$RunScript`""
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 0) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Obsidian Vault Tag & Date Router" | Out-Null

Write-Host "[4/4] Запуск роутера в фоне..." -ForegroundColor Cyan
Start-ScheduledTask -TaskName $TaskName

Write-Host "`nГотово! Скрипт запущен в фоне и добавлен в автозагрузку." -ForegroundColor Green
Write-Host "Управление задачей:"
Write-Host "  Открыть Планировщик заданий: taskschd.msc -> задача '$TaskName'"
Write-Host "  Остановить фоновый процесс:  Stop-ScheduledTask -TaskName '$TaskName'"
Write-Host "  Удалить из автозагрузки:     Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"

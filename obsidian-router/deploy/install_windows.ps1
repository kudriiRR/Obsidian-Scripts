param(
    [string[]]$ConfigPath = @()
)

$ErrorActionPreference = "Stop"

$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$ManifestPath = Join-Path $ProjectDir "generated\setup.json"
$ManagedTasksPath = Join-Path $ProjectDir "generated\windows-tasks.json"

if ($ConfigPath.Count -gt 0) {
    $ConfigFiles = @($ConfigPath | ForEach-Object { (Resolve-Path -LiteralPath $_).Path })
} elseif (Test-Path -LiteralPath $ManifestPath -PathType Leaf) {
    $Manifest = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($Manifest.deployment -ne "windows") {
        throw "Мастер настройки сохранён для '$($Manifest.deployment)'. Сначала запустите python .\deploy\setup.py и выберите Windows."
    }
    $ConfigFiles = @($Manifest.instances | ForEach-Object {
        (Resolve-Path -LiteralPath (Join-Path $ProjectDir $_.config)).Path
    })
} else {
    $LegacyConfig = Join-Path $ProjectDir "config.yaml"
    if (-not (Test-Path -LiteralPath $LegacyConfig -PathType Leaf)) {
        throw "Конфигурация не найдена. Сначала выполните: python .\deploy\setup.py"
    }
    $ConfigFiles = @((Resolve-Path -LiteralPath $LegacyConfig).Path)
}

if ($ConfigFiles.Count -eq 0) {
    throw "Мастер настройки не создал конфигураций. Запустите python .\deploy\setup.py ещё раз."
}

$InstalledTasks = @()
foreach ($Config in $ConfigFiles) {
    if (-not (Test-Path -LiteralPath $Config -PathType Leaf)) {
        throw "Файл конфигурации не найден: $Config"
    }
}

$PythonCommand = Get-Command python -ErrorAction SilentlyContinue
if (-not $PythonCommand) {
    throw "Python 3.10+ не найден. Установите Python и включите Add Python to PATH."
}
& $PythonCommand.Source -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if ($LASTEXITCODE -ne 0) {
    throw "Требуется Python 3.10 или новее."
}

$VenvDir = Join-Path $ProjectDir ".venv"
$PythonExe = Join-Path $VenvDir "Scripts\python.exe"
$PythonwExe = Join-Path $VenvDir "Scripts\pythonw.exe"
$RunnerScript = Join-Path $ProjectDir "deploy\run_instance.py"
$LogDir = Join-Path $ProjectDir "generated\logs"

Write-Host "Создаю виртуальное окружение и устанавливаю зависимости..." -ForegroundColor Cyan
& $PythonCommand.Source -m venv $VenvDir
if ($LASTEXITCODE -ne 0) { throw "Не удалось создать виртуальное окружение." }
& $PythonExe -m pip install --upgrade pip --quiet
if ($LASTEXITCODE -ne 0) { throw "Не удалось обновить pip." }
& $PythonExe -m pip install -r (Join-Path $ProjectDir "requirements.txt") --quiet
if ($LASTEXITCODE -ne 0) { throw "Не удалось установить зависимости." }

$Trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1)

foreach ($Config in $ConfigFiles) {
    $Instance = [IO.Path]::GetFileNameWithoutExtension($Config)
    $SafeInstance = ($Instance -replace '[^a-zA-Z0-9_-]', '-').Trim('-')
    if ([string]::IsNullOrWhiteSpace($SafeInstance)) { $SafeInstance = "vault" }
    $TaskName = "ObsidianRouter-$SafeInstance"
    $Arguments = "`"$RunnerScript`" --config `"$Config`" --log-dir `"$LogDir`""
    $Action = New-ScheduledTaskAction `
        -Execute $PythonwExe `
        -Argument $Arguments `
        -WorkingDirectory $ProjectDir

    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $Action `
        -Trigger $Trigger `
        -Settings $Settings `
        -Description "Obsidian Router for $Instance" `
        -Force | Out-Null
    Start-ScheduledTask -TaskName $TaskName
    $InstalledTasks += $TaskName
    Write-Host "Установлена задача $TaskName для $Config" -ForegroundColor Green
}

if (Test-Path -LiteralPath $ManagedTasksPath -PathType Leaf) {
    $PreviousTasks = @(Get-Content -LiteralPath $ManagedTasksPath -Raw -Encoding UTF8 | ConvertFrom-Json)
    foreach ($OldTask in $PreviousTasks) {
        if ($OldTask -notin $InstalledTasks) {
            Unregister-ScheduledTask -TaskName $OldTask -Confirm:$false -ErrorAction SilentlyContinue
            Write-Host "Удалена устаревшая задача $OldTask" -ForegroundColor Yellow
        }
    }
}

$LegacyTask = Get-ScheduledTask -TaskName "ObsidianRouter" -ErrorAction SilentlyContinue
if ($LegacyTask) {
    Unregister-ScheduledTask -TaskName "ObsidianRouter" -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Удалена прежняя одиночная задача ObsidianRouter" -ForegroundColor Yellow
}

New-Item -ItemType Directory -Path (Split-Path -Parent $ManagedTasksPath) -Force | Out-Null
ConvertTo-Json -InputObject @($InstalledTasks) | Set-Content -LiteralPath $ManagedTasksPath -Encoding UTF8

Write-Host "`nУстановка завершена. Логи находятся в $LogDir" -ForegroundColor Green
Write-Host "Управление задачей: Get-ScheduledTask -TaskName 'ObsidianRouter-*'"

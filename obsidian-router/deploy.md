# Запуск Obsidian Router без Docker (Linux systemd и Windows)

Если на рабочей машине не установлен Docker, скрипт можно развернуть напрямую в изолированном виртуальном окружении Python (`.venv`) с автозапуском при старте системы.

## Структура папки `deploy/`

```text
obsidian-router/
├── app/
├── deploy/
│   ├── install_linux.sh      # Автоустановка systemd-сервиса для Linux
│   └── install_windows.ps1   # Автоустановка фоновой задачи для Windows
├── config.yaml
└── requirements.txt
```

---

## 1. Подготовка `config.yaml` на локальной машине

В отличие от Docker, при нативном запуске в `vault_path` и `ignore_globs` указываются **реальные пути вашей ОС**:

### Пример для Linux:
```yaml
vault_path: "/home/username/Documents/ObsidianVault"
routing_note: "_Routing.md"
debounce_seconds: 2.0
date_archive_interval_seconds: 60.0
ignore_globs:
  - "*/.obsidian/*"
  - "*/.trash/*"
  - "*/.git/*"
  - "*.tmp"
  - "*/Templates/*"
```

### Пример для Windows:
```yaml
vault_path: "C:/Users/Username/Documents/ObsidianVault"
routing_note: "_Routing.md"
debounce_seconds: 2.0
date_archive_interval_seconds: 60.0
ignore_globs:
  - "*/.obsidian/*"
  - "*/.trash/*"
  - "*/.git/*"
  - "*.tmp"
  - "*/Templates/*"
```
*(Внутри самого `_Routing.md` менять ничего не нужно — косая черта `/` в путях папок работает одинаково на всех ОС).*

---

## 2. Установка на Linux (через `systemd --user`)

Требуется Python 3.10+ (`python3-venv`).

1. Дайте права на выполнение и запустите установщик:
   ```bash
   chmod +x deploy/install_linux.sh
   ./deploy/install_linux.sh
   ```
   *(Если конфиг лежит в другом месте, передайте путь аргументом: `./deploy/install_linux.sh ./config-team.yaml`)*.

2. Скрипт сам создаст `.venv`, поставит `watchdog` и `PyYAML`, создаст юнит `~/.config/systemd/user/obsidian-router.service` и запустит его.

### Полезные команды управления (Linux):
* **Смотреть логи в реальном времени:** `journalctl --user -u obsidian-router -f`
* **Перезапустить после обновления кода:** `systemctl --user restart obsidian-router`
* **Остановить и убрать из автозагрузки:** `systemctl --user disable --now obsidian-router`

---

## 3. Установка на Windows (скрытый фон + автозапуск)

Требуется установленный Python 3.10+ (с галочкой *Add Python to PATH*).

1. Откройте **PowerShell** в корневой папке репозитория и выполните:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\deploy\install_windows.ps1
   ```
   *(Для нестандартного пути к конфигу: `.\deploy\install_windows.ps1 -ConfigPath C:\Obsidian\config-team.yaml`)*.

2. Скрипт создаст `.venv`, настроит запуск через `pythonw.exe` (полностью без всплывающего чёрного окна терминала) и добавит задачу **`ObsidianRouter`** в Планировщик заданий Windows с автозапуском при входе в систему и автоперезапуском при сбое.

### Полезные команды управления (Windows PowerShell):
* **Остановить сервис:** `Stop-ScheduledTask -TaskName "ObsidianRouter"`
* **Запустить снова:** `Start-ScheduledTask -TaskName "ObsidianRouter"`
* **Удалить из автозагрузки:** `Unregister-ScheduledTask -TaskName "ObsidianRouter" -Confirm:$false`

---

## 4. Важное правило для командной работы (защита от гонки)

Если роутер уже крутится на общем сервере 24/7, а участник команды ставит его ещё и локально к себе на ПК:
* На **локальном ПК** ставьте `debounce_seconds: 2.0`.
* На **сервере** ставьте `debounce_seconds: 15.0`.

Тогда локальный клиент всегда будет срабатывать первым при работе в онлайне, а серверный контейнер подстрахует заметки, созданные с телефона или когда ПК выключен.

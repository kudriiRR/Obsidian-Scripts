# Деплой Obsidian Router

Роутер можно запускать в Windows, Linux, Android через Termux или Docker Compose. Общий мастер настройки спрашивает целевую систему, путь к основной базе и пути ко всем вложенным базам. Для каждой базы он создаёт отдельный профиль запуска.

## Возможности мастера настройки

Требуется Python 3.10 или новее. Для самого мастера достаточно стандартной библиотеки Python.

Откройте терминал в каталоге `obsidian-router` и запустите:

```text
python deploy/setup.py       # Windows
python3 deploy/setup.py      # Linux
```

В мастере:

1. Выберите запуск в терминале, фоновый запуск на текущей системе или Docker Compose. Termux определяется автоматически.
2. Укажите существующую папку основной базы Obsidian.
3. По желанию добавьте вложенные базы. Для каждой задайте название и существующую папку внутри основной базы. Нажмите Enter на пустом приглашении, чтобы закончить.
4. Для Docker задайте часовой пояс в формате IANA, например `Europe/Moscow`.

Пути вложенных баз должны находиться внутри основной базы и не пересекаться. Мастер создаст `generated/setup.json`, `generated/configs/*.yaml` и, для Docker, `generated/docker-compose.yaml`. Каталог `generated/` локальный и исключён из Git, потому что содержит ваши пути к хранилищам.

## Терминальное меню Windows и Linux

Откройте меню из каталога `obsidian-router`.

```text
python3 deploy/setup.py --menu       # Linux
python .\deploy\setup.py --menu      # Windows (PowerShell)
```

Выберите **Настроить хранилища**, укажите путь к базе и войдите в **Запустить профиль в терминале**. При первом запуске меню предложит установить недостающие зависимости в `.venv`. После запуска журнал виден в терминале. Нажмите Ctrl+C для остановки и возврата в меню.

Если при настройке выбран фоновый запуск, из меню можно запустить системный установщик. Остановите фоновую задачу профиля перед запуском этого же профиля в терминале.

## Android через Termux

Откройте Termux, установите необходимые пакеты и предоставьте доступ к общему хранилищу:

```bash
pkg install git python clang
termux-setup-storage
cd ~
git clone https://github.com/kudriiRR/Scripts.git
cd Scripts/obsidian-router
python deploy/setup.py --menu
```

В меню укажите путь к существующей базе, например `~/storage/shared/Documents/Obsidian`, и запустите профиль. Подтвердите установку зависимостей при первом запуске. Termux должен иметь доступ на чтение и запись в эту папку. Роутер периодически проверяет файлы, пока процесс Termux работает. Для остановки нажмите Ctrl+C. [Документация Termux о доступе к хранилищу](https://github.com/termux/termux-app/wiki/RUN_COMMAND-Intent#6-storage-permission-optional)

### Как обрабатываются вложенные базы

Мастер добавляет в конфигурацию основной базы список `exclude_paths`, например:

```yaml
vault_path: "/vault"
exclude_paths:
  - "Tasker"
  - "Techies/techies"
```

Исключения задаются относительно корня основной базы. Роутер не обрабатывает файлы внутри этих папок и не перемещает их при архивировании дат. Для каждой вложенной базы создаётся собственный профиль и отдельная служба или контейнер, поэтому её правила маршрутизации работают независимо.

При изменении состава баз снова запустите мастер и затем установщик выбранной системы. Установщики обновят конфиги и удалят созданные ими устаревшие задачи или службы. Не редактируйте файлы в `generated/` вручную: мастер перезаписывает их при следующей настройке.

Перед переключением с Docker на нативный запуск остановите существующие контейнеры командой `docker compose -f generated/docker-compose.yaml down`, пока текущая Docker-конфигурация ещё доступна.

---

## Windows без Docker

### Требования

- Windows 10 или Windows 11.
- Python 3.10+ с включённым `Add Python to PATH`.
- Учётная запись Windows, под которой доступны базы Obsidian.

### Установка

В PowerShell перейдите в каталог `obsidian-router` и выполните:

```powershell
python .\deploy\setup.py
```

Выберите Windows, укажите основную базу и вложенные базы. Затем установите и запустите фоновые задачи:

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy\install_windows.ps1
```

Установщик создаёт `.venv`, ставит зависимости, регистрирует задачу Планировщика на каждую базу и запускает их. Задачи стартуют при входе этого пользователя в систему. Живой процесс выполняется через `pythonw.exe`; журналы пишутся в `generated\logs\<имя-профиля>.log` и ротируются при достижении 5 МБ.

### Управление и обновление

```powershell
Get-ScheduledTask -TaskName 'ObsidianRouter-*'
Start-ScheduledTask -TaskName 'ObsidianRouter-master'
Stop-ScheduledTask -TaskName 'ObsidianRouter-master'
Get-Content .\generated\logs\master.log -Wait
```

Замените `master` именем нужной вложенной базы, если требуется управлять только ей. Чтобы удалить одну задачу:

```powershell
Unregister-ScheduledTask -TaskName 'ObsidianRouter-master' -Confirm:$false
```

После обновления кода или списка баз снова выполните установщик. Он переустановит текущие задачи и удалит больше не используемые задачи, созданные этим установщиком.

---

## Linux с systemd

### Требования

- Python 3.10+.
- systemd и пользовательский systemd manager.
- Пакет создания виртуальных окружений Python (часто `python3-venv`).

### Установка

Перейдите в каталог `obsidian-router`, настройте профили и установите службы:

```bash
python3 deploy/setup.py
chmod +x deploy/install_linux.sh
./deploy/install_linux.sh
```

Установщик создаёт `.venv`, ставит зависимости и регистрирует отдельную пользовательскую службу systemd для каждой базы. Службы называются `obsidian-router-master`, `obsidian-router-<имя-базы>` и запускаются после входа пользователя в систему.

### Управление и обновление

```bash
systemctl --user status obsidian-router-master
systemctl --user restart obsidian-router-master
systemctl --user stop obsidian-router-master
systemctl --user disable --now obsidian-router-master
journalctl --user -u obsidian-router-master -f
```

Для вложенной базы замените `master` на её имя. Если роутер должен работать на сервере до интерактивного входа пользователя, включите linger для своей учётной записи (может потребоваться администратор):

```bash
sudo loginctl enable-linger "$USER"
```

После обновления кода или списка баз снова выполните `./deploy/install_linux.sh`. Установщик обновит текущие службы и удалит службы из предыдущей конфигурации, созданные этим установщиком.

---

## Docker Compose на Windows или Linux

### Требования

- Docker Engine и Docker Compose v2 (`docker compose`).
- На Windows — Docker Desktop и доступ Docker Desktop к диску, где лежат базы.
- На Linux — права текущего пользователя на чтение и запись баз.

### Запуск

Из каталога `obsidian-router` запустите мастер настройки и выберите Docker Compose:

```powershell
python .\deploy\setup.py
```

Затем соберите образ и запустите все базы:

```powershell
docker compose -f .\generated\docker-compose.yaml up -d --build
```

В Linux используйте те же команды с `python3` и `./generated/docker-compose.yaml`. Мастер генерирует корректные абсолютные пути для ОС, на которой его запустили. На Linux контейнер запускается с UID/GID текущего пользователя; на Windows используется стандартный пользователь образа.

### Управление и обновление

```powershell
docker compose -f .\generated\docker-compose.yaml ps
docker compose -f .\generated\docker-compose.yaml logs -f
docker compose -f .\generated\docker-compose.yaml restart
docker compose -f .\generated\docker-compose.yaml down
```

После изменения списка вложенных баз повторно выполните мастер, затем обновите контейнеры с удалением старых экземпляров:

```powershell
docker compose -f .\generated\docker-compose.yaml up -d --build --remove-orphans
```

Команда `down` останавливает и удаляет контейнеры, но сохраняет содержимое баз и локальные конфиги.

### Совместимый compose-файл

Корневой `docker-compose.yaml` оставлен для старой схемы с одной основной базой, `Tasker` и `Techies`. Он не содержит путей конкретного компьютера; для ручного запуска задайте `MASTER_VAULT_PATH`, `TASKER_VAULT_PATH` и `TECHIES_VAULT_PATH` в `.env`. Для произвольного числа вложенных баз используйте файл, созданный мастером.

Пример `.env` для этой совместимой схемы:

```dotenv
MASTER_VAULT_PATH=D:/books
TASKER_VAULT_PATH=D:/books/Tasker
TECHIES_VAULT_PATH=D:/books/Techies/techies
```

---

## Ручной конфиг и диагностика

Установщики сохраняют поддержку существующего одиночного `config.yaml`. Для Linux передайте его явно:

```bash
./deploy/install_linux.sh ./config.yaml
```

Для Windows:

```powershell
.\deploy\install_windows.ps1 -ConfigPath .\config.yaml
```

В нативном конфиге `vault_path` — полный путь реальной папки на хосте, например `C:/Users/Name/Documents/Vault` или `/home/name/Documents/Vault`. В контейнере путь всегда `/vault`, а реальная папка указывается в bind mount. Пути в `exclude_paths` всегда относительны к `vault_path` и используют `/`.

Если роутер сразу останавливается, проверьте, что указанные папки существуют и `_Routing.md` лежит в корне каждой базы. В Windows смотрите `generated/logs/`; в Linux — `journalctl`; в Docker — `docker compose ... logs`. Если Docker Desktop не видит диск Windows, включите доступ к этому диску в настройках Docker Desktop.

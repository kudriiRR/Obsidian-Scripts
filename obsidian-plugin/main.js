const { execFile } = require("node:child_process");
const { isAbsolute, resolve } = require("node:path");
const { FileSystemAdapter, Modal, Notice, Plugin, PluginSettingTab, Setting, TFile, TFolder } = require("obsidian");

const DEFAULT_SETTINGS = {
    python: process.platform === "win32" ? "python" : "python3",
    router: "",
    profile: "",
};

const STATUS_LABELS = {
    changed: "Есть изменения",
    unchanged: "Без изменений",
    removed: "Будет удалён или перемещён в корзину",
    error: "Ошибка расчёта",
};

class PreviewModal extends Modal {
    constructor(app, path, report) {
        super(app);
        this.path = path;
        this.report = report;
    }

    onOpen() {
        this.setTitle("Предпросмотр маршрутизации");
        const { contentEl, path, report } = this;
        contentEl.createEl("p", { text: path });
        for (const warning of report.warnings) {
            contentEl.createEl("p", { text: warning.text, cls: "mod-warning" });
        }
        if (report.files.length === 0) {
            contentEl.createEl("p", { text: "В папке нет файлов для обработки." });
            return;
        }

        for (const result of report.files) {
            const details = contentEl.createEl("details");
            details.open = report.files.length === 1;
            details.createEl("summary", { text: result.path + " · " + STATUS_LABELS[result.status] });
            if (result.final_path && result.final_path !== result.path) {
                details.createEl("p", { text: "Итоговый путь: " + result.final_path });
            }
            const steps = details.createEl("ul");
            for (const message of result.messages) {
                const warning = message.level === "WARNING" || message.level === "ERROR";
                steps.createEl("li", { text: message.text, cls: warning ? "mod-warning" : undefined });
            }
        }
    }

    onClose() {
        this.contentEl.empty();
    }
}

class RouterSettings extends PluginSettingTab {
    display() {
        this.containerEl.empty();
        const fields = [
            ["python", "Python", "Команда или полный путь к Python с зависимостями роутера."],
            ["router", "Точка входа роутера", "Полный путь к obsidian-router/app/main.py."],
            ["profile", "Профиль хранилища", "Полный путь к YAML-профилю с vault_path открытого хранилища."],
        ];
        for (const [key, name, description] of fields) {
            new Setting(this.containerEl)
                .setName(name)
                .setDesc(description)
                .addText(field => field
                    .setValue(this.plugin.settings[key])
                    .onChange(async value => {
                        this.plugin.settings[key] = value.trim();
                        await this.plugin.saveData(this.plugin.settings);
                    }));
        }
    }

    constructor(app, plugin) {
        super(app, plugin);
        this.plugin = plugin;
    }
}

module.exports = class RouterPreviewPlugin extends Plugin {
    async onload() {
        this.settings = { ...DEFAULT_SETTINGS, ...await this.loadData() };
        this.addSettingTab(new RouterSettings(this.app, this));
        this.addCommand({
            id: "preview-active-file",
            name: "Предпросмотр маршрутизации открытого файла",
            checkCallback: checking => {
                const file = this.app.workspace.getActiveFile();
                if (!file) return false;
                if (!checking) this.preview(file);
                return true;
            },
        });
        this.registerEvent(this.app.workspace.on("file-menu", (menu, file) => {
            if (!(file instanceof TFile || file instanceof TFolder)) return;
            menu.addItem(item => item
                .setTitle("Предпросмотр маршрутизации")
                .setIcon("route")
                .onClick(() => this.preview(file)));
        }));
    }

    onunload() {
        this.child?.kill();
        this.child = undefined;
        this.progress?.hide();
    }

    preview(file) {
        if (this.child) {
            new Notice("Предпросмотр уже выполняется.");
            return;
        }
        const { python, router, profile } = this.settings;
        if (!python || !isAbsolute(router) || !isAbsolute(profile)) {
            new Notice("В настройках Router Preview укажите Python и полные пути к роутеру и профилю.");
            return;
        }
        const { adapter } = this.app.vault;
        if (!(adapter instanceof FileSystemAdapter)) {
            new Notice("Предпросмотр доступен для локального хранилища.");
            return;
        }

        const vault = adapter.getBasePath();
        const path = file.path;
        const target = resolve(vault, path === "/" ? "." : path);
        const args = ["-B", router, "--config", profile, "--vault", vault, "--preview", target];
        this.progress = new Notice("Рассчитываю маршрутизацию…", 0);
        const child = execFile(python, args, {
            windowsHide: true,
            encoding: "utf8",
            env: { ...process.env, PYTHONIOENCODING: "utf-8" },
            timeout: 30_000,
            maxBuffer: 8 * 1024 * 1024,
        }, (error, stdout, stderr) => {
            if (this.child !== child) return;
            this.child = undefined;
            this.progress.hide();
            this.progress = undefined;
            if (error) {
                new Notice("Предпросмотр не выполнен. " + (stderr.trim() || error.message), 8000);
                return;
            }
            try {
                const report = JSON.parse(stdout);
                if (report.version !== 1 || !Array.isArray(report.files) || !Array.isArray(report.warnings)) {
                    throw new Error("Проверьте версию Python-роутера.");
                }
                new PreviewModal(this.app, path, report).open();
            } catch (parseError) {
                new Notice("Не удалось открыть отчёт. " + parseError.message, 8000);
            }
        });
        this.child = child;
    }
};

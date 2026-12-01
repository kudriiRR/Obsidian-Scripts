const { execFile } = require("node:child_process");
const { isAbsolute, resolve } = require("node:path");
const { FileSystemAdapter, ItemView, Modal, Notice, Plugin, PluginSettingTab, Setting, TFile, TFolder, setIcon } = require("obsidian");

const DEFAULT_SETTINGS = {
    python: process.platform === "win32" ? "python" : "python3",
    router: "",
    profile: "",
};

const STATUSES = {
    changed: { label: "Изменения", icon: "arrow-right" },
    unchanged: { label: "Без изменений", icon: "check" },
    removed: { label: "Удаление или корзина", icon: "trash-2" },
    error: { label: "Ошибка", icon: "circle-alert" },
};

function addIcon(parent, name) {
    const icon = parent.createSpan({ cls: "router-preview-icon", attr: { "aria-hidden": "true" } });
    setIcon(icon, name);
}

class PreviewModal extends Modal {
    constructor(app, path, report, isFolder) {
        super(app);
        this.path = path;
        this.report = report;
        this.isFolder = isFolder;
    }

    onOpen() {
        this.modalEl.addClass("router-preview-modal");
        this.setTitle("Предпросмотр маршрутизации");
        const { contentEl, path, report, isFolder } = this;

        if (isFolder) {
            const header = contentEl.createDiv({ cls: "router-preview-context" });
            addIcon(header, "folder-open");
            header.createSpan({ text: path === "/" ? "Корень хранилища" : path });
            if (report.files.length) this.renderSummary();
        } else {
            this.modalEl.addClass("router-preview-single");
        }
        if (report.warnings.length) {
            const warnings = contentEl.createDiv({ cls: "router-preview-warnings" });
            const heading = warnings.createEl("strong");
            addIcon(heading, "triangle-alert");
            heading.createSpan({ text: "Предупреждения" });
            const list = warnings.createEl("ul");
            for (const warning of report.warnings) list.createEl("li", { text: warning.text });
        }

        if (report.files.length === 0) {
            const empty = contentEl.createDiv({ cls: "router-preview-empty" });
            addIcon(empty, "folder-open");
            empty.createSpan({ text: "В папке нет файлов для обработки." });
        } else {
            const list = contentEl.createDiv({ cls: "router-preview-results" });
            for (const result of report.files) this.renderResult(list, result);
        }

        const footer = contentEl.createDiv({ cls: "router-preview-footer" });
        footer.createEl("button", { text: "Закрыть" }).addEventListener("click", () => this.close());
    }

    renderSummary() {
        const counts = { changed: 0, unchanged: 0, removed: 0, error: 0 };
        for (const result of this.report.files) {
            const status = Object.hasOwn(counts, result.status) ? result.status : "error";
            counts[status]++;
        }

        const summary = this.contentEl.createDiv({ cls: "router-preview-metrics" });
        const metrics = [["Файлов", this.report.files.length]];
        for (const [status, count] of Object.entries(counts)) {
            if (count) metrics.push([STATUSES[status].label, count]);
        }
        for (const [label, count] of metrics) {
            const metric = summary.createDiv({ cls: "router-preview-metric" });
            metric.createEl("strong", { text: String(count) });
            metric.createSpan({ text: label });
        }
    }

    renderResult(list, result) {
        const status = STATUSES[result.status] ?? STATUSES.error;
        const details = list.createEl("details", { cls: "router-preview-result" });
        details.open = this.report.files.length === 1;
        const summary = details.createEl("summary");
        const name = summary.createSpan({ cls: "router-preview-result-name" });
        addIcon(name, "chevron-right");
        name.createSpan({ text: result.path });
        const badge = summary.createSpan({
            cls: ["router-preview-badge", `is-${result.status}`],
        });
        addIcon(badge, status.icon);
        badge.createSpan({ text: status.label });

        const body = details.createDiv({ cls: "router-preview-result-body" });
        if (result.final_path && result.final_path !== result.path) {
            const paths = body.createDiv({ cls: "router-preview-paths" });
            for (const [label, path] of [["Исходный путь", result.path], ["Итоговый путь", result.final_path]]) {
                const item = paths.createDiv();
                item.createSpan({ text: label });
                item.createEl("code", { text: path });
            }
        }

        if (result.messages.length === 0) {
            body.createEl("p", { cls: "router-preview-caption", text: "Нет шагов для отображения." });
            return;
        }
        body.createEl("h3", { text: "Ход обработки" });
        const steps = body.createEl("ol", { cls: "router-preview-steps" });
        for (const message of result.messages) {
            const warning = message.level === "WARNING" || message.level === "ERROR";
            const step = steps.createEl("li");
            if (warning) step.addClass("is-warning");
            step.createSpan({ text: message.text });
        }
    }

    onClose() {
        this.contentEl.empty();
    }
}

const ROUTING_VIEW = "router-preview-workflow";
const ACTIONS = {
    template: ["Применить шаблон", "file-text"],
    apply_template: ["Применить шаблон", "file-text"],
    move: ["Переместить", "folder-input"],
    rename_prefix: ["Добавить префикс", "pencil"],
    rename_regex: ["Переименовать по шаблону", "pencil"],
    strip_tag: ["Удалить тег", "tag"],
    trash: ["Переместить в корзину", "trash-2"],
    delete: ["Удалить файл", "trash-2"],
    cleanup: ["Убрать одноразовые теги", "tag"],
};

const SOURCE_STATUS = {
    active: "Активный профиль",
    inactive: "Другой источник выбран профилем",
    unconfigured: "Профиль для папки не найден",
};

function workflowGroups(files) {
    const groups = new Map();
    for (const file of files) {
        if (!groups.has(file.source)) {
            groups.set(file.source, {
                key: file.source, scope: file.scope, state: file.state, files: [], rules: [], triggers: new Map(),
            });
        }
        const group = groups.get(file.source);
        group.files.push(file.path);
        for (const rule of file.rules) {
            group.rules.push({ ...rule, file: file.path });
            const tags = [...new Set(rule.tags ?? [])].sort();
            const key = rule.ext || tags.join("+");
            if (!key) continue;
            const label = rule.ext || tags.map(tag => "#" + tag).join(" + ");
            group.triggers.set(key, { key, label, tags, ext: rule.ext });
        }
    }

    for (const group of groups.values()) {
        group.rules.sort((a, b) => b.priority - a.priority || (b.tags?.length ?? 0) - (a.tags?.length ?? 0));
        group.triggers = [...group.triggers.values()].sort((a, b) => a.label.localeCompare(b.label));
    }
    return [...groups.values()];
}

function workflowSteps(group, trigger) {
    const tags = new Set(trigger.tags);
    const cleanup = new Set();
    const steps = [];
    let moved = false;
    for (const rule of group.rules) {
        if (trigger.ext ? rule.ext !== trigger.ext : rule.ext || !rule.tags.every(tag => tags.has(tag))) continue;
        if (rule.action === "move") {
            if (moved) continue;
            moved = true;
        }

        if (!trigger.ext && rule.action === "strip_tag" && (!rule.target.trim() || rule.target.trim() === "-")) {
            for (const tag of rule.tags) cleanup.add(tag);
            continue;
        }

        steps.push(rule);
        if (rule.action === "delete" || rule.action === "trash") return steps;
        if (!trigger.ext && Object.hasOwn(ACTIONS, rule.action)) {
            if (rule.strip_tag) for (const tag of rule.tags) cleanup.add(tag);
            for (const tag of rule.template_tags ?? []) tags.add(tag);
        }
    }
    if (cleanup.size) steps.push({ action: "cleanup", target: [...cleanup].map(tag => "#" + tag).join(", ") });
    return steps;
}

class RoutingWorkflowView extends ItemView {
    constructor(leaf, plugin) {
        super(leaf);
        this.plugin = plugin;
    }

    getViewType() { return ROUTING_VIEW; }
    getDisplayText() { return "Граф маршрутизации"; }
    getIcon() { return "route"; }

    async onOpen() {
        this.contentEl.addClass("router-workflow");
        const header = this.contentEl.createDiv({ cls: "router-workflow-header" });
        header.createEl("h2", { text: "Граф маршрутизации" });
        this.refreshButton = header.createEl("button", { text: "Обновить правила" });
        this.refreshButton.addEventListener("click", () => void this.refresh());
        this.body = this.contentEl.createDiv({ cls: "router-workflow-body" });
        await this.refresh();
    }

    async refresh() {
        if (this.refreshButton.disabled) return;
        this.refreshButton.disabled = true;
        this.body.setAttribute("aria-busy", "true");
        try {
            this.render(await this.plugin.readReport());
        } catch (error) {
            this.body.empty();
            this.body.createEl("p", { cls: "router-workflow-message mod-warning", text: error.message });
        } finally {
            this.body.removeAttribute("aria-busy");
            this.refreshButton.disabled = false;
        }
    }

    render(report) {
        this.body.empty();
        for (const warning of report.warnings) {
            this.body.createEl("p", { cls: "mod-warning", text: warning });
        }

        this.groups = workflowGroups(report.files);
        if (!this.groups.length) {
            this.body.createEl("p", { text: "В хранилище не найдено файлов правил." });
            return;
        }

        if (!this.groups.some(group => group.key === this.groupKey)) this.groupKey = "";
        const filters = this.body.createDiv({ cls: "router-workflow-filters" });
        const source = filters.createEl("label");
        source.createSpan({ text: "Источник правил" });
        const sourceSelect = source.createEl("select");
        sourceSelect.createEl("option", { value: "", text: "Все источники" });
        this.groups.forEach((group, index) => {
            sourceSelect.createEl("option", { value: String(index), text: this.sourceName(group) });
        });
        if (this.groupKey) sourceSelect.value = String(this.groups.findIndex(group => group.key === this.groupKey));

        const trigger = filters.createEl("label");
        trigger.createSpan({ text: "Начальный тег, цепочка или расширение" });
        this.triggerSelect = trigger.createEl("select");
        this.status = this.body.createEl("p", { cls: "router-workflow-status", attr: { role: "status" } });
        this.diagram = this.body.createDiv({ cls: "router-workflow-diagram" });
        sourceSelect.addEventListener("change", () => {
            this.groupKey = sourceSelect.value === "" ? "" : this.groups[Number(sourceSelect.value)].key;
            this.drawTriggerPicker();
        });
        this.triggerSelect.addEventListener("change", () => this.drawWorkflow());
        this.drawTriggerPicker();
    }

    sourceName(group) {
        const name = group.scope === "." ? "Корень хранилища" : group.scope;
        return group.state === "active" ? name : `${name} · ${group.files[0].split("/").at(-1)}`;
    }

    visibleGroups() {
        return this.groupKey ? this.groups.filter(group => group.key === this.groupKey) : this.groups;
    }

    drawTriggerPicker() {
        const triggers = new Map();
        for (const group of this.visibleGroups()) {
            for (const trigger of group.triggers) triggers.set(trigger.key, trigger);
        }
        this.triggerSelect.empty();
        this.triggerSelect.createEl("option", { value: "", text: "Все условия" });
        this.triggerSelect.disabled = triggers.size === 0;
        for (const trigger of [...triggers.values()].sort((a, b) => a.label.localeCompare(b.label))) {
            this.triggerSelect.createEl("option", { value: trigger.key, text: trigger.label });
        }
        this.triggerSelect.value = triggers.has(this.triggerKey) ? this.triggerKey : "";
        this.drawWorkflow();
    }

    drawWorkflow() {
        this.triggerKey = this.triggerSelect.value;
        this.diagram.empty();
        let count = 0;
        let sources = 0;
        let files = 0;
        for (const group of this.visibleGroups()) {
            const triggers = this.triggerKey ? group.triggers.filter(trigger => trigger.key === this.triggerKey) : group.triggers;
            if (this.triggerKey && !triggers.length) continue;
            sources++;
            files += group.files.length;
            count += triggers.length;

            const section = this.diagram.createEl("section", { cls: "router-workflow-source" });
            const heading = section.createDiv({ cls: "router-workflow-source-heading" });
            heading.createEl("h3", { text: this.sourceName(group) });
            heading.createSpan({ text: SOURCE_STATUS[group.state] });
            if (!triggers.length) {
                section.createEl("p", { text: "Нет правил по тегам или расширениям." });
                continue;
            }
            for (const trigger of triggers) this.drawRoute(section, group, trigger);
        }
        this.status.textContent = `Источники: ${sources} · Файлы правил: ${files} · Цепочки действий: ${count}`;
    }

    drawRoute(section, group, trigger) {
        const lane = section.createDiv({
            cls: "router-workflow-lane",
            attr: { tabindex: "0", "aria-label": `Цепочка действий для ${trigger.label}` },
        });
        const graph = lane.createDiv({ cls: "router-workflow-flow" });
        const start = graph.createDiv({ cls: "router-workflow-node is-trigger" });
        const heading = start.createDiv({ cls: "router-workflow-node-heading" });
        addIcon(heading, trigger.ext ? "file" : "tag");
        heading.createSpan({ text: "Условие запуска" });
        start.createEl("strong", { text: trigger.label });

        for (const rule of workflowSteps(group, trigger)) {
            const arrow = graph.createDiv({ cls: "router-workflow-arrow" });
            addIcon(arrow, "arrow-right");
            this.drawStep(graph, rule);
        }
    }

    drawStep(graph, rule) {
        const template = rule.action === "template" || rule.action === "apply_template";
        const [title, icon] = Object.hasOwn(ACTIONS, rule.action) ? ACTIONS[rule.action] : [rule.action, "circle-alert"];
        const node = graph.createDiv({ cls: ["router-workflow-node", template ? "is-template" : "is-action"] });
        const heading = node.createDiv({ cls: "router-workflow-node-heading" });
        addIcon(heading, icon);
        heading.createSpan({ text: title });
        if (rule.template_path) {
            this.fileLink(node, rule.target.trim(), rule.template_path);
        } else if (rule.target.trim() && rule.target.trim() !== "-") {
            node.createEl("strong", { text: rule.target.trim() });
        }
        if (template && !rule.template_path) {
            node.createEl("small", { cls: "mod-warning", text: "Шаблон не найден" });
        }
        if (rule.template_tags?.length) {
            node.createEl("small", { text: "Теги шаблона · " + rule.template_tags.map(tag => "#" + tag).join(", ") });
        }
        if (rule.file) {
            const meta = node.createDiv({ cls: "router-workflow-meta" });
            meta.createSpan({ text: `Приоритет ${rule.priority}` });
            this.fileLink(meta, rule.file, rule.file);
        }
    }

    fileLink(parent, label, path) {
        const link = parent.createEl("a", {
            cls: "internal-link", text: label, attr: { href: path, title: path },
        });
        link.addEventListener("click", async event => {
            event.preventDefault();
            const file = this.app.vault.getAbstractFileByPath(path);
            if (!(file instanceof TFile)) {
                new Notice("Файл не найден. Обновите правила.");
                return;
            }
            await this.app.workspace.getLeaf("tab").openFile(file);
        });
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
        this.registerView(ROUTING_VIEW, leaf => new RoutingWorkflowView(leaf, this));
        this.addCommand({
            id: "routing-graph",
            name: "Открыть граф маршрутизации",
            callback: () => void this.openWorkflow(),
        });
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

    async openWorkflow() {
        const { workspace } = this.app;
        let leaf = workspace.getLeavesOfType(ROUTING_VIEW)[0];
        if (!leaf) {
            leaf = workspace.getLeaf("tab");
            await leaf.setViewState({ type: ROUTING_VIEW, active: true });
        }
        await workspace.revealLeaf(leaf);
    }

    onunload() {
        for (const child of this.processes ?? []) child.kill();
    }

    async preview(file) {
        const progress = new Notice("Рассчитываю маршрутизацию…", 0);
        try {
            const report = await this.readReport(file);
            new PreviewModal(this.app, file.path, report, file instanceof TFolder).open();
        } catch (error) {
            new Notice("Предпросмотр не выполнен. " + error.message, 8000);
        } finally {
            progress.hide();
        }
    }

    async readReport(file) {
        const { python, router, profile } = this.settings;
        if (!python || !isAbsolute(router) || !isAbsolute(profile)) {
            throw new Error("В настройках Router Preview укажите Python и полные пути к роутеру и профилю.");
        }
        const { adapter } = this.app.vault;
        if (!(adapter instanceof FileSystemAdapter)) {
            throw new Error("Требуется локальное хранилище.");
        }

        const vault = adapter.getBasePath();
        const args = ["-B", router, "--config", profile, "--vault", vault];
        if (file) args.push("--preview", resolve(vault, file.path === "/" ? "." : file.path));
        else args.push("--routing-graph");

        this.processes ??= new Set();
        return new Promise((resolveReport, reject) => {
            const child = execFile(python, args, {
                windowsHide: true,
                encoding: "utf8",
                env: { ...process.env, PYTHONIOENCODING: "utf-8" },
                timeout: 30_000,
                maxBuffer: 8 * 1024 * 1024,
            }, (error, stdout, stderr) => {
                this.processes.delete(child);
                if (error) {
                    reject(new Error(stderr.trim() || error.message));
                    return;
                }
                try {
                    const report = JSON.parse(stdout);
                    if (report.version !== 1 || !Array.isArray(report.files) || !Array.isArray(report.warnings)) {
                        throw new Error("Проверьте версию Python-роутера.");
                    }
                    resolveReport(report);
                } catch (parseError) {
                    reject(parseError);
                }
            });
            this.processes.add(child);
        });
    }
};

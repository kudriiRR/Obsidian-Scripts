const { execFile } = require("node:child_process");
const { isAbsolute, resolve } = require("node:path");
const { FileSystemAdapter, ItemView, Modal, Notice, Plugin, PluginSettingTab, Setting, TFile, TFolder, setIcon } = require("obsidian");

const DEFAULT_SETTINGS = {
    python: process.platform === "win32" ? "python" : "python3",
    router: "",
    profile: "",
    displayMode: "graph",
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

function describeAction(action) {
    return Object.hasOwn(ACTIONS, action) ? ACTIONS[action] : [action, "circle-alert"];
}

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

function markdownText(value) {
    return String(value).replace(/[\\`*_{}\[\]<>#!~|]/g, "\\$&");
}

function canvasLink(label, path) {
    if (!path || isAbsolute(path)) return markdownText(label);
    const target = path.split("/").map(part => encodeURIComponent(part).replace(/[()]/g, char =>
        "%" + char.charCodeAt(0).toString(16))).join("/");
    return `[${markdownText(label)}](${target})`;
}

function canvasStep(rule) {
    const [title] = describeAction(rule.action);
    const template = rule.action === "template" || rule.action === "apply_template";
    const target = rule.target.trim();
    const lines = [`### ${markdownText(title)}`];
    if (target && target !== "-") lines.push(canvasLink(target, rule.template_path));
    if (template && !rule.template_path) lines.push("Шаблон не найден");
    if (rule.template_tags?.length) {
        lines.push("Теги шаблона · " + markdownText(rule.template_tags.map(tag => "#" + tag).join(", ")));
    }
    if (rule.file) {
        lines.push(`Приоритет ${rule.priority} · ${canvasLink(rule.file, rule.file)}`);
    }
    const color = template ? "5" : rule.action === "move" ? "4"
        : rule.action === "trash" || rule.action === "delete" ? "1" : undefined;
    return { lines, color };
}

function buildWorkflowCanvas(sections) {
    const nodes = [];
    const edges = [];
    let id = 0;
    let y = 0;
    for (const { group, triggers, label } of sections) {
        const top = y;
        const index = nodes.length;
        let width = 300;
        y += 28;
        for (const trigger of triggers) {
            const cards = [
                { lines: ["### Условие запуска", markdownText(trigger.label)], color: "6" },
                ...workflowSteps(group, trigger).map(canvasStep),
            ];
            const heights = cards.map(({ lines }) => 74 + lines.reduce((height, line) => {
                const visibleText = line.replace(/\]\([^)]*\)/g, "]");
                return height + 30 + Math.max(0, Math.ceil(visibleText.length / 28) - 1) * 19;
            }, 0));
            const rowHeight = Math.max(...heights);
            let previous;
            cards.forEach(({ lines, color }, column) => {
                const height = heights[column];
                const node = {
                    id: `node-${++id}`, type: "text", x: 24 + column * 326,
                    y: y + Math.floor((rowHeight - height) / 2),
                    width: 270, height, text: lines.join("\n\n"),
                };
                if (color) node.color = color;
                nodes.push(node);
                if (previous) {
                    edges.push({
                        id: `edge-${++id}`, fromNode: previous.id, toNode: node.id,
                        fromSide: "right", toSide: "left", toEnd: "arrow",
                    });
                }
                previous = node;
                width = Math.max(width, node.x + node.width + 24);
            });
            y += rowHeight + 32;
        }

        if (!triggers.length) {
            nodes.push({
                id: `node-${++id}`, type: "text", x: 24, y, width: 270, height: 110,
                text: "В источнике нет правил по тегам или расширениям.",
            });
            y += 134;
            width = 318;
        }
        nodes.splice(index, 0, {
            id: `node-${++id}`, type: "group", label, x: 0, y: top, width, height: y - top,
        });
        y += 72;
    }
    return { nodes, edges };
}

function smoothWorkflowScroll(element, horizontal = false) {
    const window = element.ownerDocument.defaultView;
    const position = horizontal ? "scrollLeft" : "scrollTop";
    let target = 0;
    let frame = 0;
    const stop = () => {
        if (frame) window.cancelAnimationFrame(frame);
        frame = 0;
    };
    const animate = () => {
        const distance = target - element[position];
        if (!element.isConnected || Math.abs(distance) < 1) {
            if (element.isConnected) element[position] = target;
            frame = 0;
            return;
        }
        element[position] += Math.sign(distance) * Math.max(1, Math.abs(distance) * .23);
        frame = window.requestAnimationFrame(animate);
    };

    for (const type of ["pointerdown", "keydown", "touchstart"]) element.addEventListener(type, stop);
    element.addEventListener("wheel", event => {
        if (event.ctrlKey || event.metaKey || event.defaultPrevented || event.shiftKey !== horizontal
            || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

        const { deltaX, deltaY, deltaMode } = event;
        if (!deltaY || deltaX || (deltaMode === 0 && Math.abs(deltaY) % 100 !== 0)) {
            stop();
            return;
        }

        const viewport = horizontal ? element.clientWidth : element.clientHeight;
        const size = horizontal ? element.scrollWidth : element.scrollHeight;
        const delta = deltaY * (deltaMode === 1 ? 34 : deltaMode === 2 ? viewport : 1);
        const start = frame ? target : element[position];
        const next = Math.max(0, Math.min(size - viewport, start + delta));
        if (next === start) return;
        event.preventDefault();
        target = next;
        if (!frame) frame = window.requestAnimationFrame(animate);
    }, { passive: false });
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
        this.refreshButton = this.addAction("refresh-cw", "Обновить правила", () => void this.refresh());
        this.modeButton = this.addAction("list", "Компактный список", () => void this.toggleDisplayMode());
        this.modeButton.addClass("router-workflow-mode-action");
        this.updateDisplayMode();
        this.canvasButton = this.addAction("layout-dashboard", "Открыть в Canvas", () => void this.openCanvas());
        this.canvasButton.addClass("router-workflow-canvas-action");
        this.body = this.contentEl.createDiv({ cls: "router-workflow-body" });
        await this.refresh();
    }

    updateDisplayMode() {
        const compact = this.plugin.settings.displayMode === "list";
        this.modeButton.setAttribute("aria-pressed", String(compact));
        this.contentEl.classList.toggle("router-workflow-compact", compact);
    }

    async toggleDisplayMode() {
        if (this.savingDisplayMode) return;
        this.plugin.settings.displayMode = this.plugin.settings.displayMode === "list" ? "graph" : "list";
        this.updateDisplayMode();
        if (this.groups?.length) this.drawWorkflow();

        this.savingDisplayMode = true;
        try {
            await this.plugin.saveData(this.plugin.settings);
        } catch (error) {
            new Notice("Не удалось сохранить режим отображения. " + error.message, 8000);
        } finally {
            this.savingDisplayMode = false;
        }
    }

    async refresh() {
        if (this.refreshing) return;
        this.refreshing = true;
        this.refreshButton.addClass("router-workflow-refreshing");
        this.refreshButton.setAttribute("aria-disabled", "true");
        this.canvasButton.setAttribute("aria-disabled", "true");
        this.body.setAttribute("aria-busy", "true");
        try {
            this.render(await this.plugin.readReport());
        } catch (error) {
            this.groups = [];
            this.body.empty();
            this.body.createEl("p", { cls: "router-workflow-message mod-warning", text: error.message });
        } finally {
            this.refreshing = false;
            this.refreshButton.removeClass("router-workflow-refreshing");
            this.refreshButton.removeAttribute("aria-disabled");
            this.body.removeAttribute("aria-busy");
            this.updateCanvasButton();
        }
    }

    async openCanvas() {
        if (this.refreshing || this.creatingCanvas || !this.groups?.length) return;
        const sections = this.workflowSections();
        if (!sections.length) return;
        this.creatingCanvas = true;
        this.updateCanvasButton();
        try {
            const { vault, workspace } = this.app;
            const name = "Граф маршрутизации";
            let path = name + ".canvas";
            for (let suffix = 2; vault.getAbstractFileByPath(path); suffix++) {
                path = `${name} ${suffix}.canvas`;
            }
            const file = await vault.create(path, JSON.stringify(buildWorkflowCanvas(sections), null, 2));
            await workspace.getLeaf("tab").openFile(file);
        } catch (error) {
            new Notice("Не удалось открыть Canvas. " + error.message, 8000);
        } finally {
            this.creatingCanvas = false;
            this.updateCanvasButton();
        }
    }

    updateCanvasButton() {
        this.canvasButton.setAttribute("aria-disabled", String(
            this.refreshing || this.creatingCanvas || !this.groups?.length,
        ));
    }

    render(report) {
        const scrollTop = this.diagram?.scrollTop ?? 0;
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
        smoothWorkflowScroll(this.diagram);
        sourceSelect.addEventListener("change", () => {
            this.groupKey = sourceSelect.value === "" ? "" : this.groups[Number(sourceSelect.value)].key;
            this.drawTriggerPicker();
        });
        this.triggerSelect.addEventListener("change", () => this.drawWorkflow());
        this.drawTriggerPicker();
        this.diagram.scrollTop = scrollTop;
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

    workflowSections() {
        return this.visibleGroups().map(group => ({
            group,
            label: this.sourceName(group),
            triggers: this.triggerKey ? group.triggers.filter(trigger => trigger.key === this.triggerKey) : group.triggers,
        })).filter(section => !this.triggerKey || section.triggers.length);
    }

    drawWorkflow() {
        this.triggerKey = this.triggerSelect.value;
        this.diagram.empty();
        this.diagram.scrollTop = 0;
        let count = 0;
        let sources = 0;
        let files = 0;
        for (const { group, triggers, label } of this.workflowSections()) {
            sources++;
            files += group.files.length;
            count += triggers.length;

            const section = this.diagram.createEl("section", { cls: "router-workflow-source" });
            const heading = section.createDiv({ cls: "router-workflow-source-heading" });
            heading.createEl("h3", { text: label });
            heading.createSpan({ text: SOURCE_STATUS[group.state] });
            if (!triggers.length) {
                section.createEl("p", { text: "Нет правил по тегам или расширениям." });
                continue;
            }
            for (const trigger of triggers) {
                if (this.plugin.settings.displayMode === "list") this.drawCompactRoute(section, group, trigger);
                else this.drawRoute(section, group, trigger);
            }
        }
        this.status.textContent = `Источники: ${sources} · Файлы правил: ${files} · Цепочки действий: ${count}`;
    }

    drawCompactRoute(section, group, trigger) {
        const steps = workflowSteps(group, trigger);
        const row = section.createEl("details", { cls: "router-workflow-compact-row" });
        const summary = row.createEl("summary");
        const label = summary.createSpan({ cls: "router-workflow-compact-label" });
        addIcon(label, "chevron-right");
        label.createSpan({ text: trigger.label, attr: { title: trigger.label } });
        const sequence = steps.map(rule => {
            const [action] = describeAction(rule.action);
            const target = rule.target.trim();
            return target && target !== "-" ? `${action} · ${target}` : action;
        }).join(" → ");
        summary.createSpan({
            cls: "router-workflow-compact-sequence",
            text: sequence,
            attr: { title: sequence },
        });
        summary.createSpan({
            cls: "router-workflow-compact-count",
            text: String(steps.length),
            attr: { "aria-label": `Шагов: ${steps.length}` },
        });

        const list = row.createEl("ol", { cls: "router-workflow-compact-steps" });
        for (const rule of steps) {
            const step = list.createEl("li");
            const [action] = describeAction(rule.action);
            const target = rule.target.trim();
            step.createSpan({ text: action });
            if (rule.template_path) this.fileLink(step, target, rule.template_path);
            else if (target && target !== "-") step.createSpan({ text: target });

            if ((rule.action === "template" || rule.action === "apply_template") && !rule.template_path) {
                step.createSpan({ cls: "mod-warning", text: "Шаблон не найден" });
            }
            if (rule.template_tags?.length) {
                step.createSpan({
                    cls: "router-workflow-compact-meta",
                    text: "Теги шаблона · " + rule.template_tags.map(tag => "#" + tag).join(", "),
                });
            }
            if (rule.file) {
                const meta = step.createSpan({ cls: "router-workflow-compact-meta" });
                meta.createSpan({ text: `Приоритет ${rule.priority}` });
                this.fileLink(meta, rule.file, rule.file);
            }
        }
    }

    drawRoute(section, group, trigger) {
        const lane = section.createDiv({
            cls: "router-workflow-lane",
            attr: { tabindex: "0", "aria-label": `Цепочка действий для ${trigger.label}` },
        });
        smoothWorkflowScroll(lane, true);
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
        const [title, icon] = describeAction(rule.action);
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

const { createHash } = require("node:crypto");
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

function canvasId(parts) {
    return createHash("sha256").update(JSON.stringify(parts)).digest("hex").slice(0, 20);
}

function workflowSections(groups, groupKey = "", triggerKey = "", query = "") {
    const words = query.toLowerCase().trim().split(/\s+/).filter(Boolean);
    return groups.filter(group => !groupKey || group.key === groupKey).map(group => {
        const name = group.scope === "." ? "Корень хранилища" : group.scope;
        const label = group.state === "active" ? name : `${name} · ${group.files[0].split("/").at(-1)}`;
        const triggers = group.triggers.filter(trigger => {
            if (triggerKey && trigger.key !== triggerKey) return false;
            if (!words.length) return true;
            const steps = workflowSteps(group, trigger);
            const searchable = [trigger.label, label, ...steps.flatMap(step => [
                describeAction(step.action)[0], step.action, step.target, step.template_path, step.file,
            ])].join(" ").toLowerCase();
            return words.every(word => searchable.includes(word));
        });
        return { group, triggers, label };
    }).filter(section => ((!triggerKey && !words.length) || section.triggers.length));
}

function buildWorkflowCanvas(sections) {
    const nodes = [];
    const edges = [];
    let y = 0;
    for (const { group, triggers, label } of sections) {
        const top = y;
        const index = nodes.length;
        let width = 300;
        y += 28;
        for (const trigger of triggers) {
            const routeKey = [group.key, trigger.key];
            const occurrences = new Map();
            const cards = [
                { id: canvasId([...routeKey, "trigger"]), lines: ["### Условие запуска", markdownText(trigger.label)], color: "6" },
                ...workflowSteps(group, trigger).map(rule => {
                    const key = JSON.stringify([rule.file, rule.action]);
                    const index = occurrences.get(key) ?? 0;
                    occurrences.set(key, index + 1);
                    return { id: canvasId([...routeKey, key, index]), ...canvasStep(rule) };
                }),
            ];
            const heights = cards.map(({ lines }) => 74 + lines.reduce((height, line) => {
                const visibleText = line.replace(/\]\([^)]*\)/g, "]");
                return height + 30 + Math.max(0, Math.ceil(visibleText.length / 28) - 1) * 19;
            }, 0));
            const rowHeight = Math.max(...heights);
            let previous;
            cards.forEach(({ id, lines, color }, column) => {
                const height = heights[column];
                const node = {
                    id, type: "text", x: 24 + column * 326,
                    y: y + Math.floor((rowHeight - height) / 2),
                    width: 270, height, text: lines.join("\n\n"),
                };
                if (color) node.color = color;
                nodes.push(node);
                if (previous) {
                    edges.push({
                        id: canvasId([previous.id, node.id]), fromNode: previous.id, toNode: node.id,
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
                id: canvasId([group.key, "empty"]), type: "text", x: 24, y, width: 270, height: 110,
                text: "В источнике нет правил по тегам или расширениям.",
            });
            y += 134;
            width = 318;
        }
        nodes.splice(index, 0, {
            id: canvasId([group.key, "group"]), type: "group", label, x: 0, y: top, width, height: y - top,
        });
        y += 72;
    }
    return { nodes, edges };
}

function mergeWorkflowCanvas(previous, next, ownership) {
    const managedNodes = new Set(ownership.nodes);
    const managedEdges = new Set(ownership.edges);
    const oldNodes = new Map(previous.nodes.map(node => [node.id, node]));
    const retained = previous.nodes.filter(node => !managedNodes.has(node.id));
    const retainedIds = new Set(retained.map(node => node.id));
    const existing = next.nodes.map(node => {
        if (retainedIds.has(node.id)) throw new Error("Идентификатор нового узла занят");
        const old = oldNodes.get(node.id);
        return old && managedNodes.has(node.id) ? { ...old, ...node, x: old.x, y: old.y,
            width: old.width, height: old.height, color: old.color ?? node.color } : node;
    });

    const occupied = [...retained, ...existing.filter(node => oldNodes.has(node.id))]
        .filter(node => node.type !== "group");
    for (const node of existing) {
        if (node.type === "group" || oldNodes.has(node.id)) continue;
        for (const other of occupied.slice().sort((a, b) => a.y - b.y)) {
            if (node.x < other.x + other.width + 12 && node.x + node.width + 12 > other.x
                && node.y < other.y + other.height + 12 && node.y + node.height + 12 > other.y) {
                node.y = other.y + other.height + 20;
            }
        }
        occupied.push(node);
    }

    const nodes = [...existing.filter(node => node.type === "group"), ...retained,
        ...existing.filter(node => node.type !== "group")];
    const valid = new Set(nodes.map(node => node.id));
    const oldEdges = new Map(previous.edges.map(edge => [edge.id, edge]));
    const customEdges = previous.edges.filter(edge => !managedEdges.has(edge.id)
        && valid.has(edge.fromNode) && valid.has(edge.toNode));
    const customEdgeIds = new Set(customEdges.map(edge => edge.id));
    const edges = next.edges.map(edge => {
        if (customEdgeIds.has(edge.id)) throw new Error("Идентификатор новой связи занят");
        return managedEdges.has(edge.id) && oldEdges.has(edge.id) ? oldEdges.get(edge.id) : edge;
    });
    return { ...previous, nodes, edges: [...customEdges, ...edges] };
}

function canvasOwnership(canvas, filters) {
    return { filters, nodes: canvas.nodes.map(node => node.id), edges: canvas.edges.map(edge => edge.id) };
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
            const canvas = buildWorkflowCanvas(sections);
            const file = await vault.create(path, JSON.stringify(canvas, null, 2));
            const filters = { group: this.groupKey, trigger: this.triggerKey, query: this.query };
            await this.plugin.trackCanvas(file.path, canvas, filters);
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
            this.refreshing || this.creatingCanvas || !this.groups?.length || !this.workflowSections().length,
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
        const search = filters.createEl("label");
        search.createSpan({ text: "Поиск по цепочкам" });
        const searchBox = search.createEl("input", {
            type: "search", value: this.query ?? "", attr: { placeholder: "Тег, шаблон или папка" },
        });
        searchBox.addEventListener("input", () => {
            this.query = searchBox.value;
            this.drawWorkflow();
        });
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
        return workflowSections(this.groups, this.groupKey, this.triggerKey, this.query);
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
        if (!sources) this.diagram.createEl("p", { text: "Подходящих цепочек нет." });
        this.updateCanvasButton();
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

class RouterToolModal extends Modal {
    constructor(app, title, populate) {
        super(app);
        this.title = title;
        this.populate = populate;
    }

    onOpen() {
        this.setTitle(this.title);
        this.modalEl.addClass("router-tools-modal");
        void this.run(() => this.populate(this));
    }

    async run(action) {
        if (this.busy) return;
        this.busy = true;
        this.error?.remove();
        try {
            await action();
        } catch (error) {
            this.error = this.contentEl.createEl("p", { cls: "mod-warning", text: error.message });
        } finally {
            this.busy = false;
        }
    }

    button(parent, label, action, primary = false) {
        const button = parent.createEl("button", { text: label, cls: primary ? "mod-cta" : "" });
        button.addEventListener("click", () => void this.run(action));
        return button;
    }
}

function toolField(parent, label, tag = "input", options) {
    const field = parent.createEl("label", { cls: "router-tools-field" });
    field.createSpan({ text: label });
    return field.createEl(tag, options);
}

function option(select, value, text) {
    select.createEl("option", { value, text });
}

function ruleMarkdown({ type, condition, priority, action, target, cleanup }) {
    const headers = { tag: "Тег", chain: "Цепочка", ext: "Расширение" };
    const operands = [condition.trim(), priority.trim(), action, target.trim() || "-"];
    if (operands.some(value => /[|\r\n]/.test(value))) {
        throw new Error("Поля правила не должны содержать переносы строк или символ |.");
    }
    if (!operands[0] || !/^-?\d+$/.test(operands[1]) || !Number.isSafeInteger(Number(operands[1]))) {
        throw new Error("Укажите условие запуска и целый приоритет.");
    }
    if (["template", "apply_template", "move", "rename_prefix", "rename_regex"].includes(action) && !target.trim()) {
        throw new Error("Укажите параметр действия.");
    }
    const header = `| ${headers[type]} | Приоритет | Действие | Параметр | Одноразовый |\n| --- | ---: | --- | --- | --- |`;
    const row = `| ${operands.join(" | ")} | ${cleanup && type !== "ext" ? "+" : ""} |`;
    return { header, row };
}

function editRuleText(content, draft, existing) {
    const eol = content.includes("\r\n") ? "\r\n" : "\n";
    if (!existing) {
        const separator = !content ? "" : content.endsWith(eol + eol) ? "" : content.endsWith(eol) ? eol : eol + eol;
        return content + separator + draft.header.replaceAll("\n", eol) + eol + draft.row + eol;
    }
    const lines = content.split("\n");
    const index = existing.line - 1;
    const current = lines[index];
    if (current?.replace(/^\uFEFF/, "").replace(/\r$/, "") !== existing.text) {
        throw new Error("Строка правила изменилась на диске. Откройте редактор заново.");
    }
    lines[index] = (current.startsWith("\uFEFF") ? "\uFEFF" : "") + draft.row + (current.endsWith("\r") ? "\r" : "");
    return lines.join("\n");
}

async function renderRuleEditor(plugin, modal) {
    const report = await plugin.readReport();
    const available = report.files.filter(file => plugin.app.vault.getAbstractFileByPath(file.path) instanceof TFile);
    const root = modal.contentEl;
    if (!available.length) {
        root.createEl("p", { text: "Создайте файл правил в хранилище и заново откройте редактор." });
        return;
    }
    const form = root.createDiv({ cls: "router-tools-form" });
    const source = toolField(form, "Файл правил", "select");
    const row = toolField(form, "Строка", "select");
    const type = toolField(form, "Условие", "select");
    const condition = toolField(form, "Тег, цепочка или расширение", "input", { attr: { placeholder: "#встреча" } });
    const priority = toolField(form, "Приоритет", "input", { type: "number", value: "100" });
    const action = toolField(form, "Действие", "select");
    const target = toolField(form, "Параметр", "input", { attr: { list: "router-rule-targets" } });
    const choices = root.createEl("datalist", { attr: { id: "router-rule-targets" } });
    const cleanup = toolField(form, "Удалить теги триггера после обработки", "input", { type: "checkbox" });
    const preview = root.createEl("pre", { cls: "router-tools-preview" });
    const buttons = root.createDiv({ cls: "router-tools-buttons" });
    const paths = plugin.app.vault.getAllLoadedFiles();

    for (const [index, file] of available.entries()) option(source, String(index), file.path);
    for (const [key, label] of [["tag", "Тег"], ["chain", "Цепочка"], ["ext", "Расширение"]]) option(type, key, label);
    for (const [key, [label]] of Object.entries(ACTIONS)) {
        if (key !== "cleanup" && key !== "apply_template") option(action, key, label);
    }

    const selectedFile = () => available[Number(source.value)];
    const selectedRule = () => row.value === "" ? undefined : selectedFile().rules[Number(row.value)];
    const readDraft = () => ruleMarkdown({
        type: type.value, condition: condition.value, priority: priority.value, action: action.value,
        target: target.value, cleanup: cleanup.checked,
    });

    function updateChoices() {
        choices.empty();
        const file = selectedFile();
        const scope = file.scope === "." ? "" : file.scope + "/";
        if (["template", "apply_template"].includes(action.value)) {
            const folder = scope + (file.effective_settings.templates_folder ?? "Templates").replace(/^\/+|\/+$/g, "");
            for (const entry of paths) {
                if (entry instanceof TFile && entry.extension === "md" && entry.path.startsWith(folder + "/")) {
                    option(choices, entry.path.slice(folder.length + 1).replace(/\.md$/, ""), entry.path);
                }
            }
        } else if (action.value === "move") {
            for (const entry of paths) if (entry instanceof TFolder && entry.path.startsWith(scope)) {
                option(choices, entry.path.slice(scope.length), entry.path);
            }
        }
        cleanup.disabled = type.value === "ext";
    }

    function showDraft() {
        updateChoices();
        try {
            const draft = readDraft();
            preview.textContent = selectedRule() ? draft.row : draft.header + "\n" + draft.row;
        } catch (error) {
            preview.textContent = error.message;
        }
    }

    function fieldValues() {
        const rule = selectedRule();
        type.disabled = Boolean(rule);
        type.value = rule?.table ?? "tag";
        condition.value = rule?.text.trim().split("|")[1]?.trim() ?? "";
        priority.value = String(rule?.priority ?? 100);
        const configuredAction = rule?.action === "apply_template" ? "template" : rule?.action;
        action.value = Object.hasOwn(ACTIONS, configuredAction) ? configuredAction : "move";
        target.value = rule?.target ?? "";
        cleanup.checked = Boolean(rule?.strip_tag);
        showDraft();
    }

    function rows() {
        row.empty();
        option(row, "", "Добавить новое правило");
        selectedFile().rules.forEach((rule, index) => option(row, String(index), `${rule.line}: ${rule.text.trim()}`));
        fieldValues();
    }

    source.addEventListener("change", rows);
    row.addEventListener("change", fieldValues);
    form.addEventListener("input", showDraft);
    rows();
    modal.button(buttons, "Сохранить правило", async () => {
        const draft = readDraft();
        const current = selectedRule();
        const file = plugin.app.vault.getAbstractFileByPath(selectedFile().path);
        if (!(file instanceof TFile)) throw new Error("Файл правил перемещён или удалён.");
        await plugin.app.vault.process(file, data => editRuleText(data, draft, current));
        modal.close();
        new Notice("Правило сохранено.");
    }, true);
}

function renderScenarioResult(root, result, baseline) {
    root.empty();
    root.createEl("p", { text: STATUS_LABELS_FOR_SCENARIO[result.status] });
    if (result.final_path) root.createEl("code", { text: result.final_path });
    if (baseline) {
        const changed = JSON.stringify(baseline) !== JSON.stringify(result);
        root.createEl("p", { text: changed ? "Результат отличается от сохранённого." : "Результат совпадает с сохранённым." });
        if (changed) {
            root.createEl("p", { text: `Сохранённый путь: ${baseline.final_path ?? "файл отсутствует"}` });
            const previous = root.createEl("details");
            previous.createEl("summary", { text: "Сохранённые шаги" });
            const items = previous.createEl("ol");
            for (const item of baseline.messages) items.createEl("li", { text: item.text });
        }
    }
    const list = root.createEl("ol");
    for (const item of result.messages) list.createEl("li", { text: item.text });
}

const STATUS_LABELS_FOR_SCENARIO = {
    changed: "Есть изменения", unchanged: "Без изменений", removed: "Файл будет удалён или перемещён в корзину",
    error: "Ошибка расчёта",
};

function renderScenarios(plugin, modal) {
    const root = modal.contentEl;
    const form = root.createDiv({ cls: "router-tools-form" });
    const saved = toolField(form, "Сценарий", "select");
    const name = toolField(form, "Название", "input");
    const path = toolField(form, "Имя и исходная папка", "input", { attr: { placeholder: "Входящие/Заметка.md" } });
    const tags = toolField(form, "Теги через пробел или запятую", "input", { attr: { placeholder: "#встреча #проект" } });
    const buttons = root.createDiv({ cls: "router-tools-buttons" });
    const output = root.createDiv();
    const scenarios = plugin.settings.scenarios ??= [];
    let index = -1;
    const read = () => ({ path: path.value.trim(), tags: tags.value.split(/[\s,]+/).filter(Boolean) });
    const run = async scenario => (await plugin.readReport(undefined, ["--scenario"], scenario)).files[0];

    function choices() {
        saved.empty();
        option(saved, "-1", "Новый сценарий");
        scenarios.forEach((item, index) => option(saved, String(index), item.name));
        saved.value = String(index);
    }
    saved.addEventListener("change", () => {
        index = Number(saved.value);
        const item = scenarios[index];
        name.value = item?.name ?? "";
        path.value = item?.path ?? "";
        tags.value = item?.tags.join(", ") ?? "";
        output.empty();
    });
    choices();
    modal.button(buttons, "Проверить", async () => {
        const scenario = read();
        renderScenarioResult(output, await run(scenario), scenarios[index]?.baseline);
    }, true);
    modal.button(buttons, "Проверить все сохранённые", async () => {
        output.empty();
        if (!scenarios.length) {
            output.createEl("p", { text: "Сохранённых сценариев пока нет." });
            return;
        }
        const payload = scenarios.map(({ path, tags }) => ({ path, tags }));
        const report = await plugin.readReport(undefined, ["--scenario"], payload);
        let changedCount = 0;
        const summary = output.createEl("p");
        scenarios.forEach((item, index) => {
            const result = report.scenarios[index];
            const changed = JSON.stringify(item.baseline) !== JSON.stringify(result);
            if (changed) changedCount++;
            const details = output.createEl("details");
            details.createEl("summary", {
                text: `${item.name} · ${changed ? "Результат изменился" : "Результат совпал"}`,
            });
            renderScenarioResult(details.createDiv(), result, item.baseline);
        });
        summary.textContent = `Изменились результаты: ${changedCount} из ${scenarios.length}`;
    });
    modal.button(buttons, "Сохранить текущий результат", async () => {
        if (!name.value.trim()) throw new Error("Введите название сценария.");
        const scenario = read();
        const result = await run(scenario);
        const item = { name: name.value.trim(), ...scenario, baseline: result };
        if (index < 0) index = scenarios.push(item) - 1;
        else scenarios[index] = item;
        await plugin.saveData(plugin.settings);
        choices();
        renderScenarioResult(output, result);
    });
    modal.button(buttons, "Удалить сохранённый сценарий", async () => {
        if (index < 0) return;
        scenarios.splice(index, 1);
        await plugin.saveData(plugin.settings);
        index = -1;
        choices();
        saved.dispatchEvent(new Event("change"));
    });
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
        for (const [id, name, open] of [
            ["inspect-rules", "Проверить все правила", () => this.openValidation()],
            ["edit-rule", "Редактировать правила", () => this.openTool("Редактор правил", modal => renderRuleEditor(this, modal))],
            ["test-scenario", "Тестовые сценарии", () => this.openTool("Тестовые сценарии", modal => renderScenarios(this, modal))],
            ["routing-journal", "Журнал маршрутизации", () => this.openJournal()],
        ]) {
            this.addCommand({ id, name, callback: open });
        }
        this.addCommand({
            id: "refresh-canvas",
            name: "Обновить открытый Canvas маршрутизации",
            checkCallback: checking => {
                const file = this.app.workspace.getActiveFile();
                if (file?.extension !== "canvas" || !this.settings.canvases?.[file.path]) return false;
                if (!checking) void this.refreshCanvas(file);
                return true;
            },
        });
        this.registerEvent(this.app.vault.on("rename", (file, oldPath) => {
            const saved = this.settings.canvases;
            if (!saved?.[oldPath] || file.extension !== "canvas") return;
            saved[file.path] = saved[oldPath];
            delete saved[oldPath];
            void this.saveData(this.settings).catch(error => new Notice(error.message));
        }));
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

    openTool(title, populate) {
        new RouterToolModal(this.app, title, populate).open();
    }

    openValidation() {
        this.openTool("Проверка правил", async modal => {
            const report = await this.readReport(undefined, ["--validate-rules"]);
            const root = modal.contentEl;
            for (const warning of report.warnings) root.createEl("p", { cls: "mod-warning", text: warning });
            if (!report.issues.length) {
                root.createEl("p", { text: "Ошибок и конфликтов в таблицах не найдено." });
                return;
            }
            const list = root.createEl("ul", { cls: "router-tools-results" });
            for (const issue of report.issues) {
                const row = list.createEl("li");
                row.createEl("p", {
                    cls: issue.level === "error" ? "mod-warning" : "",
                    text: issue.message,
                });
                modal.button(row, `${issue.file}:${issue.line}`, async () => {
                    const file = this.app.vault.getAbstractFileByPath(issue.file);
                    if (!(file instanceof TFile)) throw new Error("Файл правил не найден в открытом хранилище.");
                    const leaf = this.app.workspace.getLeaf("tab");
                    await leaf.openFile(file, { state: { mode: "source" } });
                    const editor = leaf.view.editor;
                    if (editor) {
                        const cursor = { line: issue.line - 1, ch: 0 };
                        editor.setCursor(cursor);
                        editor.scrollIntoView({ from: cursor, to: cursor }, true);
                    }
                    modal.close();
                });
            }
        });
    }

    openJournal() {
        this.openTool("Журнал маршрутизации", async modal => {
            const root = modal.contentEl;
            const toolbar = root.createDiv({ cls: "router-tools-buttons" });
            const results = root.createDiv();
            const render = async () => {
                const { journal } = await this.readReport(undefined, ["--routing-journal"]);
                results.empty();
                if (!journal.length) {
                    results.createEl("p", { text: "Роутер ещё не записал действий для этого хранилища." });
                    return;
                }
                const list = results.createEl("ol", { cls: "router-tools-results" });
                const labels = { undo: "Отмена", archive: "Архивация" };
                for (const entry of journal) {
                    const row = list.createEl("li");
                    const scope = entry.scope === "." ? "" : entry.scope + "/";
                    row.createEl("strong", { text: labels[entry.action] ?? describeAction(entry.action)[0] });
                    row.createEl("p", {
                        text: scope + entry.source
                            + (entry.destination && entry.destination !== entry.source ? " → " + scope + entry.destination : ""),
                    });
                    row.createEl("small", {
                        text: [new Date(entry.time).toLocaleString(), entry.rule, entry.priority].filter(value => value != null && value !== "").join(" · "),
                    });
                    if (entry.can_undo) {
                        const actions = row.createDiv({ cls: "router-tools-buttons" });
                        const undo = modal.button(actions, "Отменить перемещение или переименование", async () => {
                            undo.disabled = true;
                            actions.createSpan({ text: "Вернуть файл на исходное место?" });
                            modal.button(actions, "Вернуть файл", async () => {
                                await this.readReport(undefined, ["--undo-route", entry.id]);
                                await render();
                            }, true);
                        });
                    }
                }
            };
            modal.button(toolbar, "Обновить журнал", render);
            await render();
        });
    }

    async trackCanvas(path, canvas, filters) {
        this.settings.canvases ??= {};
        this.settings.canvases[path] = canvasOwnership(canvas, filters);
        await this.saveData(this.settings);
    }

    async refreshCanvas(file) {
        if (this.updatingCanvas) return;
        this.updatingCanvas = true;
        try {
            const ownership = this.settings.canvases[file.path];
            const report = await this.readReport();
            const { group, trigger, query } = ownership.filters;
            const sections = workflowSections(workflowGroups(report.files), group, trigger, query);
            if (!sections.length) throw new Error("Для сохранённых фильтров больше нет цепочек.");
            const next = buildWorkflowCanvas(sections);
            const view = this.app.workspace.getMostRecentLeaf()?.view;
            const live = view?.file?.path === file.path ? view.canvas : undefined;
            let merged;
            await this.app.vault.process(file, raw => {
                const current = live?.getData?.() ?? JSON.parse(raw);
                merged = mergeWorkflowCanvas(current, next, ownership);
                return JSON.stringify(merged, null, 2);
            });
            if (live && merged && this.app.workspace.getActiveFile()?.path === file.path) live.setData?.(merged);
            await this.trackCanvas(file.path, next, ownership.filters);
            new Notice("Canvas обновлён.");
        } catch (error) {
            new Notice("Не удалось обновить Canvas. " + error.message, 8000);
        } finally {
            this.updatingCanvas = false;
        }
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
            const report = await this.readReport(file, file instanceof TFile ? ["--explain"] : []);
            new PreviewModal(this.app, file.path, report, file instanceof TFolder).open();
        } catch (error) {
            new Notice("Предпросмотр не выполнен. " + error.message, 8000);
        } finally {
            progress.hide();
        }
    }

    async readReport(file, flags = [], payload) {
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
        else if (!flags.length) args.push("--routing-graph");
        args.push(...flags);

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
                    if (report.version !== 1) {
                        throw new Error("Проверьте версию Python-роутера.");
                    }
                    resolveReport(report);
                } catch (parseError) {
                    reject(parseError);
                }
            });
            this.processes.add(child);
            if (payload !== undefined) {
                child.stdin.on("error", () => {});
                child.stdin.end(JSON.stringify(payload), "utf8");
            }
        });
    }
};

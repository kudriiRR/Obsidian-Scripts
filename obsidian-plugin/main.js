const { execFile } = require("node:child_process");
const { isAbsolute, resolve } = require("node:path");
const { FileSystemAdapter, Modal, Notice, Plugin, PluginSettingTab, Setting, TFile, TFolder, setIcon } = require("obsidian");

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

const TYPES = {
    file: { label: "Файл правил", color: "--color-cyan" },
    tag: { label: "Тег", color: "--color-purple" },
    chain: { label: "Цепочка", color: "--color-pink" },
    ext: { label: "Расширение", color: "--color-blue" },
    action: { label: "Действие", color: "--color-green" },
    setting: { label: "Настройка", color: "--color-orange" },
};

function graphData(report) {
    const nodes = new Map();
    const links = [];
    const linked = new Map();
    function add(type, key, label, details = []) {
        const id = JSON.stringify([type, key]);
        if (!nodes.has(id)) nodes.set(id, { type, label, details, degree: 0 });
        return nodes.get(id);
    }
    function link(from, to) {
        if (!linked.has(from)) linked.set(from, new Set());
        const targets = linked.get(from);
        if (targets.has(to)) return;
        targets.add(to);
        links.push({ from, to });
        from.degree++;
        to.degree++;
    }

    const states = {
        active: "Используется роутером",
        inactive: "Другой источник выбран профилем",
        unconfigured: "Профиль для папки не найден",
    };

    for (const file of report.files) {
        const scope = file.scope;
        const source = add("file", file.path, file.path, [
            ["Правил", file.rules.length],
            ["Состояние", states[file.state]],
        ]);
        for (const [name, tags] of Object.entries(file.chains)) {
            const chain = add("chain", [scope, name, tags], name, [["Теги", tags.map(tag => "#" + tag).join(" + ")]]);
            link(source, chain);
            for (const tag of tags) link(add("tag", tag, "#" + tag), chain);
        }
        for (const [index, rule] of file.rules.entries()) {
            const tags = rule.tags ?? [];
            const action = add("action", [file.path, index], rule.target && rule.target !== "-" ? rule.target : rule.action, [
                ["Действие", rule.action],
                ["Параметр", rule.target],
                ["Приоритет", rule.priority],
                ["Одноразовые теги", rule.strip_tag ? "Да" : ""],
                ["Файл правил", file.path],
            ]);
            link(source, action);
            if (rule.ext) {
                link(add("ext", rule.ext, rule.ext), action);
            } else if (rule.kind === "chain") {
                const chain = add("chain", [scope, rule.chain_name.toLowerCase().replace(/^@/, ""), tags], rule.chain_name, [
                    ["Теги", tags.map(tag => "#" + tag).join(" + ")],
                ]);
                link(chain, action);
                for (const tag of tags) link(add("tag", tag, "#" + tag), chain);
            } else {
                for (const tag of tags) link(add("tag", tag, "#" + tag), action);
            }
        }
        for (const [key, value] of Object.entries(file.settings)) {
            const setting = add("setting", [file.path, key], key, [
                ["Значение в файле", String(value)],
                ["Активное значение", key in file.effective_settings ? String(file.effective_settings[key]) : ""],
                ["Файл правил", file.path],
            ]);
            link(source, setting);
        }
    }

    return { nodes: [...nodes.values()], links };
}

function arrange(nodes, links) {
    const radius = Math.max(130, Math.sqrt(nodes.length) * 31);
    nodes.forEach((node, index) => {
        const angle = index * 2.399963;
        const distance = radius * Math.sqrt(index / nodes.length);
        node.x = Math.cos(angle) * distance;
        node.y = Math.sin(angle) * distance;
        node.size = node.type === "file" ? 11 : Math.min(9, 4.5 + Math.sqrt(node.degree));
    });

    if (nodes.length > 220) return;
    for (let frame = 0; frame < 120; frame++) {
        const strength = 1 - frame / 120;
        for (let i = 0; i < nodes.length; i++) {
            const a = nodes[i];
            a.x *= .995;
            a.y *= .995;
            for (let j = i + 1; j < nodes.length; j++) {
                const b = nodes[j];
                const dx = a.x - b.x;
                const dy = a.y - b.y;
                const push = strength * 1400 / Math.max(100, dx * dx + dy * dy);
                a.x += dx * push;
                a.y += dy * push;
                b.x -= dx * push;
                b.y -= dy * push;
            }
        }
        for (const { from, to } of links) {
            const dx = to.x - from.x;
            const dy = to.y - from.y;
            const distance = Math.hypot(dx, dy) || 1;
            const pull = .035 * (distance - 105) / distance;
            from.x += dx * pull;
            from.y += dy * pull;
            to.x -= dx * pull;
            to.y -= dy * pull;
        }
    }
}

class RoutingGraphModal extends Modal {
    constructor(app, report) {
        super(app);
        this.report = report;
        Object.assign(this, graphData(report));
        this.camera = { x: 0, y: 0, scale: 1 };
    }

    onOpen() {
        this.modalEl.addClass("router-graph-modal");
        this.setTitle("Граф маршрутизации");
        const results = this.report.files;
        for (const warning of this.report.warnings) {
            this.contentEl.createEl("p", { cls: "mod-warning", text: warning });
        }
        if (!results.length) {
            this.contentEl.createEl("p", { text: "В хранилище не найдено файлов правил." });
            return;
        }

        arrange(this.nodes, this.links);
        const toolbar = this.contentEl.createDiv({ cls: "router-graph-toolbar" });
        const rules = results.reduce((sum, file) => sum + file.rules.length, 0);
        toolbar.createSpan({ text: `Файлы правил: ${results.length} · Правила: ${rules}` });
        const controls = toolbar.createDiv({ cls: "router-graph-controls" });
        this.zoomButton(controls, "minus", "Уменьшить", () => this.zoom(1 / 1.25));
        this.zoomButton(controls, "plus", "Увеличить", () => this.zoom(1.25));
        this.zoomButton(controls, "maximize", "Показать весь граф", () => this.fit());

        const layout = this.contentEl.createDiv({ cls: "router-graph-layout" });
        this.canvas = layout.createEl("canvas", {
            attr: { tabindex: "0", "aria-label": "Граф маршрутизации. Стрелки перемещают, плюс и минус меняют масштаб." },
        });
        this.ctx = this.canvas.getContext("2d");
        this.panel = layout.createDiv({ cls: "router-graph-inspector" });
        const picker = this.panel.createEl("select", { attr: { "aria-label": "Выбрать узел" } });
        picker.createEl("option", { value: "", text: "Выберите узел" });
        this.nodes.forEach((node, index) => {
            node.index = index;
            picker.createEl("option", { value: String(index), text: `${TYPES[node.type].label} · ${node.label}` });
        });
        this.picker = picker;
        picker.addEventListener("change", () => {
            const node = picker.value === "" ? undefined : this.nodes[Number(picker.value)];
            this.select(node);
            if (node) {
                this.camera.x = -node.x * this.camera.scale;
                this.camera.y = -node.y * this.camera.scale;
                this.draw();
            }
        });
        this.details = this.panel.createDiv();
        this.legend = this.panel.createDiv({ cls: "router-graph-legend" });
        for (const [type, info] of Object.entries(TYPES)) {
            if (!this.nodes.some(node => node.type === type)) continue;
            const item = this.legend.createDiv();
            item.createSpan({ cls: "router-graph-dot" }).style.setProperty("background-color", `var(${info.color})`);
            item.createSpan({ text: info.label });
        }
        this.listen();
        this.observer = new ResizeObserver(() => {
            if (!this.width) this.fit();
            else this.draw();
        });
        this.observer.observe(this.canvas);
    }

    zoomButton(parent, icon, label, action) {
        const button = parent.createEl("button", { attr: { title: label, "aria-label": label } });
        setIcon(button, icon);
        button.addEventListener("click", action);
    }

    fit() {
        const rect = this.canvas.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        let x = 70;
        let y = 55;
        for (const node of this.nodes) {
            x = Math.max(x, Math.abs(node.x) + 60);
            y = Math.max(y, Math.abs(node.y) + 45);
        }
        this.camera = { x: 0, y: 0, scale: Math.min(rect.width / (2 * x), rect.height / (2 * y), 1.6) };
        this.draw();
    }

    point(node) {
        return [this.width / 2 + this.camera.x + node.x * this.camera.scale,
            this.height / 2 + this.camera.y + node.y * this.camera.scale];
    }

    zoom(factor, x = this.width / 2, y = this.height / 2) {
        const camera = this.camera;
        const scale = Math.max(.05, Math.min(4, camera.scale * factor));
        const ratio = scale / camera.scale;
        camera.x = (x - this.width / 2) * (1 - ratio) + camera.x * ratio;
        camera.y = (y - this.height / 2) * (1 - ratio) + camera.y * ratio;
        camera.scale = scale;
        this.draw();
    }

    hit(x, y) {
        return this.nodes.findLast(node => {
            const [px, py] = this.point(node);
            return Math.hypot(x - px, y - py) <= Math.max(8, node.size * this.camera.scale);
        });
    }

    listen() {
        const canvas = this.canvas;
        let drag;
        canvas.addEventListener("pointerdown", event => {
            if (event.button !== 0) return;
            canvas.setPointerCapture(event.pointerId);
            drag = { x: event.offsetX, y: event.offsetY, node: this.hit(event.offsetX, event.offsetY), moved: false };
        });
        canvas.addEventListener("pointermove", event => {
            const { offsetX: x, offsetY: y } = event;
            if (drag) {
                const dx = x - drag.x;
                const dy = y - drag.y;
                if (!drag.moved && Math.hypot(dx, dy) < 3) return;
                drag.moved = true;
                if (drag.node) {
                    drag.node.x += dx / this.camera.scale;
                    drag.node.y += dy / this.camera.scale;
                } else {
                    this.camera.x += dx;
                    this.camera.y += dy;
                }
                drag.x = x;
                drag.y = y;
            } else {
                this.hover = this.hit(x, y);
                canvas.style.cursor = this.hover ? "pointer" : "";
            }
            this.draw();
        });
        canvas.addEventListener("pointerup", () => {
            if (drag && !drag.moved) this.select(drag.node);
            drag = undefined;
        });
        canvas.addEventListener("lostpointercapture", () => { drag = undefined; });
        canvas.addEventListener("pointerleave", () => {
            this.hover = undefined;
            this.draw();
        });
        canvas.addEventListener("wheel", event => {
            event.preventDefault();
            this.zoom(event.deltaY < 0 ? 1.12 : 1 / 1.12, event.offsetX, event.offsetY);
        }, { passive: false });
        canvas.addEventListener("keydown", event => {
            const shifts = { ArrowLeft: [28, 0], ArrowRight: [-28, 0], ArrowUp: [0, 28], ArrowDown: [0, -28] };
            if (event.key === "+" || event.key === "=") this.zoom(1.25);
            else if (event.key === "-") this.zoom(1 / 1.25);
            else if (shifts[event.key]) {
                const [x, y] = shifts[event.key];
                this.camera.x += x;
                this.camera.y += y;
                this.draw();
            } else return;
            event.preventDefault();
        });
    }

    select(node) {
        this.selected = node;
        this.picker.value = node ? String(node.index) : "";
        this.details.empty();
        if (node) {
            this.details.createEl("small", { text: TYPES[node.type].label });
            this.details.createEl("h3", { text: node.label });
            const fields = this.details.createEl("dl");
            for (const [label, value] of node.details) {
                if (value === "") continue;
                fields.createEl("dt", { text: label });
                fields.createEl("dd", { text: String(value) });
            }
        }
        this.draw();
    }

    draw() {
        const ctx = this.ctx;
        const { width, height } = this.canvas.getBoundingClientRect();
        if (!width || !height) return;
        const dpr = this.canvas.ownerDocument.defaultView.devicePixelRatio || 1;
        const w = Math.round(width * dpr);
        const h = Math.round(height * dpr);
        if (this.canvas.width !== w) this.canvas.width = w;
        if (this.canvas.height !== h) this.canvas.height = h;
        this.width = width;
        this.height = height;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, width, height);
        const style = this.canvas.ownerDocument.defaultView.getComputedStyle(this.canvas);
        const active = this.hover ?? this.selected;
        const neighbors = new Set(active ? [active] : []);
        for (const { from, to } of this.links) {
            const highlighted = active === from || active === to;
            if (highlighted) { neighbors.add(from); neighbors.add(to); }
            ctx.globalAlpha = active && !highlighted ? .14 : 1;
            ctx.strokeStyle = style.getPropertyValue(highlighted ? "--text-accent" : "--background-modifier-border-hover");
            ctx.lineWidth = highlighted ? 1.7 : .8;
            ctx.beginPath();
            ctx.moveTo(...this.point(from));
            ctx.lineTo(...this.point(to));
            ctx.stroke();
        }
        for (const node of this.nodes) {
            const [x, y] = this.point(node);
            const radius = Math.max(3, node.size * this.camera.scale);
            ctx.globalAlpha = active && !neighbors.has(node) ? .26 : 1;
            ctx.fillStyle = style.getPropertyValue(TYPES[node.type].color);
            ctx.beginPath();
            ctx.arc(x, y, radius + (node === active ? 2 : 0), 0, 2 * Math.PI);
            ctx.fill();
        }

        this.drawLabels(style, active, neighbors);
        ctx.globalAlpha = 1;
    }

    drawLabels(style, active, neighbors) {
        const ctx = this.ctx;
        const labels = new Set(active ? [active] : []);
        for (const node of this.nodes) if (node.type === "file") labels.add(node);
        for (const node of neighbors) labels.add(node);
        if (this.camera.scale > 1.2) for (const node of this.nodes) labels.add(node);

        const boxes = [];
        ctx.font = "12px sans-serif";
        ctx.textBaseline = "middle";
        ctx.fillStyle = style.getPropertyValue("--text-normal");
        ctx.strokeStyle = style.getPropertyValue("--background-primary");
        ctx.lineWidth = 3;
        for (const node of labels) {
            const [x, y] = this.point(node);
            if (x < 0 || x > this.width || y < 9 || y > this.height - 9) continue;

            const label = node.label.length > 45 ? node.label.slice(0, 42) + "…" : node.label;
            const width = ctx.measureText(label).width;
            const gap = Math.max(3, node.size * this.camera.scale) + 5;
            const left = x + gap + width < this.width - 4 ? x + gap : Math.max(4, x - gap - width);
            const right = left + width;
            if (boxes.some(box => right + 5 > box.left && left - 5 < box.right && Math.abs(y - box.y) < 15)) continue;
            boxes.push({ left, right, y });
            ctx.globalAlpha = active && !neighbors.has(node) ? .35 : 1;
            ctx.strokeText(label, left, y);
            ctx.fillText(label, left, y);
        }
    }

    onClose() {
        this.observer?.disconnect();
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
            id: "routing-graph",
            name: "Открыть граф маршрутизации",
            callback: () => this.preview(),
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
        const path = file?.path;
        const args = ["-B", router, "--config", profile, "--vault", vault];
        if (file) args.push("--preview", resolve(vault, path === "/" ? "." : path));
        else args.push("--routing-graph");
        this.progress = new Notice(file ? "Рассчитываю маршрутизацию…" : "Читаю файлы правил…", 0);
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
                if (report.version !== 1 || !Array.isArray(report.files)
                    || !Array.isArray(report.warnings)) {
                    throw new Error("Проверьте версию Python-роутера.");
                }
                if (file) new PreviewModal(this.app, path, report, file instanceof TFolder).open();
                else new RoutingGraphModal(this.app, report).open();
            } catch (parseError) {
                new Notice("Не удалось открыть отчёт. " + parseError.message, 8000);
            }
        });
        this.child = child;
    }
};

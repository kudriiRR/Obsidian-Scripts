# Router Preview

Router Preview is a desktop Obsidian interface for **Obsidian Router**, a separate Python script that organizes notes and attachments according to rules in your vault. The plugin shows which rules lead from a tag, a combination of tags, or a file extension to actions such as applying a template, moving a file, or cleaning up a trigger tag.

Use Router Preview to understand a rule before relying on it, check what will happen to a saved file, and diagnose or edit rules without leaving Obsidian. The interface is currently in Russian. [Русская документация](./docs/ru.md)

![Routing graph in Obsidian showing template and move actions connected by arrows](./docs/images/workflow.png)

## Required dependency

**Router Preview requires the separate [Obsidian Router script and repository](https://github.com/kudriiRR/Obsidian-Scripts)**, a local YAML profile, Python 3.10 or later, and the script's Python dependencies. Use the script from the `main` branch, which includes the graph, validation, scenarios, and journal commands used by this release. The Obsidian plugin and the Python router have separate installation steps. [Router setup and deployment guide](https://github.com/kudriiRR/Obsidian-Scripts/blob/main/obsidian-router/deploy.md)

Use **Obsidian Desktop 1.15.1 or later**. The plugin launches a local Python process using the executable, script, and profile you select. The background file watcher can run separately. Preview, validation, graph, and scenario commands use the configuration and files on disk and work while the watcher is stopped. The watcher writes the real operations journal.

## Install and configure

1. Download or clone [Obsidian-Scripts](https://github.com/kudriiRR/Obsidian-Scripts). Open its `obsidian-router` directory and follow its [deployment guide](https://github.com/kudriiRR/Obsidian-Scripts/blob/main/obsidian-router/deploy.md) to create a local profile. The setup menu is `python3 deploy/setup.py --menu` on Linux and `python .\deploy\setup.py --menu` in Windows PowerShell.
2. Install the router's Python dependencies. The terminal setup menu offers to install them when you first start a profile. To prepare the environment separately, run the following from the `obsidian-router` directory.

   | Platform | Commands |
   | --- | --- |
   | Linux or macOS | `python3 -m venv .venv` then `.venv/bin/python -m pip install -r requirements.txt` |
   | Windows | `python -m venv .venv` then `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` |

3. Download `main.js`, `manifest.json`, and `styles.css` from the [latest Router Preview release](https://github.com/kudriiRR/router-preview/releases/latest). Copy all three to `<vault>/.obsidian/plugins/router-preview/`, using your vault’s custom config folder if you configured one.
4. Restart Obsidian and enable **Router Preview** under **Settings → Community plugins**. Open the **Router Preview** settings and fill in these fields.

   | Field | Value |
   | --- | --- |
   | Python | The executable with the dependencies installed. For a virtual environment, use the full path to `.venv/bin/python` or `.venv\Scripts\python.exe`. |
   | Router entry point (Точка входа роутера) | The absolute path to `obsidian-router/app/main.py` from Obsidian-Scripts. |
   | Vault profile (Профиль хранилища) | The absolute path to the YAML profile, often `obsidian-router/generated/configs/master.yaml`. Its `vault_path` must resolve to the vault opened in Obsidian. |

For a router deployed in Docker, use a separate **local** profile with the host's vault path for Router Preview. The app launches Python on the desktop, where a container-only path such as `/vault` is usually unavailable.

## Try a rule

1. In your vault, create the note `Templates/Meeting.md` and add a heading such as `## Agenda`.
2. Add the table below to the active configuration. Put it in `_Routing.md` at the vault root or in a Markdown file inside the root `_Routing` folder. If the folder exists, it takes precedence over the default root file.

   ```markdown
   | Тег | Приоритет | Действие | Параметр |
   | --- | ---: | --- | --- |
   | #meeting | 100 | template_clean | Meeting |
   | #meeting | 80 | move | Meetings/{year} |
   ```

3. Create and save a Markdown note containing `#meeting`. If you want to inspect it before the live router handles it, stop the router before saving or run a virtual test scenario.
4. In the command palette (`Ctrl+P` or `Cmd+P`), search for **Router Preview** and run **Open routing graph** (`Открыть граф маршрутизации`). Select `#meeting`. The graph shows the template, then the move, then trigger-tag cleanup. Click **Meeting** to open the template in a separate tab.
5. On the saved note, run **Preview routing of the open file** (`Предпросмотр маршрутизации открытого файла`). Read the proposed actions and destination. The live watcher applies the rules when you start it and create or edit an eligible file. [Routing syntax and actions](https://github.com/kudriiRR/Obsidian-Scripts#как-пользоваться)

## Explore rules in Obsidian

- **Graph.** The workspace tab shows all discovered rule sources, including nested profiles and files with no matching profile. Narrow the view by source and trigger. Use **Search workflows** (`Поиск по цепочкам`) to find tags, templates, action names, source files, or destinations. Click a template or file name to open it.
- **Compact list.** Click the list icon in the tab toolbar. Each row shows the trigger and the ordered actions. Expand a row to inspect priorities, template tags, and links. Your choice of graph or list is saved in the vault.
- **Canvas.** Click **Open in Canvas** in the tab toolbar to create an editable `.canvas` file with the currently visible workflows. Obsidian's core **Canvas** plugin must be enabled. Existing files are kept, with a numbered name used for a new copy. To update a managed board created by Router Preview 0.5.0 or later, open it and run `Обновить открытый Canvas маршрутизации`. The update uses the original filters and keeps the positions and sizes of existing managed cards.
- **Refresh.** Use the circular-arrow button in the tab toolbar after editing rule files. The current filters remain selected. Use the wheel for vertical scrolling and Shift+wheel over a graph row for horizontal scrolling.

![Compact list with an expanded rule and template link](./docs/images/compact-list.png)

![Routing rule chains in Obsidian's native editable Canvas](./docs/images/canvas.png)

## Preview, validate, and edit

| Command as shown in the palette | Use it to |
| --- | --- |
| `Предпросмотр маршрутизации открытого файла` | Preview a saved file, inspect the proposed actions and final path, and learn why rules were skipped. Use the file explorer context menu `Предпросмотр маршрутизации` for one file or a folder. A folder preview includes eligible files in its subfolders. |
| `Проверить все правила` | Check tables for missing templates, unknown actions, invalid priorities or regular expressions, and overridden moves. Click a path with a line number to open the corresponding rule. |
| `Редактировать правила` | Choose a routing file and add or replace a row. Review the Markdown draft before saving. For existing rows, saving checks that the original line still matches the one opened in the editor. |
| `Тестовые сценарии` | Provide a vault-relative path and tags for a virtual file. Save an expected result and compare it with later runs. Use `Проверить все сохранённые` to check every saved scenario after a rule change. |
| `Журнал маршрутизации` | View the last 100 operations recorded by the running router, including configured nested profiles. Review the paths and rule details before undoing an eligible move or rename. |

![Validation dialog with a missing template and a link to the rule line](./docs/images/validation.png)

![Rule editor with a live Markdown preview](./docs/images/rule-editor.png)

![Saved scenario showing an updated destination and a comparison with the expected result](./docs/images/scenarios.png)

## Local access and file changes

Router Preview uses local Node.js APIs to start the user-configured Python executable and router script. The executable, script, and profile may live **outside the vault** and are read or executed from the paths you enter. The plugin passes the vault path and command arguments to the local script. It uses no remote services, analytics, or account sign-in while running.

Graph, validation, preview, and scenario commands inspect rules and saved vault files. **Save rule** writes the selected routing file. **Open in Canvas** creates a vault file, and **Update Canvas** rewrites the managed board. The rule editor and Canvas use Obsidian's vault API. Plugin preferences, managed Canvas references, and saved scenario results are stored through Obsidian's plugin-data API.

The background script stores operation history in `.obsidian-router/history.jsonl` within each vault root. The journal stores paths, rule details, and timestamps. Undo requires confirmation in the UI and succeeds when the destination file still matches the recorded state and the original path is free. The filesystem must support hard links. Undo restores the file's location and keeps the content produced by routing. The restored file is eligible for routing again after its next change.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Router Preview reports that it cannot start Python | Verify the Python executable and install the dependencies in that same environment. |
| The graph is empty | Make sure the profile points to the open vault and that the vault has a supported `_Routing.md`, `_Routing/`, or custom routing source. Click **Refresh rules** after saving. |
| The profile is rejected | Compare the profile's `vault_path` with the actual location of the vault. On the desktop, use the host path rather than one inside Docker. |
| The journal is empty | Start the current Python watcher for that profile and trigger a rule on a test file. The journal records completed operations from this version onwards. |
| Canvas opens as an unsupported file | Enable Obsidian's built-in Canvas plugin and reopen the saved `.canvas` file. |

For issues with the plugin interface, use [Router Preview issues](https://github.com/kudriiRR/router-preview/issues). For the routing engine, deployment or platform support, use [Obsidian-Scripts issues](https://github.com/kudriiRR/Obsidian-Scripts/issues).

# Repository Guidelines

## Project Structure

Obsidian Router watches a vault and applies rules from `_Routing.md`. The Python service lives in `obsidian-router/app/`. `main.py` starts the filesystem watcher and archiver, and `handler.py` processes events. Change rule parsing in `parsers.py`, file operations in `actions.py`, template rendering and tag cleanup in `templates.py`, and date-based archiving in `archiver.py`.

The root `README.md` documents routing syntax. Update it and `obsidian-router/app/_Routing_example.md` when changing the supported syntax. See `obsidian-router/deploy.md` for Linux and Windows installation.

## Build and Local Development

Run these commands from `obsidian-router/`:

- `python3 -m venv .venv` and `.venv/bin/python -m pip install -r requirements.txt` create a local Linux environment and install dependencies. Native deployment supports Python 3.10 or later.
- `CONFIG_FILE=/path/to/test-config.yaml .venv/bin/python app/main.py` starts the watcher. Use the deployment guide to configure a temporary vault.
- `docker compose build master-base` builds the Python 3.12 image. Before starting Compose services, adjust the host vault mounts and supply the YAML files referenced by the services you intend to run.

## Coding Style and Verification

Use four spaces for indentation, `snake_case` for functions and modules, and `PascalCase` for classes. Follow existing type annotations and use `pathlib.Path` for filesystem paths. The repository has no configured formatter, test runner, or coverage threshold.

Run `python3 -m compileall -q app` to check Python syntax. For behavior changes, use a temporary vault with a sample `_Routing.md` and Markdown notes. Trigger the changed rule, check the resulting path and contents, then edit the note again to verify repeated events behave as expected.

## Commits and Pull Requests

Recent descriptive subjects are short and use both Russian and English. Use a concise subject that names the change. In the pull request, summarize the affected routing behavior, describe how you verified it, and link any related issue. Include a small rule or configuration example when contributors need to change their vault setup.

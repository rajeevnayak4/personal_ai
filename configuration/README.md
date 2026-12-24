# Configuration

Runtime settings are environment variables read by `backend/personal_ai/config.py`.
The desktop app sets them automatically; set them yourself only to run the backend standalone.

| Variable        | Default                                        | Purpose |
|-----------------|------------------------------------------------|---------|
| `PAI_DATA_DIR`  | `~/Library/Application Support/PersonalAI`     | Database, backups, logs, documents |
| `PAI_HOST`      | `127.0.0.1`                                    | Loopback only; any other value is refused |
| `PAI_PORT`      | `8765` (desktop app picks a free port)         | API port |
| `PAI_TOKEN`     | unset (desktop app generates one per launch)   | Bearer token required on every API call except `/api/health` |
| `PAI_TZ`        | the Mac's time zone                            | IANA zone for dates and reminders (mainly for tests) |
| `PAI_WORKSPACE` | `~/Personal AI Workspace`                       | The agent's own folder: always approved for reading and writing |
| `PAI_OLLAMA_BIN`| auto-detected                                  | Path to the `ollama` program, if it's somewhere unusual |

User preferences live in the database. These include theme, accent colour, default model, creativity (temperature), context length, keep-alive, reasoning and custom instructions. They are stored (`app_settings`) and are edited in the app's Settings page. Memory switches (`memory_enabled`, `memory_auto_extract`, `embedding_model`) are in the same table and are edited in the Memory Centre. `knowledge_in_chat` (whether chat searches the Knowledge Base) is edited on the Knowledge Base page. Task settings are edited in **Settings → Tasks & reminders**: `notifications_enabled`, `default_reminder_time` (used when a reminder has a day but no time) and `date_order` (`dmy` or `mdy`, for dates like 3/4).


Agent settings are edited in **Settings → Agent permissions**:
- `perm_read`, `perm_write` and `perm_execute`: `auto` | `ask` | `off`.
- `perm_control` (apps and screen): `trust` | `ask` | `off`.
- `perm_transmit` (anything leaving the Mac): `ask` | `off`.
- `agent_model`: default `qwen2.5-coder:7b`. The chat model is used if it isn't installed.
- `agent_save_memory`.

Approved folders and trusted apps are edited in the Agent Centre.

# Legacy compatibility entry points

The project now has two primary usage surfaces.

- AI automation uses `skills/paper-download/SKILL.md`. The same file is mirrored at `.claude/skills/paper-download/skill.md` for Claude-compatible discovery.
- Desktop users use `python -m gui`, `reference_tool_gui.py`, or the packaged `ReferenceTool.exe`.

The following files remain at the repository root for compatibility with existing commands and older workflows.

| File | Compatibility role |
|---|---|
| `reference_tool.py` | Original PDF reference extraction CLI |
| `reference_tool_gui.py` | Original GUI implementation used by `python -m gui` and PyInstaller |
| `run_docx_refs.py` | DOCX reference extraction wrapper |

They share the current `core/`, `src/`, `site_handlers/`, `download_paper.py`, and `batch_download.py` implementations. They are kept in place so existing scripts and saved commands continue to work.

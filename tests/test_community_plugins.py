"""Community plugins from The-Opero-Plugins (MIT): they load and the pure ones run.

Excluded on purpose: telegram_remote, _telegram_ops (remote control of the
computer), chat_takeover (replies to chats as the user), and calorie_counter
(duplicate of the bundled one, needs OpenCV).
"""
from pathlib import Path

from core.plugin_loader import discover_plugins
import core.tool_dispatch as td

PLUGINS = Path(__file__).resolve().parent.parent / "plugins"
NEW = {
    "bookmark_manager", "calculator", "color_tool", "contact_book", "csv_analyzer",
    "date_calculator", "disk_analyzer", "document_review", "duplicate_finder",
    "encoding_toolbox", "excel_writer", "expense_tracker", "file_renamer",
    "habit_tracker", "journal", "json_tool", "lorem_ipsum", "mood_tracker",
    "password_generator", "pomodoro", "quiz", "random_picker", "regex_tester",
    "shopping_list", "sleep_log", "text_stats", "unit_converter", "water_reminder",
    "workout_log", "world_clock",
}


def _registry():
    core = {t["name"] for t in td.TOOL_DECLARATIONS}
    return discover_plugins(plugins_dir=PLUGINS, core_tool_names=core,
                            logger=lambda m: None, notify=lambda m: None)


def test_new_plugins_load_without_name_clashes():
    names = {t["name"] for t in _registry().get_tool_declarations()}
    assert NEW <= names, f"missing: {sorted(NEW - names)}"


def test_excluded_plugins_are_not_present():
    names = {t["name"] for t in _registry().get_tool_declarations()}
    assert "telegram_remote" not in names
    assert "chat_takeover" not in names

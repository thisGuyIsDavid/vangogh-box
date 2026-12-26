"""Standalone reminder panel mounted above FlagRack in the left column."""

from textual.widgets import Static

from state import BoxState


class ReminderBox(Static):
    """Displays the active desk reminder message, or a dim idle indicator."""

    DEFAULT_CSS = """
    ReminderBox {
        height: auto;
        min-height: 4;
        padding: 0 1;
        content-align: left middle;
        border: tall #52525b;
        background: $panel;
        color: #94a3b8;
    }
    ReminderBox.active {
        border: tall #38bdf8;
        background: #0c4a6e;
        color: #f0f9ff;
        text-style: bold;
    }
    """

    def on_mount(self) -> None:
        self.border_title = "REMINDER"
        self.update("No active reminder")

    def sync_state(self, state: BoxState) -> None:
        active = bool(state.flags.get("reminder", False))
        msg = state.active_reminder or "Check your posture"
        if active:
            self.add_class("active")
            self.update(msg)
        else:
            self.remove_class("active")
            self.update("No active reminder")

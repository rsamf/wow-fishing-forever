"""A window listing every lure's macro with a Copy button, opened from the Setup tab."""

from __future__ import annotations

from typing import Any

from wowfish.gui.lures import LURES, Lure, macro

INTRO = (
    "Copy a macro, paste it into a new macro in the game (/macro), and put it on an action bar "
    "key. /use 16 puts the lure on the pole in your main hand."
)
COPIED_MS = 2000


class LureMacrosWindow:
    def __init__(self, parent: Any) -> None:
        import ttkbootstrap as tb

        top = self.top = tb.Toplevel(title="Lure macros")
        top.transient(parent.winfo_toplevel())
        top.bind("<Escape>", lambda _e: top.destroy())
        tb.Label(top, text=INTRO, wraplength=560, justify="left").grid(
            row=0, column=0, columnspan=4, sticky="w", padx=12, pady=(12, 8)
        )
        for r, lure in enumerate(LURES, 1):
            self._row(tb, r, lure)
        top.grid_columnconfigure(1, weight=1)

    def _row(self, tb: Any, r: int, lure: Lure) -> None:
        top = self.top
        tb.Label(top, text=lure.name).grid(row=r, column=0, sticky="nw", padx=(12, 6), pady=4)
        tb.Label(top, text=f"+{lure.bonus}, {lure.minutes} min", bootstyle="secondary").grid(
            row=r, column=1, sticky="nw", padx=6, pady=4
        )
        text = macro(lure)
        box = tb.Text(top, height=3, width=34, wrap="none")
        box.insert("1.0", text)
        box.configure(state="disabled")
        box.grid(row=r, column=2, sticky="w", padx=6, pady=4)
        note = tb.Label(top, text="", width=7)
        tb.Button(
            top,
            text="Copy",
            bootstyle="secondary-outline",
            command=lambda: self._copy(text, note),
        ).grid(row=r, column=3, sticky="w", padx=(6, 0), pady=4)
        note.grid(row=r, column=4, sticky="w", padx=(4, 12), pady=4)

    def _copy(self, text: str, note: Any) -> None:
        self.top.clipboard_clear()
        self.top.clipboard_append(text)
        note.configure(text="copied")
        self.top.after(COPIED_MS, lambda: note.winfo_exists() and note.configure(text=""))

    def raise_(self) -> None:
        self.top.deiconify()
        self.top.lift()
        self.top.focus_force()

    def alive(self) -> bool:
        return bool(self.top.winfo_exists())

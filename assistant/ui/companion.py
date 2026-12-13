"""Small optional desktop companion for the Tk GUI."""

import tkinter as tk
from tkinter import ttk


def create_companion(root, *, name, open_chat, start_voice, stop):
    """Create a movable, always visible control; close hides it without quitting Clem."""
    window = tk.Toplevel(root)
    window.title(f"{name} companion")
    window.attributes("-topmost", True)
    window.resizable(False, False)
    window.geometry("210x116+80+80")
    window.protocol("WM_DELETE_WINDOW", window.withdraw)
    frame = ttk.Frame(window, padding=8)
    frame.pack(fill="both", expand=True)
    state = tk.StringVar(value="Ready")
    ttk.Label(frame, text=f"●  {name}", font=("Segoe UI", 12, "bold")).pack(anchor="w")
    ttk.Label(frame, textvariable=state, width=25).pack(anchor="w", pady=(2, 5))
    buttons = ttk.Frame(frame)
    buttons.pack(fill="x")
    ttk.Button(buttons, text="Chat", command=open_chat).pack(side="left")
    ttk.Button(buttons, text="Talk", command=start_voice).pack(side="left", padx=4)
    ttk.Button(buttons, text="Stop", command=stop).pack(side="left")
    return window, state

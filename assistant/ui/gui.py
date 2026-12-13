"""Single-request desktop chat UI. Tk widgets are touched only on the UI thread."""

import json
import logging
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk


def continue_voice_session(active, continuous, outcome, cancelled):
    return active and continuous and not cancelled and outcome in {"done", "quiet"}


def show_startup_error(root, message):
    from tkinter import messagebox
    root.after(0, lambda: messagebox.showerror("Clem: local model unavailable", message, parent=root))


def run_gui(agent, *, name, confirmation_timeout, speech=None, emergency_hotkey="esc", config=None, startup_error=None):
    root = tk.Tk()
    logging.getLogger("clem").info("GUI Tk root created")
    def report_callback_exception(exc_type, exc_value, exc_traceback):
        logging.getLogger("clem").error("GUI callback failed", exc_info=(exc_type, exc_value, exc_traceback))
        from tkinter import messagebox
        messagebox.showerror("Clem error", f"{exc_type.__name__}: {exc_value}", parent=root)
    root.report_callback_exception = report_callback_exception
    root.title(name)
    root.geometry("720x520")
    events = queue.Queue()
    stop = threading.Event()
    busy = False
    pending = None
    closing = False
    voice_session = False
    muted = tk.BooleanVar(value=speech is None)
    mic_muted = tk.BooleanVar(value=False)
    wake_enabled = tk.BooleanVar(value=bool(config and config.wakeword.enabled))
    wake_cancel = threading.Event()
    wake_thread = None
    tray = None
    companion = None
    companion_state = None
    tray_ready = threading.Event()
    tray_closing = threading.Event()
    microphone = recognizer = None
    next_reminder_check = 0.0

    history = tk.Text(root, height=8, wrap="word", state="disabled")
    history.pack(fill="both", expand=True, padx=12, pady=12)
    status = tk.StringVar(value="Ready")
    if startup_error:
        status.set(startup_error)
        show_startup_error(root, startup_error)
    ttk.Label(root, textvariable=status, wraplength=680).pack(fill="x", padx=12)
    confirmation = ttk.Frame(root)
    confirmation.pack(fill="x", padx=12)
    entry = ttk.Entry(root)
    entry.pack(fill="x", padx=12, pady=8)
    buttons = ttk.Frame(root)
    buttons.pack(fill="x", padx=12, pady=(0, 12))

    def append(label, text):
        history.configure(state="normal")
        history.insert("end", f"{label}: {text}\n\n")
        history.see("end")
        history.configure(state="disabled")

    def confirm(tool, args):
        answer = queue.Queue(maxsize=1)
        events.put(("confirm", (tool, args, answer)))
        while not stop.is_set():
            try:
                return answer.get(timeout=0.1) is True and not stop.is_set()
            except queue.Empty:
                pass
        return False

    def answer(value):
        nonlocal pending
        if pending is not None:
            response, deadline = pending
            response.put_nowait(value and time.monotonic() < deadline)
            root.attributes("-topmost", False)
            pending = None
        yes.configure(state="disabled")
        no.configure(state="disabled")
        status.set("Working…" if busy else "Ready")

    def cancel():
        nonlocal voice_session
        voice_session = False
        stop.set()
        agent.pending_desktop_plan = None
        wake_enabled.set(False)
        wake_cancel.set()
        answer(False)
        if speech:
            speech.stop()
        status.set("Stopping…" if busy else "Stopped")

    def submit(event=None):
        text = entry.get().strip()
        if busy or closing or not text:
            return
        entry.delete(0, "end")
        begin_request(text)

    def begin_request(text=None, *, continued=False):
        nonlocal busy, voice_session
        if busy or closing:
            return False
        if text is None and mic_muted.get():
            return False
        wake_cancel.set()
        if continued and (stop.is_set() or not voice_session):
            return False
        if not continued:
            voice_session = text is None
            stop.clear()
        if speech and not continued:
            speech.stop()
        if text:
            append("You", text)
        busy = True
        send.configure(state="disabled")
        mic.configure(state="disabled")
        clear.configure(state="disabled")
        status.set("Working…")

        def work():
            nonlocal microphone, recognizer
            try:
                if wake_thread is not None:
                    wake_thread.join()
                command = text
                if command is None:
                    # Never listen to Clem's own reply. Waiting occurs on the worker.
                    if speech:
                        events.put(("status", "Speaking... (voice session active)"))
                        speech.wait()
                    if stop.is_set():
                        events.put(("done", "Request cancelled."))
                        return
                    from assistant.audio.mic import Microphone
                    from assistant.audio.stt import SpeechRecognizer
                    events.put(("status", "Preparing microphone..."))
                    if microphone is None:
                        microphone = Microphone(config.audio)
                    if recognizer is None:
                        recognizer = SpeechRecognizer(config.stt)
                    if stop.is_set():
                        events.put(("done", "Request cancelled."))
                        return
                    events.put(("status", "Listening... (press Stop or Esc to end)"))
                    recording = microphone.record(stop.is_set)
                    if recording is None or stop.is_set():
                        events.put(("quiet", "No speech detected."))
                        return
                    events.put(("status", "Transcribing..."))
                    command = recognizer.transcribe(recording.samples)
                    if not command or stop.is_set():
                        events.put(("quiet", "Please repeat in English or Tamil."))
                        return
                    events.put(("transcript", command))
                    if command.strip().casefold().rstrip(".!?") in {"stop listening", "stop conversation", "end conversation", "stop", "நிறுத்து", "பேசுவதை நிறுத்து"}:
                        events.put(("voice_stop", "Voice conversation ended."))
                        return
                result = agent.reply(command, cancelled=stop.is_set,
                                     on_progress=lambda message: events.put(("status", message)))
            except Exception:
                events.put(("failed", "Request failed. Check the Clem log."))
                return
            events.put(("done", result))

        threading.Thread(target=work, daemon=True).start()
        return True

    def clear_chat():
        if busy:
            return
        if speech:
            speech.stop()
        agent.clear_chat()
        history.configure(state="normal")
        history.delete("1.0", "end")
        history.configure(state="disabled")

    def close():
        nonlocal closing
        closing = True
        cancel()
        if not busy:
            root.destroy()

    def toggle_mic():
        if mic_muted.get():
            cancel()
        else:
            status.set("Microphone available")

    def start_wake():
        nonlocal wake_thread, wake_cancel
        if not config or busy or closing or mic_muted.get() or not wake_enabled.get():
            wake_cancel.set()
            return
        if wake_thread is not None and wake_thread.is_alive():
            return
        wake_cancel = threading.Event()
        marker = wake_cancel
        def listen():
            nonlocal microphone, recognizer
            try:
                if speech:
                    speech.wait()
                if marker.is_set():
                    return
                from assistant.audio.mic import Microphone
                from assistant.audio.stt import SpeechRecognizer
                from assistant.audio.wakeword import wait_for_wake
                if microphone is None:
                    microphone = Microphone(config.audio)
                if recognizer is None:
                    recognizer = SpeechRecognizer(config.stt)
                if wait_for_wake(microphone, recognizer, config.wakeword.phrase, marker.is_set):
                    events.put(("wake", marker))
            except Exception:
                events.put(("wake_failed", marker))
        status.set(f"Wake listening: say '{config.wakeword.phrase}'")
        wake_thread = threading.Thread(target=listen, daemon=True)
        wake_thread.start()

    def hide():
        if tray_ready.is_set():
            root.withdraw()
        else:
            root.iconify()

    def show_companion():
        nonlocal companion, companion_state
        if companion is None or not companion.winfo_exists():
            from assistant.ui.companion import create_companion
            companion, companion_state = create_companion(
                root, name=name, open_chat=lambda: events.put(("show", None)),
                start_voice=lambda: begin_request(), stop=cancel)
        else:
            companion.deiconify()
            companion.lift()

    def poll():
        nonlocal busy, pending, voice_session, next_reminder_check
        if companion_state is not None:
            companion_state.set("Working..." if busy else "Ready")
        if agent.reminders is not None and time.monotonic() >= next_reminder_check:
            next_reminder_check = time.monotonic() + 1.0
            for _, message in agent.reminders.claim_due():
                notice = f"Reminder: {message}"
                append(name, notice)
                root.bell()
                if tray_ready.is_set():
                    try:
                        tray.notify(notice, name)
                    except Exception:
                        pass
                if speech and not muted.get() and not busy:
                    speech.speak(notice)
        while True:
            try:
                kind, data = events.get_nowait()
            except queue.Empty:
                break
            if kind == "tray_unavailable":
                if root.state() == "withdrawn":
                    root.deiconify()
                status.set("Notification area unavailable. Background mode minimizes to the taskbar.")
            elif kind == "confirm":
                tool, args, response = data
                if not stop.is_set():
                    root.deiconify()
                    root.attributes("-topmost", True)
                    root.lift()
                    pending = (response, time.monotonic() + confirmation_timeout)
                    status.set(f"Approve {tool} within {confirmation_timeout:g}s? {json.dumps(args, ensure_ascii=False)}")
                    yes.configure(state="normal")
                    no.configure(state="normal")
            elif kind in {"done", "quiet", "failed", "voice_stop"}:
                busy = False
                answer(False)
                if closing:
                    root.destroy()
                    return
                repeat = continue_voice_session(voice_session, bool(config and config.audio.continuous_conversation), kind, stop.is_set())
                if kind == "quiet" and wake_enabled.get():
                    repeat = False
                if kind != "quiet" or not repeat:
                    append(name, "Request cancelled." if stop.is_set() else data)
                    if speech and not muted.get() and not stop.is_set():
                        speech.speak(data)
                if repeat and begin_request(continued=True):
                    continue
                voice_session = False
                send.configure(state="normal")
                mic.configure(state="normal" if config else "disabled")
                clear.configure(state="normal")
                status.set("Ready")
            elif kind == "transcript" and not stop.is_set():
                append("You", data)
                status.set("Working...")
            elif kind == "status" and not stop.is_set():
                status.set(data)
            elif kind == "stop":
                cancel()
            elif kind == "wake" and data is wake_cancel and not data.is_set() and wake_enabled.get() and not mic_muted.get():
                root.bell()
                begin_request()
            elif kind == "wake_failed" and data is wake_cancel and not data.is_set():
                wake_enabled.set(False)
                status.set("Wake listening unavailable; use Start voice or typed input.")
            elif kind == "show":
                root.deiconify()
                root.lift()
            elif kind == "quit":
                close()
                if closing and not busy:
                    return
            elif kind == "mute_mic":
                mic_muted.set(not mic_muted.get())
                toggle_mic()
        if pending and time.monotonic() >= pending[1]:
            append(name, "Approval timed out. You can request the action again for the existing file.")
            answer(False)
        start_wake()
        root.after(50, poll)

    yes = ttk.Button(confirmation, text="Approve", command=lambda: answer(True), state="disabled")
    no = ttk.Button(confirmation, text="Deny", command=lambda: answer(False), state="disabled")
    yes.pack(side="left")
    no.pack(side="left")
    send = ttk.Button(buttons, text="Send", command=submit)
    send.pack(side="left")
    mic = ttk.Button(buttons, text="Start voice", command=begin_request, state="normal" if config else "disabled")
    mic.pack(side="left", padx=8)
    clear = ttk.Button(buttons, text="Clear chat", command=clear_chat)
    clear.pack(side="left")
    ttk.Checkbutton(buttons, text="Mute", variable=muted, command=lambda: speech.stop() if speech and muted.get() else None).pack(side="left", padx=8)
    ttk.Button(buttons, text="Stop", command=cancel).pack(side="left", padx=8)
    options = ttk.Frame(root)
    options.pack(fill="x", padx=12, pady=(0, 8))
    ttk.Checkbutton(options, text="Wake word", variable=wake_enabled, state="normal" if config else "disabled").pack(side="left")
    ttk.Checkbutton(options, text="Mute microphone", variable=mic_muted, command=toggle_mic).pack(side="left", padx=8)
    ttk.Button(options, text="Run in background", command=hide).pack(side="left")
    ttk.Button(options, text="Show companion", command=show_companion).pack(side="left", padx=8)
    entry.bind("<Return>", submit)
    root.bind("<Escape>", lambda _: cancel())
    root.protocol("WM_DELETE_WINDOW", close)
    agent.registry._confirm = confirm
    try:
        from assistant.ui.tray import create_tray, start_tray
        tray = create_tray(name, events)
        start_tray(tray, tray_ready, tray_closing, events)
    except Exception:
        tray = None
    root.after(50, poll)
    entry.focus_set()
    handle = None
    try:
        import keyboard
        def emergency():
            stop.set()
            events.put(("stop", None))
        handle = keyboard.add_hotkey(emergency_hotkey, emergency)
    except Exception:
        status.set("Ready (use Stop or Escape in this window)")
    try:
        logging.getLogger("clem").info("GUI widgets ready; entering mainloop (state=%s)", root.state())
        root.mainloop()
    finally:
        logging.getLogger("clem").info("GUI mainloop exited")
        wake_cancel.set()
        if wake_thread is not None:
            wake_thread.join(timeout=2)
        tray_closing.set()
        if tray_ready.is_set():
            tray.stop()
        if handle is not None:
            keyboard.remove_hotkey(handle)

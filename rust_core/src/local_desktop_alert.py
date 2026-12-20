"""Submit a local Windows notice and wait only for the delivery acknowledgement."""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


_TOAST = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime] | Out-Null
[Windows.UI.Notifications.ToastNotification,Windows.UI.Notifications,ContentType=WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom.XmlDocument,ContentType=WindowsRuntime] | Out-Null
$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id)
$title = [Security.SecurityElement]::Escape($env:CHAN_LOCAL_NOTICE_TITLE)
$message = [Security.SecurityElement]::Escape($env:CHAN_LOCAL_NOTICE_TEXT)
$doc = [Windows.Data.Xml.Dom.XmlDocument]::new()
$doc.LoadXml("<toast><visual><binding template='ToastGeneric'><text>$title</text><text>$message</text></binding></visual></toast>")
$toast = [Windows.UI.Notifications.ToastNotification]::new($doc)
if ($env:CHAN_LOCAL_NOTICE_PROBE -eq '1') { Write-Output $notifier.Setting; exit 0 }
if ($notifier.Setting -ne 'Enabled') { exit 3 }
$notifier.Show($toast)
"""


def _desktop_window(title: str, message: str, ack: str, *, probe: bool = False) -> None:
    import tkinter as tk
    from tkinter import ttk

    window = tk.Tk()
    window.withdraw()
    window.title(title)
    window.attributes("-topmost", True)
    window.resizable(False, False)
    frame = ttk.Frame(window, padding=12)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text=title, font=("KaiTi", 14)).pack(anchor="w")
    ttk.Label(frame, text=message, font=("KaiTi", 12), wraplength=430).pack(anchor="w", pady=(5, 0))
    window.update_idletasks()
    width = min(window.winfo_screenwidth(), max(260, window.winfo_reqwidth()))
    height = min(window.winfo_screenheight(), window.winfo_reqheight())
    x = max(0, window.winfo_screenwidth() - width - 22)
    y = max(0, window.winfo_screenheight() - height - 90)
    window.geometry(f"{width}x{height}+{x}+{y}")
    if probe:
        window.destroy()
        return
    window.deiconify()
    window.update()
    if not window.winfo_viewable():
        window.destroy()
        raise RuntimeError("local alert window could not be shown")
    Path(ack).write_bytes(b"shown")
    window.after(8000, window.destroy)
    window.mainloop()


def submit_windows_notice(title: str, body: str) -> bool:
    if os.name != "nt":
        return False
    env = {**os.environ, "CHAN_LOCAL_NOTICE_TITLE": title, "CHAN_LOCAL_NOTICE_TEXT": body,
           "CHAN_LOCAL_NOTICE_PROBE": "0"}
    flags = subprocess.CREATE_NO_WINDOW
    try:
        toast = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _TOAST],
                               env=env, creationflags=flags, capture_output=True, timeout=6, check=False)
        if toast.returncode == 0:
            return True
    except OSError:
        pass
    except subprocess.TimeoutExpired:
        # If submission timing is ambiguous, avoid displaying a duplicate.
        raise
    # A scheduled non-interactive session cannot show a window on the user's desktop.
    desktop = ctypes.windll.user32
    from ctypes import wintypes
    desktop.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    desktop.OpenInputDesktop.restype = wintypes.HANDLE
    desktop.CloseDesktop.argtypes = [wintypes.HANDLE]
    desk = desktop.OpenInputDesktop(0, False, 0x0001)
    if not desk:
        return False
    desktop.CloseDesktop(desk)
    with tempfile.TemporaryDirectory(prefix="chan-notice-") as directory:
        ack = Path(directory) / "shown"
        proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(ack)],
                                env=env, creationflags=flags, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if ack.is_file() and ack.read_bytes() == b"shown":
                return True
            if proc.poll() is not None:
                return False
            time.sleep(0.05)
        proc.terminate()
        proc.wait(timeout=2)
        return False


if __name__ == "__main__":
    _desktop_window(os.environ["CHAN_LOCAL_NOTICE_TITLE"], os.environ["CHAN_LOCAL_NOTICE_TEXT"], sys.argv[1])

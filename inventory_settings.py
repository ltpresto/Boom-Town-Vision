"""Inventory settings window: connect to Card Inventory and toggle automatic adding.

Opened with I from the scanner. A normal window (not the camera view), so the
address and token can be pasted. Scanning is paused while it is open.
"""

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import feedback
import inventory_sync


PAD = {"padx": 10, "pady": 4}


class InventorySettings:
    def __init__(self, connection, root=None):
        self.connection = connection
        self.root = root or tk.Tk()
        self.root.title("BOOM TOWN VISION - Settings")
        self.root.resizable(False, False)
        conf = inventory_sync.settings(connection) or {}
        self.url = tk.StringVar(value=conf.get("url") or inventory_sync._get(connection, "inventory_url") or "")
        self.token = tk.StringVar()
        self.ca_file = tk.StringVar(value=conf.get("ca_file") or "")
        self.auto_add = tk.BooleanVar(value=inventory_sync.auto_add_enabled(connection))
        self.share = tk.BooleanVar(value=bool(feedback.consent(connection)))
        self.status = tk.StringVar()
        self._build()
        self.refresh()

    def _build(self):
        frame = ttk.Frame(self.root, padding=12)
        frame.grid(sticky="nsew")
        ttk.Label(frame, textvariable=self.status, justify="left", wraplength=460).grid(
            row=0, column=0, columnspan=3, sticky="w", **PAD)

        ttk.Separator(frame).grid(row=1, column=0, columnspan=3, sticky="ew", pady=6)
        self.auto_check = ttk.Checkbutton(
            frame, text="Automatically add scanned cards to the inventory",
            variable=self.auto_add, command=self.toggle_auto_add)
        self.auto_check.grid(row=2, column=0, columnspan=3, sticky="w", **PAD)

        ttk.Separator(frame).grid(row=3, column=0, columnspan=3, sticky="ew", pady=6)
        ttk.Label(frame, text="Inventory address").grid(row=4, column=0, sticky="w", **PAD)
        ttk.Entry(frame, textvariable=self.url, width=44).grid(row=4, column=1, columnspan=2, sticky="ew", **PAD)
        ttk.Label(frame, text="Scanner token").grid(row=5, column=0, sticky="w", **PAD)
        ttk.Entry(frame, textvariable=self.token, width=44, show="•").grid(
            row=5, column=1, columnspan=2, sticky="ew", **PAD)
        self.token_hint = ttk.Label(frame, foreground="#666")
        self.token_hint.grid(row=6, column=1, columnspan=2, sticky="w", padx=10)
        ttk.Label(frame, text="Certificate (optional)").grid(row=7, column=0, sticky="w", **PAD)
        ttk.Entry(frame, textvariable=self.ca_file, width=34).grid(row=7, column=1, sticky="ew", **PAD)
        ttk.Button(frame, text="Browse...", command=self.browse).grid(row=7, column=2, sticky="e", **PAD)
        ttk.Label(frame, text="Only needed for https://localhost (Caddy's root.crt).",
                  foreground="#666").grid(row=8, column=1, columnspan=2, sticky="w", padx=10)

        ttk.Separator(frame).grid(row=9, column=0, columnspan=3, sticky="ew", pady=6)
        ttk.Checkbutton(frame, text="Share scan data to help improve the scanner",
                        variable=self.share, command=self.toggle_share).grid(
            row=10, column=0, columnspan=3, sticky="w", **PAD)
        ttk.Label(frame, foreground="#666", justify="left", wraplength=460,
                  text="Sends each scan's card picture and results to the developer "
                       "(inventory.boomtowncards.com). Turning it off deletes anything not yet sent.").grid(
            row=11, column=0, columnspan=3, sticky="w", padx=10)

        buttons = ttk.Frame(frame)
        buttons.grid(row=12, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        self.connect_button = ttk.Button(buttons, text="Connect", command=self.connect)
        self.connect_button.pack(side="left", padx=4)
        self.disconnect_button = ttk.Button(buttons, text="Disconnect", command=self.disconnect)
        self.disconnect_button.pack(side="left", padx=4)
        self.retry_button = ttk.Button(buttons, text="Retry rejected scans", command=self.retry)
        self.retry_button.pack(side="left", padx=4)
        ttk.Button(buttons, text="Close", command=self.close).pack(side="right", padx=4)
        self.root.bind("<Escape>", lambda _: self.close())
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def refresh(self):
        connected = inventory_sync.settings(self.connection) is not None
        lines = inventory_sync.status_lines(self.connection)
        if not connected:
            lines.append("Enter the address and a scanner device token (Card Inventory: "
                         "Admin → Device tokens, role 'scanner'), then Connect.")
        self.status.set("\n".join(lines))
        self.auto_check.state(["!disabled"] if connected else ["disabled"])
        self.disconnect_button.state(["!disabled"] if connected else ["disabled"])
        failed = any(line.startswith("  failed scan") for line in lines)
        self.retry_button.state(["!disabled"] if failed else ["disabled"])
        self.token_hint.configure(text="Saved. Leave blank to keep it, or paste a new one."
                                  if connected else "Paste it here; it is stored on this computer.")
        self.connect_button.configure(text="Save & reconnect" if connected else "Connect")

    def browse(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="Choose the server certificate",
            filetypes=[("Certificates", "*.crt *.pem *.cer"), ("All files", "*.*")])
        if path:
            self.ca_file.set(path)

    def connect(self):
        self.root.configure(cursor="watch")
        self.root.update_idletasks()
        try:
            inventory_sync.connect(self.connection, self.url.get(), self.token.get(),
                                   self.ca_file.get().strip() or None)
        except RuntimeError as error:
            messagebox.showerror("Could not connect", str(error), parent=self.root)
            return
        finally:
            self.root.configure(cursor="")
        self.token.set("")
        self.auto_add.set(inventory_sync.auto_add_enabled(self.connection))
        self.refresh()
        messagebox.showinfo("Connected", "Connected. Scanned cards will be added to the inventory "
                            "while the box above is ticked.", parent=self.root)

    def disconnect(self):
        if messagebox.askyesno("Disconnect", "Stop sending scans and forget the token?", parent=self.root):
            inventory_sync.disconnect(self.connection)
            self.refresh()

    def toggle_auto_add(self):
        inventory_sync.set_auto_add(self.connection, self.auto_add.get())
        self.refresh()

    def toggle_share(self):
        feedback.set_consent(self.connection, self.share.get())

    def retry(self):
        count = inventory_sync.retry_failed(self.connection)
        self.refresh()
        messagebox.showinfo("Retry", f"{count} rejected scans will be sent again.", parent=self.root)

    def close(self):
        self.root.destroy()

    def run(self):
        self.root.attributes("-topmost", True)
        self.root.after(200, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()
        self.root.mainloop()


def open_settings(connection):
    """Show the window and wait for it to close."""
    InventorySettings(connection).run()

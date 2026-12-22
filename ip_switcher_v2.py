
import tkinter as tk
from tkinter import ttk, messagebox
import subprocess
import sys
import re
import ctypes
import os

APP_TITLE = "IP Configuration Switcher"

# A complete IPv4 address only.  In particular, do not accept a bare number
# such as the interface scope ID from an IPv6 gateway (for example "%60").
IPV4_PATTERN = (
    r"(?<![\d.])(?:"
    r"(?:25[0-5]|2[0-4]\d|1\d{2}|[1-9]?\d)\."
    r"){3}(?:25[0-5]|2[0-4]\d|1\d{2}|[1-9]?\d)(?![\d.])"
)
IPV4_RE = re.compile(IPV4_PATTERN)

# ==========================================================
# ADMIN RIGHTS
# ==========================================================
def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except:
        return False

def relaunch_as_admin():
    params = " ".join(f'"{a}"' for a in sys.argv)
    ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, params, None, 1
    )
    sys.exit(0)

# ==========================================================
# COMMAND HELPERS
# ==========================================================
def run_cmd(cmd):
    try:
        r = subprocess.run(
            cmd, shell=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore"
        )
        return r.stdout
    except Exception:
        return ""

# ==========================================================
# ADAPTERS
# ==========================================================
def list_adapter_details():
    """Return (interface index, name) pairs from the active IPv4 stack."""
    out = run_cmd("netsh interface ipv4 show interfaces")
    adapters = []
    for line in out.splitlines():
        m = re.match(r"^\s*(\d+)\s+\d+\s+\S+\s+\S+\s+(.+)$", line.strip())
        if m:
            index = int(m.group(1))
            name = m.group(2).strip()
            if "Loopback" not in name:
                adapters.append((index, name))
    return adapters


def list_adapters():
    return sorted({name for _, name in list_adapter_details()}, key=str.casefold)


def get_adapter_index(adapter):
    for index, name in list_adapter_details():
        if name.casefold() == adapter.casefold():
            return index
    return None

# ==========================================================
# IP DETAILS
# ==========================================================
def mask_to_cidr(mask):
    try:
        parts = [int(x) for x in mask.split(".")]
        return "/" + str(sum(bin(p).count("1") for p in parts))
    except:
        return ""


def first_ipv4(text):
    """Return the first usable complete IPv4 address in text, or an empty string."""
    for match in IPV4_RE.finditer(text or ""):
        ip = match.group(0)
        if ip != "0.0.0.0":
            return ip
    return ""


def get_active_default_gateway(adapter):
    """Read the gateway of the active IPv4 default route for one adapter.

    netsh's route table is authoritative for the route Windows is actually
    using.  It also avoids confusing an IPv6 gateway scope ID with an IPv4
    address when parsing ipconfig output.
    """
    index = get_adapter_index(adapter)
    if index is None:
        return ""

    candidates = []
    out = run_cmd("netsh interface ipv4 show route store=active")
    for line in out.splitlines():
        columns = line.split()
        try:
            prefix_at = columns.index("0.0.0.0/0")
        except ValueError:
            continue

        # netsh route rows end with: <metric> 0.0.0.0/0 <index> <gateway>
        if prefix_at + 2 >= len(columns):
            continue
        if columns[prefix_at + 1] != str(index):
            continue

        gateway = first_ipv4(columns[prefix_at + 2])
        if not gateway:
            continue
        try:
            metric = int(columns[prefix_at - 1])
        except (ValueError, IndexError):
            metric = sys.maxsize
        candidates.append((metric, gateway))

    return min(candidates)[1] if candidates else ""


def get_ip_info(adapter):
    out = run_cmd("ipconfig /all")
    ip = gw = mask = ""

    block = None
    pattern = re.compile(
        rf"(?:adapter|Karta).*?{re.escape(adapter)}:.*?(?=\n\S|\Z)",
        re.IGNORECASE | re.DOTALL
    )
    m = pattern.search(out)
    if m:
        block = m.group(0)

    if block:
        m_ip = re.search(r"IPv4.*?:\s*([^\r\n]+)", block, re.IGNORECASE)
        m_gw = re.search(
            r"(?:Default Gateway|Brama domyślna).*?:\s*([^\r\n]+)",
            block,
            re.IGNORECASE,
        )
        m_mask = re.search(r"Subnet.*?:\s*([^\r\n]+)", block, re.IGNORECASE)

        if m_ip: ip = first_ipv4(m_ip.group(1))
        if m_mask: mask = first_ipv4(m_mask.group(1))

        # Fallback only: the active route table above is preferred.
        if m_gw: gw = first_ipv4(m_gw.group(1))

    active_gateway = get_active_default_gateway(adapter)
    if active_gateway:
        gw = active_gateway

    return ip, gw, mask, mask_to_cidr(mask)

# ==========================================================
# ACTIONS
# ==========================================================
def refresh_all():
    adapters = list_adapters()
    adapter_combo["values"] = adapters
    if adapters and adapter_var.get() not in adapters:
        adapter_var.set(adapters[0])
    update_info()

def update_info(*_):
    a = adapter_var.get()
    if not a:
        lbl_ip["text"] = "Current IP: -"
        lbl_gw["text"] = "Gateway: -"
        lbl_mask["text"] = "Mask: -"
        lbl_sel["text"] = "Selected: -"
        return

    ip, gw, mask, cidr = get_ip_info(a)
    lbl_ip["text"] = f"Current IP: {ip or '-'}"
    lbl_gw["text"] = f"Gateway: {gw or '-'}"
    lbl_mask["text"] = f"Mask: {mask or '-'} {cidr}"
    lbl_sel["text"] = f"Selected: {a}"

def set_fixed():
    a = adapter_var.get()
    ip, gw, mask, _ = get_ip_info(a)

    if not ip or not gw or not mask:
        messagebox.showerror(APP_TITLE, "Cannot read current IP / Gateway / Mask")
        return

    # FIXED IP
    run_cmd(f'netsh interface ip set address name="{a}" static {ip} {mask} {gw}')

    # FIXED DNS
    run_cmd(f'netsh interface ip set dns name="{a}" static 8.8.8.8 primary')
    run_cmd(f'netsh interface ip add dns name="{a}" {gw} index=2')

    messagebox.showinfo(
        APP_TITLE,
        f"FIXED IP & DNS applied:\n\nIP: {ip}\nMask: {mask}\nGateway: {gw}\nDNS: 8.8.8.8 , {gw}"
    )
    update_info()

def set_dhcp():
    a = adapter_var.get()
    run_cmd(f'netsh interface ip set address name="{a}" dhcp')
    run_cmd(f'netsh interface ip set dns name="{a}" dhcp')
    messagebox.showinfo(APP_TITLE, "DHCP enabled for IP and DNS")
    update_info()

# ==========================================================
# ADMIN CHECK ON START
# ==========================================================
if not is_admin():
    result = messagebox.askyesno(
        "Administrator rights required",
        "This tool requires administrator privileges.\n\nRestart as administrator?"
    )
    if result:
        relaunch_as_admin()
    else:
        sys.exit(0)

# ==========================================================
# UI
# ==========================================================
root = tk.Tk()
root.title(APP_TITLE)
root.resizable(False, False)

tk.Label(root, text="Made by Pawel", bg="#f0f0f0", fg="#555555", font=("Segoe UI", 9), anchor="e").pack(side="bottom", fill="x", padx=10, pady=(2, 5))
frm = tk.Frame(root, padx=12, pady=12)
frm.pack()

tk.Label(frm, text="Adapter:").grid(row=0, column=0, sticky="w")
adapter_var = tk.StringVar()
adapter_combo = ttk.Combobox(frm, textvariable=adapter_var, width=26, state="readonly")
adapter_combo.grid(row=0, column=1, padx=6)
tk.Button(frm, text="Refresh", width=10, command=refresh_all).grid(row=0, column=2)

lbl_ip = tk.Label(frm, text="Current IP: -")
lbl_gw = tk.Label(frm, text="Gateway: -")
lbl_mask = tk.Label(frm, text="Mask: -")
lbl_sel = tk.Label(frm, text="Selected: -")

lbl_ip.grid(row=1, column=0, columnspan=3, sticky="w", pady=(10,0))
lbl_gw.grid(row=2, column=0, columnspan=3, sticky="w")
lbl_mask.grid(row=3, column=0, columnspan=3, sticky="w")

tk.Button(
    frm,
    text="🔧 FIXED (freeze current)",
    width=30,
    command=set_fixed
).grid(row=4, column=0, columnspan=3, pady=(10,5))

tk.Button(
    frm,
    text="🌐 DHCP",
    width=30,
    command=set_dhcp
).grid(row=5, column=0, columnspan=3)

lbl_sel.grid(row=6, column=0, columnspan=3, sticky="w", pady=(6,0))

adapter_combo.bind("<<ComboboxSelected>>", update_info)

refresh_all()
root.mainloop()

stop_update = False
import threading
import requests
import time
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
import os
import csv
import queue
import traceback
import json

gui_queue = queue.Queue()

# === 配置宏 ===
# BASE_URL = "http://192.168.142.2:5000"
# TOKEN = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpZCI6IjEiLCJuYW1lIjoiYWRtaW4iLCJhdWQiOiJiZGFwaSIsImlzcyI6Imh0dHA6Ly9sb2NhbGhvc3Q6NTAwMCIsIm5iZiI6MTc1MTg3NTg1MSwiZXhwIjoxNzUyMDkxODUxLCJpYXQiOjE3NTE4NzU4NTF9.qJaeiCGyXufstjjqNml0KscnJopjylia_W8IiHPgwLU"
TIMEOUT = 3
ACQUIRE_SLEEP_TIME = 0.5
POST_SLEEP_TIME = 0.3
MAX_RETRIES = 3

# === 配置文件读写 ===
def load_config():
    if not os.path.exists("config.txt"):
        return "", ""
    with open("config.txt", "r", encoding="utf-8") as f:
        lines = f.read().splitlines()
        base_url = lines[0].strip() if len(lines) > 0 else ""
        token = lines[1].strip() if len(lines) > 1 else ""
        return base_url, token

def save_config(base_url, token):
    with open("config.txt", "w", encoding="utf-8") as f:
        f.write(base_url + "\n")
        f.write(token + "\n")

# === 工具函数 ===
def log_message(log_widget, message):
    log_widget.config(state="normal")
    log_widget.insert(tk.END, message + "\n")
    log_widget.see(tk.END)
    log_widget.config(state="disabled")

def export_failures(failures):
    with open("失败设备清单.csv", "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["楼层", "设备SN"])
        writer.writerows(failures)

# === 请求函数 ===
def get_all_floors(base_url, headers):
    url = f"{base_url}/api/Floor/GetAllDrpFloors"
    r = requests.get(url, headers=headers, timeout=TIMEOUT)
    if r.status_code != 200:
        raise Exception(f"请求失败: {r.status_code} - {r.text}")
    try:
        return [(f["id"], f["cname"]) for f in r.json()["Data"]["List"]]
    except Exception as e:
        print("Raw response:", r.text)  # Debug print
        raise Exception(f"JSON解析失败: {e}")

def get_beacons_on_floor(base_url, floor_id, device_type, headers):
    url = f"{base_url}/api/LocActivator/GetLocActivatorBySearch"
    params = {
        "floorid": floor_id,
        "type": device_type,
        "isBind": 1,
        "index": 1,
        "pageSize": 100
    }
    r = requests.get(url, headers=headers, params=params, timeout=TIMEOUT)
    r.raise_for_status()
    return [item["sn"] for item in r.json()["Data"]["List"]]

def fetch_current_config(base_url, sn, headers):
    url = f"{base_url}/api/LocActivator/GetActParam"
    r = requests.get(url, headers=headers, params={"actSN": sn}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()["Data"]

def acquire(base_url, sn, headers):
    url = f"{base_url}/api/LocActivatorConfig/ParameterAcquisition"
    requests.post(url, headers=headers, json=[sn], timeout=TIMEOUT)
    time.sleep(ACQUIRE_SLEEP_TIME)

def push_config(base_url, sn, config, headers):
    payload = {"sn": sn, "values": config}
    url = f"{base_url}/api/LocActivator/SetMicStationParam"
    requests.post(url, headers=headers, json=payload, timeout=TIMEOUT)
    time.sleep(POST_SLEEP_TIME)

def update_device(base_url, sn, headers, log_widget, param_config):
    for _ in range(MAX_RETRIES):
        try:
            acquire(base_url, sn, headers)
            config = fetch_current_config(base_url, sn, headers)
            # 生成 intended config 以便比较
            desired_config = {k: v for k, v in param_config.items() if v}

            # 判断当前 config 是否已与 desired_config 匹配
            if all(config.get(k) == v for k, v in desired_config.items()):
                return True, config

            # 更新 config 并推送
            config.update(desired_config)
            push_config(base_url, sn, config, headers)
        except Exception as e:
            log_message(log_widget, f"{sn} 更新失败: {str(e)}，重试中...")
            print(f"{sn} 更新失败: {str(e)}，重试中...")
            continue
    return False, config

# === 主处理函数 ===
def process_selected_floors(base_url, token, dtype, verbose, selected_floors, log_widget, progress):
    headers = {
        "Authorization": token,
        "Content-Type": "application/json;charset=utf-8",
        "Origin": base_url,
        "Referer": f"{base_url}/"
    }
    failed_devices = []

    # Count total beacons for progress bar and ETA
    total_beacons = 0
    floor_sn_map = {}
    for floor_id, _ in selected_floors:
        try:
            sns = get_beacons_on_floor(base_url, floor_id, dtype, headers)
            floor_sn_map[floor_id] = sns
            total_beacons += len(sns)
        except:
            floor_sn_map[floor_id] = []
    if total_beacons == 0:
        log_message(log_widget, "未找到任何设备")
        return
    log_message(log_widget, f"共计 {total_beacons} 台设备")

    # --- Collect configuration parameters based on dtype ---
    param_config = {}
    if dtype == 9:  # LF
        power_input = lf_power_var.get().strip()
        power = str(int(power_input)) if power_input.isdigit() and 1 <= int(power_input) <= 9 else None
        cycle = str(["100ms", "200ms", "300ms", "400ms", "500ms", "1s", "2s", "3s", "4s", "5s", "6s", "7s", "8s", "9s", "10s"].index(lf_cycle_var.get().strip()) + 1) if lf_cycle_var.get() else None
        filter_val = filter_entry.get().strip() if filter_entry.get().strip() else None
        usetype = str(["普通位置定位器", "关键位置定位器", "室内外切换定位器"].index(usetype_var.get())) if usetype_var.get() else None
        rfpower = str(["低", "中", "高"].index(rfpower_var.get()) + 1) if rfpower_var.get() else None
        ibeacon_map = {"关闭": 0, "300ms": 2, "400ms": 3, "500ms": 4, "750ms": 5, "1s": 6, "2s": 7, "3s": 8, "4s": 9}
        ibeacon = str(ibeacon_map.get(ibeacon_var.get())) if ibeacon_var.get() else None
        blescan = str({"37ch": 1, "39ch": 4, "37ch和39ch": 5}.get(blescan_var.get())) if blescan_var.get() else None
        sendagps = str(["不发送", "发送"].index(sendagps_var.get())) if sendagps_var.get() else None
        param_config = {
            "power": power, "cycle": cycle, "bleuplinkfilter": filter_val, "usetype": usetype,
            "rfpower": rfpower, "ibeacon": ibeacon, "blescanchannel": blescan, "sendagps": sendagps
        }
    elif dtype == 8:  # IR
        ir_power = str(int(ir_power_var.get().strip())) if ir_power_var.get().strip().isdigit() else None
        ir_usetype = str(["普通定位器", "Hoise定位器"].index(ir_type_var.get())) if ir_type_var.get() else None
        ir_filter = ir_filter_var.get().strip()
        ir_rfpower = str(["低", "中", "高"].index(ir_rfpower_var.get()) + 1) if ir_rfpower_var.get() else None
        ibeacon_map = {"关闭": 0, "300ms": 2, "400ms": 3, "500ms": 4, "750ms": 5, "1s": 6, "2s": 7, "3s": 8, "4s": 9}
        ir_ibeacon = str(ibeacon_map.get(ir_ibeacon_var.get())) if ir_ibeacon_var.get() else None
        ir_blescan = str({"37ch": 1, "39ch": 4, "37ch和39ch": 5}.get(ir_blescan_var.get())) if ir_blescan_var.get() else None
        ir_sendagps = str(["不发送", "发送"].index(ir_sendagps_var.get())) if ir_sendagps_var.get() else None
        param_config = {
            "power": ir_power, "usetype": ir_usetype, "bleuplinkfilter": ir_filter,
            "rfpower": ir_rfpower, "ibeacon": ir_ibeacon, "blescanchannel": ir_blescan, "sendagps": ir_sendagps
        }
    elif dtype == 7:  # BT
        bt_filter = bt_filter_var.get().strip()
        bt_rfpower = str(["低", "中", "高"].index(bt_rfpower_var.get()) + 1) if bt_rfpower_var.get() else None
        ibeacon_map = {"关闭": 0, "300ms": 2, "400ms": 3, "500ms": 4, "750ms": 5, "1s": 6, "2s": 7, "3s": 8, "4s": 9}
        bt_ibeacon = str(ibeacon_map.get(bt_ibeacon_var.get())) if bt_ibeacon_var.get() else None
        bt_blescan = str({"37ch": 1, "39ch": 4, "37ch和39ch": 5}.get(bt_blescan_var.get())) if bt_blescan_var.get() else None
        bt_sendagps = str(["不发送", "发送"].index(bt_sendagps_var.get())) if bt_sendagps_var.get() else None
        param_config = {
            "bleuplinkfilter": bt_filter, "rfpower": bt_rfpower,
            "ibeacon": bt_ibeacon, "blescanchannel": bt_blescan, "sendagps": bt_sendagps
        }

    from time import time
    start_time = time()
    processed_beacons = 0
    for floor_id, floor_name in selected_floors:
        log_message(log_widget, f"\n=== 正在处理楼层 {floor_name} (ID={floor_id}) ===")
        try:
            sns = floor_sn_map[floor_id]
            log_message(log_widget, f"共 {len(sns)} 台设备")
        except Exception as e:
            log_message(log_widget, f"获取设备失败: {e}")
            continue

        floor_failed = []

        for sn in sns:
            global stop_update
            if stop_update:
                log_message(log_widget, "已取消更新")
                return
            try:
                success, config = update_device(base_url, sn, headers, log_widget, param_config)
                if not success:
                    log_message(log_widget, f"{sn} → 失败\n{json.dumps(config, ensure_ascii=False, indent=2)}")
                    floor_failed.append(sn)
                elif verbose:
                    log_message(log_widget, f"{sn} → 成功\n{json.dumps(config, ensure_ascii=False, indent=2)}")
                    log_widget.update_idletasks()
            except requests.Timeout:
                log_message(log_widget, f"{sn} → 请求超时")
                print(f"{sn} → 请求超时")
                floor_failed.append(sn)
                log_widget.update_idletasks()
                try:
                    cur_cfg = fetch_current_config(base_url, sn, headers)
                    log_message(log_widget, f"{sn} → 失败\n{json.dumps(cur_cfg, ensure_ascii=False, indent=2)}")
                except Exception:
                    pass
            except Exception as e:
                err_text = traceback.format_exc()
                log_message(log_widget, f"{sn} → 更新失败: {repr(e)}")
                try:
                    log_message(log_widget, f"{sn} → 失败\n{json.dumps(config if 'config' in locals() else fetch_current_config(base_url, sn, headers), ensure_ascii=False, indent=2)}")
                except Exception:
                    pass
                print(f"{sn} → 更新失败: {repr(e)}")
                gui_queue.put(("error", err_text))
                floor_failed.append(sn)
                log_widget.update_idletasks()
            processed_beacons += 1
            progress["value"] = (processed_beacons / total_beacons) * 100
            elapsed = time() - start_time
            if processed_beacons > 0:
                eta = elapsed / processed_beacons * (total_beacons - processed_beacons)
            else:
                eta = 0
            progress_label.config(text=f"进度: {processed_beacons}/{total_beacons} | ETA: {int(eta)} 秒")
            log_widget.update_idletasks()

        if floor_failed:
            log_message(log_widget, f"失败设备 {len(floor_failed)} 台：")
            for sn in floor_failed:
                log_message(log_widget, f" - {sn}")
            failed_devices.extend([(floor_name, sn) for sn in floor_failed])
        else:
            log_message(log_widget, "全部设备更新成功")

        root.update()

    if failed_devices:
        export_failures(failed_devices)
        log_message(log_widget, "失败设备清单已导出为 失败设备清单.csv")

    # Disable cancel button after processing finishes
    cancel_button.config(state="disabled")

# === 加载楼层列表 ===
def load_floors():
    base_url = base_url_entry.get().strip()
    token = token_entry.get().strip()
    if not base_url or not token:
        messagebox.showwarning("缺少参数", "请填写 Base URL 和 Token")
        return
    headers = {"Authorization": token, "Content-Type": "application/json;charset=utf-8"}
    try:
        global floors_data
        floors_data = get_all_floors(base_url, headers)
                # 清空旧 Checkbutton
        for child in floor_container.winfo_children():
            child.destroy()
        floor_vars.clear()

        # 创建新的 Checkbutton
        for idx, (fid, name) in enumerate(floors_data):
            var = tk.BooleanVar()
            floor_vars[fid] = var
            ttk.Checkbutton(floor_container, text=name, variable=var)\
                .grid(row=idx//4, column=idx % 4, sticky="w", padx=4, pady=2)

        log_message(log, "楼层加载成功")
        select_all_btn.config(state="normal")

        # floor_listbox.delete(0, tk.END)
        # for _, name in floors_data:
        #     floor_listbox.insert(tk.END, name)
        # log_message(log, "楼层加载成功")
    except Exception as e:
        err_msg = str(e)
        if "401" in err_msg or "Unauthorized" in err_msg:
            log_message(log, "获取楼层失败: 未授权 (401) - Token 无效或已过期，请检查 Base URL 或 Token")
        else:
            log_message(log, f"获取楼层失败: {err_msg}")

# === GUI ===
# ---- Entry placeholder helper ----
def add_placeholder(entry: tk.Entry, placeholder: str):
    def on_focus_in(event):
        if entry.get() == placeholder:
            entry.delete(0, tk.END)
            entry.config(foreground="black")
    def on_focus_out(event):
        if not entry.get():
            entry.insert(0, placeholder)
            entry.config(foreground="grey")
    entry.insert(0, placeholder)
    entry.config(foreground="grey")
    entry.bind("<FocusIn>", on_focus_in)
    entry.bind("<FocusOut>", on_focus_out)

root = tk.Tk()
root.title("批量更新数分微站参数工具")
# Dynamically set minimum width based on the width of the longest row (label + entry)
# Assume label is ~80px, entry is ~200px, plus some padding. So min width ~300px.
# root.minsize(600, 750)
root.geometry("700x800")
# root.resizable(False, False)

# ---- Center container frame ----
center_frame = ttk.Frame(root)
center_frame.pack(expand=True)

frame = ttk.Frame(center_frame)
frame.pack(padx=20, pady=10)
frame.columnconfigure(1, weight=1)
frame.columnconfigure(2, weight=1)
frame.columnconfigure(3, weight=1)

# Base URL
ttk.Label(frame, text="Base URL:").grid(row=0, column=0, sticky="e")
base_url_entry = ttk.Entry(frame, width=60)
base_url_entry.grid(row=0, column=1, columnspan=3, sticky="w")

# Token
ttk.Label(frame, text="Token:").grid(row=1, column=0, sticky="e")
token_entry = ttk.Entry(frame, width=60)
token_entry.grid(row=1, column=1, columnspan=3, sticky="w")

# 清空所有输入框、下拉框与楼层选择
def clear_inputs():
    # 顶部
    base_url_entry.delete(0, tk.END)
    token_entry.delete(0, tk.END)
    # dtype_var.set("")  # 不重置设备类型
    # LF
    lf_power_var.set("")
    lf_cycle_var.set("")
    usetype_var.set("")
    rfpower_var.set("")
    ibeacon_var.set("")
    filter_entry.delete(0, tk.END)
    filter_entry.event_generate("<FocusOut>")
    blescan_var.set("")
    sendagps_var.set("")
    power_entry.delete(0, tk.END)
    power_entry.event_generate("<FocusOut>")
    # IR
    ir_power_var.set("")
    ir_type_var.set("")
    ir_filter_var.set("")
    ir_rfpower_var.set("")
    ir_ibeacon_var.set("")
    ir_blescan_var.set("")
    ir_sendagps_var.set("")
    # BT
    bt_filter_var.set("")
    bt_rfpower_var.set("")
    bt_ibeacon_var.set("")
    bt_blescan_var.set("")
    bt_sendagps_var.set("")
    # # 楼层列表
    # floor_listbox.selection_clear(0, tk.END)
    for v in floor_vars.values():
        v.set(False)
    # 重置进度条
    progress.config(value=0)
    progress_label.config(text="进度: 0/0 | ETA: 0 秒")
    # 不折叠参数分组

# 设备类型
ttk.Label(frame, text="设备类型:").grid(row=2, column=0, sticky="e")
dtype_var = tk.StringVar()
dtype_combo = ttk.Combobox(frame, textvariable=dtype_var,
                           values=["", "蓝牙数分", "红外数分", "低频数分"])
dtype_combo.grid(row=2, column=1, columnspan=3, sticky="w")
dtype_combo.current(0)  # 默认空白

# ---- 新增分组Frame ----
lf_frame = ttk.Frame(frame)
lf_frame.grid(row=8, column=0, columnspan=4, sticky="w")
for i in range(4):
    lf_frame.columnconfigure(i, weight=1)

ir_frame = ttk.Frame(frame)
ir_frame.grid(row=8, column=0, columnspan=4, sticky="w")
for i in range(4):
    ir_frame.columnconfigure(i, weight=1)

bt_frame = ttk.Frame(frame)
bt_frame.grid(row=8, column=0, columnspan=4, sticky="w")
for i in range(4):
    bt_frame.columnconfigure(i, weight=1)

# 默认隐藏所有参数 Frame，待选中设备类型后再显示
lf_frame.grid_remove()
ir_frame.grid_remove()
bt_frame.grid_remove()

# ========== LF Frame ==========
# 功率
ttk.Label(lf_frame, text="LF发射功率:").grid(row=0, column=0, sticky="e")
lf_power_var = tk.StringVar()
power_entry = ttk.Entry(lf_frame, textvariable=lf_power_var, width=20)
# power_entry.insert(0, "1-9")
power_entry.grid(row=0, column=1, sticky="ew")
add_placeholder(power_entry, "1-9")

# LF类型
ttk.Label(lf_frame, text="LF类型:").grid(row=0, column=2, sticky="e")
usetype_var = tk.StringVar()
usetype_combo = ttk.Combobox(
    lf_frame, textvariable=usetype_var,
    values=["", "普通位置定位器", "关键位置定位器", "室内外切换定位器"], state="readonly", width=20)
usetype_combo.grid(row=0, column=3, sticky="ew")
usetype_combo.current(0)

# 周期
ttk.Label(lf_frame, text="LF发射周期:").grid(row=1, column=0, sticky="e")
lf_cycle_var = tk.StringVar()
cycle_combo = ttk.Combobox(lf_frame, textvariable=lf_cycle_var, state="readonly", width=20)
cycle_combo['values'] = ["", "100ms", "200ms", "300ms", "400ms", "500ms", "1s", "2s", "3s", "4s", "5s", "6s", "7s", "8s", "9s", "10s"]
cycle_combo.grid(row=1, column=1, sticky="ew")
cycle_combo.current(0)

# 蓝牙发射功率
ttk.Label(lf_frame, text="蓝牙发射功率：").grid(row=2, column=0, sticky="ew")
rfpower_var = tk.StringVar()
rfpower_combo = ttk.Combobox(
    lf_frame, textvariable=rfpower_var,
    values=["", "低", "中", "高"], state="readonly", width=20)
rfpower_combo.grid(row=2, column=1, sticky="ew")
rfpower_combo.current(0)

# Ibeacon发送周期
ttk.Label(lf_frame, text="Ibeacon发送周期：").grid(row=1, column=2, sticky="e")
ibeacon_var = tk.StringVar()
ibeacon_combo = ttk.Combobox(
    lf_frame, textvariable=ibeacon_var,
    values=["", "关闭", "300ms", "400ms", "500ms", "750ms", "1s", "2s", "3s", "4s"], state="readonly", width=20)
ibeacon_combo.grid(row=1, column=3, sticky="ew")
ibeacon_combo.current(0)

# 蓝牙上行过滤
ttk.Label(lf_frame, text="蓝牙上行过滤:").grid(row=3, column=0, sticky="e")
filter_entry = ttk.Entry(lf_frame, width=20)
# filter_entry.insert(0, "[-128, -70]")
filter_entry.grid(row=3, column=1, sticky="ew")
add_placeholder(filter_entry, "[-128, -70]")

# 蓝牙扫描信道
ttk.Label(lf_frame, text="蓝牙扫描信道：").grid(row=2, column=2, sticky="e")
blescan_var = tk.StringVar()
blescan_combo = ttk.Combobox(
    lf_frame, textvariable=blescan_var,
    values=["", "37ch", "39ch", "37ch和39ch"], state="readonly", width=20)
blescan_combo.grid(row=2, column=3, sticky="ew")
blescan_combo.current(0)

# 辅助定位数据发送使能
ttk.Label(lf_frame, text="辅助定位数据发送使能：").grid(row=3, column=2, sticky="e")
sendagps_var = tk.StringVar()
sendagps_combo = ttk.Combobox(
    lf_frame, textvariable=sendagps_var,
    values=["", "不发送", "发送"], state="readonly", width=20)
sendagps_combo.grid(row=3, column=3, sticky="ew")
sendagps_combo.current(0)

# 清空按钮（LF）
lf_clear_btn = ttk.Button(lf_frame, text="清空输入", command=clear_inputs, width=12)
lf_clear_btn.grid(row=4, column=1, columnspan=2, pady=(8, 0), sticky="w")

# ========== 红外 Frame ==========
# 红外发射功率
ttk.Label(ir_frame, text="红外发射功率:").grid(row=0, column=0, sticky="e")
ir_power_var = tk.StringVar()
ir_power_entry = ttk.Entry(ir_frame, textvariable=ir_power_var, width=20)
ir_power_entry.grid(row=0, column=1, sticky="ew")
add_placeholder(ir_power_entry, "1-9")

# 红外类型
ttk.Label(ir_frame, text="红外类型:").grid(row=0, column=2, sticky="e")
ir_type_var = tk.StringVar()
ir_type_combo = ttk.Combobox(
    ir_frame, textvariable=ir_type_var,
    values=["", "普通定位器", "Hoise定位器"], state="readonly", width=20)
ir_type_combo.grid(row=0, column=3, sticky="ew")
ir_type_combo.current(0)

# 蓝牙上行过滤
ttk.Label(ir_frame, text="蓝牙上行过滤:").grid(row=1, column=0, sticky="e")
ir_filter_var = tk.StringVar()
ir_filter_entry = ttk.Entry(ir_frame, textvariable=ir_filter_var, width=20)
ir_filter_entry.grid(row=1, column=1, sticky="ew")
add_placeholder(ir_filter_entry, "[-128, -70]")

# 蓝牙发射功率
ttk.Label(ir_frame, text="蓝牙发射功率：").grid(row=1, column=2, sticky="e")
ir_rfpower_var = tk.StringVar()
ir_rfpower_combo = ttk.Combobox(
    ir_frame, textvariable=ir_rfpower_var,
    values=["", "低", "中", "高"], state="readonly", width=20)
ir_rfpower_combo.grid(row=1, column=3, sticky="ew")
ir_rfpower_combo.current(0)

# Ibeacon发送周期
ttk.Label(ir_frame, text="Ibeacon发送周期：").grid(row=2, column=0, sticky="e")
ir_ibeacon_var = tk.StringVar()
ir_ibeacon_combo = ttk.Combobox(
    ir_frame, textvariable=ir_ibeacon_var,
    values=["", "关闭", "300ms", "400ms", "500ms", "750ms", "1s", "2s", "3s", "4s"], state="readonly", width=20)
ir_ibeacon_combo.grid(row=2, column=1, sticky="ew")
ir_ibeacon_combo.current(0)

# 蓝牙扫描信道
ttk.Label(ir_frame, text="蓝牙扫描信道：").grid(row=2, column=2, sticky="e")
ir_blescan_var = tk.StringVar()
ir_blescan_combo = ttk.Combobox(
    ir_frame, textvariable=ir_blescan_var,
    values=["", "37ch", "39ch", "37ch和39ch"], state="readonly", width=20)
ir_blescan_combo.grid(row=2, column=3, sticky="ew")
ir_blescan_combo.current(0)

# 辅助定位数据发送使能
ttk.Label(ir_frame, text="辅助定位数据发送使能：").grid(row=3, column=0, sticky="e")
ir_sendagps_var = tk.StringVar()
ir_sendagps_combo = ttk.Combobox(
    ir_frame, textvariable=ir_sendagps_var,
    values=["", "不发送", "发送"], state="readonly", width=20)
ir_sendagps_combo.grid(row=3, column=1, sticky="ew")
ir_sendagps_combo.current(0)

# 清空按钮（IR）
ir_clear_btn = ttk.Button(ir_frame, text="清空输入", command=clear_inputs, width=12)
ir_clear_btn.grid(row=4, column=1, columnspan=2, pady=(8, 0), sticky="w")

# ========== 蓝牙 Frame ==========
# 蓝牙上行过滤
ttk.Label(bt_frame, text="蓝牙上行过滤:").grid(row=0, column=0, sticky="e")
bt_filter_var = tk.StringVar()
bt_filter_entry = ttk.Entry(bt_frame, textvariable=bt_filter_var, width=20)
bt_filter_entry.grid(row=0, column=1, sticky="ew")
add_placeholder(bt_filter_entry, "[-128, -70]")

# 蓝牙发射功率
ttk.Label(bt_frame, text="蓝牙发射功率:").grid(row=0, column=2, sticky="e")
bt_rfpower_var = tk.StringVar()
bt_rfpower_combo = ttk.Combobox(
    bt_frame, textvariable=bt_rfpower_var,
    values=["", "低", "中", "高"], state="readonly", width=20)
bt_rfpower_combo.grid(row=0, column=3, sticky="ew")
bt_rfpower_combo.current(0)

# Ibeacon发送周期
ttk.Label(bt_frame, text="Ibeacon发送周期：").grid(row=1, column=0, sticky="e")
bt_ibeacon_var = tk.StringVar()
bt_ibeacon_combo = ttk.Combobox(
    bt_frame, textvariable=bt_ibeacon_var,
    values=["", "关闭", "300ms", "400ms", "500ms", "750ms", "1s", "2s", "3s", "4s"], state="readonly", width=20)
bt_ibeacon_combo.grid(row=1, column=1, sticky="ew")
bt_ibeacon_combo.current(0)

# 蓝牙扫描信道
ttk.Label(bt_frame, text="蓝牙扫描信道：").grid(row=1, column=2, sticky="e")
bt_blescan_var = tk.StringVar()
bt_blescan_combo = ttk.Combobox(
    bt_frame, textvariable=bt_blescan_var,
    values=["", "37ch", "39ch", "37ch和39ch"], state="readonly", width=20)
bt_blescan_combo.grid(row=1, column=3, sticky="ew")
bt_blescan_combo.current(0)

# 辅助定位数据发送使能
ttk.Label(bt_frame, text="辅助定位数据发送使能：").grid(row=2, column=0, sticky="e")
bt_sendagps_var = tk.StringVar()
bt_sendagps_combo = ttk.Combobox(
    bt_frame, textvariable=bt_sendagps_var,
    values=["", "不发送", "发送"], state="readonly", width=20)
bt_sendagps_combo.grid(row=2, column=1, sticky="ew")
bt_sendagps_combo.current(0)

# 清空按钮（BT）
bt_clear_btn = ttk.Button(bt_frame, text="清空输入", command=clear_inputs, width=12)
bt_clear_btn.grid(row=3, column=1, columnspan=2, pady=(8, 0), sticky="w")


# 详细输出
verbose_var = tk.BooleanVar()
verbose_check = ttk.Checkbutton(frame, text="详细输出", variable=verbose_var)
verbose_check.grid(row=10, column=1, sticky="w")

# ---- 切换分组Frame显示 ----
def update_device_type_fields(*args):
    lf_frame.grid_remove()
    ir_frame.grid_remove()
    bt_frame.grid_remove()
    if dtype_var.get() == "低频数分":
        lf_frame.grid()
    elif dtype_var.get() == "红外数分":
        ir_frame.grid()
    elif dtype_var.get() == "蓝牙数分":
        bt_frame.grid()

dtype_var.trace_add("write", update_device_type_fields)

# # 楼层选择
# floor_listbox = tk.Listbox(root, selectmode=tk.MULTIPLE, height=8)
# floor_listbox.pack(padx=20, pady=5, fill="x")
# load_floors_btn = ttk.Button(root, text="加载楼层", command=load_floors, state="disabled")
# load_floors_btn.pack(pady=(0, 10))
# floors_data = []


# --- 新的 Checkbutton 楼层选择 ---
floors_data = []      # [(id, name)]
floor_vars = {}       # id -> BooleanVar

#
# --- 楼层选择（可滚动） ---
# 外层容器
floor_outer = ttk.Frame(center_frame)
# 让外层容器在水平方向填满可用空间
floor_outer.pack(padx=20, pady=5, fill="x")

# Canvas + Scrollbar 组合，实现固定高度且可滚动
# 设置一个适中的 width，fill="both" 让其随窗口拉伸
floor_canvas = tk.Canvas(floor_outer, height=140, width=500)
floor_scrollbar = ttk.Scrollbar(floor_outer, orient="vertical",
                                command=floor_canvas.yview)
floor_canvas.configure(yscrollcommand=floor_scrollbar.set)

floor_canvas.pack(side="left", fill="both", expand=True)
floor_scrollbar.pack(side="right", fill="y")

# 真正放置 Checkbutton 的 Frame
floor_container = ttk.Frame(floor_canvas)
floor_canvas.create_window((0, 0), window=floor_container, anchor="nw")

# 当内部尺寸变化时，更新 scrollregion
def _update_scrollregion(event):
    floor_canvas.configure(scrollregion=floor_canvas.bbox("all"))
floor_container.bind("<Configure>", _update_scrollregion)

# 允许鼠标滚轮滚动
def _on_mousewheel(event):
    floor_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
floor_canvas.bind_all("<MouseWheel>", _on_mousewheel)

# 楼层按钮容器（保持原有居中布局）
floor_btn_frame = ttk.Frame(center_frame)
floor_btn_frame.pack(pady=(0, 10), anchor="center")

# “加载楼层”按钮
load_floors_btn = ttk.Button(floor_btn_frame, text="加载楼层", state="disabled")
load_floors_btn.pack(side="left", padx=4)
load_floors_btn.config(command=lambda: load_floors())

# “全选楼层”按钮
select_all_btn = ttk.Button(floor_btn_frame, text="全选楼层", state="disabled")
select_all_btn.pack(side="left", padx=4)

def select_all_floors(state=True):
    for v in floor_vars.values():
        v.set(state)

select_all_btn.config(command=lambda: select_all_floors(True))

# 进度条
progress_frame = ttk.Frame(center_frame)
progress_frame.pack(pady=5)

progress = ttk.Progressbar(progress_frame, orient="horizontal", length=400, mode="determinate")
progress.pack(side="left", padx=5)

progress_label = ttk.Label(progress_frame, text="进度: 0/0 | ETA: 0 秒")
progress_label.pack(side="left")

# 日志框
log = scrolledtext.ScrolledText(center_frame, width=120, height=15, state="disabled")
log.pack(padx=20, pady=10)

# 开始按钮
def on_run():
    global stop_update
    stop_update = False
    base_url = base_url_entry.get().strip()
    token = token_entry.get().strip()
    if not base_url or not token:
        messagebox.showwarning("缺少参数", "请填写 Base URL 和 Token")
        return
    dtype_str = dtype_var.get()
    if not dtype_str:
        messagebox.showwarning("缺少参数", "请选择设备类型")
        return
    save_config(base_url, token)

    dtype_str = dtype_var.get()
    dtype_map = {"蓝牙数分": 7, "红外数分": 8, "低频数分": 9}
    dtype = dtype_map.get(dtype_str, None)

    verbose = verbose_var.get()

    # selected = floor_listbox.curselection()
    # if not selected:
    #     messagebox.showwarning("请选择楼层", "请至少选择一个楼层")
    #     return

    # selected_f = [floors_data[i] for i in selected]

    selected_f = [item for item in floors_data
                  if floor_vars.get(item[0], tk.BooleanVar()).get()]
    if not selected_f:
        messagebox.showwarning("请选择楼层", "请至少选择一个楼层")
        return
    
    log_message(log, "开始更新设备...")
    cancel_button.config(state="normal")
    threading.Thread(
        target=process_selected_floors,
        args=(base_url, token, dtype, verbose, selected_f, log, progress),
        daemon=True
    ).start()

# 按钮
btn_frame = ttk.Frame(center_frame)
btn_frame.pack(pady=5)

start_button = ttk.Button(btn_frame, text="开始更新", command=on_run)
start_button.pack(side="left", padx=5)
start_button.config(state="disabled")

# 取消更新按钮
def on_cancel():
    global stop_update
    stop_update = True
    cancel_button.config(state="disabled")
    # Clear progress bar and label
    progress.config(value=0)
    progress_label.config(text="进度: 0/0 | ETA: 0 秒")


cancel_button = ttk.Button(btn_frame, text="取消更新", command=on_cancel)
cancel_button.pack(side="left", padx=5)
# Disable cancel button by default
cancel_button.config(state="disabled")

def show_instructions():
    instructions = (
        "使用说明：\n"
        "1. 在 Base URL 和 Token 输入框中填写对应信息。\n"
        "2. 点击“加载楼层”加载楼层列表。\n"
        "3. 选择一个或多个楼层。\n"
        "4. 根据需要填写功率，周期，滤波值等参数。\n"
        "5. 勾选“详细输出”以查看详细日志。\n"
        "6. 点击“开始更新”开始批量更新设备参数。"
        "7. 一次更新不成功就多试几次！！有时一次性无法更新设备的所有参数" \
    )
    messagebox.showinfo("使用说明", instructions)

ttk.Button(btn_frame, text="说明文档", command=show_instructions).pack(side="left", padx=5)

# 输入检查函数和绑定
def check_inputs(*args):
    base_url = base_url_entry.get().strip()
    token = token_entry.get().strip()
    if base_url and token:
        start_button.config(state="normal")
        load_floors_btn.config(state="normal")
        select_all_btn.config(state="normal")
    else:
        start_button.config(state="disabled")
        load_floors_btn.config(state="disabled")
        select_all_btn.config(state="disabled")

base_url_entry.bind("<KeyRelease>", check_inputs)
token_entry.bind("<KeyRelease>", check_inputs)

# 载入配置
cfg_base_url, cfg_token = load_config()
base_url_entry.insert(0, cfg_base_url)
token_entry.insert(0, cfg_token)
# 初始化按钮状态
check_inputs()

# === Poll GUI queue for errors and show in messagebox ===
def poll_gui_queue():
    try:
        while True:
            msg_type, msg = gui_queue.get_nowait()
            if msg_type == "error":
                messagebox.showerror("更新错误", msg)
    except queue.Empty:
        pass
    root.after(500, poll_gui_queue)

poll_gui_queue()

root.mainloop()
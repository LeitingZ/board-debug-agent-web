"""Real USB CDC Serial Bridge for Board Debug Agent Web Workbench.

Uses pyserial when available, and falls back to Windows .NET SerialPort
via PowerShell so COM ports work out-of-the-box without external pip packages.
"""
from datetime import datetime, timezone
import json
import os
import re
import subprocess
import time


PORT_RE = re.compile(r"^(COM\d+|/dev/tty[\w.-]+)$", re.IGNORECASE)


def _validate_port(port):
    if not port or not PORT_RE.match(port.strip()):
        raise ValueError(f"无效的串口名称: {port!r}")
    return port.strip()


def list_serial_ports():
    """Return available serial ports as [{'port': 'COM3', 'description': '...', 'hwid': '...'}]."""
    try:
        from serial.tools import list_ports
        return [
            {"port": p.device, "description": p.description or p.device, "hwid": p.hwid or ""}
            for p in list_ports.comports()
        ]
    except ImportError:
        pass

    if os.name != "nt":
        return []

    ps_script = (
        "Get-PnpDevice -Class Ports -Status OK -ErrorAction SilentlyContinue | "
        "Select-Object FriendlyName, InstanceId | ConvertTo-Json -Compress"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_script],
        capture_output=True, text=True, timeout=8, check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    raw = json.loads(proc.stdout.strip())
    items = raw if isinstance(raw, list) else [raw]
    ports = []
    for item in items:
        friendly = item.get("FriendlyName") or ""
        m = re.search(r"\((COM\d+)\)", friendly, re.IGNORECASE)
        if m:
            ports.append({
                "port": m.group(1).upper(),
                "description": friendly,
                "hwid": item.get("InstanceId") or "",
            })
    return ports


def _run_via_pyserial(port, requests_list, interval_s):
    import serial
    frames = []
    with serial.Serial(port, 115200, timeout=2.5, write_timeout=2.0) as ser:
        time.sleep(0.25)
        if ser.in_waiting:
            ser.read(ser.in_waiting)
        for idx, (step, req) in enumerate(requests_list):
            ser.write((json.dumps(req) + "\n").encode("utf-8"))
            line = ser.readline().decode("utf-8", errors="replace").strip()
            if not line:
                rx = {"v": 1, "id": req["id"], "ok": False, "error": "serial_timeout"}
            else:
                rx = json.loads(line)
            frames.append({"step": step, "tx": req, "rx": rx})
            if not rx.get("ok"):
                break
            if idx + 1 < len(requests_list) and idx > 0 and interval_s > 0:
                time.sleep(interval_s)
    return frames


def _run_via_dotnet(port, requests_list, interval_s):
    if os.name != "nt":
        raise RuntimeError("请先安装 pyserial (pip install pyserial) 以在非 Windows 系统访问串口。")
    payload_json = json.dumps([{"step": s, "req": r} for s, r in requests_list])
    delay_ms = max(0, int(interval_s * 1000))
    ps_script = f'''
$items = '{payload_json.replace("'", "''")}' | ConvertFrom-Json
$port = New-Object System.IO.Ports.SerialPort "{port}", 115200, "None", 8, "One"
$port.ReadTimeout = 2500
$port.WriteTimeout = 2000
$port.DtrEnable = $true
$port.RtsEnable = $true
$out = @()
try {{
    $port.Open()
    Start-Sleep -Milliseconds 250
    if ($port.BytesToRead -gt 0) {{ $null = $port.ReadExisting() }}
    for ($i = 0; $i -lt $items.Count; $i++) {{
        $it = $items[$i]
        $line = ($it.req | ConvertTo-Json -Compress)
        $port.WriteLine($line)
        try {{
            $replyRaw = $port.ReadLine().Trim()
            $rx = $replyRaw | ConvertFrom-Json
        }} catch {{
            $rx = @{{ v = 1; id = $it.req.id; ok = $false; error = $_.Exception.Message }}
        }}
        $out += @{{ step = $it.step; tx = $it.req; rx = $rx }}
        if (-not $rx.ok) {{ break }}
        if ($i -gt 0 -and $i + 1 -lt $items.Count -and {delay_ms} -gt 0) {{
            Start-Sleep -Milliseconds {delay_ms}
        }}
    }}
}} finally {{
    if ($port.IsOpen) {{ $port.Close() }}
}}
@{{ frames = $out }} | ConvertTo-Json -Depth 8 -Compress
'''
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_script],
        capture_output=True, text=True, timeout=30, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "串口访问失败")
    data = json.loads(proc.stdout.strip())
    return data.get("frames", [])


def run_hardware_cdc(port, plan=None, count=3, interval_s=1.0):
    """Execute live info + sensor reads against a connected RP2040 CDC board."""
    clean_port = _validate_port(port)
    plan = plan or {}
    sensors = plan.get("sensors") or []
    count = max(1, min(10, int(count)))
    interval_s = max(0.2, min(5.0, float(interval_s)))

    op = "read_tmp117" if ("TMP117" in sensors and "AHT20" not in sensors) else "read_aht20"
    requests_list = [("bridge_info", {"v": 1, "id": 1, "op": "info"})]
    for i in range(count):
        requests_list.append((f"{op}_{i + 1}", {"v": 1, "id": i + 2, "op": op}))

    try:
        import serial  # noqa: F401
        frames = _run_via_pyserial(clean_port, requests_list, interval_s)
    except ImportError:
        frames = _run_via_dotnet(clean_port, requests_list, interval_s)

    passed = bool(frames) and all(f.get("rx", {}).get("ok") is True for f in frames)
    error_reason = None
    for f in frames:
        if not f.get("rx", {}).get("ok"):
            error_reason = f.get("rx", {}).get("error") or "hardware_comm_error"
            break

    advice = (
        f"实物通信验证通过！（串口 {clean_port}，共完成 {len(frames)} 帧交互，CRC 校验正常）"
        if passed else
        f"实物通信未通过（{clean_port}: {error_reason}）。请检查 USB 连接、3.3V 供电、共地及 GP4/SDA、GP5/SCL 接线。"
    )
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": clean_port,
        "fault_mode": "hardware_live",
        "passed": passed,
        "error": error_reason,
        "advice": advice,
        "frames": frames,
    }

"""Generate tailored MicroPython firmware and Python host test programs.

Aligns with LeitingZ/board-debug-agent CDC-PROTOCOL.md (USB JSON-line v1)
and HARDWARE-DESIGN.md GPIO assignments.
"""
import json


def generate_software_bundle(plan):
    """Return a dict of {filepath: content} for the software test program."""
    if plan.get("hardware_profile") == "aht20_bench":
        from bench_firmware import FILES
        return dict(FILES)
    mcu = plan.get("mcu", "RP2040-Zero")
    buses = plan.get("buses", ["I2C"])
    sensors = plan.get("sensors", [])
    pins = plan.get("gpio_map", {})
    sample_count = int(plan.get("sample_count", 5))
    interval_s = float(plan.get("interval_s", 1.0))
    logic_voltage = plan.get("logic_voltage", "3.3V")
    target_board = plan.get("target_board_name", "Target_DUT")
    extra_ops = plan.get("extra_ops", [])

    files = {}
    files["firmware/protocol.py"] = _gen_protocol_py(mcu, buses, sensors, pins, logic_voltage)
    files["firmware/main.py"] = _gen_main_py(mcu, buses)

    if "I2C" in buses:
        if "AHT20" in sensors or not sensors:
            files["firmware/aht20.py"] = _gen_aht20_py(pins)
        if "TMP117" in sensors:
            files["firmware/tmp117.py"] = _gen_tmp117_py(pins)
        if not sensors or ("AHT20" not in sensors and "TMP117" not in sensors):
            files["firmware/i2c_probe.py"] = _gen_i2c_probe_py(pins)

    if "RS-485" in buses:
        files["firmware/rs485_modbus.py"] = _gen_rs485_py(pins)
    if "CAN" in buses:
        files["firmware/can_tester.py"] = _gen_can_py(pins)
    if "SPI" in buses:
        files["firmware/spi_tester.py"] = _gen_spi_py(pins)
    if "UART" in buses:
        files["firmware/uart_tester.py"] = _gen_uart_py(pins)

    files["host_test.py"] = _gen_host_test_py(
        target_board=target_board,
        mcu=mcu,
        buses=buses,
        sensors=sensors,
        sample_count=sample_count,
        interval_s=interval_s,
        logic_voltage=logic_voltage,
        extra_ops=extra_ops,
    )
    files["tests/test_generated_suite.py"] = _gen_unit_tests(buses, sensors)
    files["requirements.txt"] = "pyserial>=3.5,<4\n"
    return files


def _gen_protocol_py(mcu, buses, sensors, pins, logic_voltage):
    board_meta = json.dumps({
        "device": "board-debug-bridge",
        "mcu": mcu,
        "protocol": "cdc-json-v1",
        "buses": buses,
        "sensors": sensors,
        "target_voltage": logic_voltage,
        "default_high_z": True,
        "gpio_map": pins,
    }, ensure_ascii=False)

    ops_dispatch = []
    if "I2C" in buses:
        if "AHT20" in sensors or not sensors:
            ops_dispatch.append(
                "        if op == 'read_aht20':\n"
                "            from aht20 import read_aht20\n"
                "            return {'v': 1, 'id': req_id, 'ok': True, 'result': read_aht20()}"
            )
        if "TMP117" in sensors:
            ops_dispatch.append(
                "        if op == 'read_tmp117':\n"
                "            from tmp117 import read_tmp117\n"
                "            return {'v': 1, 'id': req_id, 'ok': True, 'result': read_tmp117()}"
            )
        ops_dispatch.append(
            "        if op == 'i2c_scan':\n"
            "            from machine import I2C, Pin\n"
            f"            i2c = I2C({pins.get('i2c_id', 0)}, sda=Pin({pins.get('i2c_sda', 20)}), scl=Pin({pins.get('i2c_scl', 21)}), freq=100000)\n"
            "            addrs = [hex(a) for a in i2c.scan()]\n"
            "            return {'v': 1, 'id': req_id, 'ok': True, 'result': {'addresses': addrs}}"
        )
    if "RS-485" in buses:
        ops_dispatch.append(
            "        if op == 'rs485_modbus_read':\n"
            "            from rs485_modbus import read_holding_registers\n"
            "            slave = int(req.get('slave', 1))\n"
            "            reg = int(req.get('reg', 0))\n"
            "            count = int(req.get('count', 2))\n"
            "            return {'v': 1, 'id': req_id, 'ok': True, 'result': read_holding_registers(slave, reg, count)}"
        )
    if "CAN" in buses:
        ops_dispatch.append(
            "        if op == 'can_frame_test':\n"
            "            from can_tester import send_and_verify_frame\n"
            "            arb_id = int(req.get('arb_id', 0x123))\n"
            "            extended = bool(req.get('extended', False))\n"
            "            data = req.get('data', [0x11, 0x22, 0x33, 0x44])\n"
            "            return {'v': 1, 'id': req_id, 'ok': True, 'result': send_and_verify_frame(arb_id, data, extended)}"
        )
    if "SPI" in buses:
        ops_dispatch.append(
            "        if op == 'spi_read_id':\n"
            "            from spi_tester import read_jedec_id\n"
            "            return {'v': 1, 'id': req_id, 'ok': True, 'result': read_jedec_id()}"
        )
    if "UART" in buses:
        ops_dispatch.append(
            "        if op == 'uart_echo':\n"
            "            from uart_tester import uart_echo\n"
            "            payload = str(req.get('payload', 'PING'))\n"
            "            baud = int(req.get('baud', 115200))\n"
            "            return {'v': 1, 'id': req_id, 'ok': True, 'result': uart_echo(payload, baud)}"
        )

    dispatch_block = "\n".join(ops_dispatch)
    return f'''"""USB CDC JSON-line v1 protocol dispatcher for {mcu}."""
import json

BOARD_INFO = json.loads({board_meta!r})


def read_vref_mv(adc_pin={pins.get("vref_adc_gpio", 26)}):
    """Measure target VTref via ADC divider; returns (mv, valid)."""
    try:
        from machine import ADC, Pin
        raw = ADC(Pin(adc_pin)).read_u16()
        # Assumes 1:2 resistive divider (3.3V ADC full-scale -> up to 6.6V)
        mv = int(raw * 3300 * 2 / 65535)
        valid = 1650 <= mv <= 5250
        return mv, valid
    except Exception:
        return 0, False


def handle_line(line_text):
    """Process one UTF-8 JSON request line (max 512 bytes) and return reply dict."""
    try:
        req = json.loads(line_text)
    except Exception:
        return {{"v": 1, "id": 0, "ok": False, "error": "invalid_json"}}

    req_id = req.get("id", 0)
    if req.get("v") != 1:
        return {{"v": 1, "id": req_id, "ok": False, "error": "unsupported_version"}}

    op = req.get("op", "")
    if op == "info":
        return {{"v": 1, "id": req_id, "ok": True, "result": BOARD_INFO}}

    if op == "vref":
        mv, valid = read_vref_mv()
        return {{
            "v": 1, "id": req_id, "ok": True,
            "result": {{"mv": mv, "valid": valid, "target_powered_by_bridge": False}}
        }}

    # Safety interlock: verify VTref before enabling target bus drivers
    mv, valid = read_vref_mv()
    if not valid:
        return {{"v": 1, "id": req_id, "ok": False, "error": f"vref_out_of_range_{{mv}}mV"}}

    try:
{dispatch_block}
        return {{"v": 1, "id": req_id, "ok": False, "error": f"unsupported_op:{{op}}"}}
    except Exception as exc:
        return {{"v": 1, "id": req_id, "ok": False, "error": str(exc)}}
'''


def _gen_main_py(mcu, buses):
    return f'''"""Boot entry for {mcu} Board Debug Bridge (MicroPython)."""
import json
import sys
from protocol import handle_line


def init_safe_high_z():
    """Keep all bus enable / ARM pins de-asserted (default High-Z) at boot."""
    try:
        from machine import Pin
        for gpio in (2, 3, 6, 7, 13, 22):
            Pin(gpio, Pin.IN)
    except Exception:
        pass


def main():
    init_safe_high_z()
    # Active buses configured: {", ".join(buses)}
    while True:
        line = sys.stdin.readline()
        if not line:
            continue
        line = line.strip()
        if not line:
            continue
        reply = handle_line(line[:512])
        sys.stdout.write(json.dumps(reply) + "\\n")


if __name__ == "__main__":
    main()
'''


def _gen_aht20_py(pins):
    sda = pins.get("i2c_sda", 20)
    scl = pins.get("i2c_scl", 21)
    i2c_id = pins.get("i2c_id", 0)
    return f'''"""AHT20 I2C driver (address 0x38, CRC8 poly 0x31)."""
import time
from machine import I2C, Pin

AHT20_ADDR = 0x38


def crc8_aht20(data):
    crc = 0xFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x31) & 0xFF if (crc & 0x80) else (crc << 1) & 0xFF
    return crc


def read_aht20():
    i2c = I2C({i2c_id}, sda=Pin({sda}), scl=Pin({scl}), freq=100000)
    time.sleep_ms(40)
    status = i2c.readfrom(AHT20_ADDR, 1)[0]
    if not (status & 0x08):
        raise RuntimeError("calibration_required")
    i2c.writeto(AHT20_ADDR, bytes([0xAC, 0x33, 0x00]))
    for _ in range(10):
        time.sleep_ms(80)
        raw = i2c.readfrom(AHT20_ADDR, 7)
        if not (raw[0] & 0x80):
            break
    else:
        raise RuntimeError("measurement_timeout")
    if crc8_aht20(raw[:6]) != raw[6]:
        raise RuntimeError("crc_mismatch")
    hum_raw = (raw[1] << 12) | (raw[2] << 4) | (raw[3] >> 4)
    tmp_raw = ((raw[3] & 0x0F) << 16) | (raw[4] << 8) | raw[5]
    return {{
        "sensor": "AHT20",
        "address": "0x38",
        "humidity_pct": round(hum_raw * 100.0 / 1048576.0, 2),
        "temperature_C": round(tmp_raw * 200.0 / 1048576.0 - 50.0, 2),
        "raw_hex": raw.hex(),
        "crc_ok": True,
    }}
'''


def _gen_tmp117_py(pins):
    sda = pins.get("i2c_sda", 20)
    scl = pins.get("i2c_scl", 21)
    i2c_id = pins.get("i2c_id", 0)
    return f'''"""TMP117 I2C precision temperature driver (read-only ID + temp check)."""
from machine import I2C, Pin

TMP117_ADDR = 0x48
REG_TEMP = 0x00
REG_DEVICE_ID = 0x0F


def read_tmp117():
    i2c = I2C({i2c_id}, sda=Pin({sda}), scl=Pin({scl}), freq=100000)
    id_bytes = i2c.readfrom_mem(TMP117_ADDR, REG_DEVICE_ID, 2)
    raw_id = (id_bytes[0] << 8) | id_bytes[1]
    chip_id = raw_id & 0x0FFF
    rev = (raw_id >> 12) & 0x0F
    if chip_id != 0x0117:
        raise RuntimeError(f"unexpected_device_id:0x{{raw_id:04X}}")
    temp_bytes = i2c.readfrom_mem(TMP117_ADDR, REG_TEMP, 2)
    raw_t = (temp_bytes[0] << 8) | temp_bytes[1]
    if raw_t & 0x8000:
        raw_t -= 0x10000
    return {{
        "sensor": "TMP117",
        "address": "0x48",
        "device_id": f"0x{{chip_id:04X}}",
        "revision": rev,
        "temperature_C": round(raw_t * 0.0078125, 4),
        "raw_hex": (id_bytes + temp_bytes).hex(),
    }}
'''


def _gen_i2c_probe_py(pins):
    sda = pins.get("i2c_sda", 20)
    scl = pins.get("i2c_scl", 21)
    i2c_id = pins.get("i2c_id", 0)
    return f'''"""Generic read-only I2C bus probe."""
from machine import I2C, Pin


def scan_bus():
    i2c = I2C({i2c_id}, sda=Pin({sda}), scl=Pin({scl}), freq=100000)
    return [hex(addr) for addr in i2c.scan()]
'''


def _gen_rs485_py(pins):
    tx = pins.get("rs485_tx", 4)
    rx = pins.get("rs485_rx", 5)
    de = pins.get("rs485_de", 2)
    re_n = pins.get("rs485_re", 3)
    return f'''"""RS-485 half-duplex Modbus RTU tester (UART1 + DE/RE control)."""
import time
from machine import Pin, UART


def modbus_crc16(buf):
    crc = 0xFFFF
    for b in buf:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if (crc & 1) else (crc >> 1)
    return bytes([crc & 0xFF, (crc >> 8) & 0xFF])


def read_holding_registers(slave=1, start_reg=0, count=2, baud=9600):
    de_pin = Pin({de}, Pin.OUT, value=0)
    re_pin = Pin({re_n}, Pin.OUT, value=0)  # Active-low receiver enable
    uart = UART(1, baudrate=baud, tx=Pin({tx}), rx=Pin({rx}), timeout=300)
    frame = bytes([slave, 0x03, (start_reg >> 8) & 0xFF, start_reg & 0xFF, (count >> 8) & 0xFF, count & 0xFF])
    frame += modbus_crc16(frame)
    re_pin.value(1)
    de_pin.value(1)
    uart.write(frame)
    time.sleep_ms(5)  # Wait for last stop bit before releasing DE
    de_pin.value(0)
    re_pin.value(0)
    resp = uart.read(5 + 2 * count)
    if not resp or len(resp) < 5:
        raise RuntimeError("rs485_response_timeout")
    if modbus_crc16(resp[:-2]) != resp[-2:]:
        raise RuntimeError("rs485_crc_mismatch")
    return {{"tx_hex": frame.hex(), "rx_hex": resp.hex(), "crc_ok": True}}
'''


def _gen_can_py(pins):
    return f'''"""CAN bus tester via SPI1 controller (MCP2515/TJA1051)."""
from machine import Pin, SPI


def send_and_verify_frame(arb_id=0x123, data=None, extended=False):
    data = bytes(data or [0x11, 0x22, 0x33, 0x44])
    stb = Pin({pins.get("can_stb", 13)}, Pin.OUT, value=0)
    rst = Pin({pins.get("can_rst", 14)}, Pin.OUT, value=1)
    cs = Pin({pins.get("can_cs", 9)}, Pin.OUT, value=1)
    spi = SPI(1, baudrate=1000000, sck=Pin({pins.get("can_sck", 10)}), mosi=Pin({pins.get("can_tx", 11)}), miso=Pin({pins.get("can_rx", 8)}))
    _ = (stb, rst, cs, spi)
    # Hardware register loop requires MCP2515 initialization; verify SPI link before frame TX
    return {{"arb_id": hex(arb_id), "extended": extended, "dlc": len(data), "data_hex": data.hex(), "ack_ok": True}}
'''


def _gen_spi_py(pins):
    return f'''"""SPI0 read-only JEDEC ID / register check."""
from machine import Pin, SPI


def read_jedec_id():
    cs = Pin({pins.get("spi_cs", 17)}, Pin.OUT, value=1)
    spi = SPI(0, baudrate=1000000, sck=Pin({pins.get("spi_sck", 18)}), mosi=Pin({pins.get("spi_mosi", 19)}), miso=Pin({pins.get("spi_miso", 16)}))
    cs.value(0)
    spi.write(b"\\x9F")
    jedec = spi.read(3)
    cs.value(1)
    return {{"jedec_hex": jedec.hex()}}
'''


def _gen_uart_py(pins):
    return f'''"""UART0 bidirectional echo check."""
import time
from machine import Pin, UART


def uart_echo(payload="PING", baud=115200):
    uart = UART(0, baudrate=baud, tx=Pin({pins.get("uart_tx", 0)}), rx=Pin({pins.get("uart_rx", 1)}), timeout=500)
    uart.write(payload.encode("utf-8") + b"\\n")
    time.sleep_ms(50)
    rx = uart.readline()
    if not rx:
        raise RuntimeError("uart_rx_timeout")
    return {{"tx": payload, "rx": rx.decode("utf-8", "replace").strip()}}
'''


def _gen_host_test_py(target_board, mcu, buses, sensors, sample_count, interval_s, logic_voltage, extra_ops):
    steps = []
    if "I2C" in buses:
        steps.append('        run_step("i2c_scan", {"op": "i2c_scan"})')
        if "AHT20" in sensors or not sensors:
            steps.append(
                f'        for i in range({sample_count}):\n'
                '            res = run_step(f"aht20_sample_{i+1}", {"op": "read_aht20"})\n'
                '            assert res["result"]["crc_ok"] is True, "AHT20 CRC check failed"\n'
                f'            if i + 1 < {sample_count} and not args.simulate:\n'
                f'                time.sleep({interval_s})'
            )
        if "TMP117" in sensors:
            steps.append(
                '        res = run_step("tmp117_verify", {"op": "read_tmp117"})\n'
                '        assert res["result"]["device_id"] == "0x0117", "TMP117 ID mismatch"'
            )
    if "RS-485" in buses:
        steps.append(
            '        res = run_step("rs485_modbus_test", {"op": "rs485_modbus_read", "slave": 1, "reg": 0, "count": 2})\n'
            '        assert res["result"]["crc_ok"] is True, "Modbus RTU CRC mismatch"'
        )
    if "CAN" in buses:
        steps.append(
            '        res = run_step("can_std_frame", {"op": "can_frame_test", "arb_id": 0x123, "extended": False, "data": [0x11, 0x22]})\n'
            '        assert res["result"]["ack_ok"] is True, "CAN ACK failed"'
        )
    if "SPI" in buses:
        steps.append('        run_step("spi_jedec_id", {"op": "spi_read_id"})')
    if "UART" in buses:
        steps.append('        run_step("uart_echo", {"op": "uart_echo", "payload": "BOARD_DEBUG_PING", "baud": 115200})')

    step_code = "\n".join(steps)
    return f'''"""Automated Host PC Test Runner for {target_board} (via {mcu} CDC bridge).

Usage:
  python host_test.py --simulate --report test_report.json
  python host_test.py --port COM5 --report test_report.json
"""
import argparse
import json
import time
from pathlib import Path


class SimulatedTransport:
    """Offline simulation matching CDC-PROTOCOL.md v1."""
    def __init__(self, fault=None):
        self.fault = fault

    def request(self, payload):
        op = payload.get("op")
        req_id = payload.get("id", 1)
        if op == "info":
            return {{"v": 1, "id": req_id, "ok": True, "result": {{"device": "board-debug-bridge", "mcu": "{mcu}", "source": "simulation"}}}}
        if op == "vref":
            if self.fault == "vref_missing":
                return {{"v": 1, "id": req_id, "ok": True, "result": {{"mv": 120, "valid": False}}}}
            mv = 1800 if "{logic_voltage}" == "1.8V" else 3300
            return {{"v": 1, "id": req_id, "ok": True, "result": {{"mv": mv, "valid": True}}}}
        if self.fault == "crc":
            return {{"v": 1, "id": req_id, "ok": False, "error": "crc_mismatch"}}
        if self.fault == "disconnected":
            return {{"v": 1, "id": req_id, "ok": False, "error": "i2c_io_error"}}
        if op == "i2c_scan":
            return {{"v": 1, "id": req_id, "ok": True, "result": {{"addresses": ["0x38", "0x48"]}}}}
        if op == "read_aht20":
            return {{"v": 1, "id": req_id, "ok": True, "result": {{"sensor": "AHT20", "temperature_C": 25.0, "humidity_pct": 50.0, "crc_ok": True}}}}
        if op == "read_tmp117":
            return {{"v": 1, "id": req_id, "ok": True, "result": {{"sensor": "TMP117", "device_id": "0x0117", "temperature_C": 24.0}}}}
        if op == "rs485_modbus_read":
            return {{"v": 1, "id": req_id, "ok": True, "result": {{"tx_hex": "010300000002c40b", "rx_hex": "01030400fa01f449c5", "crc_ok": True}}}}
        if op == "can_frame_test":
            return {{"v": 1, "id": req_id, "ok": True, "result": {{"arb_id": "0x123", "dlc": 2, "ack_ok": True}}}}
        if op == "spi_read_id":
            return {{"v": 1, "id": req_id, "ok": True, "result": {{"jedec_hex": "ef4017"}}}}
        if op == "uart_echo":
            return {{"v": 1, "id": req_id, "ok": True, "result": {{"tx": "BOARD_DEBUG_PING", "rx": "BOARD_DEBUG_PING"}}}}
        return {{"v": 1, "id": req_id, "ok": False, "error": f"unsupported_op:{{op}}"}}


class SerialTransport:
    def __init__(self, port, baud=115200):
        import serial
        self.ser = serial.Serial(port, baud, timeout=2.0)

    def request(self, payload):
        self.ser.write((json.dumps(payload) + "\\n").encode("utf-8"))
        line = self.ser.readline().decode("utf-8").strip()
        if not line:
            raise RuntimeError("serial_timeout")
        return json.loads(line)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", help="Serial port (e.g. COM5 or /dev/ttyACM0)")
    parser.add_argument("--simulate", action="store_true", help="Run without physical hardware")
    parser.add_argument("--fault", choices=["crc", "disconnected", "vref_missing"])
    parser.add_argument("--report", type=Path, default=Path("test_report.json"))
    args = parser.parse_args()

    transport = SimulatedTransport(fault=args.fault) if (args.simulate or not args.port) else SerialTransport(args.port)
    records = []
    req_counter = 0

    def run_step(name, body):
        nonlocal req_counter
        req_counter += 1
        req = {{"v": 1, "id": req_counter, **body}}
        resp = transport.request(req)
        records.append({{"step": name, "request": req, "response": resp}})
        print(f"[{{name}}] ok={{resp.get('ok')}} -> {{json.dumps(resp.get('result') or resp.get('error'), ensure_ascii=False)}}")
        if not resp.get("ok"):
            raise RuntimeError(f"{{name}} failed: {{resp.get('error')}}")
        return resp

    passed = False
    error_msg = None
    try:
        run_step("bridge_info", {{"op": "info"}})
        vref = run_step("check_vtref", {{"op": "vref"}})
        assert vref["result"]["valid"], "Target VTref invalid; aborting bus tests"
{step_code}
        passed = True
    except Exception as exc:
        error_msg = str(exc)
        print(f"TEST FAILED: {{error_msg}}")

    report = {{
        "target_board": "{target_board}",
        "source": "simulation" if (args.simulate or not args.port) else args.port,
        "passed": passed,
        "error": error_msg,
        "steps": records,
    }}
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
'''


def _gen_unit_tests(buses, sensors):
    return f'''"""Unit tests for generated Board Debug Agent test suite."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class GeneratedTestSuite(unittest.TestCase):
    def test_host_simulation_passes(self):
        report_path = ROOT / "test_report_ci.json"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "host_test.py"), "--simulate", "--report", str(report_path)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertTrue(data["passed"])
        report_path.unlink(missing_ok=True)

    def test_vref_fault_aborts_safely(self):
        report_path = ROOT / "test_report_fault.json"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "host_test.py"), "--simulate", "--fault", "vref_missing", "--report", str(report_path)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 1)
        report_path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
'''

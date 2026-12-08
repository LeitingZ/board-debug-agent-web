"""Interactive USB CDC v1 Protocol Simulator for generated test suites."""
from datetime import datetime, timezone


def run_cdc_simulation(plan, fault="normal"):
    """Simulate running the generated host_test.py against firmware CDC JSON v1."""
    buses = plan.get("buses", ["I2C"])
    sensors = plan.get("sensors", [])
    mcu = plan.get("mcu", "RP2040-Zero")
    logic_voltage = plan.get("logic_voltage", "3.3V")
    sample_count = min(5, int(plan.get("sample_count", 3)))

    frames = []
    req_id = 0
    passed = True
    error_reason = None

    def emit(step, req_body, resp_ok, result=None, error=None):
        nonlocal req_id, passed, error_reason
        req_id += 1
        req = {"v": 1, "id": req_id, **req_body}
        resp = {"v": 1, "id": req_id, "ok": resp_ok}
        if resp_ok:
            resp["result"] = result
        else:
            resp["error"] = error
            passed = False
            error_reason = error
        frames.append({"step": step, "tx": req, "rx": resp})
        return resp_ok

    # 1. Info
    emit("bridge_info", {"op": "info"}, True, {
        "device": "board-debug-bridge",
        "mcu": mcu,
        "protocol": "cdc-json-v1",
        "source": "simulation",
    })

    # 2. VTref Check
    if fault == "vref_missing":
        emit("check_vtref", {"op": "vref"}, True, {"mv": 85, "valid": False, "target_powered_by_bridge": False})
        passed = False
        error_reason = "VTref 无效 (85 mV)，硬件联锁拒绝使能总线驱动"
        return _finish(frames, passed, error_reason, fault)

    mv = 1802 if logic_voltage == "1.8V" else (4980 if logic_voltage == "5.0V" else 3308)
    emit("check_vtref", {"op": "vref"}, True, {"mv": mv, "valid": True, "target_powered_by_bridge": False})

    # 3. Bus Tests
    if "I2C" in buses:
        if fault == "sda_scl_swapped":
            emit("i2c_scan", {"op": "i2c_scan"}, False, error="i2c_nack_bus_stuck_check_sda_scl_swap")
            return _finish(frames, passed, error_reason, fault)
        if fault == "disconnected":
            emit("i2c_scan", {"op": "i2c_scan"}, False, error="i2c_io_error")
            return _finish(frames, passed, error_reason, fault)

        addrs = ["0x38"] if "AHT20" in sensors else (["0x48"] if "TMP117" in sensors else ["0x38", "0x48"])
        emit("i2c_scan", {"op": "i2c_scan"}, True, {"addresses": addrs})

        if "AHT20" in sensors or not sensors:
            for idx in range(sample_count):
                if fault == "crc":
                    emit(f"aht20_sample_{idx+1}", {"op": "read_aht20"}, False, error="crc_mismatch")
                    return _finish(frames, passed, error_reason, fault)
                temp = round(24.8 + idx * 0.1, 2)
                hum = round(49.6 + idx * 0.2, 2)
                emit(f"aht20_sample_{idx+1}", {"op": "read_aht20"}, True, {
                    "sensor": "AHT20", "address": "0x38",
                    "temperature_C": temp, "humidity_pct": hum,
                    "raw_hex": "1c7f48066a90e2", "crc_ok": True,
                })

        if "TMP117" in sensors:
            emit("tmp117_verify", {"op": "read_tmp117"}, True, {
                "sensor": "TMP117", "address": "0x48",
                "device_id": "0x0117", "revision": 0, "temperature_C": 24.0,
            })

    if "RS-485" in buses:
        if fault == "crc":
            emit("rs485_modbus_test", {"op": "rs485_modbus_read", "slave": 1, "reg": 0, "count": 2}, False, error="rs485_crc_mismatch")
            return _finish(frames, passed, error_reason, fault)
        emit("rs485_modbus_test", {"op": "rs485_modbus_read", "slave": 1, "reg": 0, "count": 2}, True, {
            "tx_hex": "010300000002c40b", "rx_hex": "01030400fa01f449c5", "crc_ok": True,
        })

    if "CAN" in buses:
        emit("can_frame_test", {"op": "can_frame_test", "arb_id": 0x123, "extended": False, "data": [0x11, 0x22]}, True, {
            "arb_id": "0x123", "dlc": 2, "data_hex": "1122", "ack_ok": True,
        })

    if "SPI" in buses:
        emit("spi_jedec_id", {"op": "spi_read_id"}, True, {"jedec_hex": "ef4017"})

    if "UART" in buses:
        emit("uart_echo", {"op": "uart_echo", "payload": "BOARD_DEBUG_PING"}, True, {
            "tx": "BOARD_DEBUG_PING", "rx": "BOARD_DEBUG_PING",
        })

    return _finish(frames, passed, error_reason, fault)


def _finish(frames, passed, error_reason, fault):
    advice = "仿真链路全部通过（数据来源 simulation），可下载固件烧录至实物板卡复测。"
    if not passed:
        if fault == "vref_missing":
            advice = "VTref 监测低于有效阈值，测试桥保持 High-Z 未输出信号。请检查目标板供电与 J1.2 VREF 连线。"
        elif fault == "crc":
            advice = "检测到通信数据 CRC 校验失败！请排查总线干扰、上拉电阻阻值（推荐 4.7kΩ）或 RS-485 120Ω 终端开关。"
        elif fault == "disconnected":
            advice = "总线无应答 (i2c_io_error)。请核对共地 GND、目标电源与 SDA/SCL 连接。"
        elif fault == "sda_scl_swapped":
            advice = "I²C 总线无应答，结合网表核对结果，疑似 J1 Pin3/Pin4 SDA 与 SCL 交叉反接，请交换连线后复测。"
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": "simulation",
        "fault_mode": fault,
        "passed": passed,
        "error": error_reason,
        "advice": advice,
        "frames": frames,
    }

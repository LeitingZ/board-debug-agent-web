"""AI Agent Co-Design Engine for Board Debug Agent Web Workbench.

Orchestrates 4 Agent stages:
1. EDA / PCB Inspection & Connector Diagnostics
2. Hardware-Software Co-Design Planning (Offline Engineering Agent or Live LLM API)
3. Software Test Program Synthesis (Firmware + Host Test Runner)
4. Hardware PCB Design Synthesis (KiCad PCB/Sch, JLCEDA JSON, BOM, Preview)
"""
import json
import re
import urllib.error
import urllib.request

from pcb_generator import generate_pcb_bundle
from software_generator import generate_software_bundle


DEFAULT_RP2040_GPIO = {
    "i2c_id": 0,
    "i2c_sda": 20,
    "i2c_scl": 21,
    "i2c_arm": 22,
    "vref_adc_gpio": 26,
    "uart_tx": 0,
    "uart_rx": 1,
    "uart_arm": 6,
    "spi_miso": 16,
    "spi_cs": 17,
    "spi_sck": 18,
    "spi_mosi": 19,
    "spi_arm": 7,
    "rs485_tx": 4,
    "rs485_rx": 5,
    "rs485_de": 2,
    "rs485_re": 3,
    "can_rx": 8,
    "can_cs": 9,
    "can_sck": 10,
    "can_tx": 11,
    "can_irq": 12,
    "can_stb": 13,
    "can_rst": 14,
}


def _infer_requirements(prompt_text, parsed_pcb, options):
    """Extract buses, sensors, voltage, sampling plan, and connector issues."""
    text = (prompt_text or "").lower()
    buses = set()
    sensors = []

    if any(k in text for k in ("i2c", "i²c", "aht20", "tmp117", "温湿度", "温度", "湿度", "eeprom", "oled", "传感器")):
        buses.add("I2C")
    if any(k in text for k in ("485", "rs485", "rs-485", "modbus")):
        buses.add("RS-485")
    if any(k in text for k in ("can", "canbus", "can总线", "扩展帧", "标准帧")):
        buses.add("CAN")
    if any(k in text for k in ("spi", "flash", "w25q", "jedec")):
        buses.add("SPI")
    if any(k in text for k in ("uart", "串口", "ttl", "rs232")):
        buses.add("UART")

    if "aht20" in text or ("温湿度" in text and "tmp117" not in text):
        sensors.append("AHT20")
    if "tmp117" in text:
        sensors.append("TMP117")

    # Merge buses & sensors discovered from uploaded PCB
    if parsed_pcb:
        for b in parsed_pcb.get("detected_buses", []):
            buses.add(b)
        for comp in parsed_pcb.get("components", []):
            val = (comp.get("value", "") + " " + comp.get("footprint", "")).upper()
            if "AHT20" in val and "AHT20" not in sensors:
                sensors.append("AHT20")
            if "TMP117" in val and "TMP117" not in sensors:
                sensors.append("TMP117")

    if not buses:
        buses.add("I2C")

    # Extract sample count & interval
    sample_count = int(options.get("sample_count", 5))
    interval_s = float(options.get("interval_s", 1.0))
    m_cnt = re.search(r"(\d+)\s*次", prompt_text or "")
    m_int = re.search(r"每(?:隔)?\s*([0-9.]+)\s*秒", prompt_text or "")
    if m_cnt:
        sample_count = max(1, min(100, int(m_cnt.group(1))))
    if m_int:
        interval_s = max(0.5, min(60.0, float(m_int.group(1))))

    logic_voltage = options.get("logic_voltage") or "3.3V"
    if "1.8v" in text or "1v8" in text:
        logic_voltage = "1.8V"
    elif "5v" in text:
        logic_voltage = "5.0V"

    sda_scl_swapped = False
    selected_conn = options.get("connector") or ""
    if parsed_pcb:
        for diag in parsed_pcb.get("diagnostics", []):
            if diag.get("code") == "SDA_SCL_SWAPPED":
                if not selected_conn or diag.get("connector") == selected_conn:
                    sda_scl_swapped = True

    mcu = options.get("mcu") or "RP2040-Zero"
    target_board_name = "Target_DUT"
    if parsed_pcb and parsed_pcb.get("board", {}).get("name"):
        target_board_name = parsed_pcb["board"]["name"]

    return {
        "mcu": mcu,
        "target_board_name": target_board_name,
        "buses": sorted(buses),
        "sensors": sensors,
        "sample_count": sample_count,
        "interval_s": interval_s,
        "logic_voltage": logic_voltage,
        "sda_scl_swapped": sda_scl_swapped,
        "gpio_map": DEFAULT_RP2040_GPIO,
        "selected_connector": selected_conn,
    }


def _call_live_llm(llm_cfg, prompt_text, parsed_pcb, base_plan):
    """Optionally enrich plan using a user-configured OpenAI-compatible LLM endpoint."""
    base_url = (llm_cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    api_key = (llm_cfg.get("api_key") or "").strip()
    model = (llm_cfg.get("model") or "").strip()
    if not api_key or not model:
        raise ValueError("在线大模型模式需要填写模型 ID 和 API Key。")

    pcb_summary = {
        "filename": parsed_pcb.get("filename") if parsed_pcb else None,
        "detected_buses": parsed_pcb.get("detected_buses") if parsed_pcb else [],
        "connectors": parsed_pcb.get("connectors") if parsed_pcb else {},
        "diagnostics": parsed_pcb.get("diagnostics") if parsed_pcb else [],
    }
    sys_msg = (
        "你是面向嘉立创 EDA 工程与实物通信测试的板卡调试助手 AI Agent（LeitingZ/board-debug-agent）。"
        "请根据用户的测试需求与上传的 PCB 网表/工程信息，输出严格的 JSON 对象，包含："
        "summary（中文工程方案概述，100字以内）、"
        "buses（数组，从 I2C, UART, SPI, RS-485, CAN 中选择）、"
        "sensors（数组，如 AHT20, TMP117）、"
        "test_checklist（数组，每项为中文验收点）、"
        "safety_warnings（数组，每项为电气安全或线序风险提示）。"
        "只输出合法 JSON，不要包含 Markdown 代码块。"
    )
    user_msg = json.dumps({
        "user_requirements": prompt_text,
        "pcb_context": pcb_summary,
        "initial_analysis": {"buses": base_plan["buses"], "sensors": base_plan["sensors"], "logic_voltage": base_plan["logic_voltage"]},
    }, ensure_ascii=False)

    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps({
            "model": model,
            "messages": [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}],
            "temperature": 0.2,
        }).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.load(resp)
        raw = data["choices"][0]["message"]["content"].strip()
        # Strip accidental markdown fences if model emits them
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S)
        return json.loads(raw)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"大模型 API 返回 HTTP {exc.code}") from None
    except Exception as exc:
        raise RuntimeError(f"大模型 API 调用或解析失败: {exc}") from None


def _build_wiring_table(plan, parsed_pcb):
    """Build explicit pin-to-pin wiring table between target PCB and generated test bridge."""
    rows = []
    buses = plan["buses"]
    if parsed_pcb and parsed_pcb.get("connectors"):
        for conn_ref, conn in parsed_pcb["connectors"].items():
            for p in conn.get("pins", []):
                sig = p.get("signal")
                bridge_target = "未分配 / 请核对"
                gpio = "—"
                status = "review"
                if sig == "GND":
                    bridge_target, gpio, status = "J1.1 (GND)", "GND 共地", "ok"
                elif sig == "VTref":
                    bridge_target, gpio, status = "J1.2 (VTref)", "GP26 (ADC0 分压)", "ok"
                elif sig == "SDA":
                    bridge_target = "J1.3 (SDA)"
                    gpio = "GP20 (I2C0_SDA)"
                    status = "warn" if plan["sda_scl_swapped"] and p["pin"] == "4" else "ok"
                elif sig == "SCL":
                    bridge_target = "J1.4 (SCL)"
                    gpio = "GP21 (I2C0_SCL)"
                    status = "warn" if plan["sda_scl_swapped"] and p["pin"] == "3" else "ok"
                elif sig == "RS485_A":
                    bridge_target, gpio, status = "J4.1 (A)", "MAX3485 Pin6", "ok"
                elif sig == "RS485_B":
                    bridge_target, gpio, status = "J4.2 (B)", "MAX3485 Pin7", "ok"
                elif sig == "CANH":
                    bridge_target, gpio, status = "J5.1 (CANH)", "TJA1051 Pin7", "ok"
                elif sig == "CANL":
                    bridge_target, gpio, status = "J5.2 (CANL)", "TJA1051 Pin6", "ok"
                elif sig in ("TX", "RX"):
                    bridge_target, gpio, status = f"J2 ({sig})", "GP0/GP1 (UART0)", "ok"
                elif sig in ("SCK", "MOSI", "MISO", "CS"):
                    bridge_target, gpio, status = f"J3 ({sig})", "GP16-GP19 (SPI0)", "ok"
                rows.append({
                    "target_pin": f"{conn_ref}.{p['pin']}",
                    "target_net": p["net"] or "NC",
                    "signal": sig or "未知网络",
                    "bridge_terminal": bridge_target,
                    "mcu_gpio": gpio,
                    "status": status,
                })
    if not rows:
        # Synthesize reference wiring rows from requested buses
        if "I2C" in buses:
            rows.extend([
                {"target_pin": "DUT_J1.1", "target_net": "GND", "signal": "GND", "bridge_terminal": "J1.1 (GND)", "mcu_gpio": "GND 共地", "status": "ok"},
                {"target_pin": "DUT_J1.2", "target_net": plan["logic_voltage"], "signal": "VTref", "bridge_terminal": "J1.2 (VTref)", "mcu_gpio": "GP26 (ADC0)", "status": "ok"},
                {"target_pin": "DUT_J1.3", "target_net": "I2C_SDA", "signal": "SDA", "bridge_terminal": "J1.3 (SDA)", "mcu_gpio": "GP20 (I2C0_SDA)", "status": "ok"},
                {"target_pin": "DUT_J1.4", "target_net": "I2C_SCL", "signal": "SCL", "bridge_terminal": "J1.4 (SCL)", "mcu_gpio": "GP21 (I2C0_SCL)", "status": "ok"},
            ])
        if "RS-485" in buses:
            rows.extend([
                {"target_pin": "DUT_J4.1", "target_net": "RS485_A", "signal": "RS485_A", "bridge_terminal": "J4.1 (A)", "mcu_gpio": "MAX3485 -> GP4/5", "status": "ok"},
                {"target_pin": "DUT_J4.2", "target_net": "RS485_B", "signal": "RS485_B", "bridge_terminal": "J4.2 (B)", "mcu_gpio": "MAX3485 (120R SW1)", "status": "ok"},
            ])
        if "CAN" in buses:
            rows.extend([
                {"target_pin": "DUT_J5.1", "target_net": "CANH", "signal": "CANH", "bridge_terminal": "J5.1 (CANH)", "mcu_gpio": "TJA1051 -> SPI1", "status": "ok"},
                {"target_pin": "DUT_J5.2", "target_net": "CANL", "signal": "CANL", "bridge_terminal": "J5.2 (CANL)", "mcu_gpio": "TJA1051 (120R SW2)", "status": "ok"},
            ])
    return rows


def run_codesign_agent(prompt_text, parsed_pcb=None, options=None, llm_cfg=None):
    """Execute the 4-stage AI Agent pipeline and return complete software + hardware outputs."""
    options = options or {}
    llm_cfg = llm_cfg or {}
    mode = llm_cfg.get("mode", "offline")

    plan = _infer_requirements(prompt_text, parsed_pcb, options)
    trace = []

    # Stage 1: EDA Inspection
    pcb_diag = parsed_pcb.get("diagnostics", []) if parsed_pcb else []
    trace.append({
        "step": 1,
        "name": "EDA / PCB 工程解析",
        "tool": "eda_parser.inspect_board",
        "status": "done",
        "detail": (
            f"已解析 {parsed_pcb['filename']} ({parsed_pcb['format']}), 器件 {parsed_pcb['component_count']} 个, "
            f"识别总线 {', '.join(parsed_pcb['detected_buses'])}, 发现 {len(pcb_diag)} 条工程核对项。"
            if parsed_pcb else
            "未上传外部 PCB 文件，将基于需求自动推导标准测试夹具接口与引脚映射。"
        ),
    })

    # Stage 2: Co-Design Planning (Offline or Live LLM)
    llm_enrichment = None
    if mode == "live":
        llm_enrichment = _call_live_llm(llm_cfg, prompt_text, parsed_pcb, plan)
        for b in llm_enrichment.get("buses", []):
            if b in ("I2C", "UART", "SPI", "RS-485", "CAN") and b not in plan["buses"]:
                plan["buses"].append(b)
        for s in llm_enrichment.get("sensors", []):
            if s.upper() in ("AHT20", "TMP117") and s.upper() not in plan["sensors"]:
                plan["sensors"].append(s.upper())
        plan["buses"] = sorted(set(plan["buses"]))

    # The purchased bare development board uses GP4/GP5 and has no VTref ADC circuit.
    if plan["buses"] == ["I2C"] and plan["sensors"] == ["AHT20"] and plan["logic_voltage"] == "3.3V":
        plan["hardware_profile"] = "aht20_bench"
        plan["gpio_map"] = dict(plan["gpio_map"], i2c_sda=4, i2c_scl=5)
    else:
        plan["hardware_profile"] = "custom_fixture_draft"

    trace.append({
        "step": 2,
        "name": "AI Agent 软硬件协同规划",
        "tool": "llm_planner.chat_completions" if mode == "live" else "engineering_planner.derive_spec",
        "status": "done",
        "detail": (
            f"主控: {plan['mcu']} · 目标电平: {plan['logic_voltage']} · 总线: {', '.join(plan['buses'])}"
            + (f" · 器件: {', '.join(plan['sensors'])}" if plan["sensors"] else "")
            + (" · ⚠️ 已检测 SDA/SCL 交叉需适配" if plan["sda_scl_swapped"] else "")
        ),
    })

    # Stage 3: Software Test Program Synthesis
    sw_files = generate_software_bundle(plan)
    trace.append({
        "step": 3,
        "name": "软件测试程序生成",
        "tool": "software_generator.synthesize",
        "status": "done",
        "detail": f"生成 {len(sw_files)} 个软件文件（MicroPython USB CDC 固件 + host_test.py 自动化测试脚本 + 单元测试）。",
    })

    # Stage 4: Hardware PCB Design Synthesis
    hw_bundle = generate_pcb_bundle(plan)
    trace.append({
        "step": 4,
        "name": "硬件测试板 PCB 设计生成",
        "tool": "pcb_generator.synthesize",
        "status": "done",
        "detail": (
            f"生成 {hw_bundle['preview']['board']['width_mm']}×{hw_bundle['preview']['board']['height_mm']} mm 双层测试夹具 PCB "
            f"({len(hw_bundle['preview']['components'])} 颗器件, KiCad + 嘉立创 EDA JSON + BOM)。"
        ),
    })

    wiring_table = _build_wiring_table(plan, parsed_pcb)
    if plan["hardware_profile"] == "aht20_bench":
        for row in wiring_table:
            if row["signal"] == "SDA":
                row.update(bridge_terminal="RP2040 GP4", mcu_gpio="GP4 (I2C0_SDA)")
            elif row["signal"] == "SCL":
                row.update(bridge_terminal="RP2040 GP5", mcu_gpio="GP5 (I2C0_SCL)")
            elif row["signal"] == "VTref":
                row.update(bridge_terminal="RP2040 3V3 → VDD", mcu_gpio="板载供电，电压未测量")


    safety_warnings = [d["message"] for d in pcb_diag if d.get("level") in ("warning", "error")]
    if llm_enrichment and llm_enrichment.get("safety_warnings"):
        safety_warnings.extend(llm_enrichment["safety_warnings"])
    if not safety_warnings:
        safety_warnings.append("已默认启用上电 High-Z 高阻保护与 VTref ADC 窗口监测，未识别总线前禁止自动写入。")

    summary_text = (
        llm_enrichment.get("summary")
        if llm_enrichment and llm_enrichment.get("summary")
        else f"已为 {plan['target_board_name']} 生成基于 {plan['mcu']} 的软硬件协同测试方案：软件侧输出 USB CDC JSON v1 固件与自动化验收脚本；硬件侧生成包含 {', '.join(plan['buses'])} 接口防护、电平监测与立创商城 BOM 的双层测试板 PCB。"
    )

    test_checklist = (
        llm_enrichment.get("test_checklist")
        if llm_enrichment and llm_enrichment.get("test_checklist")
        else _default_checklist(plan)
    )

    return {
        "mode": mode,
        "summary": summary_text,
        "plan": plan,
        "trace": trace,
        "wiring_table": wiring_table,
        "safety_warnings": safety_warnings,
        "test_checklist": test_checklist,
        "software": {
            "files": sw_files,
        },
        "hardware": hw_bundle,
    }


def _default_checklist(plan):
    checks = [
        "空载 USB-C 枚举成功，读取 info 返回协议 cdc-json-v1 且默认 High-Z",
        f"VTref ADC 自检落入 {plan['logic_voltage']} 合理窗口，掉电或缺失时拒绝驱动总线",
    ]
    if "I2C" in plan["buses"]:
        checks.append("I²C 100 kHz 扫描应答正常；AHT20 CRC8 / TMP117 ID(0x0117) 校验通过")
    if "RS-485" in plan["buses"]:
        checks.append("RS-485 Modbus RTU 0x03 请求应答 CRC-16 校验通过，DE/RE 释放时序干净")
    if "CAN" in plan["buses"]:
        checks.append("CAN 节点同波特率监听并完成标准/扩展帧 ACK 收发验证")
    if "SPI" in plan["buses"]:
        checks.append("SPI0 只读 JEDEC ID (0x9F) 与片选 CS 时序验证通过")
    if "UART" in plan["buses"]:
        checks.append("UART0 双向回环字节与波特率一致性验证通过")
    return checks

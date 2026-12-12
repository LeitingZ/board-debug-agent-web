"""Generate Hardware Test Fixture PCB Design files (KiCad PCB, KiCad Sch, JLCEDA JSON, BOM, Design Doc).

Follows LeitingZ/board-debug-agent HARDWARE-DESIGN.md GPIO assignments,
connector pinouts, and safety interlock architecture.
"""
import csv
import io
import json
import uuid


NS = uuid.UUID("864ec8dc-35ec-4737-8fd3-002e2acbc9ad")


def _uid(name):
    return str(uuid.uuid5(NS, name))


# LCSC / JLCEDA reference parts catalog
LCSC_CATALOG = {
    "RP2040-Zero": ("C2040", "Waveshare RP2040-Zero / RP2040 Stamp"),
    "ESP32-S3": ("C2913202", "ESP32-S3-WROOM-1-N8R2"),
    "STM32F103C8T6": ("C8734", "STM32F103C8T6 LQFP-48"),
    "4.7k": ("C23162", "0603 4.7kΩ ±1% 1/10W"),
    "10k": ("C25804", "0603 10kΩ ±1% 1/10W"),
    "1k": ("C21190", "0603 1kΩ ±1% 1/10W"),
    "120R": ("C22790", "0603 120Ω ±1% 1/4W"),
    "100nF": ("C14663", "0603 100nF 50V X7R"),
    "TXS0104E": ("C113358", "TI TXS0104EPWR TSSOP-14 Level Shifter"),
    "MAX3485ESA+": ("C8301", "RS-485 Half-Duplex 3.3V Transceiver SOIC-8"),
    "SM712": ("C115080", "RS-485 Asymmetric TVS Diode SOT-23"),
    "TJA1051T/3": ("C106278", "NXP High-Speed CAN Transceiver SOIC-8"),
    "MCP2515": ("C55537", "SPI CAN Controller SOIC-18"),
    "PESD2CAN": ("C155551", "CAN Bus ESD Protection SOT-23"),
    "J1_I2C": ("C494695", "4P 3.50mm Pluggable Terminal / 2.54mm PinHeader"),
    "J2_UART": ("C494696", "4P 3.81mm Pluggable Terminal"),
    "J3_SPI": ("C494698", "6P 3.50mm Pluggable Terminal"),
    "J4_RS485": ("C494694", "3P 3.81mm Pluggable Terminal"),
    "J5_CAN": ("C494700", "3P 5.08mm Pluggable Terminal"),
    "SW_2P": ("C127227", "2-Pin DIP Termination Switch"),
    "LED_GREEN": ("C72043", "0603 Emerald Green Status LED"),
}


def generate_pcb_bundle(plan):
    """Synthesize complete hardware PCB design artifacts and 2D preview geometry."""
    mcu = plan.get("mcu", "RP2040-Zero")
    buses = plan.get("buses", ["I2C"])
    pins = plan.get("gpio_map", {})
    swap_warning = plan.get("sda_scl_swapped", False)
    target_name = plan.get("target_board_name", "Target_DUT")
    logic_voltage = plan.get("logic_voltage", "3.3V")

    board_w = 84.0 if ("RS-485" in buses or "CAN" in buses) else 64.0
    board_h = 62.0 if len(buses) >= 3 else 46.0

    components = []
    tracks = []
    vias = []

    # 1. Place Main Bridge MCU (U1) in center-left
    mcu_x, mcu_y = 20.0, board_h / 2.0
    mcu_pins = _build_mcu_pads(mcu_x, mcu_y, pins, buses)
    components.append({
        "ref": "U1",
        "value": mcu,
        "footprint": "BoardDebug:RP2040_Zero_Module" if "RP2040" in mcu else f"BoardDebug:{mcu}_Module",
        "x": mcu_x,
        "y": mcu_y,
        "w": 18.0,
        "h": 25.0,
        "rotation": 0,
        "layer": "F.Cu",
        "lcsc": LCSC_CATALOG.get(mcu, ("C2040", mcu))[0],
        "desc": f"USB-C 主控调试桥 ({logic_voltage} / High-Z 默认保护)",
        "pins": mcu_pins,
    })

    # Decoupling & Status LED (left of MCU, well spaced)
    components.append(_make_2pin("C1", "100nF", "Capacitor_SMD:C_0603_1608Metric", 6.0, mcu_y - 9.0, "3V3", "GND", "F.Cu", "C14663", "MCU 电源去耦"))
    components.append(_make_2pin("R_LED", "1k", "Resistor_SMD:R_0603_1608Metric", 6.0, mcu_y + 1.0, "3V3", "LED_A", "F.Cu", "C21190", "状态灯限流"))
    components.append(_make_2pin("D_PWR", "LED_GREEN", "LED_SMD:LED_0603_1608Metric", 6.0, mcu_y + 8.0, "LED_A", "GND", "F.Cu", "C72043", "桥接板供电指示"))

    # VTref Voltage Sense Divider (above MCU, clear of pins)
    components.append(_make_2pin("R_VD1", "10k", "Resistor_SMD:R_0603_1608Metric", mcu_x - 3.5, 6.5, "VTREF_J1", "ADC_VTREF", "F.Cu", "C25804", "VTref 分压上臂"))
    components.append(_make_2pin("R_VD2", "10k", "Resistor_SMD:R_0603_1608Metric", mcu_x + 4.5, 6.5, "ADC_VTREF", "GND", "F.Cu", "C25804", "VTref 分压下臂"))

    # 2. Place Interface Blocks & Connectors along right edge (x = board_w - 7.0) with dynamic non-overlapping Y slots
    conn_x = board_w - 7.0
    slot_y = 9.0

    if "I2C" in buses:
        j1_pins = [
            ("1", "GND"),
            ("2", "VTREF_J1"),
            ("3", "I2C0_SCL" if swap_warning else "I2C0_SDA"),
            ("4", "I2C0_SDA" if swap_warning else "I2C0_SCL"),
        ]
        components.append(_make_connector("J1", "I2C_TARGET_4P", "Connector_Phoenix:MC_1.5_4-G-3.50", conn_x, slot_y, j1_pins, "C494695", "I2C 隔离/电平兼容测试端子 (GND·VREF·SDA·SCL)"))
        # Pull-ups + Level shifter
        components.append(_make_2pin("R1", "4.7k", "Resistor_SMD:R_0603_1608Metric", conn_x - 14.0, slot_y - 2.2, "VTREF_J1", "I2C0_SDA", "F.Cu", "C23162", "I2C SDA 上拉"))
        components.append(_make_2pin("R2", "4.7k", "Resistor_SMD:R_0603_1608Metric", conn_x - 14.0, slot_y + 2.2, "VTREF_J1", "I2C0_SCL", "F.Cu", "C23162", "I2C SCL 上拉"))
        components.append(_make_ic("U_LVL1", "TXS0104E", "Package_SO:TSSOP-14_4.4x5mm_P0.65mm", conn_x - 27.0, slot_y, [
            ("1", "3V3"), ("2", "MCU_SDA"), ("3", "MCU_SCL"), ("4", "I2C_ARM"),
            ("7", "GND"), ("12", "I2C0_SCL"), ("13", "I2C0_SDA"), ("14", "VTREF_J1"),
        ], "C113358", "I2C 双向电平转换 + 默认高阻使能"))
        _route_pair(tracks, vias, (mcu_x + 7.6, mcu_y - 11.4), (conn_x - 29.5, slot_y - 1.5), "MCU_SDA", "F.Cu")
        _route_pair(tracks, vias, (mcu_x + 7.6, mcu_y - 8.9), (conn_x - 29.5, slot_y + 1.5), "MCU_SCL", "F.Cu")
        _route_pair(tracks, vias, (conn_x - 24.5, slot_y - 1.5), (conn_x - 13.2, slot_y - 2.2), "I2C0_SDA", "F.Cu")
        _route_pair(tracks, vias, (conn_x - 24.5, slot_y + 1.5), (conn_x - 13.2, slot_y + 2.2), "I2C0_SCL", "B.Cu")
        _route_pair(tracks, vias, (conn_x - 13.2, slot_y - 2.2), (conn_x, slot_y + 1.27), "I2C0_SDA", "F.Cu")
        _route_pair(tracks, vias, (conn_x - 13.2, slot_y + 2.2), (conn_x, slot_y + 3.81), "I2C0_SCL", "B.Cu")
        slot_y += 14.5

    if "UART" in buses:
        components.append(_make_connector("J2", "UART_4P", "Connector_Phoenix:MC_1.5_4-G-3.81", conn_x, slot_y, [
            ("1", "GND"), ("2", "VTREF_J2"), ("3", "UART0_TX"), ("4", "UART0_RX")
        ], "C494696", "UART 测试端子 (GND·VREF·TX·RX)"))
        _route_pair(tracks, vias, (mcu_x + 7.6, mcu_y - 6.3), (conn_x, slot_y + 1.27), "UART0_TX", "F.Cu")
        _route_pair(tracks, vias, (mcu_x + 7.6, mcu_y - 3.8), (conn_x, slot_y + 3.81), "UART0_RX", "B.Cu")
        slot_y += 14.5

    if "SPI" in buses:
        components.append(_make_connector("J3", "SPI_6P", "Connector_Phoenix:MC_1.5_6-G-3.50", conn_x, slot_y + 2.5, [
            ("1", "GND"), ("2", "VTREF_J3"), ("3", "SPI0_SCK"), ("4", "SPI0_MOSI"), ("5", "SPI0_MISO"), ("6", "SPI0_CS")
        ], "C494698", "SPI 测试端子 (GND·VREF·SCK·MOSI·MISO·CS)"))
        _route_pair(tracks, vias, (mcu_x + 7.6, mcu_y - 1.2), (conn_x, slot_y + 2.5), "SPI0_SCK", "F.Cu")
        slot_y += 19.5

    if "RS-485" in buses:
        components.append(_make_connector("J4", "RS485_3P", "Connector_Phoenix:MC_1.5_3-G-3.81", conn_x, slot_y, [
            ("1", "RS485_A"), ("2", "RS485_B"), ("3", "GND")
        ], "C494694", "RS-485 差分端子 (A·B·GND)"))
        components.append(_make_ic("U2", "MAX3485ESA+", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", conn_x - 27.0, slot_y, [
            ("1", "RS485_RX"), ("2", "RS485_RE"), ("3", "RS485_DE"), ("4", "RS485_TX"),
            ("5", "GND"), ("6", "RS485_A"), ("7", "RS485_B"), ("8", "3V3")
        ], "C8301", "RS-485 3.3V 半双工收发器"))
        components.append(_make_2pin("R_485T", "120R", "Resistor_SMD:R_0603_1608Metric", conn_x - 14.0, slot_y - 2.2, "RS485_A", "RS485_B_SW", "F.Cu", "C22790", "RS-485 120Ω 终端电阻"))
        components.append(_make_2pin("SW1", "SW_TERM_485", "Button_Switch_SMD:SW_DIP_SPSTx01", conn_x - 14.0, slot_y + 2.5, "RS485_B_SW", "RS485_B", "F.Cu", "C127227", "RS-485 终端使能开关"))
        components.append(_make_2pin("D1", "SM712", "Package_TO_SOT_SMD:SOT-23", conn_x - 7.5, slot_y - 4.0, "RS485_A", "RS485_B", "F.Cu", "C115080", "RS-485 TVS 防护"))
        _route_pair(tracks, vias, (mcu_x + 7.6, mcu_y + 8.9), (conn_x - 29.5, slot_y - 1.2), "RS485_TX", "F.Cu")
        _route_pair(tracks, vias, (conn_x - 24.5, slot_y - 0.6), (conn_x, slot_y - 2.54), "RS485_A", "F.Cu")
        _route_pair(tracks, vias, (conn_x - 24.5, slot_y + 0.6), (conn_x, slot_y), "RS485_B", "B.Cu")
        slot_y += 13.5

    if "CAN" in buses:
        components.append(_make_connector("J5", "CAN_3P", "Connector_Phoenix:MSTB_2.5_3-G-5.08", conn_x, slot_y, [
            ("1", "CANH"), ("2", "CANL"), ("3", "GND")
        ], "C494700", "CAN 差分端子 (CANH·CANL·GND)"))
        components.append(_make_ic("U3", "TJA1051T/3", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", conn_x - 22.0, slot_y, [
            ("1", "CAN_TXD"), ("2", "GND"), ("3", "3V3"), ("4", "CAN_RXD"),
            ("5", "3V3"), ("6", "CANL"), ("7", "CANH"), ("8", "CAN_STB")
        ], "C106278", "CAN 高速收发器"))
        components.append(_make_ic("U4", "MCP2515", "Package_SO:SOIC-18W_7.5x11.6mm_P1.27mm", conn_x - 35.0, slot_y, [
            ("1", "CAN_TXD"), ("2", "CAN_RXD"), ("9", "GND"), ("12", "CAN_IRQ"),
            ("13", "SPI1_SCK"), ("14", "SPI1_MOSI"), ("15", "SPI1_MISO"), ("16", "SPI1_CS"), ("18", "3V3")
        ], "C55537", "SPI1 CAN 控制器"))
        components.append(_make_2pin("R_CANT", "120R", "Resistor_SMD:R_0603_1608Metric", conn_x - 11.5, slot_y - 2.2, "CANH", "CANL_SW", "F.Cu", "C22790", "CAN 120Ω 终端电阻"))
        components.append(_make_2pin("SW2", "SW_TERM_CAN", "Button_Switch_SMD:SW_DIP_SPSTx01", conn_x - 11.5, slot_y + 2.5, "CANL_SW", "CANL", "F.Cu", "C127227", "CAN 终端使能开关"))
        _route_pair(tracks, vias, (mcu_x + 7.6, mcu_y + 11.4), (conn_x - 37.5, slot_y), "SPI1_CS", "B.Cu")
        _route_pair(tracks, vias, (conn_x - 32.5, slot_y - 1.0), (conn_x - 24.5, slot_y - 1.0), "CAN_TXD", "F.Cu")
        _route_pair(tracks, vias, (conn_x - 19.5, slot_y - 0.6), (conn_x, slot_y - 2.54), "CANH", "F.Cu")
        _route_pair(tracks, vias, (conn_x - 19.5, slot_y + 0.6), (conn_x, slot_y), "CANL", "B.Cu")
        slot_y += 13.5

    # Ensure board_h fits all placed connectors cleanly
    board_h = max(board_h, round(slot_y + 4.0, 1))

    # Ground rail spine across bottom copper
    tracks.append({"net": "GND", "layer": "B.Cu", "width": 0.6, "points": [[8.5, board_h - 4.0], [conn_x, board_h - 4.0]]})
    tracks.append({"net": "GND", "layer": "B.Cu", "width": 0.6, "points": [[mcu_x - 7.5, mcu_y + 8.0], [8.5, board_h - 4.0]]})

    kicad_pcb = _render_kicad_pcb(board_w, board_h, components, tracks, vias, target_name)
    kicad_sch = _render_kicad_sch(components, target_name, mcu)
    jlc_json = _render_jlceda_json(board_w, board_h, components, tracks, target_name)
    bom_csv = _render_bom_csv(components)
    hw_doc = _render_hardware_md(plan, components, swap_warning)

    preview = {
        "board": {"name": f"DebugBridge_{target_name}", "width_mm": board_w, "height_mm": board_h, "layers": 2},
        "components": components,
        "tracks": tracks,
        "vias": vias,
    }

    return {
        "status": "engineering_draft",
        "erc_verified": False,
        "drc_verified": False,
        "bom_verified": False,
        "files": {
            "hardware/test_fixture.kicad_pcb": kicad_pcb,
            "hardware/test_fixture.kicad_sch": kicad_sch,
            "hardware/jlc_eda_pcb.json": jlc_json,
            "hardware/bom.csv": bom_csv,
            "hardware/HARDWARE-DESIGN.md": hw_doc,
        },
        "bom": _bom_rows(components),
        "preview": preview,
    }


def _build_mcu_pads(cx, cy, pins, buses):
    left_nets = ["VBUS_5V", "GND", "3V3", "ADC_VTREF", "I2C_ARM", "UART_ARM", "SPI_ARM", "LED_A", "GND", "GND"]
    right_nets = [
        "MCU_SDA", "MCU_SCL", "UART0_TX", "UART0_RX", "SPI0_SCK", "SPI0_MOSI",
        "SPI0_MISO", "SPI0_CS", "RS485_TX", "SPI1_CS"
    ]
    pads = []
    for idx, net in enumerate(left_nets):
        dy = round(-11.43 + idx * 2.54, 2)
        pads.append({"pin": str(idx + 1), "type": "thru_hole", "shape": "rect" if idx == 0 else "oval", "dx": -7.62, "dy": dy, "x": round(cx - 7.62, 2), "y": round(cy + dy, 2), "w": 1.7, "h": 1.7, "net": net})
    for idx, net in enumerate(right_nets):
        dy = round(-11.43 + idx * 2.54, 2)
        pads.append({"pin": str(idx + 11), "type": "thru_hole", "shape": "oval", "dx": 7.62, "dy": dy, "x": round(cx + 7.62, 2), "y": round(cy + dy, 2), "w": 1.7, "h": 1.7, "net": net})
    return pads


def _make_2pin(ref, value, footprint, x, y, net1, net2, layer, lcsc, desc):
    return {
        "ref": ref, "value": value, "footprint": footprint,
        "x": round(x, 2), "y": round(y, 2), "w": 3.2, "h": 1.6, "rotation": 0, "layer": layer,
        "lcsc": lcsc, "desc": desc,
        "pins": [
            {"pin": "1", "type": "smd", "shape": "roundrect", "dx": -0.8, "dy": 0, "x": round(x - 0.8, 2), "y": round(y, 2), "w": 0.9, "h": 0.95, "net": net1},
            {"pin": "2", "type": "smd", "shape": "roundrect", "dx": 0.8, "dy": 0, "x": round(x + 0.8, 2), "y": round(y, 2), "w": 0.9, "h": 0.95, "net": net2},
        ],
    }


def _make_connector(ref, value, footprint, x, y, pin_defs, lcsc, desc):
    n = len(pin_defs)
    pitch = 2.54
    pads = []
    for idx, (pin, net) in enumerate(pin_defs):
        dy = round((idx - (n - 1) / 2.0) * pitch, 2)
        pads.append({"pin": pin, "type": "thru_hole", "shape": "rect" if idx == 0 else "oval", "dx": 0, "dy": dy, "x": round(x, 2), "y": round(y + dy, 2), "w": 1.75, "h": 1.75, "net": net})
    return {
        "ref": ref, "value": value, "footprint": footprint,
        "x": round(x, 2), "y": round(y, 2), "w": 5.0, "h": round(max(6.0, n * pitch + 2.0), 2), "rotation": 0, "layer": "F.Cu",
        "lcsc": lcsc, "desc": desc, "pins": pads,
    }


def _make_ic(ref, value, footprint, x, y, pin_defs, lcsc, desc):
    half = max(1, (len(pin_defs) + 1) // 2)
    pads = []
    for idx, (pin, net) in enumerate(pin_defs):
        side = -1 if idx < half else 1
        row = idx if side < 0 else idx - half
        dx = side * 2.45
        dy = round((row - (half - 1) / 2.0) * 1.27, 2)
        pads.append({"pin": pin, "type": "smd", "shape": "rect", "dx": dx, "dy": dy, "x": round(x + dx, 2), "y": round(y + dy, 2), "w": 1.35, "h": 0.65, "net": net})
    return {
        "ref": ref, "value": value, "footprint": footprint,
        "x": round(x, 2), "y": round(y, 2), "w": 4.2, "h": round(max(4.5, half * 1.35 + 1.2), 2), "rotation": 0, "layer": "F.Cu",
        "lcsc": lcsc, "desc": desc, "pins": pads,
    }


def _route_pair(tracks, vias, p1, p2, net, layer):
    mid_x = round((p1[0] + p2[0]) / 2.0, 2)
    tracks.append({"net": net, "layer": layer, "width": 0.25, "points": [[round(p1[0], 2), round(p1[1], 2)], [mid_x, round(p1[1], 2)], [mid_x, round(p2[1], 2)], [round(p2[0], 2), round(p2[1], 2)]]})
    if layer == "B.Cu":
        vias.append({"x": mid_x, "y": round(p1[1], 2), "net": net})


def _render_kicad_pcb(board_w, board_h, components, tracks, vias, target_name):
    # Collect unique nets
    net_names = [""]
    for c in components:
        for p in c["pins"]:
            if p["net"] and p["net"] not in net_names:
                net_names.append(p["net"])
    net_ids = {name: idx for idx, name in enumerate(net_names)}

    lines = [
        "(kicad_pcb",
        "  (version 20240108)",
        '  (generator "board-debug-agent-web")',
        '  (generator_version "1.0")',
        "  (general (thickness 1.6))",
        '  (paper "A4")',
        "  (layers",
        '    (0 "F.Cu" signal)',
        '    (31 "B.Cu" signal)',
        '    (36 "B.SilkS" user "B.Silkscreen")',
        '    (37 "F.SilkS" user "F.Silkscreen")',
        '    (44 "Edge.Cuts" user)',
        "  )",
    ]
    for name, idx in net_ids.items():
        lines.append(f'  (net {idx} {json.dumps(name)})')

    ox, oy = 80.0, 60.0
    lines.append(f'  (gr_rect (start {ox} {oy}) (end {ox + board_w} {oy + board_h}) (stroke (width 0.15) (type default)) (fill none) (layer "Edge.Cuts"))')
    lines.append(f'  (gr_text "Board Debug Bridge -> {target_name}" (at {ox + 4} {oy + 2.5} 0) (layer "F.SilkS") (effects (font (size 1.2 1.2) (thickness 0.2))))')

    for c in components:
        cx, cy = ox + c["x"], oy + c["y"]
        lines.append(f'  (footprint {json.dumps(c["footprint"])} (layer "{c["layer"]}") (at {cx:.2f} {cy:.2f} {c["rotation"]})')
        lines.append(f'    (fp_text reference {json.dumps(c["ref"])} (at 0 -2.5) (layer "F.SilkS"))')
        lines.append(f'    (fp_text value {json.dumps(c["value"])} (at 0 2.5) (layer "F.SilkS"))')
        for p in c["pins"]:
            nid = net_ids.get(p["net"], 0)
            drill = " (drill 1.0)" if p["type"] == "thru_hole" else ""
            layers = '"*.Cu" "*.Mask"' if p["type"] == "thru_hole" else '"F.Cu" "F.Paste" "F.Mask"'
            lines.append(
                f'    (pad {json.dumps(p["pin"])} {p["type"]} {p["shape"]} (at {p["dx"]:.2f} {p["dy"]:.2f}) '
                f'(size {p["w"]:.2f} {p["h"]:.2f}){drill} (layers {layers}) (net {nid} {json.dumps(p["net"])}))'
            )
        lines.append("  )")

    for tr in tracks:
        nid = net_ids.get(tr["net"], 0)
        pts = tr["points"]
        for i in range(len(pts) - 1):
            x1, y1 = ox + pts[i][0], oy + pts[i][1]
            x2, y2 = ox + pts[i + 1][0], oy + pts[i + 1][1]
            lines.append(f'  (segment (start {x1:.2f} {y1:.2f}) (end {x2:.2f} {y2:.2f}) (width {tr["width"]}) (layer "{tr["layer"]}") (net {nid}))')

    for v in vias:
        nid = net_ids.get(v["net"], 0)
        lines.append(f'  (via (at {ox + v["x"]:.2f} {oy + v["y"]:.2f}) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net {nid}))')

    lines.append(")")
    return "\n".join(lines) + "\n"


def _render_kicad_sch(components, target_name, mcu):
    root_uid = _uid(f"sch-{target_name}")
    elems = []
    for idx, c in enumerate(components):
        x = 40.0 + (idx % 4) * 55.0
        y = 40.0 + (idx // 4) * 45.0
        elems.append(
            f'  (symbol (lib_id "Device:{c["ref"][0]}") (at {x:.2f} {y:.2f} 0) (unit 1) (in_bom yes) (on_board yes) (dnp no)\n'
            f'    (uuid "{_uid("sym-" + c["ref"])}")\n'
            f'    (property "Reference" {json.dumps(c["ref"])} (at {x:.2f} {y - 3:.2f} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (property "Value" {json.dumps(c["value"])} (at {x:.2f} {y + 3:.2f} 0) (effects (font (size 1.27 1.27))))\n'
            f'    (property "Footprint" {json.dumps(c["footprint"])} (at {x:.2f} {y:.2f} 0) (effects (font (size 1.27 1.27))))\n'
            f'  )'
        )
    return (
        f'(kicad_sch (version 20250114) (generator "board-debug-agent-web") (uuid "{root_uid}") (paper "A4")\n'
        f'  (title_block (title "Board Debug Test Fixture for {target_name} ({mcu})"))\n'
        + "\n".join(elems)
        + '\n  (sheet_instances (path "/" (page "1")))\n)\n'
    )


def _render_jlceda_json(board_w, board_h, components, tracks, target_name):
    doc = {
        "editorVersion": "2.2.28",
        "source": "BoardDebugAgent_JLCEDA_Generator",
        "board": {
            "name": f"DebugBridge_{target_name}",
            "width_mm": board_w,
            "height_mm": board_h,
            "layers": 2,
            "thickness_mm": 1.6,
        },
        "components": [
            {
                "ref": c["ref"],
                "value": c["value"],
                "footprint": c["footprint"],
                "lcsc": c["lcsc"],
                "x": c["x"],
                "y": c["y"],
                "pins": [{"pin": p["pin"], "net": p["net"], "dx": p["dx"], "dy": p["dy"]} for p in c["pins"]],
            }
            for c in components
        ],
        "tracks": tracks,
    }
    return json.dumps(doc, indent=2, ensure_ascii=False)


def _bom_rows(components):
    grouped = {}
    for c in components:
        key = (c["value"], c["footprint"], c["lcsc"])
        if key not in grouped:
            grouped[key] = {"refs": [], "value": c["value"], "footprint": c["footprint"], "lcsc": c["lcsc"], "desc": c["desc"], "qty": 0}
        grouped[key]["refs"].append(c["ref"])
        grouped[key]["qty"] += 1
    return [
        {
            "refs": ", ".join(v["refs"]),
            "value": v["value"],
            "footprint": v["footprint"],
            "qty": v["qty"],
            "lcsc": v["lcsc"],
            "desc": v["desc"],
        }
        for v in grouped.values()
    ]


def _render_bom_csv(components):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Designator", "Value", "Footprint", "Quantity", "LCSC_Part", "Description"])
    for row in _bom_rows(components):
        writer.writerow([row["refs"], row["value"], row["footprint"], row["qty"], row["lcsc"], row["desc"]])
    return buf.getvalue()


def _render_hardware_md(plan, components, swap_warning):
    buses = ", ".join(plan.get("buses", ["I2C"]))
    mcu = plan.get("mcu", "RP2040-Zero")
    target = plan.get("target_board_name", "Target_DUT")
    warn_line = (
        "\n> [!WARNING]\n> 检测到目标板网表 J1 Pin 3/4 (SDA/SCL) 与标准线序相反，请在连接线或端子丝印中确认交叉映射，切勿直接盲插。\n"
        if swap_warning else ""
    )
    rows = "\n".join(f"| {c['ref']} | {c['value']} | {c['lcsc']} | {c['desc']} |" for c in components)
    return f"""# 硬件测试夹具板 PCB 设计草稿 ({target})

> 当前为自动生成的设计草稿。封装尺寸、引脚映射、BOM 料号、原理图符号与连接、布线均须在 EDA 中复核；尚无 ERC/DRC 或制造验证记录。\n> `jlc_eda_pcb.json` 为项目内部数据交换结构，尚未验证可作为嘉立创 EDA 原生工程直接导入。

- **主控测试桥**: `{mcu}`
- **覆盖通信总线**: `{buses}`
- **目标逻辑电平**: `{plan.get('logic_voltage', '3.3V')}` (支持 `VTref` ADC 实时采样与窗口保护)
- **安全机制**: 固件上电所有接口默认 High-Z 高阻态，先通过 `VTref` 分压电阻核对目标电平后再使能总线驱动。
{warn_line}
## 器件清单摘要

| 位号 | 型号/参数 | 立创商城料号 | 功能说明 |
|---|---|---|---|
{rows}

## 嘉立创 EDA 导入与打样检查

1. 可直接将 `hardware/test_fixture.kicad_pcb` 与 `hardware/test_fixture.kicad_sch` 导入 **嘉立创 EDA 专业版**（文件 -> 导入 -> KiCad），或参考 `hardware/jlc_eda_pcb.json` 与 `hardware/bom.csv` 配单。
2. 打样前按 1:1 检查连接器 1 脚三角丝印、`USB-C HOST` 标识及 120Ω 终端开关 `ON` 方向。
3. 首次上电请使用限流电源不接目标板枚举 USB CDC，确认 `vref` 自检正常后再接被测板卡。
"""

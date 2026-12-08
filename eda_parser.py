"""Multi-format EDA / PCB parser for Board Debug Agent Web Workbench.

Supports:
- Allegro / JLCEDA netlist (.tel)
- KiCad XML schematic netlist (.xml)
- KiCad PCB S-expression (.kicad_pcb)
- KiCad Schematic S-expression (.kicad_sch)
- JLCEDA / EasyEDA JSON and Pro archive (.json, .epro)
"""
from collections import defaultdict
import io
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile


SIGNAL_ALIASES = {
    "GND": {"GND", "VSS", "DGND", "AGND", "PGND"},
    "VTref": {"VTREF", "VREF", "VDD", "VCC", "3V3", "+3V3", "VDD_3V3", "1V8", "+1V8", "5V", "+5V", "V+"},
    "SDA": {"SDA", "I2C_SDA", "I2C0_SDA", "I2C1_SDA"},
    "SCL": {"SCL", "I2C_SCL", "I2C0_SCL", "I2C1_SCL"},
    "TX": {"TX", "TXD", "UART_TX", "UART0_TX", "UART1_TX"},
    "RX": {"RX", "RXD", "UART_RX", "UART0_RX", "UART1_RX"},
    "SCK": {"SCK", "SCLK", "SPI_SCK", "SPI0_SCK"},
    "MOSI": {"MOSI", "SDI", "SPI_MOSI", "SPI0_MOSI"},
    "MISO": {"MISO", "SDO", "SPI_MISO", "SPI0_MISO"},
    "CS": {"CS", "CSN", "NSS", "SS", "SPI_CS"},
    "RS485_A": {"A", "RS485_A", "485_A", "D+", "DATA+"},
    "RS485_B": {"B", "RS485_B", "485_B", "D-", "DATA-"},
    "CANH": {"CANH", "CAN_H", "CAN+"},
    "CANL": {"CANL", "CAN_L", "CAN-"},
    "SWDIO": {"SWDIO", "TMS"},
    "SWCLK": {"SWCLK", "TCK"},
}

BRIDGE_J1_I2C_ORDER = {"GND": 1, "VTref": 2, "SDA": 3, "SCL": 4}


def classify_net(net_name):
    """Map a raw net name to a canonical bus/power signal if recognized."""
    if not net_name:
        return None
    tail = net_name.strip().lstrip("/").split("/")[-1].upper()
    if tail.startswith("UNCONNECTED"):
        return None
    for canonical, aliases in SIGNAL_ALIASES.items():
        if tail in aliases:
            return canonical
    # Fuzzy suffix/prefix fallback for common named nets like /J1_SDA or /I2C_SDA_3V3
    for canonical in ("SDA", "SCL", "RS485_A", "RS485_B", "CANH", "CANL", "MOSI", "MISO", "SCK", "VTREF"):
        key = "VTref" if canonical == "VTREF" else canonical
        if canonical in tail:
            return key
    if tail in {"TX", "RX", "CS"} or tail.endswith(("_TX", "_RX", "_CS")):
        return tail.split("_")[-1]
    return None


def _tokenize_sexpr(text):
    """Tokenize KiCad S-expression text."""
    tokens = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
        elif ch in "()":
            tokens.append(ch)
            i += 1
        elif ch == '"':
            j = i + 1
            buf = []
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                elif text[j] == '"':
                    j += 1
                    break
                else:
                    buf.append(text[j])
                    j += 1
            tokens.append("".join(buf))
            i = j
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in "()\"":
                j += 1
            tokens.append(text[i:j])
            i = j
    return tokens


def _parse_sexpr(text):
    """Parse KiCad S-expression into nested Python lists."""
    tokens = _tokenize_sexpr(text)
    stack = []
    current = []
    for tok in tokens:
        if tok == "(":
            stack.append(current)
            current = []
        elif tok == ")":
            if not stack:
                break
            finished = current
            current = stack.pop()
            current.append(finished)
        else:
            current.append(tok)
    return current[0] if current else []


def _find_nodes(expr, tag):
    return [item for item in expr if isinstance(item, list) and item and item[0] == tag]


def _find_one(expr, tag):
    for item in expr:
        if isinstance(item, list) and item and item[0] == tag:
            return item
    return None


def _as_float(val, default=0.0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def parse_kicad_pcb(text, filename="board.kicad_pcb"):
    """Parse a KiCad .kicad_pcb file into unified EDA structure + 2D geometry."""
    tree = _parse_sexpr(text)
    if not tree or tree[0] != "kicad_pcb":
        raise ValueError("不是有效的 KiCad .kicad_pcb 文件")

    nets_by_id = {}
    for net_node in _find_nodes(tree, "net"):
        if len(net_node) >= 3:
            nets_by_id[str(net_node[1])] = str(net_node[2])

    # Extract Edge.Cuts bounding box
    xs, ys = [], []
    for rect in _find_nodes(tree, "gr_rect"):
        layer = _find_one(rect, "layer")
        if layer and "Edge.Cuts" in layer:
            s = _find_one(rect, "start")
            e = _find_one(rect, "end")
            if s and e and len(s) >= 3 and len(e) >= 3:
                xs.extend([_as_float(s[1]), _as_float(e[1])])
                ys.extend([_as_float(s[2]), _as_float(e[2])])
    for line in _find_nodes(tree, "gr_line"):
        layer = _find_one(line, "layer")
        if layer and "Edge.Cuts" in layer:
            s = _find_one(line, "start")
            e = _find_one(line, "end")
            if s and e and len(s) >= 3 and len(e) >= 3:
                xs.extend([_as_float(s[1]), _as_float(e[1])])
                ys.extend([_as_float(s[2]), _as_float(e[2])])

    components = []
    net_nodes_map = defaultdict(list)

    for fp_tag in ("footprint", "module"):
        for fp in _find_nodes(tree, fp_tag):
            fp_name = str(fp[1]) if len(fp) > 1 and isinstance(fp[1], str) else ""
            at = _find_one(fp, "at")
            cx = _as_float(at[1]) if at and len(at) >= 3 else 0.0
            cy = _as_float(at[2]) if at and len(at) >= 3 else 0.0
            rot = _as_float(at[3]) if at and len(at) >= 4 else 0.0

            ref = ""
            val = ""
            for fpt in _find_nodes(fp, "fp_text"):
                if len(fpt) >= 3:
                    if fpt[1] == "reference":
                        ref = str(fpt[2])
                    elif fpt[1] == "value":
                        val = str(fpt[2])
            for prop in _find_nodes(fp, "property"):
                if len(prop) >= 3:
                    if prop[1] == "Reference":
                        ref = str(prop[2])
                    elif prop[1] == "Value":
                        val = str(prop[2])
            if not ref:
                ref = f"PART_{len(components) + 1}"

            pads = []
            for pad in _find_nodes(fp, "pad"):
                pin_num = str(pad[1]) if len(pad) > 1 else "?"
                pad_type = str(pad[2]) if len(pad) > 2 else "smd"
                pad_shape = str(pad[3]) if len(pad) > 3 else "rect"
                pat = _find_one(pad, "at")
                px = _as_float(pat[1]) if pat and len(pat) >= 3 else 0.0
                py = _as_float(pat[2]) if pat and len(pat) >= 3 else 0.0
                psize = _find_one(pad, "size")
                pw = _as_float(psize[1], 1.0) if psize and len(psize) >= 3 else 1.0
                ph = _as_float(psize[2], 1.0) if psize and len(psize) >= 3 else 1.0
                pnet = _find_one(pad, "net")
                net_name = ""
                if pnet and len(pnet) >= 3:
                    net_name = str(pnet[2])
                elif pnet and len(pnet) == 2:
                    net_name = nets_by_id.get(str(pnet[1]), "")

                abs_x = cx + px
                abs_y = cy + py
                xs.append(abs_x)
                ys.append(abs_y)
                pads.append({
                    "pin": pin_num,
                    "type": pad_type,
                    "shape": pad_shape,
                    "dx": px,
                    "dy": py,
                    "x": abs_x,
                    "y": abs_y,
                    "w": pw,
                    "h": ph,
                    "net": net_name,
                })
                if net_name:
                    net_nodes_map[net_name].append((ref, pin_num))

            components.append({
                "ref": ref,
                "value": val or fp_name.split(":")[-1],
                "footprint": fp_name,
                "x": cx,
                "y": cy,
                "rotation": rot,
                "pins": pads,
            })

    tracks = []
    for seg in _find_nodes(tree, "segment"):
        s = _find_one(seg, "start")
        e = _find_one(seg, "end")
        w = _find_one(seg, "width")
        layer = _find_one(seg, "layer")
        n = _find_one(seg, "net")
        if s and e and len(s) >= 3 and len(e) >= 3:
            net_name = nets_by_id.get(str(n[1]), "") if n and len(n) >= 2 else ""
            tracks.append({
                "net": net_name,
                "layer": str(layer[1]) if layer and len(layer) >= 2 else "F.Cu",
                "width": _as_float(w[1], 0.25) if w and len(w) >= 2 else 0.25,
                "points": [[_as_float(s[1]), _as_float(s[2])], [_as_float(e[1]), _as_float(e[2])]],
            })

    min_x = min(xs) if xs else 0.0
    min_y = min(ys) if ys else 0.0
    max_x = max(xs) if xs else 50.0
    max_y = max(ys) if ys else 35.0
    width_mm = round(max(10.0, max_x - min_x), 2)
    height_mm = round(max(10.0, max_y - min_y), 2)

    # Normalize coordinates to (0, 0) origin for clean viewer rendering
    for comp in components:
        comp["x"] = round(comp["x"] - min_x, 3)
        comp["y"] = round(comp["y"] - min_y, 3)
        for p in comp["pins"]:
            p["x"] = round(p["x"] - min_x, 3)
            p["y"] = round(p["y"] - min_y, 3)
    for tr in tracks:
        tr["points"] = [[round(pt[0] - min_x, 3), round(pt[1] - min_y, 3)] for pt in tr["points"]]

    rows = sorted(net_nodes_map.items(), key=lambda kv: kv[0])
    return _build_parsed_result(
        filename=filename,
        fmt="kicad_pcb",
        board={"name": Path(filename).stem, "width_mm": width_mm, "height_mm": height_mm, "layers": 2},
        components=components,
        net_rows=rows,
        tracks=tracks,
    )


def parse_kicad_sch(text, filename="schematic.kicad_sch"):
    """Parse a KiCad .kicad_sch schematic file."""
    tree = _parse_sexpr(text)
    if not tree or tree[0] != "kicad_sch":
        raise ValueError("不是有效的 KiCad .kicad_sch 原理图文件")

    components = []
    for sym in _find_nodes(tree, "symbol"):
        lib_id = _find_one(sym, "lib_id")
        if not lib_id:
            continue
        ref = ""
        val = ""
        fp = ""
        for prop in _find_nodes(sym, "property"):
            if len(prop) >= 3:
                if prop[1] == "Reference":
                    ref = str(prop[2])
                elif prop[1] == "Value":
                    val = str(prop[2])
                elif prop[1] == "Footprint":
                    fp = str(prop[2])
        if ref:
            components.append({
                "ref": ref,
                "value": val or str(lib_id[1]),
                "footprint": fp or str(lib_id[1]),
                "x": 0.0,
                "y": 0.0,
                "rotation": 0.0,
                "pins": [],
            })

    labels = []
    for lbl in _find_nodes(tree, "label"):
        if len(lbl) >= 2 and isinstance(lbl[1], str):
            labels.append(lbl[1])
    net_rows = [(name, []) for name in sorted(set(labels))]
    return _build_parsed_result(
        filename=filename,
        fmt="kicad_sch",
        board={"name": Path(filename).stem, "width_mm": 60.0, "height_mm": 40.0, "layers": 2},
        components=components,
        net_rows=net_rows,
        tracks=[],
        synthesize_layout=True,
    )


def parse_allegro_tel(text, filename="netlist.tel"):
    """Parse Allegro / JLCEDA .tel netlist (compatible with board-debug-agent/netlist.py)."""
    blocks = re.split(r"(?m)^\s*(\$[A-Z_]+)\s*$", text)
    sections = dict(zip(blocks[1::2], blocks[2::2]))
    if not {"$PACKAGES", "$NETS", "$END"} <= sections.keys():
        raise ValueError("缺少 Allegro 网表必需分段 ($PACKAGES, $NETS, $END)")

    comp_meta = {}
    for line in sections["$PACKAGES"].splitlines():
        line_s = line.strip()
        if line_s.startswith("!") and ";" in line_s:
            left, right = line_s.split(";", 1)
            parts = [p.strip().strip("'\"") for p in left.split("!") if p.strip()]
            fp = parts[0] if len(parts) > 0 else ""
            val = parts[1] if len(parts) > 1 else fp
            for r in re.findall(r"[\w#.-]+", right):
                comp_meta[r.upper()] = {"value": val, "footprint": fp}

    refs = set(comp_meta.keys())
    for m in re.finditer(r";\s*([A-Za-z0-9_#.,\s-]+?)(?=^\s*!|\Z)", sections["$PACKAGES"], re.M):
        refs.update(re.findall(r"[\w#.-]+", m.group(1).upper()))

    rows = []
    for line in sections["$NETS"].splitlines():
        if not line.strip():
            continue
        if ";" in line:
            name, atoms = line.split(";", 1)
            name = name.strip().strip("'\"")
            if not name:
                raise ValueError("Allegro 网表包含空网络名")
            rows.append((name, []))
        elif rows:
            atoms = line
        else:
            raise ValueError("Allegro $NETS 段落格式无效")
        for atom in re.split(r"[\s,]+", atoms.strip()):
            if not atom:
                continue
            if not re.fullmatch(r"[\w#-]+\.[\w#-]+", atom):
                raise ValueError(f"不支持的 Allegro 引脚标记: {atom}")
            ref, pin = atom.split(".")
            rows[-1][1].append((ref.upper(), pin))

    components = _components_from_net_rows(sorted(refs), comp_meta, rows)
    return _build_parsed_result(
        filename=filename,
        fmt="allegro_tel",
        board={"name": Path(filename).stem, "width_mm": 54.0, "height_mm": 36.0, "layers": 2},
        components=components,
        net_rows=rows,
        tracks=[],
        synthesize_layout=True,
    )


def parse_kicad_xml(text, filename="netlist.xml"):
    """Parse KiCad XML schematic netlist (.xml)."""
    root = ET.fromstring(text)
    if root.tag != "export" or root.find("nets") is None:
        raise ValueError("不是有效的 KiCad XML 网表")
    comp_meta = {}
    refs = []
    for c in root.findall("./components/comp"):
        ref = c.attrib["ref"].upper()
        refs.append(ref)
        val_el = c.find("value")
        fp_el = c.find("footprint")
        comp_meta[ref] = {
            "value": val_el.text if val_el is not None and val_el.text else ref,
            "footprint": fp_el.text if fp_el is not None and fp_el.text else "",
        }
    rows = [
        (n.attrib["name"], [(p.attrib["ref"].upper(), p.attrib["pin"]) for p in n.findall("node")])
        for n in root.findall("./nets/net")
    ]
    components = _components_from_net_rows(refs, comp_meta, rows)
    return _build_parsed_result(
        filename=filename,
        fmt="kicad_xml",
        board={"name": Path(filename).stem, "width_mm": 54.0, "height_mm": 36.0, "layers": 2},
        components=components,
        net_rows=rows,
        tracks=[],
        synthesize_layout=True,
    )


def parse_jlceda_json(data, filename="jlceda_pcb.json"):
    """Parse JLCEDA / EasyEDA JSON PCB data."""
    if isinstance(data, (bytes, str)):
        data = json.loads(data)

    # Support our normalized JLCEDA JSON schema as well as EasyEDA standard export shapes
    if "components" in data and isinstance(data["components"], list):
        board = data.get("board", {"name": Path(filename).stem, "width_mm": 54.0, "height_mm": 38.0, "layers": 2})
        components = []
        net_map = defaultdict(list)
        for c in data["components"]:
            ref = str(c.get("ref", "U?")).upper()
            cx = _as_float(c.get("x", 15.0))
            cy = _as_float(c.get("y", 15.0))
            pins = []
            for p in c.get("pins", []):
                pin_id = str(p.get("pin", "?"))
                dx = _as_float(p.get("dx", 0.0))
                dy = _as_float(p.get("dy", 0.0))
                net = str(p.get("net", ""))
                pins.append({
                    "pin": pin_id,
                    "type": p.get("type", "smd"),
                    "shape": p.get("shape", "rect"),
                    "dx": dx,
                    "dy": dy,
                    "x": round(cx + dx, 3),
                    "y": round(cy + dy, 3),
                    "w": _as_float(p.get("w", 1.2), 1.2),
                    "h": _as_float(p.get("h", 1.2), 1.2),
                    "net": net,
                })
                if net:
                    net_map[net].append((ref, pin_id))
            components.append({
                "ref": ref,
                "value": str(c.get("value", "")),
                "footprint": str(c.get("footprint", "")),
                "x": cx,
                "y": cy,
                "rotation": _as_float(c.get("rotation", 0.0)),
                "pins": pins,
            })
        tracks = data.get("tracks", [])
        return _build_parsed_result(
            filename=filename,
            fmt="jlceda_json",
            board=board,
            components=components,
            net_rows=sorted(net_map.items()),
            tracks=tracks,
        )

    # Fallback: EasyEDA Standard/Pro raw JSON with shape strings or head/canvas
    nets = defaultdict(list)
    components = []
    if isinstance(data.get("shape"), list):
        for item in data["shape"]:
            if isinstance(item, str) and item.startswith("LIB~"):
                # EasyEDA LIB string contains sub-shapes separated by #@$; extract designator and pads
                ref_m = re.search(r"TEXT~P~[^~]*~[^~]*~[^~]*~([^~]+)", item)
                ref = ref_m.group(1).upper() if ref_m else f"U{len(components)+1}"
                pads = []
                for pm in re.finditer(r"PAD~[^~]*~([^~]*)~([^~]*)~[^~]*~[^~]*~[^~]*~([^~]*)~([^~]*)~", item):
                    px, py, net_name, pin_num = _as_float(pm.group(1)) * 0.254, _as_float(pm.group(2)) * 0.254, pm.group(3), pm.group(4)
                    pads.append({"pin": pin_num or str(len(pads)+1), "type": "smd", "shape": "rect", "dx": 0, "dy": 0, "x": px, "y": py, "w": 1.2, "h": 1.2, "net": net_name})
                    if net_name:
                        nets[net_name].append((ref, pin_num or str(len(pads))))
                components.append({"ref": ref, "value": ref, "footprint": "EasyEDA", "x": 20.0, "y": 20.0, "rotation": 0, "pins": pads})
    if not components:
        raise ValueError("未能从 JSON 中识别有效的嘉立创 EDA 器件或网表结构")
    return _build_parsed_result(
        filename=filename,
        fmt="jlceda_json",
        board={"name": Path(filename).stem, "width_mm": 60.0, "height_mm": 40.0, "layers": 2},
        components=components,
        net_rows=sorted(nets.items()),
        tracks=[],
        synthesize_layout=not any(c["pins"] for c in components),
    )


def parse_epro_zip(raw_bytes, filename="project.epro"):
    """Parse JLCEDA Pro .epro archive (ZIP containing JSON PCB/schematic documents)."""
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        names = zf.namelist()
        # Look for PCB JSON or schematic JSON inside archive
        candidates = [n for n in names if n.lower().endswith((".epcb", ".json")) and "pcb" in n.lower()]
        if not candidates:
            candidates = [n for n in names if n.lower().endswith((".epcb", ".esch", ".json"))]
        for cand in candidates:
            content = zf.read(cand).decode("utf-8-sig", errors="replace")
            try:
                parsed = json.loads(content)
                if isinstance(parsed, dict) and ("components" in parsed or "shape" in parsed):
                    return parse_jlceda_json(parsed, filename=filename)
            except Exception:
                pass
            # JLCEDA Pro .epcb uses newline-delimited JSON records!
            components = []
            net_map = defaultdict(list)
            for line in content.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if isinstance(rec, list) and len(rec) >= 2 and rec[0] == "COMPONENT":
                    ref = str(rec[1]) if len(rec) > 1 else f"U{len(components)+1}"
                    components.append({"ref": ref.upper(), "value": ref, "footprint": "JLCEDA_Pro", "x": 15.0 + len(components)*10, "y": 18.0, "rotation": 0, "pins": []})
                elif isinstance(rec, list) and len(rec) >= 4 and rec[0] == "PAD":
                    net = str(rec[3]) if len(rec) > 3 else ""
                    if net:
                        net_map[net].append((components[-1]["ref"] if components else "J1", str(rec[2])))
            if components or net_map:
                return _build_parsed_result(
                    filename=filename,
                    fmt="jlceda_epro",
                    board={"name": Path(filename).stem, "width_mm": 60.0, "height_mm": 40.0, "layers": 2},
                    components=components,
                    net_rows=sorted(net_map.items()),
                    tracks=[],
                    synthesize_layout=True,
                )
    raise ValueError("未能从 .epro 工程包中解析到有效 PCB/网表数据，请确认已导出完整工程或使用 .json/.tel/.kicad_pcb")


def _components_from_net_rows(refs, comp_meta, rows):
    pins_by_ref = defaultdict(dict)
    for net_name, nodes in rows:
        for ref, pin in nodes:
            pins_by_ref[ref.upper()][str(pin)] = net_name
    components = []
    for ref in refs:
        meta = comp_meta.get(ref.upper(), {})
        pin_map = pins_by_ref.get(ref.upper(), {})
        sorted_pins = sorted(pin_map.keys(), key=lambda p: (not p.isdecimal(), int(p) if p.isdecimal() else p))
        pins = [{"pin": p, "type": "thru_hole" if ref.startswith(("J", "P", "CN")) else "smd", "shape": "rect" if idx == 0 else "oval", "dx": 0, "dy": idx * 2.54, "x": 0, "y": 0, "w": 1.6, "h": 1.6, "net": pin_map[p]} for idx, p in enumerate(sorted_pins)]
        components.append({
            "ref": ref.upper(),
            "value": meta.get("value", ref.upper()),
            "footprint": meta.get("footprint", ""),
            "x": 0.0,
            "y": 0.0,
            "rotation": 0.0,
            "pins": pins,
        })
    return components


def _auto_place_preview(board, components, net_rows):
    """Synthesize clean 2D coordinates and ratsnest tracks when parsing netlist-only files."""
    w = board["width_mm"]
    h = board["height_mm"]
    conns = [c for c in components if c["ref"].startswith(("J", "P", "CN"))]
    ics = [c for c in components if c["ref"].startswith(("U", "IC", "M"))]
    passives = [c for c in components if c not in conns and c not in ics]

    for idx, c in enumerate(conns):
        c["x"] = 8.0
        c["y"] = round(10.0 + idx * 14.0, 2)
    for idx, c in enumerate(ics):
        c["x"] = round(w * 0.68, 2)
        c["y"] = round(14.0 + idx * 14.0, 2)
    for idx, c in enumerate(passives):
        c["x"] = round(w * 0.38 + (idx % 2) * 8.0, 2)
        c["y"] = round(9.0 + (idx // 2) * 6.5, 2)

    pin_coords = {}
    for c in components:
        for pidx, p in enumerate(c["pins"]):
            if c["ref"].startswith(("J", "P", "CN")):
                p["dx"] = 0.0
                p["dy"] = round((pidx - (len(c["pins"]) - 1) / 2.0) * 2.54, 2)
            elif c["ref"].startswith(("U", "IC")):
                side = -1 if pidx < max(1, len(c["pins"]) // 2) else 1
                row = pidx if side < 0 else pidx - len(c["pins"]) // 2
                p["dx"] = round(side * 2.4, 2)
                p["dy"] = round((row - 1) * 1.27, 2)
            else:
                p["dx"] = -1.0 if pidx == 0 else 1.0
                p["dy"] = 0.0
            p["x"] = round(c["x"] + p["dx"], 2)
            p["y"] = round(c["y"] + p["dy"], 2)
            pin_coords[(c["ref"], p["pin"])] = (p["x"], p["y"])

    tracks = []
    for net_name, nodes in net_rows:
        if net_name.upper().startswith("UNCONNECTED") or len(nodes) < 2:
            continue
        pts = [pin_coords[(r.upper(), str(p))] for r, p in nodes if (r.upper(), str(p)) in pin_coords]
        for i in range(len(pts) - 1):
            tracks.append({
                "net": net_name,
                "layer": "F.Cu" if i % 2 == 0 else "B.Cu",
                "width": 0.3,
                "points": [list(pts[i]), list(pts[i + 1])],
            })
    return tracks


def _build_parsed_result(filename, fmt, board, components, net_rows, tracks, synthesize_layout=False):
    if synthesize_layout:
        tracks = _auto_place_preview(board, components, net_rows)

    connectors = {}
    detected_buses = set()
    all_nets = []
    for net_name, nodes in net_rows:
        sig = classify_net(net_name)
        all_nets.append({"name": net_name, "signal": sig, "nodes": [f"{r}.{p}" for r, p in nodes]})
        if sig in ("SDA", "SCL"):
            detected_buses.add("I2C")
        elif sig in ("TX", "RX"):
            detected_buses.add("UART")
        elif sig in ("SCK", "MOSI", "MISO", "CS"):
            detected_buses.add("SPI")
        elif sig in ("RS485_A", "RS485_B"):
            detected_buses.add("RS-485")
        elif sig in ("CANH", "CANL"):
            detected_buses.add("CAN")

    # Also infer buses from component values
    for c in components:
        val_u = (c["value"] + " " + c["footprint"]).upper()
        if any(k in val_u for k in ("AHT20", "TMP117", "BME280", "SSD1306", "AT24C", "I2C")):
            detected_buses.add("I2C")
        if any(k in val_u for k in ("MAX3485", "MAX485", "SP3485", "RS485")):
            detected_buses.add("RS-485")
        if any(k in val_u for k in ("TJA105", "MCP2515", "SN65HVD", "CAN")):
            detected_buses.add("CAN")

    diagnostics = []
    for c in components:
        if not c["ref"].startswith(("J", "P", "CN")) and not c["pins"]:
            continue
        if c["ref"].startswith(("J", "P", "CN")):
            pins_info = []
            sig_positions = {}
            for p in c["pins"]:
                sig = classify_net(p["net"])
                pins_info.append({"pin": p["pin"], "net": p["net"], "signal": sig})
                if sig:
                    sig_positions[sig] = p["pin"]
            connectors[c["ref"]] = {
                "ref": c["ref"],
                "value": c["value"],
                "footprint": c["footprint"],
                "pins": pins_info,
            }
            # Check I2C connector standard alignment (J1: 1=GND, 2=VTref, 3=SDA, 4=SCL)
            if "SDA" in sig_positions and "SCL" in sig_positions:
                if sig_positions["SDA"] == "4" and sig_positions["SCL"] == "3":
                    diagnostics.append({
                        "level": "warning",
                        "connector": c["ref"],
                        "code": "SDA_SCL_SWAPPED",
                        "message": f"{c['ref']} 的 Pin 3/4 信号为 SCL/SDA（与标准 1=GND, 2=VTref, 3=SDA, 4=SCL 相反），桥接板或线序需交叉适配或核对丝印。",
                    })
                if "GND" not in sig_positions:
                    diagnostics.append({
                        "level": "error",
                        "connector": c["ref"],
                        "code": "MISSING_GND",
                        "message": f"{c['ref']} 缺少 GND 共地引脚，禁止直接带电通信，请先确认参考地连接。",
                    })
                if "VTref" not in sig_positions:
                    diagnostics.append({
                        "level": "warning",
                        "connector": c["ref"],
                        "code": "MISSING_VTREF",
                        "message": f"{c['ref']} 未检测到 VTref/VDD 参考电压引脚，桥接板将无法自动监测目标电平。",
                    })

    # Check I2C pull-ups
    if "I2C" in detected_buses:
        pullups = [c for c in components if c["ref"].startswith("R") and any(k in c["value"].lower() for k in ("4.7k", "4k7", "2.2k", "10k"))]
        if not pullups:
            diagnostics.append({
                "level": "warning",
                "connector": "BOARD",
                "code": "MISSING_I2C_PULLUP",
                "message": "目标板未检测到明显的 4.7kΩ / 10kΩ I²C 上拉电阻，生成测试板 PCB 时将自动补充可配置上拉电阻。",
            })

    # Check RS-485/CAN termination
    if "RS-485" in detected_buses or "CAN" in detected_buses:
        terms = [c for c in components if c["ref"].startswith("R") and "120" in c["value"]]
        if not terms:
            diagnostics.append({
                "level": "info",
                "connector": "BOARD",
                "code": "TERMINATION_CHECK",
                "message": "目标板未显式标注 120Ω 终端匹配电阻，测试夹具 PCB 将集成拨码开关控制的 120Ω 终端电阻。",
            })

    if not diagnostics:
        diagnostics.append({
            "level": "ok",
            "connector": next(iter(connectors.keys()), "BOARD"),
            "code": "NETLIST_OK",
            "message": "已完成网表与接口校验：共地、参考电源及通信信号引脚映射清晰。",
        })

    return {
        "filename": filename,
        "format": fmt,
        "board": board,
        "component_count": len(components),
        "net_count": len(all_nets),
        "detected_buses": sorted(detected_buses) or ["I2C"],
        "connectors": connectors,
        "components": components,
        "nets": all_nets,
        "tracks": tracks,
        "diagnostics": diagnostics,
    }


def parse_pcb_upload(filename, raw_bytes):
    """Auto-detect and parse uploaded PCB or EDA netlist file."""
    lower = filename.lower()
    if lower.endswith(".epro") or raw_bytes[:4] == b"PK\x03\x04":
        return parse_epro_zip(raw_bytes, filename=filename)

    text = raw_bytes.decode("utf-8-sig", errors="replace")
    stripped = text.lstrip()
    if lower.endswith(".tel") or "$PACKAGES" in text:
        return parse_allegro_tel(text, filename=filename)
    if lower.endswith(".xml") or stripped.startswith("<export"):
        return parse_kicad_xml(text, filename=filename)
    if lower.endswith(".kicad_pcb") or stripped.startswith("(kicad_pcb"):
        return parse_kicad_pcb(text, filename=filename)
    if lower.endswith(".kicad_sch") or stripped.startswith("(kicad_sch"):
        return parse_kicad_sch(text, filename=filename)
    if lower.endswith(".json") or stripped.startswith("{"):
        return parse_jlceda_json(text, filename=filename)

    raise ValueError(f"暂不支持的文件格式: {filename}。支持 .kicad_pcb / .epro / .json / .tel / .xml / .kicad_sch")

"""Zero-dependency HTTP Server for Board Debug Agent Web Workbench."""
import argparse
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import mimetypes
import os
from pathlib import Path
import urllib.parse
import zipfile

from agent_engine import run_codesign_agent
from eda_parser import parse_pcb_upload
from serial_bridge import list_serial_ports, run_hardware_cdc
from simulator import run_cdc_simulation


ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
SAMPLES_DIR = ROOT / "samples"

EXAMPLES_META = [
    {
        "id": "aht20_sensor_board.kicad_pcb",
        "title": "AHT20 温湿度传感板 (.kicad_pcb)",
        "badge": "KiCad PCB",
        "recommended_prompt": "检查板卡上的 AHT20 温湿度传感器 I²C 通信，每隔2秒采样5次并校验 CRC8，输出 RP2040-Zero 测试固件、上位机校验脚本及测试夹具 PCB。",
    },
    {
        "id": "tmp117-before.tel",
        "title": "TMP117 标准网表 (.tel)",
        "badge": "Allegro / 立创网表",
        "recommended_prompt": "检查 TMP117 高精度温度传感器（读取芯片 ID 0x0117 与温度寄存器），核对 J1 接口线序并生成测试程序与测试夹具 PCB。",
    },
    {
        "id": "industrial_rs485_can.json",
        "title": "工业 RS-485 + CAN 通信板 (.json)",
        "badge": "嘉立创 EDA JSON",
        "recommended_prompt": "测试工业通信板卡的 RS-485 Modbus RTU 寄存器读取（含 CRC16 校验）、CAN 总线帧 ACK 应答及辅助 I²C 接口，生成多总线测试固件与带 120Ω 终端开关的测试板 PCB。",
    },
    {
        "id": "tmp117-after.xml",
        "title": "TMP117 网表 · 含 SDA/SCL 反接检测 (.xml)",
        "badge": "KiCad XML",
        "recommended_prompt": "对 TMP117 温度传感器板卡执行 3.3V I²C 只读 ID(0x0117) 与温度验收测试，自动检测并适配 J1 Pin3/Pin4 SDA/SCL 反接问题。",
    },
]


class WorkbenchHandler(BaseHTTPRequestHandler):
    server_version = "BoardDebugAgentWeb/1.0"

    def log_message(self, format, *args):
        # Keep console clean while still logging requests
        print(f"[HTTP] {self.address_string()} - {format % args}", flush=True)

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, status, content_type, data, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 25 * 1024 * 1024:
            raise ValueError("请求体大小无效（限制 25MB 以内）")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path

        if path == "/healthz":
            return self._send_json(200, {"ok": True})

        if path == "/api/serial/ports":
            try:
                return self._send_json(200, {"ok": True, "ports": list_serial_ports()})
            except Exception as exc:
                return self._send_json(500, {"ok": False, "error": str(exc)})

        if path == "/api/examples":
            return self._send_json(200, {"examples": EXAMPLES_META})

        if path == "/api/example":
            qs = urllib.parse.parse_qs(parsed_url.query)
            name = (qs.get("name") or [""])[0]
            meta = next((e for e in EXAMPLES_META if e["id"] == name), None)
            if not meta:
                return self._send_json(404, {"error": "示例文件不存在"})
            file_path = SAMPLES_DIR / meta["id"]
            if not file_path.exists():
                return self._send_json(404, {"error": f"示例文件缺失: {meta['id']}"})
            parsed_pcb = parse_pcb_upload(meta["id"], file_path.read_bytes())
            return self._send_json(200, {
                "meta": meta,
                "pcb": parsed_pcb,
            })

        if path == "/" or path == "/index.html":
            index_file = STATIC_DIR / "index.html"
            return self._send_bytes(200, "text/html; charset=utf-8", index_file.read_bytes())

        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            target = (STATIC_DIR / rel).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
                return self._send_json(404, {"error": "静态资源未找到"})
            ctype, _ = mimetypes.guess_type(str(target))
            if target.suffix == ".js":
                ctype = "application/javascript; charset=utf-8"
            elif target.suffix == ".css":
                ctype = "text/css; charset=utf-8"
            return self._send_bytes(200, ctype or "application/octet-stream", target.read_bytes())

        self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path

        try:
            body = self._read_json_body()
        except Exception as exc:
            return self._send_json(400, {"error": f"请求解析失败: {exc}"})

        if path == "/api/parse-pcb":
            filename = body.get("filename", "upload.kicad_pcb")
            b64 = body.get("content_b64", "")
            try:
                raw_bytes = base64.b64decode(b64)
                parsed = parse_pcb_upload(filename, raw_bytes)
                return self._send_json(200, {"ok": True, "pcb": parsed})
            except Exception as exc:
                return self._send_json(400, {"ok": False, "error": str(exc)})

        if path == "/api/generate":
            prompt = (body.get("prompt") or "").strip()
            if not prompt:
                return self._send_json(400, {"ok": False, "error": "请描述板卡需要测试的功能。"})
            parsed_pcb = body.get("pcb")
            options = body.get("options") or {}
            llm_cfg = body.get("llm") or {}
            try:
                result = run_codesign_agent(prompt, parsed_pcb=parsed_pcb, options=options, llm_cfg=llm_cfg)
                return self._send_json(200, {"ok": True, "result": result})
            except Exception as exc:
                return self._send_json(400, {"ok": False, "error": str(exc)})

        if path == "/api/simulate":
            plan = body.get("plan") or {}
            fault = body.get("fault") or "normal"
            try:
                sim = run_cdc_simulation(plan, fault=fault)
                return self._send_json(200, {"ok": True, "simulation": sim})
            except Exception as exc:
                return self._send_json(400, {"ok": False, "error": str(exc)})

        if path == "/api/serial/run":
            port = (body.get("port") or "").strip()
            plan = body.get("plan") or {}
            count = int(body.get("count", 3))
            interval_s = float(body.get("interval_s", 1.0))
            try:
                res = run_hardware_cdc(port, plan=plan, count=count, interval_s=interval_s)
                return self._send_json(200, {"ok": True, "simulation": res})
            except Exception as exc:
                return self._send_json(400, {"ok": False, "error": str(exc)})

        if path == "/api/export-zip":
            sw_files = body.get("software_files") or {}
            hw_files = body.get("hardware_files") or {}
            target_name = body.get("target_name") or "board_debug_package"
            summary = body.get("summary") or ""
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                readme = (
                    f"# Board Debug Agent 导出包 ({target_name})\n\n"
                    f"{summary}\n\n"
                    "## 目录结构\n"
                    "- `software/` : MicroPython 固件 (`firmware/`)、上位机自动化测试脚本 (`host_test.py`) 与单元测试 (`tests/`)\n"
                    "- `hardware/` : KiCad PCB (`.kicad_pcb`)、KiCad 原理图 (`.kicad_sch`)、嘉立创 EDA JSON (`jlc_eda_pcb.json`)、立创 BOM (`bom.csv`) 与硬件设计文档\n"
                )
                zf.writestr("README.md", readme)
                for rel, content in sw_files.items():
                    zf.writestr(f"software/{rel}", content)
                for rel, content in hw_files.items():
                    zf.writestr(rel if rel.startswith("hardware/") else f"hardware/{rel}", content)
            safe_name = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in target_name)
            return self._send_bytes(200, "application/zip", buf.getvalue(), filename=f"{safe_name}_codesign.zip")

        self._send_json(404, {"error": "Not found"})


def create_server(host="127.0.0.1", port=8765):
    return ThreadingHTTPServer((host, port), WorkbenchHandler)


def main():
    env_port = os.environ.get("PORT")
    default_host = "0.0.0.0" if env_port else "127.0.0.1"
    default_port = int(env_port) if env_port else 8765
    parser = argparse.ArgumentParser(description="Board Debug Agent Web Workbench")
    parser.add_argument("--host", default=default_host)
    parser.add_argument("--port", type=int, default=default_port)
    args = parser.parse_args()
    srv = create_server(args.host, args.port)
    print(f"Board Debug Agent Web Workbench running at http://{args.host}:{args.port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        srv.shutdown()


if __name__ == "__main__":
    main()

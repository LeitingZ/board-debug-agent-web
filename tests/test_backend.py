"""Comprehensive unit and HTTP integration tests for Board Debug Agent Web Workbench."""
import base64
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent_engine import run_codesign_agent
from eda_parser import parse_pcb_upload
from server import create_server
from simulator import run_cdc_simulation


class ParserTests(unittest.TestCase):
    def test_parse_tmp117_netlists_detect_swap_and_ok(self):
        raw_before = (ROOT / "samples" / "tmp117-before.tel").read_bytes()
        parsed_before = parse_pcb_upload("tmp117-before.tel", raw_before)
        self.assertEqual(parsed_before["format"], "allegro_tel")
        self.assertIn("I2C", parsed_before["detected_buses"])
        self.assertIn("NETLIST_OK", {d["code"] for d in parsed_before["diagnostics"]})

        raw_after = (ROOT / "samples" / "tmp117-after.xml").read_bytes()
        parsed_after = parse_pcb_upload("tmp117-after.xml", raw_after)
        self.assertEqual(parsed_after["format"], "kicad_xml")
        self.assertIn("SDA_SCL_SWAPPED", {d["code"] for d in parsed_after["diagnostics"]})

    def test_parse_kicad_pcb(self):
        raw = (ROOT / "samples" / "aht20_sensor_board.kicad_pcb").read_bytes()
        parsed = parse_pcb_upload("aht20_sensor_board.kicad_pcb", raw)
        self.assertEqual(parsed["format"], "kicad_pcb")
        self.assertEqual(parsed["board"]["width_mm"], 36.0)
        self.assertEqual(parsed["board"]["height_mm"], 26.0)
        self.assertIn("J1", parsed["connectors"])
        self.assertIn("I2C", parsed["detected_buses"])

    def test_parse_jlceda_json(self):
        raw = (ROOT / "samples" / "industrial_rs485_can.json").read_bytes()
        parsed = parse_pcb_upload("industrial_rs485_can.json", raw)
        self.assertEqual(parsed["format"], "jlceda_json")
        self.assertIn("RS-485", parsed["detected_buses"])
        self.assertIn("CAN", parsed["detected_buses"])
        self.assertIn("J4", parsed["connectors"])
        self.assertIn("J5", parsed["connectors"])

    def test_parse_epro_zip_archive(self):
        json_raw = (ROOT / "samples" / "industrial_rs485_can.json").read_text(encoding="utf-8")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("PCB/board.json", json_raw)
        parsed = parse_pcb_upload("demo.epro", buf.getvalue())
        self.assertIn("RS-485", parsed["detected_buses"])


class GeneratorAndSimulationTests(unittest.TestCase):
    def test_codesign_outputs_valid_software_and_kicad_pcb(self):
        pcb = parse_pcb_upload(
            "aht20_sensor_board.kicad_pcb",
            (ROOT / "samples" / "aht20_sensor_board.kicad_pcb").read_bytes(),
        )
        res = run_codesign_agent(
            "测试 AHT20 温湿度传感器，每隔2秒采样3次并校验 CRC8",
            parsed_pcb=pcb,
        )
        sw = res["software"]["files"]
        hw = res["hardware"]["files"]
        self.assertIn("firmware/main.py", sw)
        self.assertIn("firmware/protocol.py", sw)
        self.assertIn("firmware/aht20.py", sw)
        self.assertIn("host_test.py", sw)
        self.assertIn("hardware/test_fixture.kicad_pcb", hw)
        self.assertIn("hardware/test_fixture.kicad_sch", hw)
        self.assertIn("hardware/jlc_eda_pcb.json", hw)
        self.assertIn("hardware/bom.csv", hw)

        # Verify generated .kicad_pcb can be parsed back cleanly
        reparsed_hw = parse_pcb_upload(
            "test_fixture.kicad_pcb",
            hw["hardware/test_fixture.kicad_pcb"].encode("utf-8"),
        )
        self.assertEqual(reparsed_hw["format"], "kicad_pcb")
        self.assertGreaterEqual(reparsed_hw["component_count"], 5)

        # Execute generated host_test.py --simulate in temp directory
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for rel, content in sw.items():
                target = tmp_path / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(tmp_path / "host_test.py"), "--simulate", "--report", str(tmp_path / "r.json")],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
            self.assertTrue(report["passed"])

    def test_simulation_normal_and_fault_modes(self):
        plan = {"buses": ["I2C", "RS-485", "CAN"], "sensors": ["AHT20", "TMP117"], "sample_count": 2}
        ok_sim = run_cdc_simulation(plan, fault="normal")
        self.assertTrue(ok_sim["passed"])
        self.assertGreater(len(ok_sim["frames"]), 4)

        bad_vref = run_cdc_simulation(plan, fault="vref_missing")
        self.assertFalse(bad_vref["passed"])

        bad_crc = run_cdc_simulation(plan, fault="crc")
        self.assertFalse(bad_crc["passed"])


class HttpServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = create_server("127.0.0.1", 0)
        cls.port = cls.srv.server_address[1]
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}") as resp:
            return resp.status, resp.read()

    def _post(self, path, payload):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.read()

    def test_full_api_workflow(self):
        status, health_raw = self._get("/healthz")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(health_raw)["ok"])

        status, html = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Board Debug Agent", html)

        status, ex_raw = self._get("/api/examples")
        self.assertEqual(status, 200)
        examples = json.loads(ex_raw)["examples"]
        self.assertGreaterEqual(len(examples), 3)

        status, ports_raw = self._get("/api/serial/ports")
        self.assertEqual(status, 200)
        self.assertIn("ports", json.loads(ports_raw))

        # Upload PCB via base64 endpoint (tmp117-after.xml has Pin3/Pin4 SCL/SDA swapped)
        xml_bytes = (ROOT / "samples" / "tmp117-after.xml").read_bytes()
        status, parse_raw = self._post("/api/parse-pcb", {
            "filename": "tmp117-after.xml",
            "content_b64": base64.b64encode(xml_bytes).decode("ascii"),
        })
        self.assertEqual(status, 200)
        pcb = json.loads(parse_raw)["pcb"]

        # Generate software + hardware
        status, gen_raw = self._post("/api/generate", {
            "prompt": "测试 TMP117 温度传感器，验证芯片 ID 并输出测试板 PCB",
            "pcb": pcb,
            "options": {"mcu": "RP2040-Zero", "logic_voltage": "3.3V"},
        })
        self.assertEqual(status, 200)
        result = json.loads(gen_raw)["result"]
        self.assertTrue(result["plan"]["sda_scl_swapped"])

        # Simulate
        status, sim_raw = self._post("/api/simulate", {
            "plan": result["plan"],
            "fault": "sda_scl_swapped",
        })
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(sim_raw)["simulation"]["passed"])

        # Export ZIP
        status, zip_bytes = self._post("/api/export-zip", {
            "software_files": result["software"]["files"],
            "hardware_files": result["hardware"]["files"],
            "target_name": "tmp117_test",
            "summary": result["summary"],
        })
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            names = zf.namelist()
            self.assertIn("software/host_test.py", names)
            self.assertIn("hardware/test_fixture.kicad_pcb", names)


if __name__ == "__main__":
    unittest.main()

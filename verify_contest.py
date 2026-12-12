"""Run three reproducible contest cases. All sensor values here are simulated."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from agent_engine import run_codesign_agent
from eda_parser import parse_pcb_upload

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('contest-results'))
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    result = run_codesign_agent('AHT20 I2C 3.3V')
    package = output / 'aht20'
    for relative, content in result['software']['files'].items():
        target = package / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding='utf-8')
    cases = []
    for name, fault in [('aht20_simulation', None), ('crc_fault_rejected', 'crc')]:
        report = output / (name + '.json')
        command = [sys.executable, str(package / 'host_test.py'), '--simulate', '--report', str(report)]
        if fault:
            command += ['--fault', fault]
        process = subprocess.run(command, capture_output=True, text=True)
        data = json.loads(report.read_text(encoding='utf-8'))
        passed = process.returncode == (1 if fault else 0) and data['passed'] is (not bool(fault))
        cases.append({'case': name, 'source': 'simulation', 'passed': passed, 'report': report.name})
    boards = []
    hashes = {}
    for name in ['tmp117-before.tel', 'tmp117-after.xml']:
        raw = (ROOT / 'samples' / name).read_bytes()
        hashes[name] = hashlib.sha256(raw).hexdigest()
        boards.append(parse_pcb_upload(name, raw))
    maps = [
        {pin['signal']: pin['pin'] for pin in board['connectors']['J1']['pins'] if pin['signal'] in ('SDA', 'SCL')}
        for board in boards
    ]
    swapped = maps[0]['SDA'] == maps[1]['SCL'] and maps[0]['SCL'] == maps[1]['SDA']
    cases.append({'case': 'netlist_pin_swap', 'source': 'repository_fixture', 'passed': swapped, 'before': maps[0], 'after': maps[1], 'input_sha256': hashes})
    summary = {'source': 'automated_software_verification', 'hardware_tested': False, 'live_model_tested': False,
               'passed': all(case['passed'] for case in cases), 'cases': cases}
    (output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

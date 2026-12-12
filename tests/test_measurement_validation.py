import unittest
from unittest.mock import patch
from measurement_validation import validate_frames, validate_reply
from serial_bridge import run_hardware_cdc
from agent_engine import run_codesign_agent
from software_generator import generate_software_bundle


def frames():
    result = {'sensor': 'AHT20', 'address': 56, 'temperature_C': 19.28, 'humidity_pct': 52.24, 'crc_ok': True}
    return [
        {'tx': {'v': 1, 'id': 1, 'op': 'info'}, 'rx': {'v': 1, 'id': 1, 'ok': True, 'result': {'protocol': 1}}},
        {'tx': {'v': 1, 'id': 2, 'op': 'read_aht20'}, 'rx': {'v': 1, 'id': 2, 'ok': True, 'result': result}},
    ]


class MeasurementTests(unittest.TestCase):
    def test_bench_profile_matches_purchased_board(self):
        result = run_codesign_agent('AHT20 I2C')
        self.assertEqual(result['plan']['hardware_profile'], 'aht20_bench')
        self.assertEqual(result['plan']['gpio_map']['i2c_sda'], 4)
        self.assertEqual(result['plan']['gpio_map']['i2c_scl'], 5)
        self.assertIn('sda=machine.Pin(4)', result['software']['files']['firmware/main.py'])
        self.assertIn('voltage_measured', result['software']['files']['firmware/protocol.py'])

    def test_generated_firmware_has_executable_board_metadata(self):
        result = run_codesign_agent('TMP117 I2C')
        namespace = {}
        exec(result['software']['files']['firmware/protocol.py'], namespace)
        self.assertEqual(namespace['BOARD_INFO']['protocol'], 'cdc-json-v1')
        self.assertEqual(namespace['read_vref_mv'](), (0, False))
        for path, content in result['software']['files'].items():
            if path.endswith('.py'):
                compile(content, path, 'exec')

    def test_generated_pcb_is_marked_as_unverified(self):
        result = run_codesign_agent('AHT20 I2C')
        self.assertEqual(result['hardware']['status'], 'engineering_draft')
        self.assertFalse(result['hardware']['drc_verified'])

    def test_valid_aht20(self):
        validate_frames(frames(), 1, 'read_aht20')

    def test_missing_measurement_is_not_pass(self):
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            validate_frames(frames()[:1], 1, 'read_aht20')

    def test_wrong_request_id(self):
        data = frames()
        data[1]['rx']['id'] = 1
        with self.assertRaisesRegex(ValueError, 'mismatch'):
            validate_frames(data, 1, 'read_aht20')

    def test_missing_crc_is_not_pass(self):
        data = frames()
        del data[1]['rx']['result']['crc_ok']
        with self.assertRaisesRegex(ValueError, 'crc'):
            validate_frames(data, 1, 'read_aht20')

    def test_invalid_values(self):
        for field, value in [('humidity_pct', 101), ('temperature_C', float('nan')), ('temperature_C', True)]:
            data = frames()
            data[1]['rx']['result'][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                validate_frames(data, 1, 'read_aht20')

    def test_wrong_sensor_is_not_pass(self):
        data = frames()
        data[1]['rx']['result']['sensor'] = 'BMP280'
        with self.assertRaisesRegex(ValueError, 'identity'):
            validate_frames(data, 1, 'read_aht20')

    def test_device_error(self):
        data = frames()
        data[1]['rx'] = {'v': 1, 'id': 2, 'ok': False, 'error': 'crc_mismatch'}
        with self.assertRaisesRegex(ValueError, 'crc_mismatch'):
            validate_frames(data, 1, 'read_aht20')

    def test_backend_rejects_info_only(self):
        with patch('serial_bridge._run_via_pyserial', return_value=frames()[:1]), patch('serial_bridge._run_via_dotnet', return_value=frames()[:1]):
            report = run_hardware_cdc('COM3', count=1)
        self.assertFalse(report['passed'])
        self.assertEqual(report['error'], 'incomplete_measurements')

    def test_backend_accepts_complete_valid_read(self):
        with patch('serial_bridge._run_via_pyserial', return_value=frames()), patch('serial_bridge._run_via_dotnet', return_value=frames()):
            self.assertTrue(run_hardware_cdc('COM3', count=1)['passed'])


if __name__ == '__main__':
    unittest.main()

"""Validate CDC replies before treating serial traffic as measurements."""
import math


def validate_reply(request, reply):
    if not isinstance(reply, dict):
        raise ValueError('invalid_reply')
    if type(reply.get('v')) is not int or reply['v'] != 1 or type(reply.get('id')) is not int or reply['id'] != request['id']:
        raise ValueError('reply_version_or_id_mismatch')
    if reply.get('ok') is not True:
        raise ValueError(str(reply.get('error') or 'device_error'))
    data = reply.get('result')
    if not isinstance(data, dict):
        raise ValueError('missing_result')
    if request['op'] == 'info':
        if data.get('protocol') not in (1, 'cdc-json-v1'):
            raise ValueError('unsupported_device_protocol')
        return
    temp = data.get('temperature_C')
    if type(temp) not in (int, float) or not math.isfinite(temp) or not -50 <= temp <= 150:
        raise ValueError('invalid_temperature')
    if request['op'] == 'read_aht20':
        if data.get('sensor') != 'AHT20' or data.get('address') not in (0x38, '0x38'):
            raise ValueError('invalid_sensor_identity')
        if data.get('crc_ok') is not True:
            raise ValueError('crc_not_verified')
        humidity = data.get('humidity_pct')
        if type(humidity) not in (int, float) or not math.isfinite(humidity) or not 0 <= humidity <= 100:
            raise ValueError('invalid_humidity')
    elif request['op'] == 'read_tmp117':
        if data.get('sensor') != 'TMP117' or data.get('device_id') not in (0x117, '0x0117'):
            raise ValueError('invalid_device_id')
    else:
        raise ValueError('unsupported_measurement')


def validate_frames(frames, count, op):
    if len(frames) != count + 1:
        raise ValueError('incomplete_measurements')
    for index, frame in enumerate(frames):
        request = {'v': 1, 'id': index + 1, 'op': 'info' if index == 0 else op}
        if frame.get('tx') != request:
            raise ValueError('unexpected_request_sequence')
        validate_reply(request, frame.get('rx'))

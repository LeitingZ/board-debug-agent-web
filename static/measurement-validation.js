// Shared by the browser and regression suite. No USB access here.
export function validateReply(request, reply) {
  if (!reply || typeof reply !== 'object' || Array.isArray(reply)) throw new Error('invalid_reply');
  if (reply.v !== 1 || !Number.isInteger(reply.id) || reply.id !== request.id) throw new Error('reply_version_or_id_mismatch');
  if (reply.ok !== true) throw new Error(reply.error || 'device_error');
  const data = reply.result;
  if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Error('missing_result');
  if (request.op === 'info') {
    if (![1, 'cdc-json-v1'].includes(data.protocol)) throw new Error('unsupported_device_protocol');
    return;
  }
  if (!Number.isFinite(data.temperature_C) || data.temperature_C < -50 || data.temperature_C > 150) throw new Error('invalid_temperature');
  if (request.op === 'read_aht20') {
    if (data.sensor !== 'AHT20' || ![0x38, '0x38'].includes(data.address)) throw new Error('invalid_sensor_identity');
    if (data.crc_ok !== true) throw new Error('crc_not_verified');
    if (!Number.isFinite(data.humidity_pct) || data.humidity_pct < 0 || data.humidity_pct > 100) throw new Error('invalid_humidity');
  } else if (request.op === 'read_tmp117') {
    if (data.sensor !== 'TMP117' || ![0x117, '0x0117'].includes(data.device_id)) throw new Error('invalid_device_id');
  } else throw new Error('unsupported_measurement');
}

export function validateFrames(frames, count, op) {
  if (frames.length !== count + 1) throw new Error('incomplete_measurements');
  frames.forEach((frame, index) => {
    const request = {v: 1, id: index + 1, op: index === 0 ? 'info' : op};
    if (!frame.tx || frame.tx.v !== 1 || frame.tx.id !== request.id || frame.tx.op !== request.op) throw new Error('unexpected_request_sequence');
    validateReply(request, frame.rx);
  });
}

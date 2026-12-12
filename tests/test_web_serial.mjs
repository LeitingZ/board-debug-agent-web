import assert from 'node:assert/strict';
import fs from 'node:fs';
const validation = fs.readFileSync('static/measurement-validation.js', 'utf8');
const {validateReply, validateFrames} = await import('data:text/javascript;base64,' + Buffer.from(validation).toString('base64'));
const source = fs.readFileSync('static/app.js', 'utf8');
const start = source.indexOf('async function runViaWebSerial(');
const end = source.indexOf('async function executeHardwareRun(', start);
assert.ok(start >= 0 && end > start);
const functionSource = source.slice(start, end).replace('timeoutMs = 2500', 'timeoutMs = 30');

function makePort(mode) {
  let pending, queued, current;
  const stats = {readerRelease: 0, writerRelease: 0, close: 0};
  const port = {
    readable: null, writable: null,
    async open() {
      port.readable = {getReader() { return {
        async read() {
          if (queued !== undefined) { const text = queued; queued = undefined; return {value: new TextEncoder().encode(text), done: false}; }
          return new Promise(resolve => { pending = resolve; });
        },
        async cancel() { if (pending) { pending({done: true}); pending = null; } },
        releaseLock() { stats.readerRelease++; },
      }; }};
      port.writable = {getWriter() { return {
        async write(bytes) {
          current = JSON.parse(new TextDecoder().decode(bytes));
          if (mode === 'write_error') throw new Error('usb_disconnected');
          if (mode === 'timeout') return;
          const result = current.op === 'info' ? {protocol: 1} :
            {sensor: 'AHT20', address: 56, temperature_C: 19.28, humidity_pct: 52.24, crc_ok: mode !== 'crc'};
          queued = JSON.stringify({v: 1, id: mode === 'wrong_id' ? 99 : current.id, ok: true, result}) + '\n';
        },
        releaseLock() { stats.writerRelease++; },
      }; }};
    },
    async close() { stats.close++; port.readable = null; port.writable = null; },
  };
  return {port, stats};
}
for (const mode of ['normal', 'crc', 'wrong_id', 'timeout', 'write_error']) {
  const {port, stats} = makePort(mode);
  const state = {webSerialPort: port, serialBusy: false};
  const run = new Function('state', 'validateReply', 'validateFrames', functionSource + '; return runViaWebSerial;')(state, validateReply, validateFrames);
  if (mode === 'write_error') await assert.rejects(run({sensors: ['AHT20']}, 1, 0), /usb_disconnected/);
  else {
    const report = await run({sensors: ['AHT20']}, 1, 0);
    assert.equal(report.passed, mode === 'normal', mode);
    if (mode === 'timeout') assert.equal(report.error, 'serial_timeout');
  }
  assert.equal(state.serialBusy, false, mode);
  assert.deepEqual(stats, {readerRelease: 1, writerRelease: 1, close: 1}, mode);
}
assert.throws(() => validateFrames([], 1, 'read_aht20'), /incomplete/);
assert.throws(() => validateReply({id: 1, op: 'read_aht20'}, {v: 1, id: 1, ok: true, result: {sensor: 'AHT20', address: 56, temperature_C: 20, humidity_pct: 101, crc_ok: true}}), /humidity/);
console.log('Web Serial regression suite passed: success, CRC, request ID, timeout, disconnect, cleanup, incomplete data.');

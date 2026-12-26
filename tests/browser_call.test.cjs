const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync(require.resolve('../cam2sip/web/static/call.js'), 'utf8');

test('hanging up before permission and video startup releases late media', async () => {
  let grant, openVideo, revoked;
  let stopped = 0, sockets = 0;
  const permission = new Promise(resolve => { grant = resolve; });
  const CameraCall = vm.runInNewContext(source + '\nCameraCall', {
    clearTimeout,
    location: { protocol: 'https:', host: 'localhost' },
    navigator: { mediaDevices: { getUserMedia: () => permission } },
    URL: { createObjectURL: () => 'blob:camera', revokeObjectURL: url => { revoked = url; } },
    WebSocket: class {
      constructor() { sockets++; }
      close() {}
    },
    window: {
      isSecureContext: true,
      AudioContext: class {
        createGain() { return { connect() {} }; }
        async close() {}
      },
      MediaSource: class {
        static isTypeSupported() { return true; }
        addEventListener(event, callback) { openVideo = callback; }
      },
    },
  });
  const call = new CameraCall('door');
  const starting = call.start({ async play() {} });
  call.stop();
  openVideo();
  grant({ getTracks: () => [{ stop() { stopped++; } }] });
  assert.equal(await starting, 'off');
  assert.equal(stopped, 1);
  assert.equal(sockets, 1);
  assert.equal(revoked, 'blob:camera');
});

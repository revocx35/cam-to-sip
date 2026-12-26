import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from cam2sip.engine import BridgeSession, CameraBusy, Engine
from cam2sip.media import g711
from cam2sip.media.rtp import Pacer
from cam2sip.models import Bridge, Camera
from cam2sip.settings import Settings
from cam2sip.store import Store


@pytest.mark.parametrize("operation", ["dial", "speaker"])
async def test_camera_reserved_until_cancellation(tmp_path, operation):
    store = Store(tmp_path)
    camera = Camera(name="Door", kind="custom", talk_url="rtsp://example.test/audio")
    bridge = Bridge(phone_id="phone", camera_id=camera.id)
    store.config.cameras.append(camera)
    store.config.bridges.append(bridge)
    engine = Engine(Settings(data_dir=str(tmp_path)), store)
    entered = asyncio.Event()

    async def block(*args):
        entered.set()
        await asyncio.Event().wait()

    engine.ua.accounts["phone"] = SimpleNamespace(state="registered", dial=block)
    engine.go2rtc.play = block
    engine.go2rtc.stop_play = AsyncMock()
    task = asyncio.create_task(engine.dial(bridge.id, "600") if operation == "dial"
                               else engine.test_speaker(camera))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        with pytest.raises(CameraBusy):
            await asyncio.wait_for(engine.dial(bridge.id, "601"), 1)
        with pytest.raises(CameraBusy):
            await asyncio.wait_for(engine.test_speaker(camera), 1)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await engine.go2rtc.close()
    assert not engine.busy
    assert not engine.talk_server.sessions
    for item in (camera, bridge):
        item.enabled = False
        with pytest.raises(ValueError, match="disabled"):
            await asyncio.wait_for(engine.dial(bridge.id, "600"), 1)
        item.enabled = True


def test_codec_changes_during_silence_and_prompt():
    call = SimpleNamespace(codec=None, state="active", rtp=Mock(), negotiated=SimpleNamespace(remote_pt=0))
    session = BridgeSession(Mock(), Bridge(phone_id="p", camera_id="c"), call)
    session.pacer = Pacer(session._to_phone, g711.SILENCE["PCMA"])
    call.codec = "PCMU"
    session._to_phone(session.pacer.next_frame())
    call.rtp.send.assert_called_once_with(0, g711.silence("PCMU"), 160)
    prompt = g711.tone("PCMU", 440, 0.04)
    session._play(prompt, "PCMU")
    call.codec = "PCMA"
    call.negotiated.remote_pt = 8
    session._to_phone(session.pacer.next_frame())
    call.rtp.send.assert_called_with(8, g711.convert(prompt[:160], "PCMU", "PCMA"), 160)


async def test_menu_keeps_new_digit_during_disconnect():
    call = SimpleNamespace(codec="PCMA", answered=asyncio.Event())
    session = BridgeSession(Mock(), Bridge(phone_id="p", camera_id="c"), call)
    session.phase = "connected"
    session.pacer = Pacer(session._to_phone, g711.SILENCE["PCMA"])
    session.pacer.push(b"x" * 640)
    session._digits.put_nowait("1")

    async def disconnect():
        session._on_dtmf("2")

    session._disconnect = disconnect
    await session._back_to_menu()
    try:
        assert not session.pacer.buf
        assert session._digits.get_nowait() == "2"
    finally:
        await session.stop()

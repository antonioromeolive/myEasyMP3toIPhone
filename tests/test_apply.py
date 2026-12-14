import asyncio
import threading
from types import SimpleNamespace

import pytest

from myeasymp3toiphone import iphone
from myeasymp3toiphone.gui.iphone_panel import IPhonePanel
from myeasymp3toiphone.pending import Pending, SEND


def test_every_session_uses_the_queued_phone(tmp_path, monkeypatch):
    devices = [SimpleNamespace(is_usb=True, serial="A")]
    connections = []

    async def listed():
        return devices

    async def connect(serial, **kwargs):
        connections.append(serial)
        return SimpleNamespace(short_info={"DeviceName": "Stesso nome"}, display_name="Modello", close=close)

    async def close():
        pass

    monkeypatch.setattr(iphone, "driver_available", lambda: True)
    monkeypatch.setattr(iphone, "list_devices", listed)
    monkeypatch.setattr(iphone, "create_using_usbmux", connect)
    token = iphone.target_device.set("")
    try:
        queue = Pending(tmp_path)
        queue.device_id = iphone.get_device_info().device_id
        queue.set(tmp_path / "uno.mp3", SEND)
        queue.save()
        devices.insert(0, SimpleNamespace(is_usb=True, serial="B"))
        with pytest.raises(iphone.IPhoneError, match="un solo iPhone"):
            iphone.get_device_info()
        iphone.get_device_info(Pending(tmp_path).device_id)
        asyncio.run(iphone._open_lockdown())
        devices.pop()
        with pytest.raises(iphone.IPhoneError, match="anteprima"):
            asyncio.run(iphone._open_lockdown())
        assert connections == ["A", "A", "A"] and Pending(tmp_path).total() == 1
    finally:
        iphone.target_device.reset(token)


@pytest.mark.parametrize("outcome", ["ok", "error", "cancel"])
def test_download_only_cleans_its_own_folder(tmp_path, monkeypatch, outcome):
    existing = tmp_path / ".salvataggio_iphone"
    existing.mkdir()
    original = existing / "originale.mp3"
    original.write_bytes(b"originale")

    def download(items, temp, progress, cancel):
        assert temp.parent == tmp_path and temp != existing
        (temp / "parziale.mp3").write_bytes(b"parziale")
        if outcome == "error":
            raise iphone.IPhoneError("disconnesso")
        if outcome == "cancel":
            cancel.set()
        return iphone.TransferReport([], [], [], cancel.is_set()), []

    def run(title, work, done):
        if outcome == "error":
            with pytest.raises(iphone.IPhoneError):
                work(None, threading.Event())
        else:
            work(None, threading.Event())

    monkeypatch.setattr(iphone, "download_music", download)
    window = SimpleNamespace(registry=None, runner=SimpleNamespace(run=run))
    panel = SimpleNamespace(_window=window, _connected=True, _after_save=None)
    IPhonePanel._save_to(panel, [], tmp_path)
    assert list(tmp_path.iterdir()) == [existing]
    assert original.read_bytes() == b"originale"

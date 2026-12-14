import threading
from types import SimpleNamespace

import pytest

from myeasymp3toiphone import iphone
from myeasymp3toiphone.gui.iphone_panel import IPhonePanel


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

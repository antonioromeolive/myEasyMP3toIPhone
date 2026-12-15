import asyncio
import threading
from types import SimpleNamespace

import pytest

from myeasymp3toiphone import iphone, phone_actions
from myeasymp3toiphone.gui.iphone_panel import IPhonePanel
from myeasymp3toiphone.pending import Pending, REPLACE, SEND, active_queue


@pytest.mark.parametrize("stage", ["before", "deleted", "sent"])
def test_restart_after_replacement_interruption(tmp_path, monkeypatch, stage):
    from myeasymp3toiphone.library import Track
    from myeasymp3toiphone.phone_library import PhoneTrack
    from myeasymp3toiphone.tags import TrackTags
    tags = TrackTags(title="Uno", album="Disco", artist="Gruppo")
    phone = PhoneTrack(1, "uno.mp3", 1, 1, tags, sync_id=11)
    track = Track(tmp_path / "uno.mp3", tags)
    track.path.write_bytes(phone_actions.SERVICE_FRAME * 400)
    queue = Pending(tmp_path)
    queue.set_phone(1, REPLACE, track.path)
    queue.save()
    present = [phone]

    async def delete(ids, progress, report, registry, home):
        if stage != "before":
            present.clear()
        if stage != "sent":
            raise iphone.IPhoneError("interrotto")

    async def wait_gone(*args, **kwargs):
        return set(), set(), set()

    async def send(items, *args):
        items[0].sent_as = 21
        active_queue.get().checkpoint(items)
        present.append(PhoneTrack(2, "nuovo.mp3", 1, 1, tags, sync_id=21))
        raise iphone.IPhoneError("interrotto")

    monkeypatch.setattr(phone_actions, "_delete_batches", delete)
    monkeypatch.setattr(phone_actions, "_wait_gone", wait_gone)
    monkeypatch.setattr(phone_actions, "_send_batches", send)
    token = active_queue.set(queue)
    try:
        with pytest.raises(iphone.IPhoneError):
            phone_actions.replace_tracks([(phone, track)], None, home=tmp_path)
    finally:
        active_queue.reset(token)
    reloaded = Pending(tmp_path)
    assert reloaded.needs_refresh
    reloaded.recover(present)
    assert Pending(tmp_path).get(track.path) == {"before": REPLACE, "deleted": SEND, "sent": ""}[stage]


def test_failed_final_refresh_keeps_only_missing_upload(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone.gui.main_window import MainWindow
    from myeasymp3toiphone.library import Track
    from myeasymp3toiphone.pending import Job, file_key
    from myeasymp3toiphone.tags import TrackTags
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(MainWindow, "_startup", lambda self: None)
    window = MainWindow()
    panel = window.iphone_panel
    panel._connected = True
    tracks = [Track(tmp_path / f"{name}.mp3", TrackTags(title=name)) for name in ("Uno", "Due")]
    jobs = [Job(file_key(track.path), SEND, track=track) for track in tracks]
    for track in tracks:
        window.pending.set(track.path, SEND)

    def refresh():
        saved = Pending(window.pending.home)
        assert saved.total() == 1 and saved.get(tracks[1].path) == SEND
        raise iphone.IPhoneError("scollegato")

    def run(title, work, done, failed):
        done(work(lambda *_: None, threading.Event()))
        return True

    monkeypatch.setattr(window.runner, "run", run)
    monkeypatch.setattr(iphone, "post_sync_finished", lambda: True)
    monkeypatch.setattr(iphone, "list_music_app_playlists", refresh)
    monkeypatch.setattr(phone_actions, "send_tracks", lambda *_: phone_actions.ActionReport(
        done=1, sent_tracks=tracks[:1], lost_tracks=tracks[1:]))
    try:
        panel._run_jobs(jobs, tracks, [], [], [], [], False, None)
        assert not panel.connected and window.pending.total() == 1
        assert Pending(window.pending.home).get(tracks[1].path) == SEND
    finally:
        window._exit_checked = True
        window.close()
        app.processEvents()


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


@pytest.mark.parametrize("answer", ["yes", "no"])
def test_another_phone_empties_the_queue_only_after_the_warning(tmp_path, monkeypatch, answer):
    """La coda è per l'iPhone A (anche messa a telefono scollegato: vale l'ultimo collegato) ed è collegato B: un
    avviso che nomina i due telefoni, senza leggere la musica di B. Sì: la coda si svuota e B si connette; no: la
    coda resta per A e B resta scollegato."""
    from PySide6.QtWidgets import QApplication, QMessageBox
    from myeasymp3toiphone.gui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(MainWindow, "_startup", lambda self: None)
    window = MainWindow()
    panel = window.iphone_panel
    window.pending.device_id = "id-a"
    window.pending.device_name = "iPhone A"
    window.pending.set(tmp_path / "uno.mp3", SEND)
    window._save_pending()
    phone_b = iphone.DeviceInfo(name="iPhone B", model="Modello", ios_version="18", device_id="id-b")
    asked = []
    read = []

    def device_info(expected=""):
        if expected == "id-a":
            raise iphone.IPhoneError(iphone.WRONG_DEVICE)
        return phone_b

    def warning(_parent, _title, text, *_args):
        asked.append(text)
        return QMessageBox.Yes if answer == "yes" else QMessageBox.No

    def run(title, work, done, failed):
        done(work(lambda *_: None, threading.Event()))
        return True

    monkeypatch.setattr(iphone, "get_device_info", device_info)
    monkeypatch.setattr(iphone, "list_music_app_playlists", lambda: read.append(1) or ([], []))
    monkeypatch.setattr(iphone, "sync_registry", lambda *_: window.registry)
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(warning))
    monkeypatch.setattr(window.runner, "run", run)
    try:
        panel.connect_device()
        assert len(asked) == 1 and "«iPhone A»" in asked[0] and "iPhone B" in asked[0]
        saved = Pending(window.pending.home)
        if answer == "yes":
            assert read == [1] and panel.connected
            assert saved.total() == 0 and saved.device_id == "id-b" and saved.device_name == "iPhone B"
        else:
            assert read == [] and not panel.connected
            assert saved.total() == 1 and saved.device_id == "id-a" and saved.device_name == "iPhone A"
            assert "iPhone A" in panel._status.text()
    finally:
        window._exit_checked = True
        window.close()
        app.processEvents()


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


def test_save_from_iphone_tells_saved_present_and_not_saved_apart(tmp_path):
    """Copia da iPhone a PC per fasi: un brano scaricato ma non salvato (nella cartella un file diverso con lo stesso
    nome, che non si tocca, o un annullamento) non risulta copiato né "già presente"."""
    from myeasymp3toiphone.gui.iphone_panel import SaveOutcome, classify_saved, save_text
    from myeasymp3toiphone.library import CopyReport, Track, copy_organized, target_relative_path
    from myeasymp3toiphone.phone_library import PhoneTrack
    from myeasymp3toiphone.tags import TrackTags
    temp = tmp_path / "scaricati"
    temp.mkdir()
    target = tmp_path / "Musica"
    by_local = {}
    tracks = []
    for pid, title in enumerate(["Nuovo", "Uguale", "Diverso"], start=1):
        tags = TrackTags(title=title, artist="Gruppo Finto", album="Disco")
        item = PhoneTrack(pid=pid, remote_path=f"/F01/{pid}.mp3", size=4, length=1.0, tags=tags)
        local = temp / f"{pid}.mp3"
        local.write_bytes(title.encode())
        track = Track(path=local, tags=tags.copy())
        by_local[str(local)] = item
        tracks.append(track)
    for track, content in ((tracks[1], b"Uguale"), (tracks[2], b"un altro brano")):
        existing = target / target_relative_path(track)
        existing.parent.mkdir(parents=True, exist_ok=True)
        existing.write_bytes(content)
    lost = temp / "4.mp3"                                    # scaricato, poi l'annullamento prima della cartella
    lost.write_bytes(b"perso")
    by_local[str(lost)] = PhoneTrack(pid=4, remote_path="/F01/4.mp3", size=5, length=1.0,
                                     tags=TrackTags(title="Perso", artist="Gruppo Finto", album="Disco"))
    report = copy_organized(tracks, target, move=True, overwrite=False)
    outcome = SaveOutcome(requested=5, downloaded=4, not_downloaded=[("Mancante", "disconnesso")])
    classify_saved(by_local, report, {}, {}, outcome)
    assert [item.tags.title for item, _path in outcome.saved] == ["Nuovo"]
    assert [item.tags.title for item, _path in outcome.present] == ["Uguale"]
    reasons = dict(outcome.not_saved)
    assert reasons["Gruppo Finto — Diverso"].startswith("nella cartella c'è già un file diverso con lo stesso nome")
    assert reasons["Gruppo Finto — Perso"] == "operazione annullata prima di salvarlo nella cartella"
    assert (target / target_relative_path(tracks[2])).read_bytes() == b"un altro brano"   # non toccato
    text = save_text(outcome, target)
    assert "Dall'iPhone: 5 brani scelti, 4 scaricati." in text
    assert "• salvati come file nuovi: 1" in text and "• non salvati: 2" in text
    assert "• già presenti, con lo stesso audio (non riscritti): 1" in text
    assert "Non scaricati dall'iPhone:\nMancante: disconnesso" in text
    empty = SaveOutcome()
    classify_saved({}, CopyReport(), {}, {}, empty)
    assert empty.saved == [] and empty.not_saved == []

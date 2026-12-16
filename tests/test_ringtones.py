# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Le suonerie: i .m4r sul PC (ffmpeg solo se c'è: altrimenti quei test si saltano), le operazioni e una sessione
Ringtone con un iPhone simulato, il catalogo dell'host, l'elenco dell'iPhone, la coda e Applica. Valori inventati."""

import array
import asyncio
import plistlib
from datetime import datetime
from pathlib import Path

import pytest

from conftest import write_mp3
from myeasymp3toiphone import phone_ringtones as pr, phone_sync as ps, ringtones
from myeasymp3toiphone.config import AppSettings
from myeasymp3toiphone.pending import RING_DELETE, RING_SEND, SEND, Job, Pending
from test_phone_sync import FIXTURES, FakeAfc, _prefs

FFMPEG = ringtones.find_ffmpeg()
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg non installato")


# --------------------------------------------------------------------------- PC

def test_peaks_and_selection():
    samples = array.array("h", [0, 16384, -32768, 100] * 10)
    peaks = ringtones.peaks_from_pcm(samples.tobytes(), 4)
    assert len(peaks) == 4 and max(peaks) == 1.0 and min(peaks) >= 0.5
    assert ringtones.peaks_from_pcm(b"", 10) == []
    assert ringtones.clamp_selection(10, 80, 200) == (10, 10 + ringtones.MAX_SECONDS)   # al massimo ~40 s
    assert ringtones.clamp_selection(-5, 3, 200) == (0, 3)
    assert ringtones.clamp_selection(190, 230, 200) == (190, 200)                       # dentro il brano
    assert ringtones.alert_selection(10, 200) == (10, 10 + ringtones.ALERT_SECONDS)     # Avviso breve
    assert ringtones.alert_selection(198, 200) == (200 - ringtones.ALERT_SECONDS, 200)  # torna indietro
    assert ringtones.alert_selection(0, 2.5) == (0, 2.5)                                # brano più corto


def test_ffmpeg_commands(tmp_path):
    ffmpeg = Path("ffmpeg.exe")
    fades = ringtones.Effects(fade_in=0.5, fade_out=2.0)
    command = ringtones.ringtone_command(ffmpeg, Path("brano.mp3"), Path("s.m4r"), 12.5, 40.5, fades, "Prova")
    assert "-n" in command                                       # mai sopra un file che c'è
    assert command[command.index("-ss") + 1] == "12.500" and command[command.index("-t") + 1] == "28.000"
    assert command[command.index("-af") + 1] == "afade=t=in:st=0:d=0.50,afade=t=out:st=26.00:d=2.00"
    assert command[command.index("-f") + 1] == "ipod" and "title=Prova" in command
    plain = ringtones.preview_command(ffmpeg, Path("brano.mp3"), Path("p.wav"), 0, 10, ringtones.Effects())
    assert "-af" not in plain and plain[-1] == "p.wav"


def test_volume_and_rising_volume_filters():
    louder = ringtones._filters(30, ringtones.Effects(gain_db=4))
    assert louder == ["volume=+4.0dB", "alimiter=limit=0.95:level=false"]       # alzando: il limitatore
    assert ringtones._filters(30, ringtones.Effects(gain_db=-3)) == ["volume=-3.0dB"]
    steps = ringtones.Effects(rise_from=30, rise_seconds=20, rise_step=5, fade_out=2)
    assert ringtones._filters(30, steps) == [
        "volume='pow(min(1,0.300+0.700*floor(t/5.00)*5.00/20.00),2)':eval=frame",
        "afade=t=out:st=28.00:d=2.00"]
    smooth = ringtones.Effects(rise_from=50, rise_seconds=10)
    assert ringtones._filters(30, smooth) == ["volume='pow(min(1,0.500+0.500*t/10.00),2)':eval=frame"]
    assert ringtones.rise_levels(steps) == [(0.0, 30), (5.0, 48), (10.0, 65), (15.0, 82), (20.0, 100)]
    assert ringtones.rise_levels(smooth) == [(0.0, 50), (10.0, 100)]
    assert ringtones.rise_levels(ringtones.Effects()) == []
    # Normalizza alza solo i pezzi piani, al massimo di MAX_BOOST; mai abbassa
    assert ringtones.normalize_boost(-15.0) == 4.0
    assert ringtones.normalize_boost(-40.0) == ringtones.MAX_BOOST
    assert ringtones.normalize_boost(-8.0) == 0.0 and ringtones.normalize_boost(None) == 0.0


def test_find_ffmpeg(tmp_path, monkeypatch):
    exe = tmp_path / "bin" / "ffmpeg.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    assert ringtones.find_ffmpeg(str(exe)) == exe
    assert ringtones.find_ffmpeg(str(exe.parent)) == exe        # anche la cartella
    assert ringtones.find_ffmpeg(str(tmp_path / "manca.exe")) is None
    monkeypatch.setattr(ringtones.shutil, "which", lambda name: None)
    assert ringtones.find_ffmpeg("") is None


def test_unique_target_rename_and_trash_rules(tmp_path):
    folder = tmp_path / "Suonerie"
    folder.mkdir()
    (folder / "Prova.m4r").write_bytes(b"x")
    assert ringtones.unique_target(folder, "Prova") == folder / "Prova (2).m4r"
    assert ringtones.unique_target(folder, "a/b:c") == folder / "a_b_c.m4r"
    renamed = ringtones.rename_ringtone(folder / "Prova.m4r", folder, "Nuova")
    assert renamed == folder / "Nuova.m4r" and renamed.exists()
    (folder / "Altra.m4r").write_bytes(b"y")
    with pytest.raises(ringtones.RingtoneError):
        ringtones.rename_ringtone(folder / "Altra.m4r", folder, "Nuova")      # c'è già
    other = tmp_path / "Musica" / "brano.m4r"
    other.parent.mkdir()
    other.write_bytes(b"z")
    with pytest.raises(ringtones.RingtoneError):
        ringtones.rename_ringtone(other, folder, "x")                         # fuori dalla cartella delle suonerie
    assert ringtones.in_folder(folder / "Altra.m4r", folder) and not ringtones.in_folder(other, folder)
    broken = ringtones.read_ringtone(folder / "Altra.m4r")
    assert broken.name == "Altra" and broken.error


def test_trash_preview_lists_all_and_only_approved_ringtones(tmp_path, monkeypatch):
    from PySide6.QtCore import QFile
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone.gui.main_window import MainWindow
    from myeasymp3toiphone.gui.widgets import TrashDialog
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        panel = window.ringtones_panel
        paths = [tmp_path / f"Test & {i}.m4r" for i in range(18)]
        outside = tmp_path / "altro" / "fuori.m4r"
        outside.parent.mkdir()
        items = []
        for path in paths + [outside, tmp_path / "musica.mp3"]:
            path.touch()
            items.append(ringtones.RingtoneFile(path, path.stem))
        monkeypatch.setattr(panel, "folder", lambda: tmp_path)
        monkeypatch.setattr(panel, "_selected_pc", lambda: items)
        monkeypatch.setattr(panel, "refresh_pc", lambda: None)
        trashed = []
        monkeypatch.setattr(QFile, "moveToTrash", staticmethod(lambda path: trashed.append(path) or True))

        def confirm(dialog):
            assert not trashed
            assert dialog.files.toPlainText().splitlines() == [str(p) for p in paths]
            return TrashDialog.Accepted

        monkeypatch.setattr(TrashDialog, "exec", confirm)
        panel._trash()
        assert trashed == [str(p) for p in paths]
    finally:
        window.close()
        app.processEvents()


def test_same_ringtone_and_settings(tmp_path, monkeypatch):
    assert ringtones.same_ringtone("Money", 30000, "money ", 30400)
    assert not ringtones.same_ringtone("Money", 30000, "Money", 26000)
    assert ringtones.same_ringtone("Money", 30000, "Money", 0)               # durata sconosciuta
    monkeypatch.setenv("CARTELLA_PROVA", str(tmp_path))
    settings = AppSettings(ringtone_folder="$CARTELLA_PROVA/Suonerie")
    assert settings.ringtone_path() == tmp_path / "Suonerie"
    assert AppSettings().ringtone_path() is None


@needs_ffmpeg
def test_create_ringtone_with_ffmpeg(tmp_path):
    source = tmp_path / "brano.m4a"
    ringtones._run_ffmpeg([str(FFMPEG), "-v", "error", "-nostdin", "-f", "lavfi", "-i", "sine=frequency=440:duration=60",
                           "-c:a", "aac", str(source)])
    total, peaks = ringtones.waveform(FFMPEG, source, 100)
    assert 59 < total < 61 and len(peaks) == 100 and max(peaks) > 0.1
    folder = tmp_path / "Suonerie"
    made = ringtones.create_ringtone(FFMPEG, source, folder, 5, 25, ringtones.Effects(fade_in=0.5, fade_out=2),
                                     "La mia suoneria")
    assert made == folder / "La mia suoneria.m4r"
    facts = ringtones.read_ringtone(made)
    assert facts.name == "La mia suoneria" and 19500 < facts.duration_ms < 20500 and not facts.error
    second = ringtones.create_ringtone(FFMPEG, source, folder, 0, 10, ringtones.Effects(), "La mia suoneria")
    assert second.name == "La mia suoneria (2).m4r"                         # il primo file non si tocca
    assert [item.name for item in ringtones.list_folder(folder)] == ["La mia suoneria", "La mia suoneria"]
    with pytest.raises(ringtones.RingtoneError):
        ringtones.create_ringtone(FFMPEG, source, folder, 0, 45, ringtones.Effects(), "Troppo lunga")
    preview = ringtones.make_preview(FFMPEG, source, 1, 3, ringtones.Effects())
    assert preview.stat().st_size > 1000
    preview.unlink()
    # una suoneria riaperta e accorciata, con tutti gli effetti: un file nuovo, quella di partenza non cambia
    before = made.read_bytes()
    effects = ringtones.Effects(fade_out=1, normalize=True, gain_db=2, rise_from=30, rise_seconds=6, rise_step=2)
    shorter = ringtones.create_ringtone(FFMPEG, made, folder, 2, 12, effects, "La mia suoneria")
    assert shorter.name == "La mia suoneria (3).m4r" and made.read_bytes() == before
    assert 9500 < ringtones.read_ringtone(shorter).duration_ms < 10500
    loudness = ringtones.measure_loudness(FFMPEG, source, 0, 10)
    assert loudness is not None and -40 < loudness < 0


# --------------------------------------------------------------------------- operazioni e sessione

def test_ringtone_operations():
    insert = ps.insert_ringtone(7, "  Money ", 30000, "0123456789ABCDEF")
    assert insert == {"operation": "insert_track", "pid": 7,
                      "item": {"title": "Money", "sort_name": "Money", "is_ringtone": True, "total_time_ms": 30000},
                      "ringtone_info": {"guid": "0123456789ABCDEF"}}
    for pid, ms, guid in ((0, 1000, "0123456789ABCDEF"), (7, 41000, "0123456789ABCDEF"), (7, 1000, "xyz")):
        with pytest.raises(ps.PhoneSyncError):
            ps.insert_ringtone(pid, "X", ms, guid)
    delete = ps.delete_ringtone(7, "/iTunes_Control/Ringtones/ABCD.m4r")
    assert delete["device_path"] == delete["path"] == "/iTunes_Control/Ringtones/ABCD.m4r"
    with pytest.raises(ps.PhoneSyncError):
        ps.delete_ringtone(7, "/Purchases/import_1.m4r")          # fatta sull'iPhone: non si toglie
    request = ps.requesting_ringtone_sync(ps.parse_prefs(_prefs()), "PC", 3)
    assert request["Params"]["Dataclasses"] == ["Ringtone", "Keybag"]
    assert request["Params"]["DataclassAnchors"] == {"Ringtone": "3"}       # niente Media
    finished = ps.finished_ringtone_metadata(4)["Params"]
    assert finished == {"DataclassAnchors": {"Ringtone": "4"}, "SyncTypes": {"Ringtone": 1, "Keybag": 1}}
    assert len(pr.new_guid()) == 16


class RingAfc(FakeAfc):
    async def rm(self, path):
        self.log.append(("toglie", path))
        del self.files[path]


class RingPhone:
    """Il servizio com.apple.atc di un iPhone per una sessione Ringtone (come quella vera del 26/11/2026)."""

    def __init__(self, afc, reply, anchor="2"):
        self.afc = afc
        self.reply = reply
        self.anchor = anchor
        self.sent = []
        self.queue = []

    async def send_plist(self, message, endianity, fmt):
        self.sent.append(message)
        command = message["Command"]
        if command == "Ping":
            self.queue += [{"Command": "Pong"},
                           {"Command": "Capabilities", "Params": {"GrappaSupportInfo": {
                               "version": 1, "deviceType": 0, "protocolVersion": 1}}},
                           {"Command": "AssetMetrics", "Params": {"Ringtone": {"_Count": 2}}},
                           {"Command": "SyncAllowed", "Params": {"ManualSync": True, "DataProtected": False,
                                                                 "EducationModeEnabled": False,
                                                                 "DisabledAssetTypes": []}}]
        elif command == "RequestingSync":
            self.queue += [{"Command": "ReadyForSync", "Session": 2, "Params": {
                "DataclassAnchors": {"Ringtone": self.anchor}, "DeviceInfo": {"Grappa": self.reply}}}]
        elif command == "FinishedSyncingMetadata":
            operations = plistlib.loads(self.afc.files[ps.RINGTONE_OPERATIONS_PATH])["operations"]
            manifest = []
            for operation in operations:
                if operation["operation"] == "insert_track":
                    manifest.append({"AssetID": str(operation["pid"]), "AssetType": "Unknown", "IsDownload": True})
                else:
                    name = operation["path"].lstrip("/")
                    self.afc.files.pop(name, None)            # l'iPhone toglie il file subito
            if manifest:
                self.queue.append({"Command": "AssetManifest", "Params": {"AssetManifest": {"Ringtone": manifest}}})
            else:
                self.queue.append({"Command": "SyncFinished"})
        elif command == "FileComplete":
            params = message["Params"]
            self.afc.files[params["AssetPath"]] = self.afc.files.pop(ps.RINGTONE_AIRLOCK + "/" + params["AssetID"])
            self.queue.append({"Command": "SyncFinished"})

    async def recv_plist(self, endianity):
        return self.queue.pop(0)

    async def close(self):
        pass


class RingLockdown:
    def __init__(self, phone):
        self.phone = phone

    async def start_lockdown_service(self, name):
        assert name == ps.ATC_SERVICE
        return self.phone

    async def close(self):
        pass


def _reply():
    result = plistlib.loads((FIXTURES / "grappa-fixed-vectors.plist").read_bytes())[0]["reply"]
    return result


def _ring_files(anchor="2"):
    files = {ps.RINGTONE_ANCHOR_PATH: plistlib.dumps({"syncAnchor": anchor}),
             ps.RINGTONE_SYNC + "/Sync_00000000.plist": plistlib.dumps({"revision": 2, "operations": []}),
             ps.RINGTONE_SYNC + "/Sync_00000000.plist.cig2": b"vecchia firma",
             ps.PREFS_PATH: _prefs()}
    return files


def test_ringtone_session_sends_and_cleans_old_files(tmp_path, monkeypatch):
    import pymobiledevice3.services.afc as afc_module
    afc = RingAfc(_ring_files())
    phone = RingPhone(afc, _reply())
    monkeypatch.setattr(afc_module, "AfcService", lambda _lockdown: afc)
    audio = tmp_path / "s.m4r"
    audio.write_bytes(b"audio della suoneria")
    operation = ps.insert_ringtone(101, "Prova", 8000, "0123456789ABCDEF")
    upload = ps.Upload(101, audio, ps.RINGTONE_FOLDER + "/ABCD.m4r")
    report = asyncio.run(ps.run_ringtone_session(RingLockdown(phone), ps.parse_prefs(_prefs()), "PC", [operation],
                                                 [upload], datetime(2026, 11, 26, 12, 0, 0)))
    assert (report.anchor_before, report.anchor_after, report.uploaded) == (2, 3, ["101"])
    assert ("toglie", ps.RINGTONE_SYNC + "/Sync_00000000.plist.cig2") in afc.log   # i resti già applicati
    staged = plistlib.loads(afc.files[ps.RINGTONE_OPERATIONS_PATH])
    assert staged["revision"] == 3 and staged["operations"] == [operation]       # niente update_db_info
    assert afc.files[ps.RINGTONE_SIGNATURE_PATH] == ps.Signer(_reply()).sign(afc.files[ps.RINGTONE_OPERATIONS_PATH])
    assert afc.files[ps.RINGTONE_FOLDER + "/ABCD.m4r"] == b"audio della suoneria"
    commands = [m["Command"] for m in phone.sent]
    assert commands == ["Ping", "RequestingSync", "FinishedSyncingMetadata", "FileComplete"]
    assert phone.sent[3]["Params"]["Dataclass"] == "Ringtone"
    assert not any(name.startswith(ps.SYNC_MEDIA) for name in afc.files)         # la musica non si tocca


def test_ringtone_session_refuses_unfinished_sync_and_other_anchor(monkeypatch):
    import pymobiledevice3.services.afc as afc_module
    files = _ring_files()
    files[ps.RINGTONE_SYNC + "/Sync_00000000.plist"] = plistlib.dumps({"revision": 5, "operations": []})
    afc = RingAfc(files)
    phone = RingPhone(afc, _reply())
    monkeypatch.setattr(afc_module, "AfcService", lambda _lockdown: afc)
    delete = ps.delete_ringtone(9, "/iTunes_Control/Ringtones/ABCD.m4r")
    with pytest.raises(ps.PhoneSyncError):
        asyncio.run(ps.run_ringtone_session(RingLockdown(phone), ps.parse_prefs(_prefs()), "PC", [delete], [],
                                            datetime(2026, 11, 26)))
    assert phone.sent == [] and afc.log == []
    afc = RingAfc(_ring_files())
    phone = RingPhone(afc, _reply(), anchor="7")
    monkeypatch.setattr(afc_module, "AfcService", lambda _lockdown: afc)
    with pytest.raises(ps.PhoneSyncError):
        asyncio.run(ps.run_ringtone_session(RingLockdown(phone), ps.parse_prefs(_prefs()), "PC", [delete], [],
                                            datetime(2026, 11, 26)))
    assert "FinishedSyncingMetadata" not in [m["Command"] for m in phone.sent]
    assert ps.RINGTONE_OPERATIONS_PATH not in afc.files


# --------------------------------------------------------------------------- l'iPhone: elenco e Applica

def test_catalog_round_trip():
    data = pr.catalog_bytes({"ABCD.m4r": ("Money", 12, "0123456789ABCDEF", 30000)})
    assert b"<?xml" in data
    assert pr.parse_catalog(data) == {"ABCD.m4r": ("Money", 12, "0123456789ABCDEF", 30000)}
    assert pr.parse_catalog(b"rovinato") == {}


def test_list_on_phone_three_kinds():
    files = {pr.CATALOG_PATH: pr.catalog_bytes({"ABCD.m4r": ("Mia", 12, "0123456789ABCDEF", 8000),
                                                "SPAR.m4r": ("Sparita", 13, "0123456789ABCDE0", 1000)}),
             ps.RINGTONE_FOLDER + "/ABCD.m4r": b"a",
             ps.RINGTONE_FOLDER + "/LXGU.m4r": b"resto",
             pr.PURCHASES_CATALOG_PATH: plistlib.dumps({"Ringtones": {"import_1.m4r": {"Name": "Money",
                                                                                          "GUID": "G"}}}),
             pr.PURCHASES_FOLDER + "/import_1.m4r": b"b"}
    items = asyncio.run(pr.list_on_phone(FakeAfc(files)))
    kinds = [(item.name, item.origin, item.removable) for item in items]
    assert kinds == [("Mia", pr.ORIGIN_COMPUTER, True), ("Money", pr.ORIGIN_PHONE, False),
                     ("LXGU", pr.ORIGIN_LEFTOVER, False)]                     # la sparita (senza file) no
    assert items[0].path == "/iTunes_Control/Ringtones/ABCD.m4r" and items[0].pid == 12


def test_apply_batch_updates_the_host_catalog(tmp_path, monkeypatch):
    import pymobiledevice3.services.afc as afc_module
    files = _ring_files()
    files[pr.CATALOG_PATH] = pr.catalog_bytes({"OLDX.m4r": ("Vecchia", 55, "0123456789ABCDEF", 9000)})
    files[ps.RINGTONE_FOLDER + "/OLDX.m4r"] = b"vecchia"
    afc = RingAfc(files)
    phone = RingPhone(afc, _reply())
    monkeypatch.setattr(afc_module, "AfcService", lambda _lockdown: afc)
    audio = tmp_path / "Nuova.m4r"
    audio.write_bytes(b"nuova")
    report = pr.ActionReport()
    sends = [pr.RingtoneSend("suoneria:x", audio, "Nuova", 8000)]
    old = pr.PhoneRingtone("Vecchia", "/iTunes_Control/Ringtones/OLDX.m4r", pr.ORIGIN_COMPUTER, 55)
    deletes = [pr.RingtoneDelete("suoneria_iphone:oldx.m4r", old)]
    asyncio.run(pr._apply_batch(RingLockdown(phone), ps.parse_prefs(_prefs()), sends, deletes, report))
    assert sorted(report.done_keys) == ["suoneria:x", "suoneria_iphone:oldx.m4r"] and not report.errors
    catalog = pr.parse_catalog(afc.files[pr.CATALOG_PATH])
    assert list(catalog.values())[0][0] == "Nuova" and "OLDX.m4r" not in catalog
    operations = plistlib.loads(afc.files[ps.RINGTONE_OPERATIONS_PATH])["operations"]
    assert [operation["operation"] for operation in operations] == ["delete_track", "insert_track"]


# --------------------------------------------------------------------------- coda e Applica

def test_pending_ringtones_round_trip(tmp_path):
    pending = Pending(tmp_path)
    m4r = tmp_path / "Prova.m4r"
    m4r.write_bytes(b"x")
    pending.set_ringtone(m4r, RING_SEND)
    ringtone = pr.PhoneRingtone("Vecchia", "/iTunes_Control/Ringtones/OLDX.m4r", pr.ORIGIN_COMPUTER, 55)
    pending.set_phone_ringtone(ringtone, RING_DELETE)
    pending.save()
    again = Pending(tmp_path)
    assert again.ringtone_action(m4r) == RING_SEND and again.phone_ringtone_action("OLDX.m4r") == RING_DELETE
    assert again.counts()[RING_SEND] == 1 and again.total() == 2
    # già sull'iPhone; e la suoneria da togliere che sull'iPhone non c'è più
    assert again.reconcile_ringtones(lambda path: True, []) == 2 and again.total() == 0
    again.set_ringtone(m4r, RING_SEND)
    m4r.unlink()
    assert again.reconcile_ringtones(lambda path: False) == 1          # il file non c'è più


def test_apply_dialog_texts_and_done_jobs():
    pytest.importorskip("PySide6")
    from myeasymp3toiphone.gui.apply_dialog import describe, summary
    from myeasymp3toiphone.gui.iphone_panel import done_jobs
    from myeasymp3toiphone.phone_actions import ActionReport
    pc = ringtones.RingtoneFile(Path("C:/Suonerie/Prova.m4r"), "Prova", 28000)
    phone = pr.PhoneRingtone("Vecchia", "/iTunes_Control/Ringtones/OLDX.m4r", pr.ORIGIN_COMPUTER, 55)
    jobs = [Job("suoneria:a", RING_SEND, track=pc), Job("suoneria:b", RING_SEND, track=pc),
            Job("suoneria_iphone:oldx.m4r", RING_DELETE, phone=phone)]
    assert summary(jobs) == ("2 suonerie da inviare da PC a iPhone · 1 suoneria da eliminare "
                             "dall'iPhone")
    assert describe(jobs[0]) == ("♪ Prova", "0:28 · Prova.m4r")
    assert describe(jobs[2]) == ("♪ Vecchia", "OLDX.m4r")
    report = ActionReport(done_keys=["suoneria:b"])
    assert done_jobs(jobs + [Job("file:x", SEND, track=pc)], report) == [jobs[1]]


def test_dialog_waits_visibly_while_ffmpeg_creates(tmp_path, monkeypatch):
    """Crea la suoneria: ffmpeg in sottofondo; intanto il pulsante è spento e dice che lavora, la scritta di attesa si
    vede, Esc non chiude. Alla fine la finestra si chiude con il file creato. ffmpeg finto."""
    import threading
    import time

    from PySide6.QtWidgets import QApplication

    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from myeasymp3toiphone.gui.ringtone_dialog import RingtoneDialog
    app = QApplication.instance() or QApplication([])
    release = threading.Event()
    target = tmp_path / "Squillo.m4r"

    def create(*_args):
        release.wait(10)
        return target

    monkeypatch.setattr(ringtones, "waveform", lambda _ffmpeg, _source: (60.0, [0.5] * 100))
    monkeypatch.setattr(ringtones, "create_ringtone", create)
    source = tmp_path / "brano.mp3"
    source.write_bytes(b"x")
    dialog = RingtoneDialog(None, tmp_path / "ffmpeg.exe", source, "Squillo", tmp_path)
    dialog.show()

    def wait_for(condition):
        end = time.monotonic() + 10
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        assert condition()

    wait_for(dialog._create.isEnabled)
    switch = dialog._mode_switch
    assert switch.isEnabled() and not switch.is_right()                # Suoneria
    dialog._rise.setChecked(True)
    dialog._fade_in.setChecked(True)
    # un clic sul nome a destra: Avviso, 4 s, dissolvenza corta, niente crescita
    QTest.mouseClick(switch, Qt.LeftButton, Qt.NoModifier, QPoint(switch.width() - 3, switch.height() // 2))
    assert switch.is_right()
    assert (dialog._start.value(), dialog._end.value()) == (0.0, ringtones.ALERT_SECONDS)
    effects = dialog._effects()
    assert effects.fade_in == 0 and effects.fade_out == ringtones.ALERT_FADE_OUT and effects.rise_seconds == 0
    assert dialog._name.text() == "Avviso - Squillo"     # sull'iPhone si distingue solo dal nome
    QTest.mouseClick(switch, Qt.LeftButton, Qt.NoModifier, QPoint(switch.width() - 3, switch.height() // 2))
    assert switch.is_right() and dialog._name.text() == "Avviso - Squillo"     # già lì: niente cambia
    dialog._start.setValue(10.0)                         # spostato mentre è un avviso
    track = switch._areas()[1]                           # un clic sulla levetta: l'altro lato, di nuovo suoneria
    QTest.mouseClick(switch, Qt.LeftButton, Qt.NoModifier, track.center())
    assert not switch.is_right()                         # com'era, da dove inizia ora
    assert (dialog._start.value(), dialog._end.value()) == (10.0, 10.0 + ringtones.DEFAULT_SECONDS)
    effects = dialog._effects()
    assert effects.fade_in == 0.5 and effects.fade_out == 2.0 and effects.rise_seconds > 0
    assert dialog._name.text() == "Squillo"
    switch.setFocus()
    QTest.keyClick(switch, Qt.Key_Right)                 # da tastiera: la freccia sceglie il lato
    assert switch.is_right() and dialog._name.text() == "Avviso - Squillo"
    dialog._make()
    assert not dialog._create.isEnabled() and dialog._create.text() == "Creazione in corso…"
    assert not dialog._busy_text.isHidden() and not dialog._name.isEnabled()
    dialog.reject()                                      # Esc mentre ffmpeg scrive: si aspetta
    assert dialog.isVisible()
    release.set()
    wait_for(lambda: not dialog.isVisible())
    assert dialog.created == target and dialog.result() == RingtoneDialog.Accepted


def _write_wav(path: Path, seconds: float, rate: int = 1000) -> Path:
    """Un WAV mono a 16 bit in cui ogni campione è il suo numero: si vede da dove parte una copia tagliata."""
    import wave
    samples = array.array("h", [index % 30000 for index in range(int(seconds * rate))])
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(samples.tobytes())
    return path


def test_cut_wav_starts_at_the_offset(tmp_path):
    import wave
    source = _write_wav(tmp_path / "pezzo.wav", 2.0)
    cut = ringtones.cut_wav(source, 0.5)
    try:
        with wave.open(str(cut), "rb") as reader:
            assert reader.getnframes() == 1500 and reader.getframerate() == 1000
            first = array.array("h", reader.readframes(1))
        assert first[0] == 500
    finally:
        cut.unlink()
    with pytest.raises(ringtones.RingtoneError):
        ringtones.cut_wav(tmp_path / "manca.wav", 0.5)


def test_dialog_plays_pauses_and_continues_like_a_stereo(tmp_path, monkeypatch):
    """Play / Pause, Stop e Posizione: Play verde che mentre suona diventa Pause giallo, Stop rosso solo quando c'è
    qualcosa da fermare; in pausa la riga rossa resta, si sposta (campo o trascinandola, solo dentro il pezzo) e Play
    riparte da lì senza rifare il lavoro di ffmpeg. ffmpeg e winsound finti: niente suono."""
    import time
    import winsound

    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from myeasymp3toiphone.gui.ringtone_dialog import PAUSED, PLAYING, STOPPED, RingtoneDialog
    app = QApplication.instance() or QApplication([])
    previews = []
    played = []

    def preview(_ffmpeg, _source, start, end, _effects):
        target = _write_wav(tmp_path / f"anteprima{len(previews)}.wav", end - start)
        previews.append((start, end))
        return target

    monkeypatch.setattr(ringtones, "waveform", lambda _ffmpeg, _source: (60.0, [0.5] * 100))
    monkeypatch.setattr(ringtones, "make_preview", preview)
    monkeypatch.setattr(winsound, "PlaySound", lambda sound, _flags: played.append(sound))
    source = tmp_path / "brano.mp3"
    source.write_bytes(b"x")
    dialog = RingtoneDialog(None, tmp_path / "ffmpeg.exe", source, "Squillo", tmp_path)
    dialog.resize(900, 600)
    dialog.show()

    def wait_for(condition):
        end = time.monotonic() + 10
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        assert condition()

    wait_for(dialog._create.isEnabled)
    assert dialog._state == STOPPED and dialog._wave.cursor < 0
    assert dialog._play.text() == "Play" and dialog._play.property("role") == "go" and dialog._play.isEnabled()
    assert not dialog._stop.isEnabled()                                     # niente da fermare: grigio
    dialog._play.click()
    wait_for(lambda: dialog._state == PLAYING)
    assert dialog._play.text() == "Pause" and dialog._play.property("role") == "pause"   # giallo: sta suonando
    assert dialog._stop.isEnabled() and dialog._stop.property("role") == "danger"       # rosso: si può fermare
    assert dialog._position_spin.isReadOnly()                               # mentre suona scorre da sola
    assert previews == [(0.0, 30.0)] and played[-1] == str(tmp_path / "anteprima0.wav")
    dialog._play.click()                                                    # Pause
    assert dialog._state == PAUSED and dialog._play.text() == "Play" and dialog._play.property("role") == "go"
    assert dialog._stop.isEnabled() and not dialog._position_spin.isReadOnly()
    assert played[-1] is None                                               # il suono si è fermato
    assert dialog._wave.cursor >= 0 and dialog._wave.cursor_movable         # la riga rossa resta
    dialog._position_spin.setValue(12.3)                                    # al decimo di secondo
    assert dialog._wave.cursor == pytest.approx(12.3)
    assert dialog._position_text.text() == "0:12.3 · 12.3 s nel pezzo"
    # la riga rossa si trascina, ma non oltre la fine del pezzo
    wave = dialog._wave
    x = int(wave._x(12.3))
    QTest.mousePress(wave, Qt.LeftButton, Qt.NoModifier, QPoint(x, 10))
    QTest.mouseMove(wave, QPoint(wave.width() - 2, 10))
    QTest.mouseRelease(wave, Qt.LeftButton, Qt.NoModifier, QPoint(wave.width() - 2, 10))
    assert dialog._position == pytest.approx(30.0)
    assert (dialog._start.value(), dialog._end.value()) == (0.0, 30.0)     # il pezzo non è cambiato
    dialog._position_spin.setValue(12.3)
    dialog._play.click()                                                    # Play: dalla riga rossa, subito
    assert dialog._state == PLAYING and previews == [(0.0, 30.0)]           # niente ffmpeg di nuovo
    assert played[-1] != str(tmp_path / "anteprima0.wav")                   # una copia tagliata da lì
    assert dialog._play_start == pytest.approx(12.3)
    dialog._fade_in.setChecked(True)                                        # cambiare il suono: pausa lì
    assert dialog._state == PAUSED and dialog._position >= 12.3
    dialog._position_spin.setValue(15.0)
    dialog._use_start.click()                                               # Usa come inizio
    assert (dialog._start.value(), dialog._end.value()) == (15.0, 30.0)
    assert dialog._position_spin.minimum() == 15.0
    dialog._position_spin.setValue(25.0)
    dialog._use_end.click()                                                 # Usa come fine
    assert (dialog._start.value(), dialog._end.value()) == (15.0, 25.0)
    dialog._stop.click()                                                    # Stop: fermo, niente riga
    assert dialog._state == STOPPED and dialog._wave.cursor < 0 and not dialog._stop.isEnabled()
    dialog._play.click()                                                    # pezzo nuovo: ffmpeg di nuovo
    wait_for(lambda: dialog._state == PLAYING)
    assert previews[-1] == (15.0, 25.0)
    dialog._player._finish()                                                # arrivato alla fine da solo
    assert dialog._state == STOPPED and dialog._play.text() == "Play"
    dialog.reject()


def test_dialog_zoom_shows_the_piece_with_five_seconds_around(tmp_path, monkeypatch):
    """Zoom: si vede il pezzo con 5 s prima e dopo; la vista resta ferma mentre si trascina un bordo e si rifà al
    rilascio. Play e Stop hanno la stessa larghezza qualunque cosa ci sia scritto."""
    import time

    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from myeasymp3toiphone.gui.ringtone_dialog import RingtoneDialog
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(ringtones, "waveform", lambda _ffmpeg, _source: (120.0, [0.5] * 6000))
    source = tmp_path / "brano.mp3"
    source.write_bytes(b"x")
    dialog = RingtoneDialog(None, tmp_path / "ffmpeg.exe", source, "Squillo", tmp_path)
    dialog.resize(900, 600)
    dialog.show()
    end = time.monotonic() + 10
    while not dialog._create.isEnabled() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    wave = dialog._wave
    assert dialog._zoom.isEnabled() and (wave.view_start, wave.view_end) == (0.0, 120.0)
    width = dialog._play.width()
    assert dialog._stop.width() == width
    dialog._end.setValue(50.0)
    dialog._start.setValue(20.0)                                            # il pezzo 20…50
    assert (dialog._start.value(), dialog._end.value()) == (20.0, 50.0)
    dialog._zoom.click()
    assert dialog._zoom.isChecked() and (wave.view_start, wave.view_end) == (15.0, 55.0)
    # il bordo della fine trascinato oltre il margine: si ferma al margine, la vista non si muove mentre trascina
    x = int(wave._x(50.0))
    QTest.mousePress(wave, Qt.LeftButton, Qt.NoModifier, QPoint(x, 40))
    QTest.mouseMove(wave, QPoint(wave.width() + 50, 40))
    assert dialog._end.value() == pytest.approx(55.0) and wave.view_end == 55.0
    QTest.mouseRelease(wave, Qt.LeftButton, Qt.NoModifier, QPoint(wave.width() + 50, 40))
    assert (wave.view_start, wave.view_end) == (15.0, 60.0)                 # al rilascio: di nuovo 5 s dopo la fine
    dialog._end.setValue(45.0)                                              # scritto: la vista segue subito
    assert wave.view_end == 50.0
    dialog._zoom.click()
    assert (wave.view_start, wave.view_end) == (0.0, 120.0)
    assert dialog._play.width() == width                                    # la scritta cambia, la larghezza no
    dialog.reject()


def test_ruler_ticks_are_never_too_close():
    from myeasymp3toiphone.gui.ringtone_dialog import _tick_label, _tick_step
    assert _tick_step(900 / 40) == 5.0              # 40 s su 900 pixel: una tacca ogni 5 s
    assert _tick_step(900 / 240) == 30.0            # un brano di 4 minuti: ogni 30 s
    assert _tick_step(900 / 3) == 0.5               # 3 s: ogni mezzo secondo
    assert _tick_label(75.0, 5.0) == "1:15" and _tick_label(12.5, 0.5) == "0:12.5"

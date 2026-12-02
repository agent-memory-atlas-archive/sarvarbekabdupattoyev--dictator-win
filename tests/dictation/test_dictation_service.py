"""install(harness), settings API, status lines, language candidates, HUD indicator model."""
import json

import pytest

from dictator.core.harness import Harness
from dictator.core.paths import Paths
from dictator.dictation import install, l10n
from dictator.dictation.indicator import COMPLETED_VISIBLE, FAILED_VISIBLE, PROCESSING_MINIMUM, IndicatorModel
from dictator.dictation.service import DictationService, candidate_languages, status_line
from dictator.dictation.settings import DictationSettings


@pytest.fixture(autouse=True)
def english():
    l10n.set_language("en")
    yield
    l10n.set_language("uz")


def test_install_registers_the_service_and_the_local_transcriber(tmp_path):
    harness = Harness(Paths(tmp_path))
    service = install(harness)
    assert harness.components["dictation"] is service
    assert harness.transcribers[0].name == "whisper-local"
    assert service.settings_path == harness.paths.state / "dictation.json"
    install_again = DictationService(harness)
    assert install_again.settings == DictationSettings()


def test_update_settings_persists_and_reports(tmp_path):
    service = DictationService(state_dir=tmp_path / "state", cache_dir=tmp_path / "cache")
    statuses = []
    service.on_status(statuses.append)
    new = service.update_settings(mode="tap", soundVolume=0.25, hud_position="bottom")
    assert new.mode == "tap" and new.sound_volume == 0.25 and new.hud_position == "bottom"
    data = json.loads((tmp_path / "state" / "dictation.json").read_text())
    assert data["mode"] == "tap" and data["soundVolume"] == 0.25
    assert DictationService(state_dir=tmp_path / "state").settings.mode == "tap"
    assert statuses and statuses[-1].state == "off" and statuses[-1].line == "Dictation: off"


def test_status_lines_in_three_languages():
    s = DictationSettings()
    assert status_line("ready", s) == "Dictation: hold Ctrl+Win to talk"
    assert status_line("ready", s.updated(mode="tap")) == "Dictation: tap Ctrl+Win to talk"
    assert status_line("ready", s, "loading") == "Dictation: loading the speech model…"
    l10n.set_language("uz")
    assert status_line("ready", s) == "Diktovka: gapirish uchun Ctrl+Win ni bosib turing"
    assert status_line("off", s) == "Diktovka: o‘chiq"
    l10n.set_language("ru")
    assert status_line("listening", s) == "Диктовка: слушаю"


def test_every_string_has_uzbek_english_and_russian():
    for key, entry in l10n.STRINGS.items():
        assert set(entry) >= {"uz", "en", "ru"}, key


def test_candidate_languages():
    s = DictationSettings()
    l10n.set_language("uz")
    assert candidate_languages(s, keyboard=["en", "ru"]) == ["uz", "en", "ru"]
    assert candidate_languages(s.updated(last_detected_language="ru"), keyboard=["en", "ru", "de"]) == ["ru", "uz", "en"]
    assert candidate_languages(s.updated(locale="uz-Latn-UZ"), keyboard=["en"]) == ["uz"]
    assert candidate_languages(s.updated(whisper_languages=["kk"]), keyboard=["en", "ru"]) == ["uz", "en", "ru", "kk"]


def test_indicator_model_timings():
    m = IndicatorModel()
    m.handle(("started",), 0.0)
    assert m.phase == "recording"
    m.handle(("submitted", 1), 1.0)
    assert m.phase == "transcribing"
    m.handle(("jobCompleted", 1), 1.05)
    assert m.phase == "completed"
    assert not m.tick(1.0 + PROCESSING_MINIMUM + COMPLETED_VISIBLE - 0.01)
    assert m.tick(1.0 + PROCESSING_MINIMUM + COMPLETED_VISIBLE)
    assert m.phase == "hidden"
    m.handle(("started",), 2.0)
    m.handle(("cancelled",), 2.5)
    assert m.phase == "hidden"
    m.handle(("submitted", 2), 3.0)
    m.handle(("started",), 3.2)                 # a new press while transcribing
    assert m.phase == "recording"
    m.handle(("discarded",), 3.3)
    assert m.phase == "transcribing"
    m.handle(("jobFailed", 2), 4.0)
    assert m.phase == "failed"
    assert m.tick(4.0 + FAILED_VISIBLE) and m.phase == "hidden"

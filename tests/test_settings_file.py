"""A damaged or hand-edited settings file never stops the app: what's of the wrong kind is left
out (and so goes back to normal), and everything that reads the settings copes."""
import json
import math

import pytest
from conftest import pump
import test_app

from mtg_scanner import gui as G

app = test_app.app
KEYS = ["accent", "advanced", "camera", "camera_manual", "camera_name", "camera_source", "camera_tuning",
        "camera_url", "daily_prices", "picture", "pictures_offered", "price_currency",
        "price_market", "prices_all_markets", "prices_updated", "printings", "scan_mode", "sort_limit", "sort_rule", "sounds",
        "tidied_for", "update_check"]
BAD = ["x", [1, 2], {"a": None}, None, 10**12, -5, 3.7, True, {"brightness": "loud", "zoom": math.inf}]


def test_good_settings_are_kept():
    good = {"advanced": True, "camera": 2, "camera_name": "USB webcam", "sounds": False,
            "picture": {"brightness": 20, "contrast": 120, "zoom": 2.0, "zoom_x": 0.4, "upscale": True},
            "camera_manual": {"USB webcam": {"exposure": -6, "exposure_auto": False}},
            "camera_tuning": {"USB webcam": {"focus": 30, "exposure": -5, "manual_mode": 1}},
            "printings": {"lightning bolt": "m10"}, "from_a_newer_version": [1, 2]}
    assert G.clean_settings(good) == good
    # (what an older version kept for the AI and the foil check is dropped)
    assert G.clean_settings({"use_ai": True, "detect_foil": False, "close_ai_on_exit": True}) == {}


@pytest.mark.parametrize("bad", BAD, ids=repr)
def test_wrong_kinds_are_left_out(bad):
    clean = G.clean_settings({k: bad for k in KEYS})
    for k, v in clean.items():
        if k in G._BOOL_SETTINGS:
            assert isinstance(v, bool)
        elif k in G._TEXT_SETTINGS:
            assert isinstance(v, str)
        elif k == "sort_limit":
            assert isinstance(v, float) and 0 <= v < 1e6
        elif k == "camera":
            assert isinstance(v, int) and 0 <= v < 64
        else:
            assert isinstance(v, dict)
    pic = G.clean_settings({"picture": {"brightness": 900, "contrast": -4, "zoom": 50, "sharpen": "a"}})["picture"]
    assert pic == {"brightness": 100, "contrast": 50, "zoom": G.MAX_ZOOM}
    assert G.clean_settings("not a dict") == {} and G.clean_settings(None) == {}


@pytest.mark.parametrize("bad", BAD, ids=repr)
def test_the_app_copes(app, tmp_path, bad):
    app.settings_path.write_text(json.dumps({k: bad for k in KEYS}))
    app.settings = app._load_settings()
    app.set_advanced(True)
    app._picture_changed()
    for t in ("Collection", "Decks", "Scan"):
        app.show_tab(t)
        pump(app.root, 0.2)
    app.open_settings()
    pump(app.root, 0.5)
    log = tmp_path / "error.log"
    assert not log.exists() or "Traceback" not in log.read_text(encoding="utf-8")

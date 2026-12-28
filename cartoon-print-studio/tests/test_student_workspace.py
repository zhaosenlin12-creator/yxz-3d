"""Regressions for the student workflow. No credentials or network required."""
import io
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError

import numpy as np
from PIL import Image, ImageDraw
import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import api_image
import keys_store
import mesh_postprocess


def test_split_image_pool_and_distribute_concurrent_requests(monkeypatch):
    pool = keys_store.parse_lines(["yingke-image-key: first,second,first"]).by_label
    assert pool["yingke-image-key"] == ["first", "second"]
    monkeypatch.setattr(api_image, "YINGKE_IMAGE_KEYS", pool["yingke-image-key"])
    monkeypatch.setattr(api_image, "_yingke_turn", 0)
    with ThreadPoolExecutor(max_workers=4) as executor:
        starts = list(executor.map(lambda _: api_image._yingke_turn_order()[0], range(20)))
    assert starts.count("first") == starts.count("second") == 10


def test_rate_limit_retries_other_slot_and_recovers(monkeypatch):
    monkeypatch.setattr(api_image, "YINGKE_IMAGE_KEYS", ["first", "second"])
    monkeypatch.setattr(api_image, "_YINGKE_UNTIL", {})
    monkeypatch.setattr(api_image, "_YINGKE_DEAD_KEYS", set())
    monkeypatch.setattr(api_image, "_yingke_turn", 0)
    monkeypatch.setattr(api_image, "_report_key_dead", lambda *args: None)
    used = []

    def respond(request, **kwargs):
        used.append(request.get_header("Authorization"))
        if len(used) == 1:
            raise HTTPError("unit", 429, "busy", {}, io.BytesIO(b""))
        return io.BytesIO(json.dumps({"data": [{"b64_json": "YWJj"}]}).encode())

    monkeypatch.setattr(api_image.urllib.request, "urlopen", respond)
    assert api_image._yingke_image_call("cat") == [b"abc"]
    assert used == ["Bearer first", "Bearer second"]
    assert api_image._yingke_turn_order() == ["second"]
    api_image._YINGKE_UNTIL["first"] = 0
    assert sorted(api_image._yingke_turn_order()) == ["first", "second"]


def test_relief_base_is_horizontal_and_keeps_notches(tmp_path):
    image = Image.new("RGBA", (120, 130), (0, 0, 0, 0))
    ImageDraw.Draw(image).polygon([(0, 0), (40, 0), (40, 78), (79, 78),
                                   (79, 0), (119, 0), (119, 129), (0, 129)], fill="orange")
    source = tmp_path / "toy.png"
    image.save(source)
    mesh_postprocess.cartoon_3d_figurine(str(source), str(tmp_path), target_side=100)
    mesh = trimesh.load(tmp_path / "mesh.stl", force="mesh")
    assert mesh.is_volume and mesh.is_watertight
    disk, figure = sorted(mesh.split(), key=lambda m: m.extents[2])
    assert np.isclose(disk.extents[2], 2.5)
    assert disk.bounds[0, 2] == 0
    assert not np.any((abs(figure.vertices[:, 0]) < 10) & (figure.vertices[:, 2] > 90))

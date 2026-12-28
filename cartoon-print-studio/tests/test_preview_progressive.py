"""出图「一张好一张就先交出去」的契约测试。

为什么需要它：`on_image` 是后加的回调，谁要是把 `_try_*` 的调用改回去（漏传 on_image），
用户就又变成「等四张全好才看到东西」，而这种退化不会报错、只会变慢。
"""

import os
import sys

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(WORKTREE, "backend"))

import api_image  # noqa: E402


def _tiny_png() -> bytes:
    # 1x1 透明 PNG，够用就行
    return bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        "0000000a49444154789c6300010000050001a5f645400000000049454e44ae426082"
    )


def test_generate_previews_calls_on_image_per_picture(monkeypatch):
    calls = []

    monkeypatch.setattr(api_image, "MINIMAX_IMAGE_KEYS", ["fake-key"])
    monkeypatch.setattr(api_image, "_provider_is_open", lambda name: False)
    monkeypatch.setattr(api_image, "_provider_reachable", lambda name, **kw: True)
    monkeypatch.setattr(api_image, "_provider_has_live_key", lambda name: True)
    monkeypatch.setattr(api_image, "_minimax_image_call",
                        lambda prompt, **kwargs: [_tiny_png()])

    def on_image(index, blob, tag):
        calls.append((index, len(blob), tag))

    source, items = api_image.generate_previews(
        ["一个校园徽章", "一个桌面摆件"],
        prefer="minimax",
        sid=None,
        on_image=on_image,
    )

    assert source, "应当返回来源标签"
    assert len(items) == 2
    assert sorted(index for index, _, _ in calls) == [0, 1], "每张图都要回调一次"
    assert all(size > 0 for _, size, _ in calls)


def test_on_image_failure_does_not_break_generation(monkeypatch):
    monkeypatch.setattr(api_image, "MINIMAX_IMAGE_KEYS", ["fake-key"])
    monkeypatch.setattr(api_image, "_provider_is_open", lambda name: False)
    monkeypatch.setattr(api_image, "_provider_reachable", lambda name, **kw: True)
    monkeypatch.setattr(api_image, "_provider_has_live_key", lambda name: True)
    monkeypatch.setattr(api_image, "_minimax_image_call",
                        lambda prompt, **kwargs: [_tiny_png()])

    def boom(index, blob, tag):
        raise OSError("disk full")

    source, items = api_image.generate_previews(["一个徽章"], prefer="minimax", on_image=boom)

    assert source
    assert len(items) == 1, "回调抛错不能影响出图结果"
    assert items[0][0] is not None

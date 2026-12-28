"""P1：统一出图适配器 —— 新旧实现同 fixtures 双跑对比。

对每一家供应商（yingke/minimax/aixj/jojo），用同一组 mock 同时调用旧的
`_legacy_try_*` 实现和新的统一适配器，结果（图片槽位、标签、on_image 回调、
调用次数）必须完全一致。环境变量 `YXZ_IMAGE_LEGACY=1` 时入口回到旧实现。
"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

WORKTREE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKTREE / "backend"))

import api_image  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32

# (provider name, call attr, legacy fn, adapter fn, key list attr, kwargs)
PROVIDERS = [
    ("yingke", "_yingke_image_call", "_legacy_try_yingke_image", "_try_yingke_image", "YINGKE_IMAGE_KEYS", {}),
    ("minimax", "_minimax_image_call", "_legacy_try_minimax_image", "_try_minimax_image", "MINIMAX_IMAGE_KEYS", {}),
    ("aixj", "_aixj_image_call", "_legacy_try_aixj_image", "_try_aixj_image", "AIXJ_IMAGE_KEYS", {}),
    ("jojo", "_jojo_call", "_legacy_try_jojo_image", "_try_jojo_image", "JOJO_KEYS", {}),
]


class AdapterParityTests(unittest.TestCase):
    def _run_pair(self, name, call_attr, legacy_fn, adapter_fn, key_attr, prompts,
                  call_result=PNG, extra_call=None):
        calls_legacy, calls_adapter = [], []
        events_legacy, events_adapter = [], []

        def make_mock(bucket, events):
            def _call(prompt, **kwargs):
                bucket.append((prompt, kwargs.get("model")))
                if extra_call is not None:
                    return extra_call(prompt, len(bucket))
                return [call_result]
            return _call

        with patch.object(api_image, key_attr, ["key-1", "key-2"]), \
             patch.object(api_image, "_provider_has_live_key", return_value=True):
            with patch.object(api_image, call_attr, make_mock(calls_legacy, events_legacy)):
                legacy = getattr(api_image, legacy_fn)(
                    prompts, "1024x1024",
                    **({"on_image": lambda i, b, t: events_legacy.append((i, t))} if name != "jojo" else {}))
            with patch.object(api_image, call_attr, make_mock(calls_adapter, events_adapter)):
                adapter = getattr(api_image, adapter_fn)(
                    prompts, "1024x1024",
                    **({"on_image": lambda i, b, t: events_adapter.append((i, t))} if name != "jojo" else {}))

        self.assertEqual(legacy, adapter, f"{name}: 新旧输出不一致")
        self.assertEqual(len(calls_legacy), len(calls_adapter), f"{name}: 调用次数不一致")
        if name != "jojo":
            self.assertEqual(sorted(events_legacy), sorted(events_adapter), f"{name}: on_image 不一致")
        return legacy, calls_legacy, calls_adapter

    def test_full_success_all_providers(self):
        for name, call_attr, legacy_fn, adapter_fn, key_attr, _ in PROVIDERS:
            with self.subTest(provider=name):
                result, _, _ = self._run_pair(
                    name, call_attr, legacy_fn, adapter_fn, key_attr, ["a", "b", "c"])
                self.assertEqual(len(result), 3)
                self.assertTrue(all(blob == PNG for blob, _ in result))
                self.assertEqual([tag for _, tag in result],
                                 [f"{name}#{i+1}" for i in range(3)])

    def test_all_failed_returns_none(self):
        for name, call_attr, legacy_fn, adapter_fn, key_attr, _ in PROVIDERS:
            with self.subTest(provider=name):
                without = lambda prompt, **kwargs: []
                with patch.object(api_image, key_attr, ["key-1"]):
                    with patch.object(api_image, call_attr, side_effect=without):
                        legacy = getattr(api_image, legacy_fn)(["a", "b"], "1024x1024")
                    with patch.object(api_image, call_attr, side_effect=without):
                        adapter = getattr(api_image, adapter_fn)(["a", "b"], "1024x1024")
                self.assertIsNone(legacy)
                self.assertIsNone(adapter)

    def test_partial_failure_slots_match(self):
        def flaky(prompt, **kwargs):
            return [PNG] if prompt == "b" else []

        for name, call_attr, legacy_fn, adapter_fn, key_attr, _ in PROVIDERS:
            with self.subTest(provider=name):
                with patch.object(api_image, key_attr, ["key-1"]):
                    with patch.object(api_image, call_attr, side_effect=flaky):
                        legacy = getattr(api_image, legacy_fn)(["a", "b"], "1024x1024")
                    with patch.object(api_image, call_attr, side_effect=flaky):
                        adapter = getattr(api_image, adapter_fn)(["a", "b"], "1024x1024")
                self.assertEqual(legacy, adapter)
                for i, (blob, tag) in enumerate(adapter):
                    if blob is None:
                        self.assertTrue(tag.endswith(f"#fail{i+1}"), tag)
                    else:
                        self.assertEqual(tag, f"{name}#{i+1}")


class AdapterDetailTests(unittest.TestCase):
    def test_yingke_falls_back_to_second_model(self):
        models = []

        def call(prompt, **kwargs):
            models.append(kwargs.get("model"))
            return [PNG] if len(models) == 2 else []

        with patch.object(api_image, "YINGKE_IMAGE_KEYS", ["k"]), \
             patch.object(api_image, "_yingke_image_call", side_effect=call):
            out = api_image._try_yingke_image(["a"], "1024x1024")
        self.assertIsNotNone(out)
        self.assertEqual(len(models), 2)
        self.assertEqual(models[1], api_image.YINGKE_IMAGE_FALLBACK_MODEL)

    def test_aixj_retries_once_before_succeeding(self):
        calls = []

        def call(prompt, **kwargs):
            calls.append(kwargs.get("model"))
            return [PNG] if len(calls) >= 2 else []

        with patch.object(api_image, "AIXJ_IMAGE_KEYS", ["k"]), \
             patch.object(api_image, "_provider_has_live_key", return_value=True), \
             patch.object(api_image, "_aixj_image_call", side_effect=call):
            out = api_image._try_aixj_image(["a"], "1024x1024")
        self.assertIsNotNone(out)
        self.assertEqual(len(calls), 2)

    def test_jojo_runs_sequentially_in_prompt_order(self):
        order = []

        def call(prompt, **kwargs):
            order.append(prompt)
            return [PNG]

        with patch.object(api_image, "JOJO_KEYS", ["k"]), \
             patch.object(api_image, "_jojo_call", side_effect=call):
            out = api_image._try_jojo_image(["a", "b", "c"], "1024x1024")
        self.assertEqual(order, ["a", "b", "c"])
        self.assertEqual(len(out), 3)

    def test_env_flag_restores_legacy_implementation(self):
        marker = [(PNG, "legacy#1")]
        with patch.dict(os.environ, {"YXZ_IMAGE_LEGACY": "1"}), \
             patch.object(api_image, "_legacy_try_minimax_image", return_value=marker) as legacy:
            out = api_image._try_minimax_image(["a"], "1024x1024")
        self.assertTrue(legacy.called)
        self.assertEqual(out, marker)

    def test_missing_keys_short_circuits(self):
        with patch.object(api_image, "YINGKE_IMAGE_KEYS", []):
            self.assertIsNone(api_image._try_yingke_image(["a"], "1024x1024"))


if __name__ == "__main__":
    unittest.main()

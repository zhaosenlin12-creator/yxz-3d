"""The generic OpenAI-compatible adapter: the "○ 兼容" providers must really work.

The catalogue advertises 智谱 / 通义 / Kimi / 火山 / 硅基流动 / 阶跃 / OpenAI /
OpenRouter as pickable.  This file proves the claim for the code path, without
touching the network: the HTTP call is patched, and what is asserted is the
*decision* -- which provider is used, with which base URL, model and key.

That decision is where the bugs live.  If it is wrong, the visitor pastes a key,
picks a provider, and silently keeps being billed on MiniMax.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = tempfile.TemporaryDirectory(prefix="cartoon-llm-adapter-")
os.environ["CARTOON_ROOT"] = WORKTREE
os.environ["CARTOON_DATA_DIR"] = DATA.name
os.environ["YXZ_KEYS_FILE"] = os.path.join(DATA.name, "keys.txt")
sys.path.insert(0, os.path.join(WORKTREE, "backend"))

import keys_store  # noqa: E402
import llm_client  # noqa: E402
import provider_config  # noqa: E402

ZHIPU_KEY = "abc123.def456"


def _fake_response(text: str):
    payload = json.dumps({"choices": [{"message": {"content": text}}]}).encode("utf-8")

    class _Response:
        def read(self):
            return payload

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    return _Response()


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self._codex = mock.patch.object(keys_store, "_codex_env_keys", return_value=([], []))
        self._codex.start()
        llm_client.MINIMAX_API_KEYS.clear()
        llm_client.DEEPSEEK_API_KEYS.clear()
        llm_client._KEY_COOLDOWN.clear()
        if os.path.isfile(os.environ["YXZ_KEYS_FILE"]):
            os.remove(os.environ["YXZ_KEYS_FILE"])
        # P3：密钥默认加密存 keys.dat，清状态时要一并清掉
        if os.path.isfile(keys_store.encrypted_path()):
            os.remove(keys_store.encrypted_path())
        provider_config.clear_pick("chat")
        provider_config.clear_pick("vision")

    def tearDown(self):
        self._codex.stop()
        llm_client.reload_keys()

    def test_no_choice_means_no_selected_provider(self):
        keys_store.save({"zhipu-key": ZHIPU_KEY})
        self.assertIsNone(llm_client.selected_provider("chat"))

    def test_a_choice_without_its_key_is_not_used(self):
        provider_config.set_pick("chat", "zhipu")
        self.assertIsNone(llm_client.selected_provider("chat"))

    def test_a_choice_with_its_key_resolves_to_base_url_and_model(self):
        keys_store.save({"zhipu-key": ZHIPU_KEY})
        provider_config.set_pick("chat", "zhipu", model="glm-4.6")

        chosen = llm_client.selected_provider("chat")
        self.assertEqual(chosen["id"], "zhipu")
        self.assertEqual(chosen["model"], "glm-4.6")
        self.assertEqual(chosen["baseUrl"], "https://open.bigmodel.cn/api/paas/v4")
        self.assertEqual(chosen["keys"], [ZHIPU_KEY])

    def test_hand_integrated_providers_keep_their_own_code_path(self):
        keys_store.save({"deepseek-key": "sk-f" + "1" * 30})
        provider_config.set_pick("chat", "deepseek")
        self.assertIsNone(
            llm_client.selected_provider("chat"),
            "DeepSeek has key rotation and cooldowns; the generic adapter must not bypass it",
        )

    def test_has_provider_sees_a_catalogue_provider(self):
        self.assertFalse(llm_client.has_provider())
        keys_store.save({"zhipu-key": ZHIPU_KEY})
        provider_config.set_pick("chat", "zhipu")
        self.assertTrue(llm_client.has_provider())
        self.assertIn("selected_chat_provider", llm_client.key_counts())


class CallTests(unittest.TestCase):
    def setUp(self):
        self._codex = mock.patch.object(keys_store, "_codex_env_keys", return_value=([], []))
        self._codex.start()
        llm_client.MINIMAX_API_KEYS.clear()
        llm_client.DEEPSEEK_API_KEYS.clear()
        llm_client._KEY_COOLDOWN.clear()
        keys_store.save({"zhipu-key": ZHIPU_KEY})
        provider_config.set_pick("chat", "zhipu", model="glm-4.6")
        provider_config.set_pick("vision", "zhipu", model="glm-4v-plus-0111")

    def tearDown(self):
        self._codex.stop()
        llm_client.reload_keys()

    def test_the_chosen_provider_answers_before_the_built_in_chain(self):
        llm_client.MINIMAX_API_KEYS.append("sk-cp-" + "9" * 40)

        with mock.patch.object(llm_client, "_call_openai_style", return_value="智谱的回答") as call, \
                mock.patch.object(llm_client, "_minimax_call", return_value="MiniMax 的回答") as minimax:
            text, provider = llm_client.llm_call("你好")

        self.assertEqual(text, "智谱的回答")
        self.assertEqual(provider, "zhipu")
        minimax.assert_not_called()

        url = call.call_args.args[0]
        body = call.call_args.args[1]
        self.assertEqual(url, "https://open.bigmodel.cn/api/paas/v4/chat/completions")
        self.assertEqual(body["model"], "glm-4.6")
        self.assertEqual(body["messages"][-1]["content"], "你好")
        self.assertEqual(call.call_args.args[2], ZHIPU_KEY)

    def test_a_failing_choice_falls_back_to_the_built_in_chain(self):
        llm_client.DEEPSEEK_API_KEYS.append("sk-f" + "2" * 30)

        with mock.patch.object(llm_client, "_call_openai_style", return_value=None), \
                mock.patch.object(llm_client, "_deepseek_call", return_value="DeepSeek 的回答"):
            text, provider = llm_client.llm_call("你好")

        self.assertEqual(text, "DeepSeek 的回答")
        self.assertEqual(provider, "DeepSeek")

    def test_a_rejected_key_is_cooled_down_instead_of_retried_forever(self):
        llm_client.DEEPSEEK_API_KEYS.clear()
        provider_config.set_pick("chat", "zhipu", model="glm-4.6")
        keys_store.save({"zhipu-key": ZHIPU_KEY})

        with mock.patch.object(llm_client, "_call_openai_style", return_value=None):
            self.assertIsNone(llm_client.selected_provider("chat").get("error"))
            llm_client.llm_call("你好")

        self.assertGreater(llm_client._KEY_COOLDOWN.get(ZHIPU_KEY, 0), 0)

    def test_vision_uses_the_chosen_vision_provider(self):
        with mock.patch.object(llm_client, "_call_openai_style", return_value="一只蓝色小摆件") as call:
            text = llm_client.vision_chat("这张图画了什么", "aGVsbG8=")

        self.assertEqual(text, "一只蓝色小摆件")
        body = call.call_args.args[1]
        self.assertEqual(body["model"], "glm-4v-plus-0111")
        self.assertEqual(body["messages"][0]["content"][0]["type"], "image_url")

    def test_the_system_prompt_travels_with_the_request(self):
        with mock.patch.object(llm_client, "_call_openai_style", return_value="ok") as call:
            llm_client.llm_call("写一句标语", system="你是设计助手")

        messages = call.call_args.args[1]["messages"]
        self.assertEqual(messages[0], {"role": "system", "content": "你是设计助手"})


if __name__ == "__main__":
    unittest.main()

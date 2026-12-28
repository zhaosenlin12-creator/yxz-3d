"""The provider pick-list must stay complete, grouped and honest.

Three things are checked here, and they are the three that would silently rot:

1. every capability group has at least one provider that works today;
2. every provider's key label is writable through the settings page (a label the
   catalogue shows but ``keys_store`` rejects is a dead button);
3. ``status`` is honest -- a provider is only ``integrated`` if some code path
   here actually calls it.
"""
from __future__ import annotations

import os
import sys
import unittest

WORKTREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(WORKTREE, "backend"))

import keys_store  # noqa: E402
import provider_catalog  # noqa: E402

#: Providers a code path in this backend really calls today.
INTEGRATED = {
    "minimax", "deepseek", "aixj", "jojo", "tripo", "hunyuan3d",
    "edge-tts", "local-whisper",
}


class CatalogShapeTests(unittest.TestCase):
    def test_groups_cover_every_capability_the_catalog_uses(self):
        data = provider_catalog.catalog()
        group_ids = {group["id"] for group in data["groups"]}

        used = set()
        for provider in data["providers"]:
            used.update(provider["capabilities"].keys())
        self.assertTrue(used, "catalog has no capabilities at all")
        self.assertEqual(used - group_ids, set(), "a capability has no group to render under")

    def test_every_group_has_at_least_one_integrated_provider(self):
        grouped = provider_catalog.by_capability()
        for group in provider_catalog.groups():
            group_id = group["id"]
            candidates = [p for p in grouped.get(group_id, []) if p["id"] in INTEGRATED]
            self.assertTrue(
                candidates,
                f"group {group_id!r} only offers providers that cannot run yet",
            )

    def test_each_provider_declares_a_status_the_ui_understands(self):
        for provider in provider_catalog.providers():
            self.assertIn(
                provider.get("status"),
                {"integrated", "openai-compatible", "adapter-needed"},
                f"{provider.get('id')} has an unknown status",
            )

    def test_integrated_claims_match_the_code(self):
        for provider in provider_catalog.providers():
            if provider.get("status") == "integrated":
                self.assertIn(
                    provider["id"], INTEGRATED,
                    f"{provider['id']} claims to be integrated but nothing calls it",
                )

    def test_capabilities_carry_a_base_url_and_a_default_model(self):
        for provider in provider_catalog.providers():
            for capability_id, capability in provider["capabilities"].items():
                self.assertTrue(
                    str(capability.get("baseUrl") or "").strip(),
                    f"{provider['id']}.{capability_id} has no baseUrl",
                )
                models = capability.get("models") or []
                self.assertTrue(models, f"{provider['id']}.{capability_id} lists no models")
                self.assertIn(
                    capability.get("default"), models,
                    f"{provider['id']}.{capability_id} default is not one of its models",
                )

    def test_presets_only_pick_real_providers_and_capabilities(self):
        by_id = {provider["id"]: provider for provider in provider_catalog.providers()}
        for preset in provider_catalog.presets():
            for capability_id, provider_id in preset.get("picks", {}).items():
                self.assertIn(provider_id, by_id, f"preset {preset['id']} picks an unknown provider")
                self.assertIn(
                    capability_id,
                    by_id[provider_id]["capabilities"],
                    f"preset {preset['id']} picks {provider_id} for {capability_id} which it cannot do",
                )


class KeyLabelTests(unittest.TestCase):
    def test_every_catalog_key_label_is_writable(self):
        """A shown field must be a working field, otherwise the UI is a lie."""
        labels = [p.get("keyLabel") for p in provider_catalog.providers() if p.get("keyLabel")]
        self.assertTrue(labels)
        known = keys_store.spec_by_label()
        for label in labels:
            self.assertIn(label.lower(), known, f"settings page would reject {label!r}")

    def test_catalog_only_labels_are_accepted_and_kept(self):
        import tempfile

        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "keys.txt")
            with mock.patch.dict(os.environ, {"YXZ_KEYS_FILE": path}, clear=False):
                keys_store.save({"zhipu-key": "abc123.def456"})

                buckets = keys_store.load()
                self.assertEqual(buckets.by_label.get("zhipu-key"), ["abc123.def456"])

                status = keys_store.status()
                zhipu = next(p for p in status["providers"] if p["label"] == "zhipu-key")
                self.assertTrue(zhipu["present"])
                self.assertNotIn("def456", zhipu["masked"])

    def test_a_provider_without_a_key_is_marked_as_such(self):
        for provider in provider_catalog.providers():
            if provider["id"] in ("edge-tts", "local-whisper", "ollama"):
                self.assertEqual(provider.get("keyLabel"), "",
                                 f"{provider['id']} needs a key, update the test")


if __name__ == "__main__":
    unittest.main()

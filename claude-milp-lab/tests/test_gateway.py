import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from milp_lab.gateway import gateway_config, prepare_gateway


ENV = {"UPSTREAM_BASE_URL": "https://gateway.example/v1", "UPSTREAM_MODEL": "vendor/model",
       "UPSTREAM_API_KEY": "never-persist-upstream-key", "MILP_GATEWAY_KEY": "sk-local-very-long-random-key"}


class GatewayTests(unittest.TestCase):
    def test_credentials_are_references_and_chat_translation_is_explicit(self):
        config = gateway_config(ENV)
        text = json.dumps(config)
        self.assertNotIn(ENV["UPSTREAM_API_KEY"], text)
        self.assertNotIn(ENV["MILP_GATEWAY_KEY"], text)
        params = config["model_list"][0]["litellm_params"]
        self.assertEqual(params["api_key"], "os.environ/UPSTREAM_API_KEY")
        self.assertEqual(params["api_base"], "os.environ/UPSTREAM_BASE_URL")
        self.assertEqual(params["model"], "custom_openai/vendor/model")
        self.assertEqual(config["general_settings"]["master_key"], "os.environ/MILP_GATEWAY_KEY")

    def test_invalid_configuration_fails_without_echoing_secrets(self):
        for changes in ({"UPSTREAM_API_KEY": ""}, {"UPSTREAM_BASE_URL": "https://user:password@host/v1"},
                        {"UPSTREAM_BASE_URL": "https://host/v1/chat/completions"},
                        {"UPSTREAM_BASE_URL": "https://host/v1?api_key=secret"},
                        {"UPSTREAM_MODEL": "bad\nmodel"}, {"MILP_GATEWAY_KEY": "short"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                gateway_config({**ENV, **changes})

    def test_writes_json_as_valid_yaml_without_secrets(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, ENV):
            path = prepare_gateway(Path(tmp) / "nested" / "gateway.yaml")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), gateway_config(ENV))
            self.assertNotIn(ENV["UPSTREAM_API_KEY"], path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

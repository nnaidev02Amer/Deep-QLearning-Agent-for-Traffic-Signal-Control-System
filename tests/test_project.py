"""Smoke tests: project layout, configs, model loading and backend API.

Run from the project root:  python -m unittest discover -s tests -v
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class LayoutTests(unittest.TestCase):
    def test_required_paths_exist(self) -> None:
        for rel in (
            "backend/server.py",
            "frontend/index.html",
            "simulation/environment.net.xml",
            "simulation/sumo_config.sumocfg",
            "training/training_settings.yaml",
            "evaluation/testing_settings.yaml",
            "models/medium_training/trained_model.pt",
            "models/quick_test/trained_model.pt",
        ):
            self.assertTrue((ROOT / rel).exists(), rel)

    def test_all_config_sumocfg_references_resolve(self) -> None:
        import yaml

        for f in [*ROOT.glob("training/*.yaml"), *ROOT.glob("evaluation/*.yaml"),
                  *ROOT.glob("models/**/*_settings.yaml")]:
            cfg = yaml.safe_load(f.read_text(encoding="utf-8"))
            self.assertTrue((ROOT / cfg["sumocfg_file"]).exists(), f"{f}: {cfg['sumocfg_file']}")


class SettingsAndModelTests(unittest.TestCase):
    def test_settings_validate(self) -> None:
        from tlcs.settings import load_testing_settings, load_training_settings

        load_training_settings(ROOT / "training/training_settings.yaml")
        load_testing_settings(ROOT / "evaluation/testing_settings.yaml")

    def test_trained_model_loads(self) -> None:
        from tlcs.agent import Agent
        from tlcs.settings import load_training_settings

        path = ROOT / "models/medium_training"
        Agent(settings=load_training_settings(path / "training_settings.yaml"),
              epsilon=0, model_path=path)


class BackendTests(unittest.TestCase):
    def setUp(self) -> None:
        from backend.server import app

        self.client = app.test_client()

    def test_endpoints(self) -> None:
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        self.assertIn("medium_training", [m["name"] for m in self.client.get("/api/models").get_json()["models"]])
        self.assertEqual(self.client.get("/api/network").status_code, 200)
        self.assertEqual(self.client.get("/api/training/medium_training").status_code, 200)
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        page.close()


if __name__ == "__main__":
    unittest.main()

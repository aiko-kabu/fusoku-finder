from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
PROMPT_DIR = ROOT / "prompts"
DATA_DIR = ROOT / "data"
CACHE_DIR = DATA_DIR / "cache"
PDF_DIR = DATA_DIR / "pdfs"
RESULTS_DIR = ROOT / "results"


def load_yaml(name: str) -> dict:
    with open(CONFIG_DIR / name, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def thresholds() -> dict:
    return load_yaml("thresholds.yaml")


def keywords() -> dict:
    return load_yaml("keywords.yaml")


def testset() -> dict:
    return load_yaml("testset.yaml")


def prompt(name: str) -> str:
    return (PROMPT_DIR / name).read_text(encoding="utf-8")

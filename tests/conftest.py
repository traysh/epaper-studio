"""Load pure modules without requiring a full Home Assistant installation."""
import sys
import types
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
# HA integration package __init__ imports HA; standalone tests use a package shell.
mod=types.ModuleType('studio_under_test')
mod.__path__=[str(ROOT/'custom_components'/'epaper_studio')]
sys.modules['studio_under_test']=mod

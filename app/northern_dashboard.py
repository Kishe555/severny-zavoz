"""Main entry point of the Lena northern-supply case branch."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.northern_supply_view import render
render()

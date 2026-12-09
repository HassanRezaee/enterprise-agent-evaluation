from pathlib import Path
import sys

# The tests also run directly from a clean checkout without an editable install.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

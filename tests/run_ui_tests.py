from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as tmp:
    script = Path(tmp) / "tests.luau"
    sources = "".join(
        f"local {name}Source = [====[{(root / 'ugreen' / (name + '.luau')).read_text()}]====]\n"
        for name in ("panel", "widget")
    )
    script.write_text(sources + (root / "tests/ui.luau").read_text())
    subprocess.run(["luau", str(script)], check=True)

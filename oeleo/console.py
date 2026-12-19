"""Console output for oeleo.

Uses ``rich`` when it is installed (``pip install oeleo[rich]``) and falls back
to plain ``print`` otherwise, so the core package has no hard dependency on it.
"""

from datetime import datetime


class PlainConsole:
    """Minimal stand-in for ``rich.console.Console`` (only what oeleo uses)."""

    def print(self, *objects, end="\n", **kwargs):
        print(*objects, end=end, flush=True)

    def log(self, *objects, **kwargs):
        timestamp = datetime.now().strftime("%H:%M:%S")
        print(f"[{timestamp}]", *objects, flush=True)


try:
    from rich.console import Console
except ImportError:  # rich is optional
    Console = PlainConsole

simple_console = Console()
console = Console()


if __name__ == "__main__":
    simple_console.print("Hello, Simple World!")
    console.print("Hello, World!")

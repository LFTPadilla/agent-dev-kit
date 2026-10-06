#!/usr/bin/env python3
"""Replace the review layer in a page with the canonical layer (assets/layer/layer.html).

Usage: inject.py <page.html> [--check] [--template <file-with-a-layer>]
The layer is the block between <!-- cmt:begin and <!-- cmt:end -->. The rest of the file stays unchanged.
It serves both skills: mockup-review (assets/template/index.html) and live-app-review (assets/template/review-frame.html).
--check writes nothing. It exits 1 when the page layer differs from the source.
"""
import re
import sys
from pathlib import Path

# Path.resolve() follows symlinks, so a symlinked install still finds the layer.
LAYER = Path(__file__).resolve().parent.parent / "assets" / "layer" / "layer.html"
BLOCK = re.compile(r"<!-- cmt:begin.*?<!-- cmt:end -->", re.S)


def layer_of(html: str, source: str) -> str:
    found = BLOCK.findall(html)
    if len(found) != 1:
        sys.exit(f"{source}: expected exactly one cmt:begin ... cmt:end block, found {len(found)}")
    return found[0]


def inject(page: str, source: str) -> str:
    layer = layer_of(source, "layer source")
    layer_of(page, "page")
    return BLOCK.sub(lambda _m: layer, page, count=1)


def main(argv: list[str]) -> None:
    args = [a for a in argv if not a.startswith("--")]
    template = Path(argv[argv.index("--template") + 1]) if "--template" in argv else LAYER
    if "--template" in argv:
        args.remove(str(template))
    check = "--check" in argv
    if len(args) != 1:
        sys.exit(__doc__)
    target = Path(args[0])
    page = target.read_text(encoding="utf-8")
    if 'id="cmt-config"' not in page:
        print("warning: the page has no cmt-config block. Copy it from the template.", file=sys.stderr)
    out = inject(page, template.read_text(encoding="utf-8"))
    if out == page:
        print(f"{target}: layer already current")
        return
    if check:
        sys.exit(f"{target}: layer differs from {template}")
    target.write_text(out, encoding="utf-8")
    print(f"{target}: layer updated")


if __name__ == "__main__":
    main(sys.argv[1:])

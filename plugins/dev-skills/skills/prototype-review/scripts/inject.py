#!/usr/bin/env python3
"""Replace the review layer in a prototype with the current layer from the template.

Usage: inject.py <prototype-index.html> [--template <template-index.html>]
The layer is the block between <!-- cmt:begin and <!-- cmt:end -->. The rest of the file stays unchanged.
"""
import re
import sys
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent / "assets" / "template" / "index.html"
BLOCK = re.compile(r"<!-- cmt:begin.*?<!-- cmt:end -->", re.S)


def layer_of(html: str, source: str) -> str:
    found = BLOCK.findall(html)
    if len(found) != 1:
        sys.exit(f"{source}: expected exactly one cmt:begin ... cmt:end block, found {len(found)}")
    return found[0]


def inject(page: str, template: str) -> str:
    layer = layer_of(template, "template")
    layer_of(page, "prototype")
    return BLOCK.sub(lambda _m: layer, page, count=1)


def main(argv: list[str]) -> None:
    args = [a for a in argv if not a.startswith("--")]
    template = Path(argv[argv.index("--template") + 1]) if "--template" in argv else TEMPLATE
    if "--template" in argv:
        args.remove(str(template))
    if len(args) != 1:
        sys.exit(__doc__)
    target = Path(args[0])
    page = target.read_text(encoding="utf-8")
    if 'id="cmt-config"' not in page:
        print("warning: the prototype has no cmt-config block. Copy it from the template.", file=sys.stderr)
    out = inject(page, template.read_text(encoding="utf-8"))
    if out == page:
        print(f"{target}: layer already current")
        return
    target.write_text(out, encoding="utf-8")
    print(f"{target}: layer updated")


if __name__ == "__main__":
    main(sys.argv[1:])

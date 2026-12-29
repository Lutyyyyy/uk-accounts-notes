from __future__ import annotations

import argparse
import json

from . import __doc__ as about
from .common import Release


def main() -> None:
    parser = argparse.ArgumentParser(prog="release", description=about, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["facts", "stata", "draw", "score", "sheet", "pack"],
                        help="facts: counts; stata: .dta files, compared with the CSV; draw: the hand check; score: its result; "
                             "sheet: info sheet and README; pack: the zip")
    parser.add_argument("--config", required=True)
    parser.add_argument("--answers", help="for score: the exported answers (default: results.csv in the check's folder)")
    args = parser.parse_args()
    release = Release(args.config)
    if args.step == "facts":
        from .facts import facts
        print(json.dumps(facts(release), indent=1))
    elif args.step == "stata":
        from .stata import stata
        stata(release)
    elif args.step == "draw":
        from .hand_check import draw
        draw(release)
    elif args.step == "score":
        from .hand_check import score
        score(release, args.answers)
    elif args.step == "sheet":
        from .sheet import sheet
        print(sheet(release))
    else:
        from .pack import pack
        pack(release)


if __name__ == "__main__":
    main()

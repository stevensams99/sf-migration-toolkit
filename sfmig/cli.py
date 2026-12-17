"""Command line + simple interactive menu.

    python -m sfmig                      -> interactive menu (file picker dialogs)
    python -m sfmig profile  [paths] [--pick]
    python -m sfmig init-mapping [paths] [--pick] --out mapping.xlsx
    python -m sfmig run --mapping mapping.xlsx [paths] [--pick]
    python -m sfmig media [paths] [--pick] --out media.xlsx
    python -m sfmig restore-media media.xlsx out_folder
    python -m sfmig list-rules | list-formats
"""
from __future__ import annotations

import argparse
import os
import sys

from . import __version__


def _inputs(args) -> list:
    paths = list(getattr(args, "paths", []) or [])
    if getattr(args, "pick", False) or not paths:
        from .picker import pick_files
        paths += pick_files(folder=getattr(args, "folder", False))
    if not paths:
        sys.exit("No files selected.")
    return paths


def cmd_profile(args):
    from .pipeline import profile, run_folder, setup_logging
    out = run_folder(args.out, "profile")
    setup_logging(out, args.verbose)
    res = profile(_inputs(args), out, {"ocr": args.ocr, "max_media_mb": args.max_media_mb,
                                       "media_key_regex": r"^(\d+)",
                                       "dump_tables": args.dump})
    for k, v in res.items():
        print(f"{k:8}: {v}")


def cmd_init(args):
    from .pipeline import init_mapping, setup_logging
    setup_logging(os.path.dirname(os.path.abspath(args.out)) or ".", args.verbose)
    ents = [e.strip() for e in args.entities.split(",")] if args.entities else None
    print("Mapping workbook:", init_mapping(_inputs(args), args.out, entities=ents))
    print("Next: review Entities / FieldMap / ValueMaps, then run:  python -m sfmig run --mapping", args.out)


def cmd_init_templates(args):
    from .pipeline import init_from_templates, setup_logging
    setup_logging(os.path.dirname(os.path.abspath(args.out)) or ".", args.verbose)
    tdir = os.path.abspath(args.templates)
    rel = os.path.relpath(tdir, os.path.dirname(os.path.abspath(args.out)))
    print("Mapping workbook:", init_from_templates(_inputs(args), tdir, args.out, rel))


def cmd_compare(args):
    from .pipeline import compare_done
    r = compare_done(args.done, args.output, args.out, args.key)
    print(f"Matched {r['matched_rows']} rows on '{r['key']}' ({r['only_in_done']} only in the Done file, "
          f"{r['only_in_tool']} only in the tool output); {r['fields_with_differences']} fields differ.")
    print("Report:", r["report"])


def cmd_run(args):
    from .pipeline import run
    res = run(_inputs(args), args.mapping, args.out)
    for k, v in res.items():
        print(f"{k:9}: {v}")


def cmd_media(args):
    from .media import encode_file, write_media_workbook
    from .readers import expand_paths
    files = expand_paths(_inputs(args))
    recs = [encode_file(f, {"max_media_mb": args.max_media_mb, "ocr": args.ocr,
                            "media_key_regex": args.key_regex, "image_max_px": args.image_max_px}) for f in files]
    print("Media workbook:", write_media_workbook(recs, args.out))
    for r in recs:
        print(f"  {r['status']:10} {r['file_name']}  {r['size_bytes']:,} bytes  chunks={r['chunks']}")


def cmd_restore(args):
    from .media import restore_media
    for r in restore_media(args.workbook, args.out_dir):
        print(f"  {r['status']:13} {r['file_name']}")


def cmd_list_rules(args):
    from .rules import list_rules, load_custom_rules
    load_custom_rules(args.custom_rules)
    for r in list_rules():
        print(f"{r['rule']:20} ({r['parameters']})\n{'':20} {r['description']}")


def cmd_list_formats(args):
    from .readers import supported_extensions
    print("Read as tables/text:", " ".join(supported_extensions()))
    print("Archives          : .zip (extracted and read recursively)")
    print("Everything else   : treated as media/binary -> Base64 text (images, video, audio, ...)")


def interactive():
    print(f"SF Migration Toolkit v{__version__}")
    menu = {"1": "Profile source files (what does the data look like?)",
            "2": "Create mapping workbook from source files",
            "3": "Run full migration (clean + validate + SF load files)",
            "4": "Convert images/videos/any files to Base64 Excel",
            "5": "Restore files from a Base64 Excel",
            "0": "Exit"}
    for k, v in menu.items():
        print(f"  {k}. {v}")
    c = input("Choose: ").strip()
    ns = argparse.Namespace(paths=[], pick=True, folder=False, verbose=False, ocr=False, max_media_mb=25,
                            dump=True, out="output", entities=None)
    if c == "1":
        cmd_profile(ns)
    elif c == "2":
        ns.out = input("Mapping file name [mapping.xlsx]: ").strip() or "mapping.xlsx"
        cmd_init(ns)
    elif c == "3":
        ns.mapping = input("Mapping workbook path [mapping.xlsx]: ").strip().strip('"') or "mapping.xlsx"
        ns.out = None
        cmd_run(ns)
    elif c == "4":
        ns.out = input("Output workbook [media_base64.xlsx]: ").strip() or "media_base64.xlsx"
        ns.key_regex, ns.image_max_px = r"^(\d+)", None
        cmd_media(ns)
    elif c == "5":
        ns.workbook = input("Media workbook path: ").strip().strip('"')
        ns.out_dir = input("Restore into folder [restored]: ").strip() or "restored"
        cmd_restore(ns)


def main(argv=None):
    if argv is None and len(sys.argv) == 1:
        return interactive()
    p = argparse.ArgumentParser(prog="sfmig", description="Source data -> clean -> SuccessFactors import files")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("paths", nargs="*", help="Files and/or folders (omit to open a file picker)")
        sp.add_argument("--pick", action="store_true", help="Open the file picker (adds to given paths)")
        sp.add_argument("--folder", action="store_true", help="Pick a whole folder instead of files")
        sp.add_argument("-v", "--verbose", action="store_true")

    sp = sub.add_parser("profile", help="Read everything and write a data profile report")
    common(sp)
    sp.add_argument("--out", default="output")
    sp.add_argument("--ocr", action="store_true", help="OCR images / scanned PDFs (needs Tesseract)")
    sp.add_argument("--max-media-mb", type=float, default=25)
    sp.add_argument("--dump", action="store_true", help="Also write all source tables into one workbook")
    sp.set_defaults(func=cmd_profile)

    sp = sub.add_parser("init-mapping", help="Create a starter mapping workbook from the source data")
    common(sp)
    sp.add_argument("--out", default="mapping.xlsx")
    sp.add_argument("--entities", help="Comma list, e.g. BasicImport,PersonalInfo,JobInfo (default: all)")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("init-from-templates", help="Create the mapping from the client's SF templates + SAP extracts")
    common(sp)
    sp.add_argument("--templates", required=True, help="Folder with the client's SF templates (.xlsx)")
    sp.add_argument("--out", default="mapping.xlsx")
    sp.set_defaults(func=cmd_init_templates)

    sp = sub.add_parser("compare", help="Compare a manually filled ('Done') template with a tool output file")
    sp.add_argument("done")
    sp.add_argument("output", help="Tool output CSV (sf_load_files/...)")
    sp.add_argument("--out", default="compare_report.xlsx")
    sp.add_argument("--key", default=None)
    sp.set_defaults(func=cmd_compare)

    sp = sub.add_parser("run", help="Clean, validate and export SF load files")
    common(sp)
    sp.add_argument("--mapping", required=True)
    sp.add_argument("--out", default=None, help="Output base folder (default: Settings.output_dir)")
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("media", help="Convert any files (images, video...) to Base64 text in Excel")
    common(sp)
    sp.add_argument("--out", default="media_base64.xlsx")
    sp.add_argument("--max-media-mb", type=float, default=25)
    sp.add_argument("--ocr", action="store_true")
    sp.add_argument("--key-regex", default=r"^(\d+)", help="Regex to extract employee key from file name")
    sp.add_argument("--image-max-px", type=int, default=None)
    sp.set_defaults(func=cmd_media)

    sp = sub.add_parser("restore-media", help="Rebuild original files from a Base64 workbook")
    sp.add_argument("workbook")
    sp.add_argument("out_dir")
    sp.set_defaults(func=cmd_restore)

    sp = sub.add_parser("list-rules", help="Show all cleaning rules")
    sp.add_argument("--custom-rules", default="custom_rules")
    sp.set_defaults(func=cmd_list_rules)

    sp = sub.add_parser("list-formats", help="Show supported input formats")
    sp.set_defaults(func=cmd_list_formats)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()

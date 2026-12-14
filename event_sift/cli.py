"""EventSift komandrindas saskarne: python -m event_sift list|organize ..."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

from .config import ConfigError, load_config
from .exporter import export_csv, export_json
from .filtering import SORT_KEYS, filter_items, sort_items
from .grouping import effective_gap_minutes, group_items
from .metadata import FfprobeNotFoundError
from .organizer import MODES, execute_plan, plan_organization
from .pipeline import analyze_folder


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("folder", help="Mape ar video/foto failiem (meklē rekursīvi)")
    common.add_argument("--config", help="Ceļš uz config.yaml (noklusējums: ./config.yaml, ja eksistē)")
    common.add_argument("--media", choices=["video", "both", "photo"],
                        help="Mediju režīms: video (noklusējums), both (video+foto) vai photo (tikai foto)")
    common.add_argument("--hide-burst-duplicates", action="store_true",
                        help="Paslēpt sērijveida foto dublikātus (atstāt tikai asāko no katras sērijas)")
    common.add_argument("--method", choices=["time_gap", "dbscan"], help="Grupēšanas metode")
    common.add_argument("--gap", type=float, help="Laika sprīdis minūtēs jaunam notikumam")
    common.add_argument("--sensitivity", choices=["low", "medium", "high"], help="Jutīgums")
    common.add_argument("--use-device", action=argparse.BooleanOptionalAction, default=None,
                        help="Grupēt katru ierīci atsevišķi")
    common.add_argument("--use-gps", action=argparse.BooleanOptionalAction, default=None,
                        help="Sadalīt notikumu, ja GPS attālums pārsniedz rādiusu")
    common.add_argument("--suggest-names", action=argparse.BooleanOptionalAction, default=None,
                        help="Ieteikt notikumu nosaukumus no datuma/laika un GPS vietas")
    common.add_argument("--no-cache", action="store_true", help="Neizmantot kešu")
    common.add_argument("--min-score", type=float, help="Minimālais vērtējums (0–100)")
    common.add_argument("--event", type=int, help="Rādīt tikai šo notikuma numuru")
    common.add_argument("--device", help="Filtrs pēc ierīces (teksta fragments)")
    common.add_argument("--sort", default="date", choices=list(SORT_KEYS), help="Kārtošanas lauks")
    common.add_argument("--desc", action="store_true", help="Dilstoša kārtība")
    common.add_argument("--quiet", action="store_true", help="Bez progresa joslas")

    parser = argparse.ArgumentParser(
        prog="event_sift",
        description="EventSift – notikumos balstīta video un foto organizēšanas un kvalitātes filtrēšanas programma",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", parents=[common], help="Parādīt video sarakstu ar vērtējumiem / eksportēt")
    p_list.add_argument("--csv", help="Eksportēt uz CSV")
    p_list.add_argument("--json", help="Eksportēt uz JSON")

    p_org = sub.add_parser("organize", parents=[common], help="Izveidot mapju struktūru")
    p_org.add_argument("--dest", required=True, help="Mērķa mape")
    p_org.add_argument("--mode", choices=MODES, default="dry-run", help="Režīms (noklusējums: dry-run)")
    p_org.add_argument("--rename", action="store_true", help="Pievienot datumu/laiku faila nosaukuma sākumā")
    p_org.add_argument("--yes", action="store_true", help="Nejautāt apstiprinājumu (move režīmā)")
    return parser


def apply_overrides(cfg: dict, args) -> dict:
    if getattr(args, "media", None):
        cfg["media_mode"] = args.media
    g = cfg["grouping"]
    if args.method:
        g["method"] = args.method
    if args.gap is not None:
        g["gap_minutes"] = args.gap
    if args.sensitivity:
        g["sensitivity"] = args.sensitivity
    if args.use_device is not None:
        g["use_device"] = args.use_device
    if args.use_gps is not None:
        g["use_gps"] = args.use_gps
    if getattr(args, "suggest_names", None) is not None:
        g["suggest_names"] = args.suggest_names
    return cfg


def load_cfg_from_args(args) -> dict:
    path = args.config
    if path is None and Path("config.yaml").is_file():
        path = "config.yaml"
    return apply_overrides(load_config(path), args)


def print_report(events: list, items: list) -> None:
    ids = {i.event_id for i in items}
    for ev in events:
        if ev.id not in ids:
            continue
        evitems = [i for i in items if i.event_id == ev.id]
        avg = sum(i.score for i in evitems) / len(evitems)
        print(f"Notikums {ev.id:>2} ({ev.name}): {ev.start_time:%Y-%m-%d %H:%M} – {ev.end_time:%H:%M} | "
              f"{len(evitems)} vienības | vid. vērtējums {avg:.1f}")
    rows = []
    for i in items:
        s = i.subscores
        f = lambda v: "-" if v is None else f"{v:.0f}"
        if i.is_photo:
            dur_txt = ("Foto★" if i.burst_best else "Foto(d)") if i.burst_id else "Foto"
        else:
            dur_txt = f"{i.duration:.0f}s"
        rows.append({
            "Not.": i.event_id,
            "Sākums": f"{i.start_time:%Y-%m-%d %H:%M:%S}",
            "Fails": i.path.name[:32],
            "Ierīce": (i.device or "-")[:18],
            "Tips/Gar.": dur_txt,
            "Izšķ.": f"{i.metadata.width}x{i.metadata.height}",
            "VĒRT.": f"{i.score:.1f}",
            "Teh": f(s.technical), "Gar": f(s.duration), "Kust": f(s.motion),
            "Asum": f(s.sharpness), "Eksp": f(s.exposure),
        })
    print()
    print(pd.DataFrame(rows).to_string(index=False) if rows else "Nav vienību, kas atbilst filtriem.")


def run(args) -> int:
    cfg = load_cfg_from_args(args)
    items, problems = analyze_folder(args.folder, cfg, use_cache=not args.no_cache,
                                     show_progress=not args.quiet)
    for path, msg in problems:
        print(f"BRĪDINĀJUMS: izlaists {path}: {msg}", file=sys.stderr)
    if not items:
        print("Nav atrasts neviens derīgs mediju fails.")
        return 1
    events = group_items(items, cfg)
    g = cfg["grouping"]
    n_vid = sum(not i.is_photo for i in items)
    n_ph = sum(i.is_photo for i in items)
    n_dup = sum(i.is_photo and i.burst_id is not None and not i.burst_best for i in items)
    dup_info = f", sēriju dublikāti: {n_dup}" if n_dup else ""
    print(f"Atrasti {len(items)} faili ({n_vid} video, {n_ph} foto{dup_info}), {len(events)} notikumi "
          f"(metode: {g['method']}, sprīdis: {effective_gap_minutes(g):.0f} min).")
    selected = filter_items(
        items, args.min_score, args.event, args.device,
        hide_burst_duplicates=getattr(args, "hide_burst_duplicates", False),
    )
    selected = sort_items(selected, args.sort, args.desc)

    if args.command == "list":
        print_report(events, selected)
        if args.csv:
            print(f"CSV saglabāts: {export_csv(args.csv, selected, events)}")
        if args.json:
            print(f"JSON saglabāts: {export_json(args.json, selected, events)}")
        return 0

    # organize
    rename = args.rename or cfg["organizer"]["rename"]
    plan = plan_organization(events, args.dest, rename=rename, allowed=selected)
    if args.mode == "move" and not args.yes:
        if input(f"Pārvietot {len(plan)} failus uz '{args.dest}'? [j/N]: ").strip().lower() not in ("j", "y"):
            print("Atcelts.")
            return 0
    done, errors = execute_plan(plan, args.mode)
    for src, msg in errors:
        print(f"KĻŪDA: {src}: {msg}", file=sys.stderr)
    if args.mode == "dry-run":
        print(f"\nDRY-RUN: neviens fails netika mainīts ({done} darbības parādītas). "
              f"Lai izpildītu, lieto --mode copy vai --mode move.")
    else:
        print(f"\nPabeigts ({args.mode}): {done} faili, kļūdas: {len(errors)}.")
    return 0 if not errors else 3


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except FfprobeNotFoundError as exc:
        print(f"KĻŪDA: {exc}", file=sys.stderr)
        return 2
    except (ConfigError, FileNotFoundError, ValueError) as exc:
        print(f"KĻŪDA: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Pārtraukts.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

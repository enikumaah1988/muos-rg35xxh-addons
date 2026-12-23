"""muOS 標準の機種・コア・Catalogue 情報から対応同期範囲を検出する。"""
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat

from drive_sync import App, EXTENSIONS, _slot_conflicts, durable, exclusive, logical_scope_slot, plain_chain, read
from local_bisync import assert_plain, safe_slug

SYSTEM_LABELS = {
    "gba": "ゲームボーイアドバンス",
    "pce": "PCエンジン",
    "pcecd": "PCエンジン CD-ROM²",
    "sfc": "スーパーファミコン",
    "ps1": "PlayStation",
    "fc": "ファミコン",
    "nes": "NES / ファミコン",
    "fds": "ファミコンディスクシステム",
    "gb": "ゲームボーイ",
    "gbc": "ゲームボーイカラー",
    "md": "メガドライブ",
    "mdcd": "メガCD",
    "sega32x": "スーパー32X",
    "sms": "マスターシステム",
    "gg": "ゲームギア",
    "ss": "セガサターン",
    "dc": "ドリームキャスト",
    "n64": "NINTENDO 64",
    "nds": "ニンテンドーDS",
    "psp": "PSP",
    "vb": "バーチャルボーイ",
    "ws": "ワンダースワン",
    "wsc": "ワンダースワンカラー",
    "ngp": "ネオジオポケット",
    "ngpc": "ネオジオポケットカラー",
    "neogeo": "ネオジオ",
    "neocd": "ネオジオCD",
    "arcade": "アーケード",
    "lynx": "Atari Lynx",
    "3do": "3DO",
    "msx": "MSX",
    "amiga": "Amiga",
    "c64": "Commodore 64",
    "scummvm": "ScummVM",
    "pico8": "PICO-8",
    "ports": "Ports（非対象）",
    "other": "共通",
}

FOLDER_ALIASES = {"ps": "ps1"}

VERIFIED_PICKLES_CORES = {
    "mgba": {".gba"},
    "mednafen_pce": {".pce"},
    "mednafen_pce_fast": {".pce"},
    "snes9x": {".sfc", ".smc"},
}

VERIFIED_PICKLES_SYSTEMS = {
    "mgba": "gba",
    "mednafen_pce": "pce",
    "mednafen_pce_fast": "pce",
    "snes9x": "sfc",
}

SYSTEM_EXTRA_EXTENSIONS = {
    "fds": ("fds",),
    "supergrafx": ("sgx",),
    "sega32x": ("32x",),
    "sg1000": ("sg",),
    "vb": ("vb", "vboy"),
    "ws": ("ws",),
    "wsc": ("wsc", "ws"),
    "ngp": ("ngp",),
    "ngpc": ("ngc", "ngp"),
    "lynx": ("lnx",),
    "psp": ("cso",),
    "dc": ("gdi", "cdi"),
    "ss": ("mdf", "mds"),
    "a2600": ("a26",),
    "a5200": ("a52",),
    "a7800": ("a78",),
    "pokemini": ("min",),
    "gw": ("mgw",),
    "coleco": ("col",),
    "intv": ("int",),
    "vectrex": ("vec",),
    "msx": ("rom", "mx1", "mx2", "dsk", "cas"),
    "amiga": ("adf", "lha", "hdf", "ipf", "dms"),
    "c64": ("d64", "t64", "prg", "crt", "g64", "tap"),
    "dos": ("exe", "com", "bat", "dosz", "conf"),
    "scummvm": ("scummvm",),
    "pico8": ("p8",),
}

NON_ROM_CATALOGUES = {"External - Ports", "Book Reader", "Media Player", "Internet TV/Radio"}


def _norm_key(value):
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _safe_id(value, fallback):
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", value.lower()).strip("-_")
    try:
        return safe_slug(cleaned)
    except ValueError:
        return safe_slug(fallback)


def _read_json(path):
    try:
        if path and path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return None


def _muos_paths(lab=None):
    if lab is not None:
        if not isinstance(lab, Path):
            return None
        muos = lab / "muos"
        return {
            "core_json": [muos / "manifest" / "core.json"],
            "folder_json": [muos / "name" / "folder.json"],
            "content": [muos / "content"],
            "cores": [lab / "cores"],
            "stores": [lab / "local"],
            "roms": [lab / "local" / "roms"],
            "bindmap": muos / "bindmap",
            "bios_ref": muos / "bios",
        }
    return {
        "core_json": [
            Path("/run/muos/storage/info/manifest/core.json"),
            Path("/opt/muos/share/info/manifest/core.json"),
        ],
        "folder_json": [
            Path("/run/muos/storage/info/name/folder.json"),
            Path("/opt/muos/share/info/name/folder.json"),
        ],
        "content": [Path("/opt/muos/share/info/content")],
        "cores": [Path("/opt/muos/share/core")],
        "stores": [Path("/mnt/sdcard"), Path("/mnt/mmc")],
        "roms": [Path("/mnt/sdcard/ROMS"), Path("/mnt/mmc/ROMS")],
        "bindmap": Path("/run/muos/storage/bindmap"),
        "bios_ref": Path("/run/muos/storage/bios"),
    }


def _first_json(paths):
    for p in paths:
        data = _read_json(p)
        if isinstance(data, dict):
            return data
    return {}


def _match_system(folder_name, core_json, folder_json, content_cfg):
    key = _norm_key(folder_name)
    if content_cfg:
        lines = [ln.strip() for ln in content_cfg.splitlines() if ln.strip()]
        if len(lines) >= 2:
            cat_name = lines[1]
            for sys_key, entry in core_json.items():
                if entry.get("catalogue") == cat_name or sys_key == cat_name:
                    return sys_key, entry, lines[0]
    mapped = folder_json.get(key)
    for sys_key, entry in core_json.items():
        if key in {_norm_key(item) for item in entry.get("friendly", [])}:
            return sys_key, entry, None
        if mapped and _norm_key(mapped) in {_norm_key(sys_key), _norm_key(entry.get("catalogue", ""))}:
            return sys_key, entry, None
    return None, None, None


def _rom_scope_system(scope):
    parts = scope["remote"].removeprefix("Gaming/").split("/")
    category = parts[0]
    if category == "roms" and len(parts) > 1:
        return parts[1]
    if category == "muos" and len(parts) >= 4 and parts[1] == "catalogue":
        return parts[2]
    if category in ("artwork", "metadata") and len(parts) > 2 and parts[1] == "muos":
        return parts[2]
    if scope.get("rom_scope", "").startswith("roms-"):
        return scope["rom_scope"][5:]
    return "other"


def _installed_cores(paths):
    cores = set()
    for directory in paths:
        if directory.is_dir():
            for item in directory.glob("*_libretro.so"):
                cores.add(item.name[:-12])
    return cores


def _existing_dir(path):
    try:
        if not path.is_dir():
            return False
        plain_chain(Path(path.anchor), path)
        return True
    except (OSError, ValueError):
        return False


def _parse_bindmap_bios(bindmap_path):
    """muOS の bindmap（key|TAG|/abs/path 形式）から bios 行を厳密に 1 件取得する。"""
    if not isinstance(bindmap_path, Path) or not os.path.lexists(bindmap_path):
        return None, "BIOS の bindmap が見つかりません"
    try:
        info = assert_plain(bindmap_path)
        if not stat.S_ISREG(info.st_mode):
            return None, "BIOS の bindmap が通常ファイルではありません"
        text = bindmap_path.read_text(encoding="utf-8", errors="strict")
    except (OSError, UnicodeDecodeError, ValueError):
        return None, "BIOS の bindmap を読み取れません"
    entries = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split("|")
        if parts[0] == "bios":
            if len(parts) != 3 or any(not p for p in parts):
                return None, "BIOS の bindmap 形式が不正です"
            entries.append((parts[1], parts[2]))
    if not entries:
        return None, "bindmap に BIOS の定義がありません"
    if len(entries) != 1:
        return None, "bindmap に BIOS の定義が重複しています"
    return entries[0], ""


def resolve_bios_location(*, lab=None, paths=None, mount_check=os.path.ismount, mount_roots=None):
    """有効な共通 BIOS 保存先を一意に特定する（特定不能時は (None, 理由)）。"""
    paths = paths or _muos_paths(lab)
    if paths is None:
        return None, "BIOS の参照先設定が不正です"
    parsed, err = _parse_bindmap_bios(paths.get("bindmap"))
    if err:
        return None, err
    tag, phys_raw = parsed
    if tag not in ("SDCARD", "ROM"):
        return None, "未対応の BIOS マウント種別です"
    phys = Path(phys_raw)
    if not phys.is_absolute() or ".." in phys.parts:
        return None, "BIOS の物理パスが不正です"

    if lab is None:
        roots = mount_roots if mount_roots is not None else {
            "SDCARD": Path("/mnt/sdcard"),
            "ROM": Path("/mnt/mmc"),
        }
        mount_root = roots[tag]
        if not mount_check(str(mount_root)):
            return None, "BIOS の保存先マウントが有効ではありません"
        try:
            rel = PurePosixPath(phys.relative_to(mount_root).as_posix().casefold())
        except ValueError:
            return None, "BIOS の物理保存先がマウント先と異なります"
        if str(rel) != "muos/bios":
            return None, "BIOS の物理保存先が許容外です"
        if not _existing_dir(phys):
            return None, "BIOS の物理フォルダーが存在しません"
        bios_ref = paths.get("bios_ref")
        if not isinstance(bios_ref, Path) or not os.path.lexists(bios_ref):
            return None, "BIOS の実参照先が特定できません"
        try:
            ref_info = assert_plain(bios_ref)
            if not stat.S_ISDIR(ref_info.st_mode) or not os.path.samefile(bios_ref, phys):
                return None, "BIOS の実参照先が物理保存先と異なります"
        except (OSError, ValueError):
            return None, "BIOS の実参照先が特定できません"
        return phys, ""

    local_root = lab / "local"
    try:
        rel_posix = PurePosixPath(phys.relative_to(local_root).as_posix().casefold()).as_posix()
    except ValueError:
        return None, "試験用 BIOS の物理保存先が不正です"
    expected_tag = {"sd1/muos/bios": "ROM", "sd2/muos/bios": "SDCARD"}.get(rel_posix)
    if rel_posix not in ("muos/bios", "sd1/muos/bios", "sd2/muos/bios"):
        return None, "試験用 BIOS の物理保存先が許容外です"
    if expected_tag and expected_tag != tag:
        return None, "BIOS のマウントタグと物理保存先が異なります"
    if mount_roots is not None:
        mount_root = mount_roots[tag]
        if not phys.is_relative_to(mount_root) or not mount_check(str(mount_root)):
            return None, "BIOS の保存先マウントが有効ではありません"
    if not _existing_dir(phys):
        return None, "BIOS の物理フォルダーが存在しません"
    bios_ref = paths.get("bios_ref")
    if isinstance(bios_ref, Path) and os.path.lexists(bios_ref):
        try:
            ref_info = assert_plain(bios_ref)
            if not stat.S_ISDIR(ref_info.st_mode) or not os.path.samefile(bios_ref, phys):
                return None, "BIOS の実参照先が物理保存先と異なります"
        except (OSError, ValueError):
            return None, "BIOS の実参照先が特定できません"
    return phys, ""


def discover_platform_state(scopes, *, lab=None, production=True):
    """muOS の標準構成と既存スコープを照合し、候補範囲と非対応理由を返す。"""
    prefix = "" if production else "Gaming/"
    paths = _muos_paths(lab)
    if paths is None:
        return [], {}, dict(SYSTEM_LABELS)
    core_json = _first_json(paths["core_json"])
    folder_json = _first_json(paths["folder_json"])
    installed_cores = _installed_cores(paths["cores"])

    existing_ids = {s["id"] for s in scopes}
    existing_locals = {str(Path(s["local"])).casefold().rstrip("/") + "/" for s in scopes}
    existing_remotes = {s["remote"].casefold().rstrip("/") + "/" for s in scopes}
    existing_slots = {slot for s in scopes for slot in (logical_scope_slot(s.get("remote", "")),) if slot is not None}

    system_names = dict(SYSTEM_LABELS)
    unsupported = {}
    candidates = []

    def _overlaps(item, pool):
        return item in pool or any(item.startswith(other) or other.startswith(item) for other in pool)

    def can_add(candidate):
        if candidate["id"] in existing_ids:
            return False
        slot = logical_scope_slot(candidate.get("remote", ""))
        if slot is not None and _slot_conflicts(existing_slots, slot):
            return False
        local_p = str(Path(candidate["local"])).casefold().rstrip("/") + "/"
        remote_p = candidate["remote"].casefold().rstrip("/") + "/"
        if _overlaps(local_p, existing_locals) or _overlaps(remote_p, existing_remotes):
            return False
        return True

    def register(candidate):
        if can_add(candidate):
            existing_ids.add(candidate["id"])
            slot = logical_scope_slot(candidate.get("remote", ""))
            if slot is not None:
                existing_slots.add(slot)
            existing_locals.add(str(Path(candidate["local"])).casefold().rstrip("/") + "/")
            existing_remotes.add(candidate["remote"].casefold().rstrip("/") + "/")
            candidates.append(candidate)

    # 共通 BIOS 範囲は core.json の有無に依存せず検出する（既定 OFF・重複および旧 bios との併存なし）
    bios_dir, _ = resolve_bios_location(lab=lab, paths=paths)
    if bios_dir is not None:
        register({
            "id": "system",
            "local": str(bios_dir),
            "remote": f"{prefix}system",
            "enabled": False,
            "label": "共通 BIOS",
        })

    if not core_json:
        return candidates, unsupported, system_names

    rom_dirs = {}
    for rom_root in paths["roms"]:
        if _existing_dir(rom_root):
            for entry in sorted(rom_root.iterdir(), key=lambda p: p.name.casefold()):
                if _existing_dir(entry):
                    rom_dirs.setdefault(entry.name, entry)
    for content_root in paths["content"]:
        if content_root.is_dir():
            for entry in sorted(content_root.iterdir(), key=lambda p: p.name.casefold()):
                if entry.is_dir() and entry.name not in rom_dirs:
                    rom_dirs.setdefault(entry.name, None)

    known_rom_by_sys = {_rom_scope_system(s): s["id"] for s in scopes if s["id"].startswith("roms-")}
    seen_catalogues = set()

    resolved_entries = []
    core_to_systems = {}
    active_core_systems = {}
    for folder_name, rom_path in rom_dirs.items():
        cfg_text = ""
        for content_root in paths["content"]:
            cfg = content_root / folder_name / "core.cfg"
            if cfg.is_file():
                cfg_text = cfg.read_text(encoding="utf-8", errors="replace")
                break
        sys_key, sys_entry, active_core = _match_system(folder_name, core_json, folder_json, cfg_text)
        raw_slug = FOLDER_ALIASES.get(folder_name.lower(), folder_name.lower())
        slug = _safe_id(raw_slug, "sys")
        if slug not in system_names:
            system_names[slug] = (sys_entry or {}).get("name") or folder_json.get(_norm_key(folder_name)) or folder_name
        catalogue_name = (sys_entry or {}).get("catalogue") or folder_json.get(_norm_key(folder_name)) or folder_name
        core_candidates = []
        if active_core and active_core.endswith("_libretro.so"):
            active_name = active_core[:-12]
            core_candidates.append(active_name)
            active_core_systems.setdefault(active_name, set()).add(slug)
        for lr_entry in ((sys_entry or {}).get("libretro") or {}).values():
            core_file = lr_entry.get("core") or ""
            if core_file.endswith("_libretro.so"):
                core_candidates.append(core_file[:-12])
        core_candidates = list(dict.fromkeys(core_candidates))
        for core_name in core_candidates:
            core_to_systems.setdefault(core_name, set()).add(slug)
        resolved_entries.append((folder_name, rom_path, sys_entry, catalogue_name, slug, core_candidates))

    for folder_name, rom_path, sys_entry, catalogue_name, slug, core_candidates in resolved_entries:
        if catalogue_name in NON_ROM_CATALOGUES or folder_name.lower() == "ports":
            unsupported.setdefault(slug, {})["roms"] = "未対応（非ROM管理対象）"
            unsupported[slug]["saves"] = "未対応（外部起動形式）"
            unsupported[slug]["states"] = "未対応（外部起動形式）"
            continue

        rom_scope_id = known_rom_by_sys.get(slug)
        if rom_path is None:
            if rom_scope_id is None:
                unsupported.setdefault(slug, {})["roms"] = "未対応（端末に保存先なし）"
        elif rom_scope_id is None:
            extra_exts = SYSTEM_EXTRA_EXTENSIONS.get(slug, ())
            base_exts = EXTENSIONS["roms"].split()
            merged_exts = list(dict.fromkeys([*base_exts, *extra_exts]))
            cand = {
                "id": _safe_id(f"roms-{slug}", "roms-sys"),
                "local": str(rom_path),
                "remote": f"{prefix}roms/{slug}",
                "enabled": False,
                "label": f"{system_names[slug]} の ROM",
            }
            if extra_exts:
                cand["extensions"] = merged_exts
            register(cand)
            if cand["id"] in existing_ids:
                rom_scope_id = cand["id"]
                known_rom_by_sys[slug] = rom_scope_id

        # Catalogue 画像・説明（実機に存在する有効ストアのフォルダーのみ・共有 Catalogue 重複防止）
        if catalogue_name not in seen_catalogues:
            for store in paths["stores"]:
                cat_base = store / ("catalogue" if lab is not None else "MUOS/info/catalogue") / catalogue_name
                if not _existing_dir(cat_base):
                    continue
                seen_catalogues.add(catalogue_name)
                for kind, cat_type, remote_path, label_suffix, extra in (
                    ("box", "artwork", f"{prefix}muos/catalogue/{slug}/box", "のパッケージ画像", {}),
                    ("preview", "artwork", f"{prefix}muos/catalogue/{slug}/preview", "のプレビュー画像", {}),
                    ("text", "metadata", f"{prefix}muos/catalogue/{slug}/text", "のゲーム説明", {"catalogue_text": True}),
                ):
                    target_dir = cat_base / kind
                    if _existing_dir(target_dir):
                        register({
                            "id": _safe_id(f"catalogue-{slug}-{kind}", "catalogue-sys"),
                            "local": str(target_dir),
                            "remote": remote_path,
                            "enabled": False,
                            "label": f"{system_names[slug]} {label_suffix}",
                            **extra,
                        })
                break

        # Pickles セーブ・ステート（実証済み4コアかつ 1対1 で安全に照合できる範囲のみ）
        verified_for_sys = [
            c for c in core_candidates
            if c in VERIFIED_PICKLES_CORES
            and c in installed_cores
            and VERIFIED_PICKLES_SYSTEMS.get(c) == slug
            and len(active_core_systems.get(c, {slug}) | {slug}) == 1
        ]
        has_existing_saves = any(_rom_scope_system(s) == slug and s["id"].endswith("-saves") for s in scopes)
        has_existing_states = any(_rom_scope_system(s) == slug and s["id"].endswith("-states") for s in scopes)

        if verified_for_sys and rom_scope_id:
            for core_name in verified_for_sys:
                for pkind, cat_name, label_kind in (("sram", "saves", "ゲーム内セーブ"), ("state", "states", "中断セーブ")):
                    for store in paths["stores"]:
                        pickles_dir = store / ("pickles" if lab is not None else "MUOS/pickles") / pkind / core_name
                        if _existing_dir(pickles_dir):
                            register({
                                "id": _safe_id(f"pickles-{core_name}-{cat_name}", f"pickles-{cat_name}"),
                                "label": f"{system_names[slug]}（{core_name}） の{label_kind}",
                                "format": "pickles",
                                "rom_scope": rom_scope_id,
                                "enabled": False,
                                "local": str(pickles_dir),
                                "remote": f"{prefix}{cat_name}/{core_name}/pickles",
                            })
                            if cat_name == "saves":
                                has_existing_saves = True
                            else:
                                has_existing_states = True
                            break

        has_shared_verified_core = any(
            c in VERIFIED_PICKLES_CORES and VERIFIED_PICKLES_SYSTEMS.get(c) != slug
            for c in core_candidates
        ) or any(
            c in VERIFIED_PICKLES_CORES and len(active_core_systems.get(c, set())) > 1
            for c in core_candidates
        )
        has_shared_candidate = any(len(core_to_systems.get(c, set())) > 1 for c in core_candidates)
        if not has_existing_saves or not has_existing_states:
            if has_shared_verified_core:
                reason = "未対応（共有保存先・要個別確認）"
            elif core_candidates and has_shared_candidate:
                reason = "未対応（対応候補・共有保存先）"
            elif core_candidates:
                reason = "未対応（対応候補・未検証）"
            else:
                reason = "未対応（保存形式未確認）"
            if not has_existing_saves:
                unsupported.setdefault(slug, {})["saves"] = reason
            if not has_existing_states:
                unsupported.setdefault(slug, {})["states"] = reason

    return candidates, unsupported, system_names


def _has_rom_files(rom_dir):
    if not _existing_dir(rom_dir):
        return False
    for _, _, files in os.walk(rom_dir):
        if any(name != "RCLONE_TEST" and not name.startswith(".") for name in files):
            return True
    return False


def _folder_core_cfg(paths, folder):
    for content_root in paths["content"]:
        cfg = content_root / folder / "core.cfg"
        if not cfg.is_file() and content_root.is_dir():
            cfg = next((d / "core.cfg" for d in content_root.iterdir()
                        if d.is_dir() and d.name.casefold() == folder.casefold() and (d / "core.cfg").is_file()), None)
        if cfg and cfg.is_file():
            return cfg.read_text(encoding="utf-8", errors="replace")
    return ""


def _folder_uses_core(folder, paths, expected_so, core_json, folder_json):
    cfg_text = _folder_core_cfg(paths, folder)
    if cfg_text:
        lines = [ln.strip() for ln in cfg_text.splitlines() if ln.strip()]
        if lines:
            return lines[0] == expected_so
    _, sys_entry, _ = _match_system(folder, core_json, folder_json, "")
    if sys_entry:
        cores = {lr.get("core") for lr in (sys_entry.get("libretro") or {}).values() if lr.get("core")}
        return cores == {expected_so}
    return False


def shared_pickles_collision(scopes, scope, *, lab=None):
    """既存の有効な Pickles 範囲に対し、別機種が同一コア・保存先を共有していないか検査する。"""
    if not scope.get("enabled") or scope.get("format") != "pickles":
        return None
    core = Path(scope["local"]).name
    rom_scope_id = scope.get("rom_scope")
    category = scope.get("remote", "").removeprefix("Gaming/").split("/")[0]
    for other in scopes:
        if other is scope or not other.get("enabled"):
            continue
        other_cat = other.get("remote", "").removeprefix("Gaming/").split("/")[0]
        if other.get("format") == "pickles" and other_cat == category and Path(other["local"]).name == core:
            return other.get("label", other["id"])
    paths = _muos_paths(lab)
    if paths is None:
        return None
    expected_so = f"{core}_libretro.so"
    core_json = _first_json(paths["core_json"])
    folder_json = _first_json(paths["folder_json"])
    own_folders = {Path(s["local"]).name.casefold() for s in scopes if s["id"] == rom_scope_id and s.get("local")}
    seen_folders = set(own_folders)
    for other in scopes:
        if other["id"] == rom_scope_id:
            continue
        other_cat = other.get("remote", "").removeprefix("Gaming/").split("/")[0]
        if other_cat != "roms":
            continue
        rom_path = Path(other["local"])
        folder = rom_path.name
        seen_folders.add(folder.casefold())
        if not other.get("enabled") and not _has_rom_files(rom_path):
            continue
        if _folder_uses_core(folder, paths, expected_so, core_json, folder_json):
            return folder
    for rom_root in paths["roms"]:
        if not _existing_dir(rom_root):
            continue
        for entry in sorted(rom_root.iterdir(), key=lambda p: p.name.casefold()):
            key = entry.name.casefold()
            if key in seen_folders or not _existing_dir(entry):
                continue
            seen_folders.add(key)
            if _has_rom_files(entry) and _folder_uses_core(entry.name, paths, expected_so, core_json, folder_json):
                return entry.name
    return None


def upgrade_discovered_scopes(app):
    """未登録の対応機種範囲を既定 OFF で追記する（プロファイル全体の整合確認後に永続化）。"""
    candidates, _, _ = discover_platform_state(app.scopes, lab=app.lab, production=app.production)
    if not candidates:
        return app
    probe = App.__new__(App)
    probe.root, probe.lab = app.root, app.lab
    base_scopes = list(app.scopes)
    valid = []
    for scope in candidates:
        try:
            probe.validate_scopes(base_scopes + valid + [scope])
        except Exception:
            continue
        valid.append(scope)
    if not valid:
        return app
    with exclusive(app.root):
        profile = read(app.root / "profile.json")
        if profile == app.profile:
            combined = list(profile["scopes"]) + valid
            try:
                probe.validate_scopes(combined)
            except Exception:
                return app
            durable(app.root / "profile.json", profile | {"scopes": combined})
    return App(app.root, lab=app.lab, guard=app.guard)

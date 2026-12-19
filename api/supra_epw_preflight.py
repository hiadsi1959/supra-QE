#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Garde-fous EPW 6.1 : générer / corriger les paramètres avant lancement.

Leçons Nb (décembre 2026) :
  * epw.x : nproc == npool × nimage  → géré à part (_qe_mpi_extra_args)
  * kmaps n'est plus dans le namelist &inputepw
  * NSCF EPW : grille k complète nk1×nk2×nk3 (K_POINTS crystal), SANS nosym
    (EPW ≥5.3 : nosym=.true. corrompt kgmap → malloc après « Symmetries of crystal »)
  * dis_win / dis_froz sont des eV QE **absolus** (pas EF=0) ; trop étroits → abort Wannier90
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

_KMAPS_RE = re.compile(r"^[ \t]*kmaps[ \t]*=[ \t]*\S+.*\n?", re.IGNORECASE | re.MULTILINE)
_ELI_TRUE_RE = re.compile(r"^\s*eliashberg\s*=\s*\.true\.", re.IGNORECASE | re.MULTILINE)
_EPHWRITE_RE = re.compile(r"^\s*ephwrite\s*=\s*(\.true\.|\.false\.)", re.IGNORECASE | re.MULTILINE)
_NK_RE = re.compile(r"^\s*nk([123])\s*=\s*(\d+)", re.IGNORECASE | re.MULTILINE)
_NBNDSUB_RE = re.compile(r"^\s*nbndsub\s*=\s*(\d+)", re.IGNORECASE | re.MULTILINE)
_WIN_RE = re.compile(
    r"^\s*(dis_win_min|dis_win_max|dis_froz_min|dis_froz_max)\s*=\s*([^\s!,/]+)",
    re.IGNORECASE | re.MULTILINE,
)
_KPTS_OUT_RE = re.compile(r"number of k points\s*=\s*(\d+)", re.IGNORECASE)
_FERMI_RE = re.compile(r"the Fermi energy is\s+([-\d.]+)\s+ev", re.IGNORECASE)
_CALC_RE = re.compile(r"^\s*calculation\s*=\s*'([^']+)'", re.IGNORECASE | re.MULTILINE)


def strip_kmaps(text: str) -> Tuple[str, bool]:
    """Retire kmaps du namelist (absent d'EPW 6.1)."""
    new, n = _KMAPS_RE.subn("", text)
    return new, n > 0


def ensure_ephwrite_for_eliashberg(text: str) -> Tuple[str, bool]:
    """eliashberg=.true. exige ephwrite=.true. (dossier prefix.ephmat/ + freq)."""
    if not _ELI_TRUE_RE.search(text):
        return text, False
    m = _EPHWRITE_RE.search(text)
    if m:
        if m.group(1).lower() == ".true.":
            return text, False
        return _EPHWRITE_RE.sub("    ephwrite       = .true.", text, count=1), True
    new, n = _ELI_TRUE_RE.subn(
        "    eliashberg     = .true.\n    ephwrite       = .true.",
        text,
        count=1,
    )
    return new, n > 0


def host_mem_gb() -> Optional[float]:
    try:
        txt = Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r"MemTotal:\s+(\d+)\s+kB", txt, re.I)
    return (int(m.group(1)) / 1024.0 / 1024.0) if m else None


def max_epw_fine_grid(mem_gb: Optional[float]) -> int:
    """nkf/nqf max pour ne pas malloc après kgmap (poste 11 Go ≠ cluster 64 Go)."""
    if mem_gb is None:
        return 40
    if mem_gb < 16:
        return 12
    if mem_gb < 20:
        return 16
    if mem_gb < 32:
        return 20
    if mem_gb < 48:
        return 32
    return 40


def _replace_fine_triplet(text: str, key: str, n: int) -> str:
    line = f"    {key}1 = {n}, {key}2 = {n}, {key}3 = {n}"
    pat_line = re.compile(
        rf"^[ \t]*{key}1\s*=\s*\d+\s*,\s*{key}2\s*=\s*\d+\s*,\s*{key}3\s*=\s*\d+[ \t]*$",
        re.IGNORECASE | re.MULTILINE,
    )
    if pat_line.search(text):
        return pat_line.sub(line, text, count=1)
    out = text
    for i in (1, 2, 3):
        pat = re.compile(
            rf"^[ \t]*{key}{i}\s*=\s*\d+.*$",
            re.IGNORECASE | re.MULTILINE,
        )
        if pat.search(out):
            out = pat.sub(f"    {key}{i} = {n}", out, count=1)
    return out


def clamp_epw_fine_grid(
    text: str,
    mem_gb: Optional[float] = None,
) -> Tuple[str, Optional[int], Optional[int]]:
    """Ramène nkf/nqf au plafond machine. Retourne (texte, n_avant, n_après)."""
    cap = max_epw_fine_grid(mem_gb if mem_gb is not None else host_mem_gb())
    found: List[int] = []
    for key in ("nkf", "nqf"):
        m = re.search(
            rf"{key}1\s*=\s*(\d+)\s*,\s*{key}2\s*=\s*(\d+)\s*,\s*{key}3\s*=\s*(\d+)",
            text,
            re.IGNORECASE,
        )
        if m:
            found.extend(int(m.group(i)) for i in (1, 2, 3))
        else:
            for i in (1, 2, 3):
                mm = re.search(rf"^\s*{key}{i}\s*=\s*(\d+)", text, re.I | re.M)
                if mm:
                    found.append(int(mm.group(1)))
    if not found:
        return text, None, cap
    current = max(found)
    if current <= cap:
        return text, current, current
    text = _replace_fine_triplet(text, "nkf", cap)
    text = _replace_fine_triplet(text, "nqf", cap)
    return text, current, cap


def parse_nk_mesh(epw_text: str) -> Optional[Tuple[int, int, int]]:
    found: Dict[int, int] = {}
    for m in _NK_RE.finditer(epw_text):
        found[int(m.group(1))] = int(m.group(2))
    if {1, 2, 3} <= set(found):
        return found[1], found[2], found[3]
    # nk1 = 8, nk2 = 8, nk3 = 8 sur une ligne
    m = re.search(
        r"nk1\s*=\s*(\d+)\s*,\s*nk2\s*=\s*(\d+)\s*,\s*nk3\s*=\s*(\d+)",
        epw_text,
        re.IGNORECASE,
    )
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    return None


def parse_nbndsub(epw_text: str, default: int = 10) -> int:
    m = _NBNDSUB_RE.search(epw_text)
    return int(m.group(1)) if m else default


def parse_windows(epw_text: str) -> Dict[str, Optional[float]]:
    out = {
        "dis_win_min": None,
        "dis_win_max": None,
        "dis_froz_min": None,
        "dis_froz_max": None,
    }
    for m in _WIN_RE.finditer(epw_text):
        try:
            out[m.group(1).lower()] = float(m.group(2).replace("d", "e").replace("D", "e"))
        except ValueError:
            continue
    return out


def kmesh_crystal(n1: int, n2: int, n3: int) -> str:
    """Grille Γ-centrée, même ordre que kmesh.pl / exemples EPW."""
    nx, ny, nz = (max(1, int(n1)), max(1, int(n2)), max(1, int(n3)))
    ntot = nx * ny * nz
    w = 1.0 / ntot
    lines = ["K_POINTS crystal", str(ntot)]
    for i in range(nx):
        for j in range(ny):
            for k in range(nz):
                lines.append(
                    f"  {i / nx:12.8f} {j / ny:12.8f} {k / nz:12.8f} {w:.6e}"
                )
    return "\n".join(lines)


def parse_nscf_bands(nscf_out: str) -> Tuple[Optional[int], Optional[float], List[List[float]]]:
    """nk, EF (eV), listes d'énergies par k depuis un journal pw.x nscf."""
    nk = None
    m = _KPTS_OUT_RE.search(nscf_out)
    if m:
        nk = int(m.group(1))
    ef = None
    m = _FERMI_RE.search(nscf_out)
    if m:
        ef = float(m.group(1))
    marker = "End of band structure calculation"
    body = nscf_out[nscf_out.find(marker):] if marker in nscf_out else nscf_out
    blocks = re.split(r"\n\s+k\s*=", body)[1:]
    eigs: List[List[float]] = []
    for blk in blocks:
        mm = re.search(
            r"bands \(ev\):\s*(.*?)\n\s*occupation numbers",
            blk,
            re.IGNORECASE | re.DOTALL,
        )
        if not mm:
            continue
        vals = [float(x) for x in mm.group(1).split()]
        if vals:
            eigs.append(vals)
    return nk, ef, eigs


def _count_in_window(row: Sequence[float], lo: float, hi: float) -> int:
    return sum(1 for e in row if lo - 1e-8 <= e <= hi + 1e-8)


def windows_valid(
    eigs: Sequence[Sequence[float]],
    nbndsub: int,
    win: Dict[str, Optional[float]],
    ef: Optional[float] = None,
) -> bool:
    wmin, wmax = win.get("dis_win_min"), win.get("dis_win_max")
    fmin, fmax = win.get("dis_froz_min"), win.get("dis_froz_max")
    if None in (wmin, wmax, fmin, fmax) or not eigs:
        return False
    if not (wmin < wmax and fmin < fmax):
        return False
    if fmin < wmin - 1e-6 or fmax > wmax + 1e-6:
        return False
    if ef is not None and not (fmin < ef < fmax and wmin < ef < wmax):
        return False
    outer = [_count_in_window(row, wmin, wmax) for row in eigs]
    frozen = [_count_in_window(row, fmin, fmax) for row in eigs]
    return min(outer) >= nbndsub and max(frozen) <= nbndsub


def suggest_wannier_windows(
    eigs: Sequence[Sequence[float]],
    ef: float,
    nbndsub: int,
) -> Dict[str, float]:
    """Fenêtres absolues (eV QE) : outer ≥ nbndsub partout, frozen ≤ nbndsub, autour de EF."""
    flat = [e for row in eigs for e in row]
    emin, emax = min(flat), max(flat)
    nsub = max(1, int(nbndsub))

    def outer_ok(lo: float, hi: float) -> bool:
        return min(_count_in_window(row, lo, hi) for row in eigs) >= nsub

    wmin, wmax = ef - 20.0, ef + 15.0
    guard = 0
    while not outer_ok(wmin, wmax) and guard < 80:
        guard += 1
        if wmin > emin + 0.2:
            wmin = max(emin - 1.0, wmin - 2.0)
        elif wmax < emax - 0.2:
            wmax = min(emax + 1.0, wmax + 2.0)
        else:
            wmin, wmax = emin - 1.0, emax + 1.0
            break
    if not outer_ok(wmin, wmax):
        wmin, wmax = emin - 1.0, emax + 1.0

    def frozen_ok(lo: float, hi: float) -> bool:
        if lo >= hi:
            return False
        if lo < wmin - 1e-6 or hi > wmax + 1e-6:
            return False
        counts = [_count_in_window(row, lo, hi) for row in eigs]
        return max(counts) <= nsub and min(counts) >= 1

    fmin, fmax = max(wmin, ef - 10.0), min(wmax, ef + 5.0)
    guard = 0
    while not frozen_ok(fmin, fmax) and guard < 80:
        guard += 1
        counts = [_count_in_window(row, fmin, fmax) for row in eigs]
        if counts and max(counts) > nsub:
            # trop de bandes gelées → resserrer vers EF
            if fmax - ef > ef - fmin:
                fmax = max(ef + 0.5, fmax - 1.0)
            else:
                fmin = min(ef - 0.5, fmin + 1.0)
        elif counts and min(counts) < 1:
            fmin = max(wmin, fmin - 1.0)
            fmax = min(wmax, fmax + 1.0)
        else:
            break
    if not frozen_ok(fmin, fmax):
        # dernier recours : autour de EF (jamais wmin→wmin+8, souvent sous EF)
        fmin = max(wmin, ef - 4.0)
        fmax = min(wmax, ef + 4.0)
        if fmin >= fmax:
            fmin, fmax = max(wmin, ef - 2.0), min(wmax, ef + 2.0)
        if not frozen_ok(fmin, fmax):
            fmin, fmax = max(wmin, ef - 2.0), min(wmax, ef + 2.0)
    return {
        "dis_win_min": round(wmin, 4),
        "dis_win_max": round(wmax, 4),
        "dis_froz_min": round(fmin, 4),
        "dis_froz_max": round(fmax, 4),
    }


def _set_namelist_real(text: str, key: str, value: float) -> str:
    line = f"    {key}    = {value:.4f}"
    pat = re.compile(rf"^[ \t]*{re.escape(key)}[ \t]*=[ \t]*[^\n]+$", re.IGNORECASE | re.MULTILINE)
    if pat.search(text):
        return pat.sub(line, text, count=1)
    m = re.search(r"(^[ \t]*/[ \t]*$)", text, re.MULTILINE)
    if m:
        return text[: m.start()] + line + "\n" + text[m.start():]
    return text.rstrip() + "\n" + line + "\n/\n"


def apply_windows(text: str, win: Dict[str, float]) -> str:
    out = text
    for key in ("dis_win_min", "dis_win_max", "dis_froz_min", "dis_froz_max"):
        out = _set_namelist_real(out, key, float(win[key]))
    return out


def _is_epw_nscf(input_path: Path, text: str) -> bool:
    parts = {p.lower() for p in input_path.parts}
    if "epw" in parts:
        return True
    sibling = list(input_path.parent.glob("*.epw.in"))
    if sibling:
        return True
    if re.search(r"^\s*nosym\s*=\s*\.true\.", text, re.IGNORECASE | re.MULTILINE):
        return True
    return False


def _parse_automatic_k(text: str) -> Optional[Tuple[int, int, int]]:
    m = re.search(
        r"K_POINTS\s+automatic\s+(\d+)\s+(\d+)\s+(\d+)",
        text,
        re.IGNORECASE,
    )
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    return None


def ensure_nscf_crystal_mesh(text: str, mesh: Tuple[int, int, int]) -> Tuple[str, bool]:
    """Grille crystal complète ; retire nosym (interdit EPW ≥5.3, malloc kgmap)."""
    changed = False
    new, n = re.subn(
        r"^[ \t]*nosym[ \t]*=[ \t]*\.true\.[ \t]*\n?",
        "",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    if n:
        text = new
        changed = True
    auto = _parse_automatic_k(text)
    if auto or re.search(r"K_POINTS\s+automatic", text, re.IGNORECASE):
        n1, n2, n3 = mesh
        mesh_txt = kmesh_crystal(n1, n2, n3)
        text = re.sub(
            r"K_POINTS\s+\S[\s\S]*\Z",
            mesh_txt + "\n",
            text,
            count=1,
            flags=re.IGNORECASE,
        )
        changed = True
    elif not re.search(r"K_POINTS\s+crystal", text, re.IGNORECASE):
        text = text.rstrip() + "\n\n" + kmesh_crystal(*mesh) + "\n"
        changed = True
    return text, changed


def _frac01(v: float) -> float:
    t = float(v) - int(float(v))
    if t < 0:
        t += 1.0
    return t


def _near0(v: float) -> bool:
    t = _frac01(v)
    return t < 1e-3 or t > 1 - 1e-3


def _near_half(v: float) -> bool:
    return abs(_frac01(v) - 0.5) < 1e-3


def parse_ibrav_positions(text: str) -> Tuple[Optional[int], List[Tuple[str, float, float, float]]]:
    """ibrav + liste (symbole, x, y, z) depuis un input pw.x."""
    ibrav = None
    m = re.search(r"^\s*ibrav\s*=\s*(-?\d+)", text, re.IGNORECASE | re.MULTILINE)
    if m:
        ibrav = int(m.group(1))
    pos: List[Tuple[str, float, float, float]] = []
    mpos = re.search(
        r"ATOMIC_POSITIONS[^\n]*\n(.*?)(?=\n\s*[A-Z_]{3,}|\Z)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if mpos:
        for ln in mpos.group(1).splitlines():
            parts = ln.split()
            if len(parts) < 4:
                continue
            try:
                pos.append((parts[0], float(parts[1]), float(parts[2]), float(parts[3])))
            except ValueError:
                continue
    return ibrav, pos


def ibrav_basis_error(ibrav: Optional[int], positions: Sequence[Tuple[str, float, float, float]]) -> Optional[str]:
    """Incohérence maille / motif — à refuser avant ph.x (et SCF/NSCF)."""
    if ibrav is None or not positions:
        return None
    n = len(positions)
    if ibrav in (3, -3) and n == 2:
        s0, s1 = positions[0][0], positions[1][0]
        if s0.lower() != s1.lower():
            return None
        orig = [p for p in positions if _near0(p[1]) and _near0(p[2]) and _near0(p[3])]
        body = [
            p for p in positions
            if _near_half(p[1]) and _near_half(p[2]) and _near_half(p[3])
        ]
        if len(orig) == 1 and len(body) == 1:
            return (
                "ibrav=3 (BCC primitif) exige 1 atome à l'origine. "
                "2 atomes en 0 et (½,½,½) = supercellule (densité ×2), phonons inexploitables. "
                "Corrige la maille (1 atome, ibrav=3) et relance SCF avant ph.x. "
                "Cubique conventionnelle : ibrav=1 et 2 atomes."
            )
    if ibrav == 2 and n == 4:
        return (
            "ibrav=2 (FCC primitif) se décrit en 1 atome. "
            "4 atomes = maille conventionnelle → ibrav=1. "
            "Vérifie avant ph.x."
        )
    return None


def qe_save_nat(workdir: Path, prefix: str) -> Optional[int]:
    """Nombre d'atomes dans prefix.save / prefix.xml (calcul déjà fait)."""
    cands = [
        workdir / f"{prefix}.xml",
        workdir / f"{prefix}.save" / "data-file-schema.xml",
        workdir / "epw" / f"{prefix}.xml",
    ]
    for p in cands:
        if not p.is_file():
            continue
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        m = re.search(r"<atomic_structure[^>]*\bnat\s*=\s*\"(\d+)\"", raw, re.IGNORECASE)
        if m:
            return int(m.group(1))
        m = re.search(r"<atomic_positions[^>]*>(.*?)</atomic_positions>", raw, re.IGNORECASE | re.DOTALL)
        if m:
            n = len(re.findall(r"<atom\b", m.group(1), re.IGNORECASE))
            if n:
                return n
    return None


def _sibling_scf_text(input_path: Path) -> str:
    for name in (
        input_path.name.replace(".ph.in", ".scf.in").replace(".nscf.in", ".scf.in").replace(".epw.in", ".scf.in"),
        f"{input_path.stem.split('.')[0]}.scf.in",
    ):
        p = input_path.parent / name
        if p.is_file() and p != input_path:
            try:
                return p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
    for p in input_path.parent.glob("*.scf.in"):
        try:
            return p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    return ""


def validate_cell_for_launch(program: str, input_path: Path, workdir: Path) -> Optional[str]:
    """Bloque pw.x / ph.x / epw.x si ibrav et motif atomique sont incompatibles."""
    if program not in ("pw.x", "ph.x", "epw.x"):
        return None
    try:
        text = input_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"lecture input impossible : {exc}"

    ibrav, pos = parse_ibrav_positions(text)
    if ibrav is None or not pos:
        extra = _sibling_scf_text(input_path)
        if extra:
            ibrav2, pos2 = parse_ibrav_positions(extra)
            if ibrav is None:
                ibrav = ibrav2
            if not pos:
                pos = pos2
    err = ibrav_basis_error(ibrav, pos)
    if err:
        return err

    prefix = "pwscf"
    m = re.search(r"^\s*prefix\s*=\s*'([^']*)'", text, re.IGNORECASE | re.MULTILINE)
    if not m:
        scf = _sibling_scf_text(input_path)
        m = re.search(r"^\s*prefix\s*=\s*'([^']*)'", scf, re.IGNORECASE | re.MULTILINE)
    if m:
        prefix = m.group(1)
    nat_save = qe_save_nat(workdir, prefix)
    if program == "ph.x" and ibrav in (3, -3) and nat_save is not None and nat_save >= 2:
        return (
            f"{prefix}.save contient {nat_save} atomes alors que ibrav=3 est une primitive BCC (1 atome). "
            "ph.x est refusé — relance le SCF avec 1 atome avant les phonons."
        )
    return None


def _run_folder_stem(path: Optional[Path]) -> Optional[str]:
    """Nom de run (Al_P10GPa) depuis un dossier epw/classic/outputs."""
    if path is None:
        return None
    name = path.name
    if name.lower() in ("epw", "classic", "sscha", "inputs", "outputs"):
        return _run_folder_stem(path.parent)
    if not name or name in (".", "/"):
        return None
    return name


def find_nscf_out(epw_input: Path, workdir: Path, output_path: Optional[Path] = None) -> Optional[Path]:
    """prefix.nscf.out d'abord ; sinon <dossier>.nscf.out (runs _P10GPa)."""
    prefix = "pwscf"
    try:
        t = epw_input.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"^\s*prefix\s*=\s*'([^']*)'", t, re.IGNORECASE | re.MULTILINE)
        if m:
            prefix = m.group(1)
    except OSError:
        pass

    names: List[str] = []

    def _add(name: Optional[str]) -> None:
        if name and name not in names:
            names.append(name)

    _add(f"{prefix}.nscf.out")
    for p in (workdir, epw_input.parent,
              None if output_path is None else output_path.parent,
              output_path):
        if p is None:
            continue
        n = p.name
        if n.endswith(".epw.out"):
            _add(n[:-8] + ".nscf.out")
        elif n.endswith(".nscf.out"):
            _add(n)
        else:
            stem = _run_folder_stem(p)
            if stem:
                _add(f"{stem}.nscf.out")

    dirs: List[Path] = []
    for d in (workdir / "epw", workdir, epw_input.parent,
              None if output_path is None else output_path.parent):
        if d is not None and d not in dirs:
            dirs.append(d)

    for d in dirs:
        for name in names:
            cand = d / name
            if cand.is_file():
                return cand

    # Dossier pression : Al_P10GPa.nscf.out alors que prefix = Al.
    hits: List[Path] = []
    seen = set()
    for d in dirs:
        if not d.is_dir():
            continue
        for cand in sorted(d.glob("*.nscf.out")):
            stem = cand.name[:-9] if cand.name.endswith(".nscf.out") else ""
            if stem != prefix and not stem.startswith(prefix + "_"):
                continue
            try:
                key = str(cand.resolve())
            except OSError:
                key = str(cand)
            if key not in seen:
                seen.add(key)
                hits.append(cand)
    if hits:
        return hits[0]
    return None


def prepare_nscf_launch(input_path: Path) -> List[str]:
    """Avant pw.x : si NSCF EPW en automatic, réécrit la grille crystal."""
    notes: List[str] = []
    try:
        text = input_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return notes
    calc_m = _CALC_RE.search(text)
    if not calc_m or calc_m.group(1).lower() != "nscf":
        return notes
    if not _is_epw_nscf(input_path, text):
        return notes
    mesh = _parse_automatic_k(text)
    if mesh is None:
        epw_sib = next(iter(input_path.parent.glob("*.epw.in")), None)
        if epw_sib:
            try:
                mesh = parse_nk_mesh(epw_sib.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                mesh = None
    if mesh is None:
        mesh = (8, 8, 8)
    new, changed = ensure_nscf_crystal_mesh(text, mesh)
    if changed:
        input_path.write_text(new, encoding="utf-8")
        ntot = mesh[0] * mesh[1] * mesh[2]
        notes.append(
            f"NSCF EPW : grille K_POINTS crystal {mesh[0]}×{mesh[1]}×{mesh[2]} "
            f"({ntot} points), sans nosym (EPW ≥5.3)."
        )
    return notes


def prepare_epw_launch(
    input_path: Path,
    workdir: Path,
    output_path: Optional[Path] = None,
) -> Tuple[Optional[str], List[str]]:
    """Avant epw.x : retire kmaps, vérifie nk NSCF, calcule les fenêtres Wannier."""
    notes: List[str] = []
    try:
        text = input_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"lecture epw.in impossible : {exc}", notes

    new, stripped = strip_kmaps(text)
    if stripped:
        notes.append("kmaps retiré du namelist (absent d'EPW 6.1).")
        text = new

    mesh = parse_nk_mesh(text)
    nscf_out_p = find_nscf_out(input_path, workdir, output_path)
    if nscf_out_p is None:
        input_path.write_text(text, encoding="utf-8")
        return (
            "NSCF EPW introuvable (prefix.nscf.out ou <dossier>.nscf.out). "
            "Lance le NSCF EPW avec la grille crystal nk1×nk2×nk3 avant epw.x.",
            notes,
        )
    try:
        nscf_txt = nscf_out_p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"lecture {nscf_out_p.name} impossible : {exc}", notes

    nk_out, ef, eigs = parse_nscf_bands(nscf_txt)
    if mesh and nk_out is not None:
        need = mesh[0] * mesh[1] * mesh[2]
        if nk_out != need:
            input_path.write_text(text, encoding="utf-8")
            return (
                f"Grille k NSCF ({nk_out} points) ≠ nk1×nk2×nk3 = {need} "
                f"({mesh[0]}×{mesh[1]}×{mesh[2]}). Relance le NSCF EPW "
                f"(K_POINTS crystal, pas automatic / IBZ). epw.x n'a pas été lancé.",
                notes,
            )
        notes.append(f"NSCF : {nk_out} k-points = {mesh[0]}×{mesh[1]}×{mesh[2]}.")

    if eigs and ef is not None:
        nbndsub = parse_nbndsub(text)
        current = parse_windows(text)
        if windows_valid(eigs, nbndsub, current, ef=ef):
            notes.append("Fenêtres Wannier déjà cohérentes avec le NSCF.")
        else:
            win = suggest_wannier_windows(eigs, ef, nbndsub)
            text = apply_windows(text, win)
            notes.append(
                f"Fenêtres Wannier auto (EF={ef:.2f} eV, nbndsub={nbndsub}) : "
                f"outer {win['dis_win_min']:.2f}→{win['dis_win_max']:.2f}, "
                f"frozen {win['dis_froz_min']:.2f}→{win['dis_froz_max']:.2f}."
            )

    text, n_old, n_new = clamp_epw_fine_grid(text)
    if n_old is not None and n_new is not None and n_old > n_new:
        notes.append(
            f"Grille fine EPW ramenée de {n_old}³ à {n_new}³ "
            "(RAM de ce PC : 40³ provoque malloc après kgmap). "
            "Ce n'est pas une grille de publication — densifier après JOB DONE."
        )

    text, ephw = ensure_ephwrite_for_eliashberg(text)
    if ephw:
        notes.append(
            "ephwrite=.true. (Éliashberg lit prefix.ephmat/freq — "
            "sans ça write_freq abort)."
        )

    input_path.write_text(text, encoding="utf-8")
    return None, notes

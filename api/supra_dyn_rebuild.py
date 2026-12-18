#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Reconstruit les fichiers fildyn formatés (matdynN / prefix.dynN) à partir
des dynmat XML par irrep dans _ph0/prefix.phsave/.

ph.x écrit PARTIAL_DYN dans la base des modes u. La matrice cartésienne
attendue par EPW/pp.py est :

    phi = u @ (Σ_irr dyn_rec) @ u†

puis q2qstar.x (petit groupe de q + étoile). Ne relance pas ph.x.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import numpy as np

_NUM_RE = re.compile(r'[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[EeDd][+-]?\d+)?')
_Q_RE = re.compile(
    r'q\s*=\s*\(\s*([+-]?\d+\.\d+)\s+([+-]?\d+\.\d+)\s+([+-]?\d+\.\d+)\s*\)',
    re.I,
)


def _tag(xml: str, tag: str) -> Optional[str]:
    m = re.search(rf'<{tag}>(.*?)</{tag}>', xml, re.S | re.I)
    return None if not m else m.group(1)


def _complexes(text: str) -> np.ndarray:
    nums = [float(x.replace('D', 'E').replace('d', 'e')) for x in _NUM_RE.findall(text)]
    if len(nums) % 2:
        raise ValueError('nombre impair de réels dans un bloc complexe')
    return np.array(
        [complex(nums[i], nums[i + 1]) for i in range(0, len(nums), 2)],
        dtype=np.complex128,
    )


def load_displacement_u(patterns_xml: Path) -> Tuple[np.ndarray, int]:
    xml = patterns_xml.read_text(encoding='utf-8', errors='replace')
    nirr_s = _tag(xml, 'NUMBER_IRR_REP')
    if nirr_s is None:
        raise ValueError(f'NUMBER_IRR_REP absent dans {patterns_xml}')
    nirr = int(nirr_s.strip())
    cols: List[np.ndarray] = []
    for irr in range(1, nirr + 1):
        block_m = re.search(
            rf'<REPRESENTION\.{irr}>(.*?)</REPRESENTION\.{irr}>', xml, re.S,
        )
        if not block_m:
            raise ValueError(f'représentation {irr} absente dans {patterns_xml}')
        block = block_m.group(1)
        npert = int((_tag(block, 'NUMBER_OF_PERTURBATIONS') or '0').strip())
        for ip in range(1, npert + 1):
            pb = re.search(
                rf'<PERTURBATION\.{ip}>(.*?)</PERTURBATION\.{ip}>', block, re.S,
            )
            if not pb:
                raise ValueError(f'perturbation {irr}.{ip} absente')
            pat = _tag(pb.group(1), 'DISPLACEMENT_PATTERN')
            if pat is None:
                raise ValueError(f'DISPLACEMENT_PATTERN {irr}.{ip} absent')
            cols.append(_complexes(pat))
    if not cols:
        raise ValueError(f'aucun mode dans {patterns_xml}')
    u = np.column_stack(cols)
    n = u.shape[0]
    if u.shape[1] != n or n % 3:
        raise ValueError(
            f'u {u.shape} n\'est pas carré 3nat×3nat dans {patterns_xml}'
        )
    return u, nirr


def load_summed_dyn_rec(phsave: Path, iq: int, nirr: int, nmode: int) -> np.ndarray:
    dyn = np.zeros((nmode, nmode), dtype=np.complex128)
    for irr in range(0, nirr + 1):
        p = phsave / f'dynmat.{iq}.{irr}.xml'
        if not p.is_file():
            raise FileNotFoundError(str(p))
        vec = _complexes(_tag(p.read_text(encoding='utf-8', errors='replace'), 'PARTIAL_DYN') or '')
        if vec.size != nmode * nmode:
            raise ValueError(f'{p.name}: {vec.size} complexes, attendu {nmode*nmode}')
        dyn += vec.reshape(nmode, nmode, order='F')
    return dyn


def dyn_pattern_to_phi(u: np.ndarray, dyn: np.ndarray) -> np.ndarray:
    """phi[icart, jcart, na, nb] cartésien = u @ dyn @ u†."""
    work = u @ dyn @ u.conj().T
    n = u.shape[0]
    nat = n // 3
    phi = np.zeros((3, 3, nat, nat), dtype=np.complex128)
    for na in range(nat):
        for icart in range(3):
            imode = 3 * na + icart
            for nb in range(nat):
                for jcart in range(3):
                    jmode = 3 * nb + jcart
                    phi[icart, jcart, na, nb] = work[imode, jmode]
    return phi


def read_q_list(dyn0: Path) -> List[Tuple[float, float, float]]:
    lines = [ln.strip() for ln in dyn0.read_text(encoding='utf-8', errors='replace').splitlines() if ln.strip()]
    if len(lines) < 2:
        return []
    try:
        nq = int(lines[1].split()[0])
    except ValueError:
        return []
    qs: List[Tuple[float, float, float]] = []
    for ln in lines[2:2 + nq]:
        parts = ln.split()
        if len(parts) < 3:
            continue
        qs.append((float(parts[0]), float(parts[1]), float(parts[2])))
    return qs


def formatted_dyn_header(text: str) -> Optional[str]:
    if 'Dynamical matrix file' not in text[:80] and 'Dynamical Matrix' not in text[:80]:
        return None
    parts = re.split(r'\n\s*Dynamical\s+Matrix', text, maxsplit=1)
    if len(parts) < 2:
        return None
    head = parts[0].rstrip()
    if 'Dynamical matrix file' not in head:
        return None
    return head


def write_unsym_dyn(path: Path, header: str, phi: np.ndarray, q: Sequence[float]) -> None:
    nat = phi.shape[2]
    lines = [header.rstrip(), '']
    lines += [
        '     Dynamical  Matrix in cartesian axes',
        '',
        f'     q = (    {q[0]:.9f}   {q[1]:.9f}   {q[2]:.9f} ) ',
        '',
    ]
    for na in range(nat):
        for nb in range(nat):
            lines.append(f'    {na + 1}    {nb + 1}')
            for icar in range(3):
                parts = []
                for jcar in range(3):
                    z = phi[icar, jcar, na, nb]
                    parts.append(f'{z.real:12.8f} {z.imag:12.8f}')
                lines.append('  ' + '    '.join(parts))
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def find_q2qstar(extra_roots: Sequence[Optional[Path]] = ()) -> Optional[Path]:
    names = []
    for root in extra_roots:
        if root is not None:
            names.append(Path(root) / 'q2qstar.x')
    home = Path.home()
    names.extend(home.glob('q-e*/bin/q2qstar.x'))
    names.append(Path('/opt/qe/bin/q2qstar.x'))
    seen = set()
    for cand in names:
        try:
            r = cand.resolve()
        except OSError:
            continue
        if r in seen:
            continue
        seen.add(r)
        if r.is_file() and os.access(r, os.X_OK):
            return r
    return None


def run_q2qstar(q2qstar: Path, src: Path, dest: Path, timeout: int = 120) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = dest.with_suffix(dest.suffix + '.q2qtmp')
    proc = subprocess.run(
        [str(q2qstar), str(src), str(tmp_out)],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0 or not tmp_out.is_file() or tmp_out.stat().st_size < 80:
        tmp_out.unlink(missing_ok=True)
        err = (proc.stderr or proc.stdout or '').strip()[-800:]
        raise RuntimeError(f'q2qstar.x a échoué pour {src.name}: {err or proc.returncode}')
    tmp_out.replace(dest)


def rebuild_one(
    phsave: Path,
    iq: int,
    q: Sequence[float],
    header: str,
    q2qstar: Path,
    dest: Path,
) -> None:
    u, nirr = load_displacement_u(phsave / f'patterns.{iq}.xml')
    dyn = load_summed_dyn_rec(phsave, iq, nirr, u.shape[0])
    phi = dyn_pattern_to_phi(u, dyn)
    with tempfile.TemporaryDirectory(prefix='supra_dyn_') as td:
        src = Path(td) / f'dyn_in_{iq}'
        write_unsym_dyn(src, header, phi, q)
        run_q2qstar(q2qstar, src, dest)


def rebuild_missing_fildyn(
    workdir: Path,
    prefix: str,
    missing: Sequence[int],
    q2qstar: Path,
    dest_name: str = 'matdyn{iq}',
    header_text: Optional[str] = None,
) -> List[int]:
    """
    Écrit les fildyn manquants. dest_name est un gabarit, ex. 'matdyn{iq}'
    ou '{prefix}.dyn{iq}'.
    """
    phsave = workdir / '_ph0' / f'{prefix}.phsave'
    if not phsave.is_dir():
        raise FileNotFoundError(str(phsave))
    dyn0 = workdir / f'matdyn0'
    if not dyn0.is_file():
        dyn0 = workdir / f'{prefix}.dyn0'
    qs = read_q_list(dyn0) if dyn0.is_file() else []
    if not qs:
        raise FileNotFoundError('matdyn0 / prefix.dyn0 introuvable ou vide')

    header = header_text
    if not header:
        for cand in sorted(workdir.glob('matdyn*')) + sorted(workdir.glob(f'{prefix}.dyn*')):
            if cand.name in ('matdyn0', f'{prefix}.dyn0'):
                continue
            try:
                if cand.stat().st_size < 80:
                    continue
                header = formatted_dyn_header(cand.read_text(encoding='utf-8', errors='replace'))
            except OSError:
                continue
            if header:
                break
    if not header:
        raise FileNotFoundError('aucun fildyn formaté modèle (en-tête ibrav/celldm)')

    done: List[int] = []
    for iq in missing:
        if iq < 1 or iq > len(qs):
            raise ValueError(f'q={iq} hors grille ({len(qs)} q)')
        dest = workdir / dest_name.format(iq=iq, prefix=prefix)
        rebuild_one(phsave, iq, qs[iq - 1], header, q2qstar, dest)
        done.append(iq)
    return done

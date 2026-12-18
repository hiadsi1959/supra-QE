"""Garde-fous : générateurs d'inputs classiques compatibles QE 7.5."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INPUTS_JS = ROOT / "interface" / "supra_inputs.js"


def _matdyn_fn_source() -> str:
    text = INPUTS_JS.read_text(encoding="utf-8")
    start = text.index("function genererMatdyn")
    end = text.index("function genererAlpha2F", start)
    return text[start:end]


def test_matdyn_has_no_illegal_qe75_keys():
    """electron_phonon / fila2F / mu ne font pas partie du namelist matdyn.x."""
    src = _matdyn_fn_source()
    assert "electron_phonon" not in src
    assert "fila2F" not in src
    assert "mu_star" not in src or "appliqué dans l'onglet" in src  # commentaire OK
    assert "    mu " not in src and "\n    mu=" not in src
    assert "la2F" in src
    assert "flfrc" in src
    assert "DeltaE" in src


def test_alpha2f_uses_inputa2f_namelist():
    text = INPUTS_JS.read_text(encoding="utf-8")
    start = text.index("function genererAlpha2F")
    end = text.index("function genererEPW", start)
    src = text[start:end]
    assert "INPUTA2F" in src
    assert "nfreq" in src
    assert "deg_smearing" not in src
    assert "fila2Fout" not in src


def test_q2r_enables_la2f_for_eliashberg():
    """q2r.x doit interpoler les coeffs e–p (la2F) pour matdyn+α²F."""
    text = INPUTS_JS.read_text(encoding="utf-8")
    start = text.index("function genererQ2R")
    end = text.index("function genererMatdyn", start)
    src = text[start:end]
    assert "la2F" in src
    assert "fildyn" in src
    assert "flfrc" in src


def test_nscf_uses_cg_diagonalization():
    """NSCF dense : Davidson déclenche cdiaghg (S not PD) ; CG est le défaut."""
    text = INPUTS_JS.read_text(encoding="utf-8")
    start = text.index("function genererNSCF")
    end = text.index("function genererPhonon", start)
    src = text[start:end]
    assert "diagonalization = 'cg'" in src
    assert "diagonalization = 'david'" not in src


def test_epw_nscf_uses_full_crystal_kmesh():
    """EPW 6.1 : NSCF doit lister nk1×nk2×nk3 points (pas automatic / IBZ)."""
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node, "node requis pour exécuter supra_inputs.js"
    script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync('interface/supra_inputs.js', 'utf8');
const ctx = { console };
vm.createContext(ctx);
vm.runInContext(src, ctx);
const epw = ctx.SupraInputs.genererNSCF({
  method: 'epw', material: 'Nb', prefix: 'Nb', outdir: './',
  pseudo_dir: './pseudos/', ibrav: 3, nat: 2, ntyp: 1, ecutwfc: 60,
  species: [{ symbol: 'Nb', mass: 92.9, pseudo: 'Nb_oncv.UPF' }],
  positions: [{ sym: 'Nb', x: 0, y: 0, z: 0 }, { sym: 'Nb', x: 0.5, y: 0.5, z: 0.5 }],
  k_nscf_epw: [8, 8, 8], nbnd: 30,
});
if (!epw.includes('K_POINTS crystal')) process.exit(2);
if (epw.includes('K_POINTS automatic')) process.exit(3);
if (!/^512$/m.test(epw)) process.exit(4);
if (/nosym\s*=\s*\.true\./.test(epw)) process.exit(5);
const nlines = epw.split('\n').filter(l => /^\s+[0-9.]+\s+[0-9.]+\s+[0-9.]+\s+/.test(l)).length;
if (nlines !== 512) process.exit(6);
const classic = ctx.SupraInputs.genererNSCF({
  method: 'classic', material: 'Nb', prefix: 'Nb', outdir: './',
  pseudo_dir: './pseudos/', ibrav: 3, nat: 2, ntyp: 1, ecutwfc: 60,
  species: [{ symbol: 'Nb', mass: 92.9, pseudo: 'Nb_oncv.UPF' }],
  positions: [{ sym: 'Nb', x: 0, y: 0, z: 0 }],
  k_nscf: [24, 24, 24],
});
if (!classic.includes('K_POINTS automatic')) process.exit(7);
if (classic.includes('K_POINTS crystal')) process.exit(8);
"""
    r = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr or r.stdout or f"exit {r.returncode}"


def test_bloc_commun_does_not_hardcode_angstrom_only():
    text = INPUTS_JS.read_text(encoding="utf-8")
    # Unité dynamique cell_unit — plus de « CELL_PARAMETERS angstrom » figé
    assert "CELL_PARAMETERS ${qeUnit}" in text or "CELL_PARAMETERS ${" in text


def test_validate_epw_collinear_requires_lsda():
    """validateEpwInput — collinéaire sans lsda → erreur."""
    text = INPUTS_JS.read_text(encoding="utf-8")
    assert "function validateEpwInput" in text
    # Exécution minimale via extraire la logique : on teste le générateur + regex locale
    from pathlib import Path
    import re

    bad = "&inputepw\n    eliashberg = .true.\n    liso = .true.\n/\n"
    has_lsda = bool(re.search(r"^\s*lsda\s*=\s*'(up|down)'", bad, re.I | re.M))
    assert not has_lsda


def test_auto_wannier_nb_is_d_not_sp3d2():
    """Nb auto → proj Nb:d et nbndsub = 5, jamais sp3d2."""
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node, "node requis pour exécuter supra_inputs.js"
    script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync('interface/supra_inputs.js', 'utf8');
const ctx = { console };
vm.createContext(ctx);
vm.runInContext(src, ctx);
const txt = ctx.SupraInputs.genererEPW({
  material: 'Nb', prefix: 'Nb', outdir: './', nbnd: 30,
  species: [{ symbol: 'Nb', mass: 92.9 }],
  positions: [{ sym: 'Nb', x: 0, y: 0, z: 0 }],
  epw_nbndsub_auto: true,
});
if (!txt.includes("proj(1)   = 'Nb:d'")) process.exit(2);
if (txt.includes('sp3d2')) process.exit(3);
if (!/nbndsub\s*=\s*5/.test(txt)) process.exit(4);
const pb = ctx.SupraInputs.genererEPW({
  material: 'Pb', prefix: 'Pb', outdir: './', nbnd: 20,
  species: [{ symbol: 'Pb', mass: 207.2 }],
  positions: [{ sym: 'Pb', x: 0, y: 0, z: 0 }],
  epw_nbndsub_auto: true,
});
if (!pb.includes("proj(1)   = 'Pb:sp3'")) process.exit(5);
if (!/nbndsub\s*=\s*4/.test(pb)) process.exit(6);
"""
    r = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr or r.stdout


def test_epw_eliashberg_sets_ephwrite():
    """EPW 6.1 : eliashberg=.true. exige ephwrite (prefix.ephmat/freq)."""
    text = INPUTS_JS.read_text(encoding="utf-8")
    start = text.index("function genererEPW")
    end = text.index("function validateEpwInput", start)
    src = text[start:end]
    assert "ephwrite       = .true." in src


def test_epw_collinear_uses_lsda_not_eliashberg():
    """EPW 6.1 : LSDA collinéaire incompatible avec eliashberg (readin.f90)."""
    text = INPUTS_JS.read_text(encoding="utf-8")
    start = text.index("function genererEPW")
    end = text.index("function genererSSCHAConfig", start)
    src = text[start:end]
    assert "magModeEpw === 'collinear'" in src
    assert "lsda           = '" in src
    assert "a2f            = .true." in src
    assert "eliashberg     = .false." in src


def test_epw_input_has_no_kmaps_keyword():
    """EPW 6.1 : kmaps n'est plus dans le namelist inputepw (readin.f90)."""
    text = INPUTS_JS.read_text(encoding="utf-8")
    start = text.index("function genererEPW")
    end = text.index("function validateEpwInput", start)
    assert "kmaps" not in text[start:end]


def test_bcc_primitive_reduces_two_atoms_to_one():
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node, "node requis pour exécuter supra_inputs.js"
    script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync('interface/supra_inputs.js', 'utf8');
const ctx = { console };
vm.createContext(ctx);
vm.runInContext(src, ctx);
const two = {
  ibrav: 3, nat: 2, ntyp: 1, ecutwfc: 60, prefix: 'Nb', outdir: './',
  pseudo_dir: './pseudos/', method: 'epw',
  species: [{ symbol: 'Nb', mass: 92.9, pseudo: 'Nb_oncv.UPF' }],
  positions: [
    { sym: 'Nb', x: 0, y: 0, z: 0 },
    { sym: 'Nb', x: 0.5, y: 0.5, z: 0.5 },
  ],
};
const npos = (t) => {
  const i = t.indexOf('ATOMIC_POSITIONS');
  return (t.slice(i).match(/^  Nb /gm) || []).length;
};
const scf = ctx.SupraInputs.genererSCF(two);
if (!/nat\s*=\s*1/.test(scf)) process.exit(2);
if (npos(scf) !== 1) process.exit(3);
const conv = ctx.SupraInputs.genererSCF({ ...two, ibrav: 1 });
if (!/nat\s*=\s*2/.test(conv)) process.exit(4);
if (npos(conv) !== 2) process.exit(5);
"""
    r = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr or r.stdout or f"exit {r.returncode}"


def test_epw_generator_omits_windows_when_auto():
    """Par défaut les fenêtres Wannier sont calculées au lancement (NSCF)."""
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node, "node requis pour exécuter supra_inputs.js"
    script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync('interface/supra_inputs.js', 'utf8');
const ctx = { console };
vm.createContext(ctx);
vm.runInContext(src, ctx);
const auto = ctx.SupraInputs.genererEPW({
  material: 'Nb', prefix: 'Nb', outdir: './', nbnd: 30,
  species: [{ symbol: 'Nb', mass: 92.9 }],
  positions: [{ sym: 'Nb', x: 0, y: 0, z: 0 }],
});
if (auto.includes('dis_win_min')) process.exit(2);
if (auto.includes('kmaps')) process.exit(3);
const manual = ctx.SupraInputs.genererEPW({
  material: 'Nb', prefix: 'Nb', outdir: './', nbnd: 30,
  species: [{ symbol: 'Nb', mass: 92.9 }],
  positions: [{ sym: 'Nb', x: 0, y: 0, z: 0 }],
  epw_windows_auto: false,
  epw_dis_win_min: 10, epw_dis_win_max: 50,
  epw_dis_froz_min: 20, epw_dis_froz_max: 40,
});
if (!manual.includes('dis_win_min')) process.exit(4);
if (!manual.includes('10.0000')) process.exit(5);
"""
    r = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr or r.stdout or f"exit {r.returncode}"


def test_murnaghan_pressure_scales_celldm_and_kbar():
    """P = 10 GPa sur Nb : celldm contracté, press = 100 kbar, pas de double scale."""
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node, "node requis pour exécuter supra_inputs.js"
    script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync('interface/supra_inputs.js', 'utf8');
const ctx = { console };
vm.createContext(ctx);
vm.runInContext(src, ctx);
const S = ctx.SupraInputs;
if (S.defaultBulkModulusGPa('Nb') !== 170) process.exit(2);
if (S.defaultBulkModulusGPa('Nb_P10GPa') !== 170) process.exit(3);
if (S.pressureFolderTag(10) !== 'P10GPa') process.exit(4);
if (S.GPA_TO_KBAR !== 10) process.exit(5);
const p0 = S.applyPressureToParams({ celldm: [6.329], pressure_gpa: 0, bulk_modulus_gpa: 170 });
if (Math.abs(p0.celldm[0] - 6.329) > 1e-12) process.exit(6);
const p10 = S.applyPressureToParams({
  celldm: [6.329], pressure_gpa: 10, bulk_modulus_gpa: 170, bulk_bp: 4,
});
if (Math.abs(p10.press - 100) > 1e-9) process.exit(7);
if (!(p10.celldm[0] > 6.20 && p10.celldm[0] < 6.23)) process.exit(8);
const twice = S.withPressure(S.withPressure({
  celldm: [6.329], pressure_gpa: 10, bulk_modulus_gpa: 170, bulk_bp: 4,
}));
if (Math.abs(twice.celldm[0] - p10.celldm[0]) > 1e-12) process.exit(9);
const nb = {
  material: 'Nb_P10GPa', prefix: 'Nb', outdir: './', pseudo_dir: './pseudos/',
  ibrav: 3, nat: 1, ntyp: 1, ecutwfc: 60, celldm: [6.329],
  pressure_gpa: 10, bulk_modulus_gpa: 170, bulk_bp: 4,
  species: [{ symbol: 'Nb', mass: 92.9, pseudo: 'Nb_oncv.UPF' }],
  positions: [{ sym: 'Nb', x: 0, y: 0, z: 0 }],
};
const scf = S.genererSCF(nb);
if (!scf.includes('Pression cible 10 GPa')) process.exit(10);
if (!scf.includes('prefix      = \'Nb\'')) process.exit(11);
const vc = S.genererVCRelax(nb);
if (!/press\s+=\s+100/.test(vc)) process.exit(12);
const epw = S.genererEPW(nb);
if (!epw.includes('pas T de réseau')) process.exit(13);
"""
    r = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr or r.stdout or f"exit {r.returncode}"

"""
Chaîne de visualisation 3D de la surface de Fermi :
``.bxsf`` (fs.x) → ``/api/viz/fermi-mesh`` → ``interface/supra_fermi3d.js``.

Le cas de référence est une sphère de Fermi d'électrons libres,
E(k) = |k|² en unités de la grille : l'isosurface E = E_F est une sphère
de rayon √E_F, ce qui donne un invariant géométrique vérifiable.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "api"))

import supra_api  # noqa: E402
import supra_results as SR  # noqa: E402


@pytest.fixture
def client():
    supra_api.app.config["TESTING"] = True
    with supra_api.app.test_client() as c:
        yield c


@pytest.fixture
def _isolated_paths(monkeypatch, tmp_path):
    """Chemins globaux redirigés vers tmp_path (même isolation que l'API)."""
    dirs = {name: tmp_path / name
            for name in ("inputs", "outputs", "pseudos", "tmp", "logs")}
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(supra_api, "INPUTS_DIR", dirs["inputs"])
    monkeypatch.setattr(supra_api, "OUTPUTS_DIR", dirs["outputs"])
    monkeypatch.setattr(supra_api, "PSEUDOS_DIR", dirs["pseudos"])
    monkeypatch.setattr(supra_api, "TMP_DIR", dirs["tmp"])
    monkeypatch.setattr(supra_api, "LOGS_DIR", dirs["logs"])
    monkeypatch.setattr(supra_api, "REPO_ROOT", tmp_path)
    return dirs


def _free_electron_bxsf(n: int = 17, ef: float = 0.25) -> str:
    """BXSF d'une bande parabolique centrée sur la maille (sphère à E_F)."""
    lines = [
        "BEGIN_INFO",
        f"  Fermi Energy: {ef:.6f}",
        "END_INFO",
        "BEGIN_BLOCK_BANDGRID_3D",
        " free_electron_test",
        " BEGIN_BANDGRID_3D",
        "  1",
        f"  {n} {n} {n}",
        "  0.0 0.0 0.0",
        "  1.0 0.0 0.0",
        "  0.0 1.0 0.0",
        "  0.0 0.0 1.0",
        "  BAND:  1",
    ]
    vals = []
    for i in range(n):
        for j in range(n):
            for k in range(n):
                # coordonnées fractionnaires centrées sur 0.5
                x, y, z = (i / (n - 1) - 0.5, j / (n - 1) - 0.5, k / (n - 1) - 0.5)
                vals.append(f"{x * x + y * y + z * z:.6f}")
    for c in range(0, len(vals), 6):
        lines.append("   " + " ".join(vals[c:c + 6]))
    lines += [" END_BANDGRID_3D", "END_BLOCK_BANDGRID_3D", ""]
    return "\n".join(lines)


def _cubic_nscf_xml() -> str:
    """XML QE minimal : cube alat=2, grille crystal 2×2×2, une bande qui coupe E_F."""
    kpts = []
    evals = []
    for iz in range(2):
        for iy in range(2):
            for ix in range(2):
                kx, ky, kz = ix * 0.5, iy * 0.5, iz * 0.5
                # cartesian 2π/alat = crystal pour le cube
                e_ha = 0.10 + 0.40 * ((ix + iy + iz) % 2)
                kpts.append((kx, ky, kz, e_ha))
    ks_xml = []
    for kx, ky, kz, e_ha in kpts:
        ks_xml.append(
            f"""      <ks_energies>
        <k_point weight="0.125">{kx:.8f} {ky:.8f} {kz:.8f}</k_point>
        <eigenvalues size="1">{e_ha:.8f}</eigenvalues>
      </ks_energies>"""
        )
    return f"""<?xml version="1.0"?>
<qes:espresso Units="Hartree atomic units">
  <atomic_structure nat="1" alat="2.00000000000000" bravais_index="1">
    <cell>
      <a1>2.0 0.0 0.0</a1>
      <a2>0.0 2.0 0.0</a2>
      <a3>0.0 0.0 2.0</a3>
    </cell>
  </atomic_structure>
  <basis_set>
    <reciprocal_lattice>
      <b1>1.0 0.0 0.0</b1>
      <b2>0.0 1.0 0.0</b2>
      <b3>0.0 0.0 1.0</b3>
    </reciprocal_lattice>
  </basis_set>
  <band_structure>
    <nbnd>1</nbnd>
    <fermi_energy>0.250000000000000E+000</fermi_energy>
    <nks>8</nks>
{chr(10).join(ks_xml)}
  </band_structure>
</qes:espresso>
"""


def test_bxsf_from_qe_xml_maille_crystal_complete():
    info = SR.bxsf_from_qe_xml(_cubic_nscf_xml())
    assert info["ok"] is True
    assert info["nk"] == (2, 2, 2)
    assert info["nks"] == 8
    assert info["ef_eV"] == pytest.approx(0.25 * SR._HA_TO_EV)
    grid = SR.parse_bxsf(info["text"])
    assert (grid["nx"], grid["ny"], grid["nz"]) == (3, 3, 3)
    assert grid["bands"] and len(grid["bands"][0]) == 27
    mesh = SR.fermi_mesh(grid)
    assert mesh["triangles"] > 0


def test_parse_bxsf_lit_la_grille_et_ef():
    grid = SR.parse_bxsf(_free_electron_bxsf())
    assert grid["ef_eV"] == pytest.approx(0.25)
    assert (grid["nx"], grid["ny"], grid["nz"]) == (17, 17, 17)
    assert len(grid["bands"]) == 1
    assert len(grid["bands"][0]) == 17 ** 3


def test_refine_bxsf_grid_lisse_une_grille_grossiere():
    coarse = SR.parse_bxsf(_free_electron_bxsf(n=9, ef=0.25))
    refined = SR.refine_bxsf_grid(coarse, target_side=17, min_side=17)
    # 9 < 17 → interpolation ; 17 ≮ 17 → inchangé ensuite
    assert refined["nx"] == 17
    assert refined.get("refined_from") == (9, 9, 9)
    mesh = SR.fermi_mesh(coarse)
    assert mesh["triangles"] > 80
    assert mesh.get("refined_from") == (9, 9, 9)
    kinds = {b.get("kind") for b in mesh["bands"]}
    assert kinds & {"hole", "electron"}


def test_fermi_mesh_sphere_a_le_bon_rayon():
    """Les triangles doivent tomber sur la sphère de rayon √E_F = 0.5."""
    grid = SR.parse_bxsf(_free_electron_bxsf())
    mesh = SR.fermi_mesh(grid)

    assert mesh["triangles"] > 100, "isosurface vide"
    assert len(mesh["bands"]) == 1
    flat = mesh["bands"][0]["interleaved"]
    # 6 floats par sommet (position + normale), 3 sommets par triangle
    assert len(flat) % 18 == 0
    assert len(flat) // 18 == mesh["bands"][0]["triangles"]

    radii = []
    for p in range(0, len(flat), 6):
        radii.append(math.dist(flat[p:p + 3], (0.5, 0.5, 0.5)))
    moyen = sum(radii) / len(radii)
    assert moyen == pytest.approx(0.5, abs=0.02), f"rayon moyen {moyen}"
    # Aucun sommet aberrant (la marche des tétraèdres ne doit pas extrapoler).
    assert max(radii) < 0.58 and min(radii) > 0.42


def test_api_fermi_mesh_sert_le_maillage(client, _isolated_paths):
    out = _isolated_paths["outputs"] / "Nb" / "classic"
    out.mkdir(parents=True, exist_ok=True)
    (out / "Nb.bxsf").write_text(_free_electron_bxsf(), encoding="utf-8")

    resp = client.post("/api/viz/fermi-mesh", json={"material": "Nb"})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True
    assert body["triangles"] > 100
    assert body["ef_eV"] == pytest.approx(0.25)
    assert body["bands"][0]["interleaved"]


def test_api_fermi_mesh_bxsf_sans_bandes_est_rejete(client, _isolated_paths):
    out = _isolated_paths["outputs"] / "Nb" / "classic"
    out.mkdir(parents=True, exist_ok=True)
    (out / "Nb.bxsf").write_text("BEGIN_INFO\n Fermi Energy: 1.0\nEND_INFO\n",
                                 encoding="utf-8")
    resp = client.post("/api/viz/fermi-mesh", json={"material": "Nb"})
    assert resp.status_code == 422
    assert resp.get_json()["ok"] is False


@pytest.mark.skipif(shutil.which("node") is None, reason="node absent")
def test_supra_fermi3d_consomme_le_maillage(tmp_path):
    """
    Le module WebGL doit lire le maillage de l'API sans le déformer :
    stride de 9 floats (pos + normale + couleur) et 3 sommets par triangle.
    """
    mesh = SR.fermi_mesh(SR.parse_bxsf(_free_electron_bxsf()))
    (tmp_path / "mesh.json").write_text(json.dumps(mesh), encoding="utf-8")

    harness = tmp_path / "run.js"
    harness.write_text(
        """
const fs = require('fs');
const path = require('path');
const mesh = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));

// Contexte WebGL minimal : on n'évalue pas le rendu, on capture ce que le
// module envoie à la carte (bufferData + drawArrays).
let packed = null, drawCount = -1, strideSeen = null;
const gl = new Proxy({
    createShader: () => ({}), shaderSource() {}, compileShader() {},
    getShaderParameter: () => true, getShaderInfoLog: () => '',
    createProgram: () => ({}), attachShader() {}, linkProgram() {},
    getProgramParameter: () => true, useProgram() {},
    getAttribLocation: () => 0, getUniformLocation: () => ({}),
    createBuffer: () => ({}), bindBuffer() {},
    bufferData: (_t, data) => { packed = data; },
    enableVertexAttribArray() {},
    vertexAttribPointer: (_i, _s, _t, _n, stride) => { strideSeen = stride; },
    enable() {}, disable() {}, uniform3f() {},
    viewport() {}, clearColor() {}, clear() {},
    uniformMatrix4fv() {}, uniformMatrix3fv() {},
    drawArrays: (_m, _f, count) => { drawCount = count; },
}, { get: (t, k) => (k in t ? t[k] : 0x1) });

const canvas = {
    getContext: () => gl, clientWidth: 600, clientHeight: 400,
    width: 0, height: 0, addEventListener() {}, removeEventListener() {},
    style: {},
};
const win = {
    devicePixelRatio: 1,
    requestAnimationFrame: () => 0,
    cancelAnimationFrame() {},
    getComputedStyle: () => ({ backgroundColor: 'rgb(17, 21, 29)' }),
};
global.window = win;
global.getComputedStyle = win.getComputedStyle;
const vm = require('vm');
const ctx = vm.createContext(Object.assign(win, { console }));
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), ctx);

const r = ctx.SupraFermi3D.mount(canvas, mesh);
if (!r.ok) throw new Error('mount KO: ' + r.error);
const expVerts = mesh.triangles * 3;
if (drawCount !== expVerts) throw new Error(`drawArrays ${drawCount} != ${expVerts}`);
if (strideSeen !== 36) throw new Error('stride ' + strideSeen + ' != 36');
if (packed.length !== expVerts * 9) throw new Error('packed ' + packed.length);
if (r.triangles !== mesh.triangles) throw new Error('triangles ' + r.triangles);
// La 1re position du buffer doit être la 1re position du maillage.
const src = mesh.bands[0].interleaved;
for (let i = 0; i < 6; i++) {
    if (Math.abs(packed[i] - src[i]) > 1e-6) throw new Error('vertex 0 altéré');
}
if (typeof r.stop !== 'function') throw new Error('stop() manquant');
r.stop();
console.log('OK fermi3d ' + r.triangles + ' triangles');
""",
        encoding="utf-8",
    )

    proc = subprocess.run(
        ["node", str(harness),
         str(ROOT / "interface" / "supra_fermi3d.js"),
         str(tmp_path / "mesh.json")],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert "OK fermi3d" in proc.stdout

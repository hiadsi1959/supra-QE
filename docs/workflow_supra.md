# Workflow détaillé — Supra-QE

Module **autonome** pour le calcul de la température critique supraconductrice
Tᶜ à partir d'une structure déjà relaxée.

**Version interface 1.4** : prise en charge des systèmes **non magnétiques et magnétiques**
(spin collinéaire, non collinéaire, SOC) sur **SCF et NSCF** ; exécution prévue sur **postes
de calcul performants** (voir magnétisme étape 1).

**Binaires** : Supra-QE lance les programmes depuis `supra-QE/bin/` (`QE_BIN_DIR`).
Installation type : branche **EPW 6.1** (`Program EPW v.6.1`) via
`./scripts/associer_binaires_qe.sh --copy /chemin/vers/q-e-EPW-6.1/bin`, puis
`./ARRETER.sh && ./DEMARRER.sh`.

---

## Résumé global — inputs générés (v1.4)

Générateur : `interface/supra_inputs.js` → `inputs/<mat>/classic/` ou `…/epw/`.

| Fichier | Non magnétique | Magnétique collinéaire | Magnétique non collin. / SOC |
|---------|----------------|------------------------|------------------------------|
| **scf.in / nscf.in** | smearing métal, pas de `nspin` | `nspin=2` + `starting_magnetization(i)` | `nspin=4` ; SOC : `lspinorb=.true.` |
| **ph.in** (WF1) | `electron_phonon=interpolated` | pas de `nspin` (save SCF) | idem |
| **ph.in** (WF2) | `fildvscf`, pas d’`electron_phonon` | idem | idem |
| **q2r / matdyn** (WF1) | `la2F` pour α²F | inchangé | inchangé |
| **epw.in** (WF2) | `eliashberg`, `liso`, `temps`, `muc` | **`lsda='up'`** (ou `down`), **`a2f=.true.`**, **`eliashberg=.false.`** (EPW 6.1 LSDA) | Éliashberg par défaut — **doc EPW** |
| **fs.in** | `&fermi` | idem | idem |

**WF2 collinéaire :** EPW 6.1 refuse **LSDA + Éliashberg** (`readin.f90`) ; la voie WF2 magnétique
vise le couplage e–p / α²F LSDA, pas Tᶜ Éliashberg. **WF1** reste la référence McMillan pour λ / Tᶜ(μ*) en collinéaire.

---

## Vue d'ensemble

```
[Structure Relaxée]  →  1. SCF dense  →  2. NSCF dense  →  3. ph.x (DFPT)  →  4. q2r.x  →  5. matdyn.x  →  Tᶜ
```

Chaque étape est strictement séquentielle : la suivante ne démarre que si
`JOB DONE` est trouvé dans la sortie de la précédente.

---

## Étape 0 — Structure relaxée

Entrée : un fichier `<material>.vc-relax.out` (ou `<material>.relax.out`)
terminé. L'interface extrait automatiquement :

- `ibrav`, `celldm(1)` (alat),
- `CELL_PARAMETERS`,
- `ATOMIC_SPECIES` (avec pseudos),
- `ATOMIC_POSITIONS`,
- `ecutwfc`, `ecutrho`.

Fichier généré côté serveur : `inputs/<material>/<material>.vc-relax.out`
et `inputs/<material>/<material>.structure.json`.

---

## Étape 1 — SCF métallique (`pw.x`)

**Magnétisme (v1.4)** — dans l’onglet Calculs, section SCF :

| Mode interface | Clés QE ajoutées |
|----------------|------------------|
| Non magnétique | (défaut, nspin = 1) |
| Spin collinéaire | `nspin = 2`, `starting_magnetization(i)` par espèce |
| Non collinéaire | `nspin = 4`, `starting_magnetization(i)` |
| Spin-orbite (SOC) | `lspinorb = .true.`, `nspin = 4` + pseudos FR |

Les mêmes réglages sont **recopiés sur NSCF** (classic et EPW) à la génération.
Le SCF utilisateur peut aussi définir le magnétisme : l’interface le **relit** (`detectMagModeFromScf`).
**ph.x** : pas de clés spin dans `ph.in` — le spin vient du **save** produit par le SCF magnétique.
**epw.x** : voir le tableau « Résumé global » (LSDA collinéaire vs Éliashberg).

**Onglet Résultats (v1.4)** : après `scf.out`, l’exploration lit le **mode magnétique**, `nspin`, `|M|` et `M_total` (Bohr mag/cell), plus l’input SCF utilisateur si présent. Le journal, le catalogue (**1a · Magnétisme**), la synthèse et les KPI affichent ces grandeurs avec des **remarques d’interprétation** (N(E_F) par spin, prudence Tᶜ BCS). Pas encore : courbes spin-résolues, comparaison ↑↓ spin, export dédié magnétisme.

**Particularité métallique** : occupation par smearing (métaux simples ou magnétiques métalliques).

| Paramètre   | Valeur conseillée                              |
|-------------|------------------------------------------------|
| `smearing`  | `mv` (Marzari-Vanderbilt) ou `mp` (Methfessel-Paxton) |
| `degauss`   | 0.01 – 0.02 Ry                                 |
| `ecutwfc`   | ≥ 60 Ry (selon le pseudo NC)                   |
| `ecutrho`   | 4×–8× `ecutwfc`                                |
| `K_POINTS`  | grille standard, ex. **8 × 8 × 8**             |
| `conv_thr`  | 1.0d-10                                        |

Sortie : `<material>.scf.out` (+ `<material>_outdir/`).

**Contrôle métal / isolant.** Après `JOB DONE`, l’interface lit occupations
fractionnaires, le flag QE (« insulating » / « metallic ») et un éventuel
gap imprimé. Un gap ≳ 0,15 eV **arrête** la chaîne e–p / Tᶜ : sans surface
de Fermi, pas de paires de Cooper conventionnelles.

**Étapes communes WF1 ↔ WF2.** L’interface reprend sans relancer :

- **SCF** : `scf.out` « JOB DONE » sur l’autre voie (dossier `outputs/<mat>/…` ou outdir QE).
- **ph.x (vers WF2 uniquement)** : un `ph.out` terminé en voie **classique** (après NSCF) est
  accepté pour enchaîner le NSCF coarse EPW puis `epw.x`.

En passant de WF2 → WF1, le **NSCF dense** et un **ph.x** lancé avant NSCF en EPW ne suffisent pas :
il faut le NSCF classique puis relancer `ph.x` si besoin. Les durées restantes affichées dans
**Calculs** tiennent compte du PC qui exécute l’API (CPU, RAM, MPI saisis).

---

## Étape 2 — NSCF dense (`pw.x`)

**But** : grille `k` très dense pour cartographier précisément la surface
de Fermi. Sur cette grille, `la2F = .true.` est activé pour préparer
le couplage électron-phonon.

| Paramètre   | Valeur conseillée                              |
|-------------|------------------------------------------------|
| `calculation` | `nscf`                                       |
| `K_POINTS`  | **16³**, **24³**, voire **32³**                |
| `la2F`      | `.true.`                                       |
| `conv_thr`  | 1.0d-10                                        |

Sortie : `<material>.nscf.out`.

> **Input `fs.in`.** Avec **Générer les inputs**, Supra-QE écrit aussi
> `inputs/<material>/<voie>/<material>.fs.in` (namelist `&fermi`, même
> `prefix` / `outdir` que le SCF). Ce fichier sert à **`fs.x`** après NSCF ;
> il ne lance pas automatiquement la surface 3D pendant la chaîne Tᶜ.

---

## Étape 3 — Phonons + couplage e-p (`ph.x`)

**Cœur du calcul.** Matrice dynamique + éléments de matrice du couplage
électron-phonon sur la grille `q`.

Paramètres-clés (`&INPUTPH`) :

```fortran
fildvscf        = 'aldv'
electron_phonon = 'interpolated'   ! ou 'simple'
tr2_ph          = 1.0d-12
ldisp           = .true.
nq1, nq2, nq3   = 4, 4, 4          ! q-grille modeste
```

> ⚠️ **Norm-Conserving uniquement.** USPP/PAW sont refusés par l'interface :
> le calcul de `ph.x` ne supporte pas le couplage e-p sur ces pseudos.

Sortie : `<material>.ph.out` + `matdyn0`, `matdyn1`, … (fichiers de matrice
dynamique par point q).

### Reprise après coupure (`ph.x`)

Si le calcul s'arrête (coupure, kill, crash) **sans** `JOB DONE`, Quantum ESPRESSO
peut reprendre tant que le dossier **`outdir/_ph0/`** (et `prefix.phsave/`) est intact :

- l'interface affiche **⏸ interrompu · reprise possible** et le bouton **♻️ Reprendre** ;
- l'input est patché avec `recover = .true.` ;
- le journal `.out` est **complété** (append), pas effacé ;
- l'API refuse une reprise sans `recover`, sans `_ph0/` ni `.out` partiel, ou si `ph.x` tourne encore ;
- l'API refuse un **🚀 Lancer** « neuf » tant que `_ph0/` existe sans `recover = .true.`.

Ne pas relancer **🚀 Lancer** sur ph.x dans ce cas (cela repartirait de zéro) :
utiliser **♻️ Reprendre**. Pour `pw.x` (SCF/NSCF), la reprise utilise
`restart_mode = 'restart'` si `prefix.save` existe.

### Convergence asymétrique K vs Q

| Aspect          | Grille `k` (NSCF) | Grille `q` (ph.x) |
|-----------------|-------------------|-------------------|
| But             | surface de Fermi  | dispersions de phonons |
| Taille typique  | 16³ – 32³         | 4³ – 6³           |
| Coût            | linéaire          | très non-linéaire |

L'interface impose : **chaque axe de `k` doit être un multiple entier
de l'axe correspondant de `q`** (ratio ≥ 2, ≥ 4 conseillé).

---

## Étape 4 — Post-traitement (`q2r.x` + `matdyn.x`)

### 4a. `q2r.x`

Transforme les matrices dynamiques de l'espace réciproque (`matdyn*`) en
constantes de force interatomiques en espace réel (fichier `ifc.fc`).

```fortran
&INPUT
   fildyn = 'matdyn'
   flfrc  = 'ifc.fc'
   zasr   = 'simple'
/
```

### 4b. `matdyn.x`

Calcule la DOS phononique et, avec `la2F = .true.`, interpole α²F(ω) / λ
à partir des coefficients e–p (QE 7.x).  
**Namelist** : uniquement les clés de `matdyn.x` (`flfrc`, `asr`, `dos`,
`nk*`, `DeltaE`, `la2F`, `amass`, …).  
Ne pas mettre `electron_phonon`, `fila2F` ni `mu` (clés `ph.x` / `lambda.x`
— refusées par le namelist QE 7.5).

```fortran
&INPUT
   asr     = 'simple'
   flfrc   = 'ifc.fc'
   dos     = .true.
   nk1 = 8, nk2 = 8, nk3 = 8   ! dense pour intégrer α²F
   DeltaE  = 1.0
   la2F    = .true.
/
```

μ* et Tᶜ (McMillan / Allen–Dynes) sont calculés dans l’**onglet Résultats**
à partir de α²F / λ extraits des sorties.

### Sortie attendue

Fichiers type `a2F.dos`, `elph.inp_lambda.*`, et dans le journal matdyn
des lignes `lambda` / `<log w>`. Tᶜ(μ*) : bouton Explorer dans l’interface.

### Formules

**McMillan (1968)** :

$$
T_c = \frac{\omega_{\log}}{1.20}\,\exp\!\left[-\frac{1.04(1+\lambda)}{\lambda - \mu^\*(1+0.62\lambda)}\right]
$$

**Allen–Dynes (1975)** : ajoute les facteurs correctifs `f1`, `f2`
dépendant de λ, μ* et ω₂/ω_log.

---

## Paramètres pré-remplis par défaut

| Paramètre              | Valeur par défaut | Pourquoi                          |
|------------------------|-------------------|-----------------------------------|
| `smearing`             | `mv`              | meilleur compromis pour les métaux|
| `degauss`              | 0.02 Ry           | standard supra conventionnel      |
| `k_scf`                | 8 × 8 × 8         | suffisant pour la densité SCF     |
| `k_nscf`               | 24 × 24 × 24      | dense pour la surface de Fermi    |
| `q_phonon`             | 4 × 4 × 4         | équilibre coût / précision        |
| `tr2_ph`               | 1.0d-12           | convergence stricte des phonons   |
| `electron_phonon`      | `interpolated`    | recommandation actuelle de QE     |
| `μ*`                   | 0.10              | standard littérature (95 %)       |
| `ecutwfc / ecutrho`    | hérités du vc-relax | cohérence avec la relaxation    |

---

## Sécurité et autonomie

`supra-QE` est totalement **indépendant** des autres projets :

- pseudos uniquement dans `supra-QE/pseudos/` (uploadables via l'interface),
- outputs dans `supra-QE/outputs/`,
- inputs générés dans `supra-QE/inputs/<material>/` (voir ci-dessous),
- aucun chemin n'est lu en dehors du dossier `supra-QE/`.

### Fichiers `.in` générés (par voie)

| Voie | Fichiers (dans `inputs/<mat>/classic/` ou `…/epw/`) |
|------|--------------------------------------------------------|
| **classic** | `scf`, `nscf`, `ph`, `q2r`, `matdyn`, **`fs`** (+ aide `alpha2f.README` optionnelle) |
| **epw** | `scf`, `ph`, `nscf`, `epw`, **`fs`** |

---

## Post-traitement — surface de Fermi 3D (`fs.x`)

**Hors chaîne automatique** (après **SCF + NSCF** `JOB DONE`).

| Élément | Détail |
|---------|--------|
| Prérequis | Grille **k régulière** au NSCF ; densité dans le `outdir` du SCF |
| Input | `<material>.fs.in` (généré par l’interface) |
| Commande | `fs.x < <material>.fs.in > <material>.fs.out` |
| Sortie | `<material>.bxsf` (format **XCrySDen**) |
| Visualisation | `xcrysden --bxsf <material>.bxsf` |

Dans l’UI (**Résultats → Anisotropie**) :

- **Lancer fs.x (générer .bxsf)** — actif après NSCF OK ;
- **Visualiser la surface de Fermi** — actif quand un `.bxsf` est trouvé ;
- **Fin des calculs — ouvrir Résultats** — tente `fs.x` puis l’exploration.

L’histogramme E−E_F reste une analyse d’**occupation** ; seul XCrySDen affiche
la **géométrie** 3D de la surface de Fermi.

Binaires : lier `fs.x` (et le reste) avec
`./scripts/associer_binaires_qe.sh /chemin/vers/qe/bin` → `supra-QE/bin/`.

---

## 🌟 Méthode alternative — EPW (Wannier + Éliashberg)

Sélectionnable dans l’onglet **Calculs** (cartes WF1 / WF2).
Cette méthode remplace la chaîne `q2r.x → matdyn.x` par un seul programme
`epw.x` qui :

1. **Wannierise** les fonctions d'onde du NSCF en fonctions de Wannier localisées
   (appelle `wannier90` en interne),
2. **Transforme** les matrices électron-phonon dans la base de Wannier,
3. **Interpole** sur des grilles K et Q ultra-denses (par défaut 40³),
4. Résout les **équations d'Éliashberg** (isotrope ou anisotrope) et donne
   directement Tᶜ et le gap Δ.

### Workflow EPW

```
[Structure relaxée] → 1. SCF → 2. ph.x (dvscf + dyn) → [regroupement save/] → 3. NSCF coarse + nbnd élevé → 4. epw.x → Tᶜ + Δ
```

L'ordre `ph.x` **avant** `nscf` est celui de la documentation EPW : `ph.x` doit
repartir des fonctions d'onde SCF, or le NSCF les écrase dans `outdir`. Entre
`ph.x` et `epw.x`, les matrices dynamiques et les `dvscf` doivent être regroupés
dans un dossier `save/` (script `pp.py` livré avec EPW).

### Spécificités à respecter

| Étape | Particularité EPW                                                    |
|-------|----------------------------------------------------------------------|
| ph.x  | lancé **juste après le SCF**, `fildvscf` sauvegardé, **sans** `electron_phonon=interpolated` |
| save/ | `python3 $EPW/bin/pp.py` regroupe `*.dyn*` et `_ph0/*.dvscf*` — lu par `dvscf_dir` |
| NSCF  | lancé **après** `ph.x` : `K_POINTS crystal` = `nk1×nk2×nk3` (grille **complète**, **sans** `nosym` — EPW ≥5.3), `nbnd` **élevé** |
| epw.x | `nk1,nk2,nk3` == grille NSCF, `nq1,nq2,nq3` == grille ph.x            |

### Fenêtres de Wannier (énergies en eV, EF = 0)

| Paramètre       | Valeur par défaut | Rôle                                              |
|-----------------|-------------------|---------------------------------------------------|
| `dis_win_min`   | −3.0              | borne inférieure de la fenêtre de désintrication  |
| `dis_win_max`   | 15.0              | borne supérieure (doit englober assez de bandes)  |
| `dis_froz_min`  | −3.0              | bandes **gelées** entièrement incluses            |
| `dis_froz_max`  | 8.0               | bornes de la fenêtre gelée                         |
| `nbndsub`       | 5                 | nombre de fonctions de Wannier finales            |
| `proj(:)`       | `Xx:sp3d2`        | projections initiales (1 par espèce)              |

### Magnétisme et EPW 6.1

| Régime | Contenu typique de `epw.in` généré |
|--------|-------------------------------------|
| **Non magnétique** | `eliashberg=.true.`, `liso` ou `laniso`, balayage `temps` |
| **Spin collinéaire** | `lsda='up'` (spin ↑ ; `'down'` possible via paramètre avancé `epw_lsda`), `a2f=.true.`, **`eliashberg=.false.`** |
| **Non collinéaire / SOC** | Éliashberg comme non magnétique — **validation manuelle** recommandée |

Spin collinéaire : optionnel `epw_lsda: 'down'` dans les paramètres passés au générateur (défaut `'up'`).

### Équations d'Éliashberg (non magnétique ou cas EPW compatibles)

| Paramètre       | Valeur par défaut | Rôle                                              |
|-----------------|-------------------|---------------------------------------------------|
| `liso` / `laniso` | `liso=.true.`   | isotrope (rapide) vs anisotrope (gap par bande)   |
| `muc`           | 0.10              | μ* écranter (identique au classique)              |
| `fsthick`       | 0.4 eV            | fenêtre autour de EF utilisée pour les e-p        |
| `degaussw`      | 0.05 eV           | smearing électronique                              |
| `degaussq`      | 0.5 meV           | smearing phonon                                    |
| `nkf, nqf`      | 40 × 40 × 40      | grilles fines d'interpolation                      |
| `nstemp`        | 30                | nombre de températures balayées                    |
| `temps`         | 30 K              | température max                                    |

### Sortie EPW

`<material>.epw.out` contient typiquement :

```
Electron-phonon coupling strength = 0.85
omega_log = 412.3 K
Temperature   30.000 K   max Delta = 0.000 meV
Temperature   25.000 K   max Delta = 1.234 meV
...
Temperature    1.000 K   max Delta = 2.987 meV
Tc = 28.4 K
```

L'interface extrait automatiquement λ, ω_log, Tᶜ, le gap Δ(T~0) et
Δ_k (si `laniso`), et les affiche dans l’onglet **Résultats** (journal +
spectres + anisotropie).

---

## Calcul long ou interface « figée »

Sur un **PC de calcul**, `ph.x` et `epw.x` peuvent tourner **plusieurs jours** sans que le
fichier `.out` soit modifié : l’interface affiche alors **⏳ actif · log silencieux** (processus
détecté) — **ne relance pas** la même étape en parallèle.

| Affichage | Signification | Action |
|-----------|---------------|--------|
| **⏳ actif · log silencieux** | QE tourne, journal peu ou pas mis à jour | Attendre · **↻ Revérifier** · `tail -f` sur le `.out` |
| **⚠ journal figé · à confirmer** | Pas d’écriture depuis ~15 min, détection processus incertaine | `./DEMARRER.sh` si l’API a été relancée · **↻ Revérifier** · `pgrep -af ph.x` |
| **⏸ interrompu · reprise possible** | Pas de `JOB DONE`, fichiers de reprise présents | **♻️ Reprendre** sur la carte (recover ph.x / restart pw.x) |
| **❌ erreur QE** | Processus absent, signature d’erreur dans le `.out` | Lire le journal · corriger · relancer l’étape |

L’enchaînement se **rafraîchit automatiquement** (~15 s) tant qu’un calcul est considéré actif.

**Bouton 🔍 Calcul figé ?** (en-tête du panneau ou sur la ligne de l’étape) :

1. Interroge le PC de calcul (processus `ph.x` / `pw.x` / `epw.x` + fichier `.out`).
2. Si le job **tourne encore** → proposer **✅ Activer la surveillance** (badge « surveillance · actif », refresh ~15 s).
3. Si le job **s’est arrêté** mais `_ph0/` ou `prefix.save` existe → **♻️ Reprendre** (recover / restart).
4. Sinon → **relance** ou **Terminal** / **Suivi** depuis la même fenêtre.

---

## Onglet Résultats — journal et surface de Fermi

Dès qu’un matériau est validé, l’exploration lit
`outputs/<matériau>/classic/`, `inputs/<matériau>/<voie>/` et `…/epw/`.

- **Journal** (fiche technique, onglet par défaut) : avancement des deux
  voies, **magnétisme v1.4** (mode, |M|, starting_mag, notes publication),
  états à E_F (k-points sur la SF, N(E_F), smearing), catalogue des
  grandeurs, remarques. **Ouvrir HTML** / **Ouvrir PDF** incluent le journal
  (magnétisme + KPI + synthèse). CSV / LaTeX / **rapport texte** : module Synthèse.
- **Analyse à E_F** : les paires de Cooper ne se forment que dans une
  coquille ~ ħω_log autour de E_F. Fenêtre d’analyse ±0,25 eV pour compter
  les k qui recoupent la SF ; `fsthick` EPW doit couvrir ħω_log.
- **Visualisation 3D** : **XCrySDen**, format QE `.bxsf`.
  1. Générer `<mat>.fs.in` (bouton **Générer les inputs**).
  2. Terminer **NSCF** (`JOB DONE`).
  3. Lancer **`fs.x`** (UI : barre **Surface de Fermi**, module **Anisotropie**,
     ou automatiquement via **Fin des calculs — ouvrir Résultats**).
  4. **Explorer tous les résultats** si le `.bxsf` vient d’être créé.
  5. **Visualiser** (API → XCrySDen sur le serveur) ou `xcrysden --bxsf` en local.
  L’histogramme E−E_F est une occupation, pas la SF géométrique.

---

## 🆚 Comparatif classique vs EPW

| Aspect                       | Classique (matdyn) | EPW                       |
|------------------------------|--------------------|---------------------------|
| Coût total                   | Modéré             | Élevé (Wannier + Eliashberg) |
| NSCF                         | très dense (24³)   | coarse + nbnd élevé        |
| Précision Tᶜ                 | bonne (McMillan)   | excellente (Éliashberg)    |
| Gap supraconducteur Δ        | non                | **oui** (isotrope/anisotrope) |
| Adapté aux matériaux         | conventionnels     | conventionnels **et** complexes |
| Sensibilité aux fenêtres     | aucune             | forte (Wannier)            |
| Publication-ready            | rapports / TP      | publications haut niveau   |

---

## Ordres de grandeur — temps wall-clock (fin de chaîne Tᶜ)

Estimations **indicatives**. Le goulot est presque toujours **`ph.x`** (classique)
puis **`epw.x`** (voie EPW). Facteurs ×2–×10 selon machine, MPI, ecut et pseudo.
Grilles par défaut : SCF 8³, NSCF 24³, q 4³ ; EPW nkf/nqf 40³.

### Poste labo / nœud ≈ 8–16 cœurs

| Complexité | Exemple | Atomes | WF1 classique | WF2 EPW |
|------------|---------|--------|---------------|---------|
| **Très simple** | Nb, Al BCC | 1 | **2–8 h** | **8–24 h** |
| **Simple** | Pb, Ta | 1 | **½–2 j** | **1–4 j** |
| **Moyen** | binaire 2–4 at. | 2–4 | **1–4 j** | **3–10 j** |
| **Complexe** | multicomposant | 8–20 | **1–3 sem.** | **plusieurs sem.** |
| **Très complexe** | supercellule / modes mous | ≫ 20 | souvent impraticable en DFPT dense | approximations / SSCHA |

### PC fort (ex. Intel Core i9-14900K, 64 Go+ RAM)

~24 P-cores utiles ; hyperthreading peu rentable pour QE → viser **`nprocs ≈ 16–24`**.
Gain typique vs 8–16 cœurs labo : **×1.5–×3** sur le wall-clock (pas linéaire : I/O + mémoire).

| Complexité | WF1 classique | WF2 EPW | Mémoire (ordre) |
|------------|---------------|---------|-----------------|
| Nb / Al (1 at., q 4³) | **~1–4 h** | **~4–12 h** | 8–24 Go |
| Pb / Ta | **~4–12 h** | **~1–2 j** | 16–40 Go |
| Binaire 2–4 at. | **~½–2 j** | **~2–5 j** | 32–64 Go+ |
| 8–20 at. | **plusieurs jours – 1–2 sem.** | **1–3+ sem.** | 64 Go souvent juste |

Conseils 14900K / 64 Go+ :
1. Ne pas lancer 32 MPI « pour remplir les cœurs » — saturation + swap.
2. Surveiller RAM pendant `ph.x` / EPW ; baisser ecut ou `nq` si swap.
3. Toujours valider **WF1** avant EPW ; smoke-test `nq=2³` pour enchaîner vite.
4. Annulation : bouton UI **Annuler le calcul** ou `POST /api/job/<id>/cancel`.

### Répartition typique (cas Nb / DEMO, WF1)

| Étape | Part du temps | Commentaire |
|-------|---------------|-------------|
| SCF + NSCF | ~5–15 % | NSCF dense coûte plus que SCF |
| **ph.x** | **~70–90 %** | scale ≈ Nq × coût DFPT (~ N_at³–⁴) |
| q2r + matdyn + α²F | ~1–5 % | rapide une fois les dyn.mats OK |
| EPW (Wannier + interp. + Δ(T)) | — | souvent **×2–×5** vs WF1 seul |

Les temps réels s’affichent dans le journal d’exécution (`elapsed` du job API)
et dans les sorties QE (`PWSCF` / `PHONON` wall time).
